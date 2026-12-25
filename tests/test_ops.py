"""第 4 步：运维。HTTP 重试（429 的 Retry-After、断流、解压错误）、HTML 验证页判失败、整轮时限、看门狗。
全部用假的网络层，不连外网。
"""
import email.message
import http.client
import io
import time
import unittest
import urllib.error
import zlib

from monitor.adapters import ecfr
from monitor.cli import run_sources
from monitor.config import load_scope
from monitor.http import BudgetExceeded, FetchError, HttpClient
from monitor.store import Store
from monitor.util import today
from monitor.watchdog import watchdog_state

from .helpers import ECFR_FULL, FakeGitHub, FakeHttp, TempEnv, ecfr_routes

SCOPE = load_scope()


class Resp:
    def __init__(self, body: bytes, status=200, headers=None):
        self._body, self.status = body, status
        self.headers = email.message.Message()
        for k, v in (headers or {}).items():
            self.headers[k] = v

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def http_error(code, headers=None, body=b"err"):
    h = email.message.Message()
    for k, v in (headers or {}).items():
        h[k] = v
    return urllib.error.HTTPError("https://x.test/a", code, "x", h, io.BytesIO(body))


class Scripted:
    """Fake urlopen: returns or raises the scripted items in order."""

    def __init__(self, *items):
        self.items, self.calls = list(items), 0

    def __call__(self, req, timeout=None):
        self.calls += 1
        item = self.items.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item


def client(*items, **kw):
    sleeps = []
    c = HttpClient(opener=Scripted(*items), sleep=sleeps.append, pause=0, **kw)
    return c, sleeps


class HttpRetries(unittest.TestCase):
    def test_429_respects_retry_after(self):
        c, sleeps = client(http_error(429, {"Retry-After": "7"}), Resp(b'{"ok": 1}'))
        self.assertEqual(c.get_json("https://x.test/a"), {"ok": 1})
        self.assertGreaterEqual(sleeps[0], 7)
        self.assertLess(sleeps[0], 7 + 2)  # small jitter only
        self.assertEqual([x.status for x in c.calls], [429, 200])

    def test_incomplete_read_is_retried_and_logged(self):
        c, _ = client(http.client.IncompleteRead(b"partial"), Resp(b'{"ok": 2}'))
        self.assertEqual(c.get_json("https://x.test/a"), {"ok": 2})
        self.assertEqual(len(c.calls), 2)
        self.assertIsNone(c.calls[0].status)
        self.assertIn("IncompleteRead", c.calls[0].error)

    def test_bad_deflate_is_retried(self):
        c, _ = client(Resp(b"not deflate", headers={"Content-Encoding": "deflate"}),
                      Resp(zlib.compress(b'{"ok": 3}'), headers={"Content-Encoding": "deflate"}))
        self.assertEqual(c.get_json("https://x.test/a"), {"ok": 3})
        self.assertEqual(len(c.calls), 2)

    def test_retries_exhausted_raise_fetch_error(self):
        c, _ = client(http.client.IncompleteRead(b""), http.client.IncompleteRead(b""), http.client.IncompleteRead(b""))
        with self.assertRaises(FetchError):
            c.get_json("https://x.test/a")

    def test_html_verification_page_is_a_failure_not_text(self):
        page = b"<!DOCTYPE html><html><head><title>Request Access</title></head><body>verify you are human</body></html>"
        c, _ = client(Resp(page, headers={"Content-Type": "text/html"}), Resp(page), Resp(page))
        with self.assertRaises(FetchError) as cm:
            c.get_text("https://www.ecfr.gov/api/versioner/v1/full/2026-11-18/title-16.xml")
        self.assertIn("HTML", str(cm.exception))


class RunBudget(unittest.TestCase):
    def test_expired_budget_makes_no_request(self):
        c, _ = client(Resp(b"{}"), deadline=time.monotonic() - 1)
        with self.assertRaises(BudgetExceeded):
            c.get_json("https://x.test/a")
        self.assertEqual(c.opener.calls, 0)

    def test_run_sources_records_health_when_budget_runs_out(self):
        opened = Scripted()
        with TempEnv("2026-12-25T01:00:00Z") as tmp:
            rows, _ = run_sources(["fr", "ecfr", "recall"], data_dir=tmp / "d", calendar_dir=tmp / "c", budget_seconds=0,
                                  http_factory=lambda: HttpClient(opener=opened, sleep=lambda s: None, pause=0))
            self.assertEqual(opened.calls, 0)
            self.assertEqual([r["ok"] for r in rows], [False, False, False])
            self.assertTrue(all("整轮时限" in r["problems"][0] for r in rows))
            self.assertEqual(set(Store(tmp / "d").health_latest()), {"federal_register", "ecfr", "cpsc_recall"})

    def test_ecfr_stops_at_the_budget_instead_of_failing_every_part(self):
        calls = {"n": 0}

        def budget_after_canary(path, p):
            calls["n"] += 1
            if "/versions/" in path and p.get("part") != "1263":
                return BudgetExceeded("https://www.ecfr.gov" + path)
            return None
        with TempEnv("2026-12-25T01:00:00Z") as tmp:
            with self.assertRaises(BudgetExceeded):
                ecfr.run(SCOPE, Store(tmp), FakeHttp(budget_after_canary, ecfr_routes("2026-11-18", ECFR_FULL)), today(), "r")
            self.assertLess(calls["n"], 6)


class Watchdog(unittest.TestCase):
    def _health(self, store, run_at, successes):
        store.write_health([{"run_at": run_at, "run_id": f"{run_at}-{src}", "source": src, "ok": True, "records_seen": 1,
                             "problems": []} for src in successes])

    def test_recent_runs_are_fine(self):
        with TempEnv("2026-12-25T01:40:00Z") as tmp:
            store = Store(tmp)
            self._health(store, "2026-12-25T01:37:00Z", ["federal_register", "ecfr", "cpsc_recall"])
            self.assertEqual(watchdog_state(store, SCOPE)["problems"], {})

    def test_no_run_for_36_hours(self):
        with TempEnv("2026-12-23T00:17:00Z") as tmp:
            env = TempEnv.current
            store = Store(tmp)
            self._health(store, "2026-12-23T00:17:00Z", ["federal_register", "ecfr", "cpsc_recall"])
            env.set_now("2026-12-24T13:00:00Z")  # 36 h 43 min later, nothing ran
            st = watchdog_state(store, SCOPE)
            self.assertIn("(定时任务)", st["problems"])
            self.assertFalse(st["all_ok"])

    def test_one_source_not_successful_for_too_long(self):
        with TempEnv("2026-12-22T01:37:00Z") as tmp:
            env = TempEnv.current
            store = Store(tmp)
            self._health(store, "2026-12-22T01:37:00Z", ["ecfr"])
            env.set_now("2026-12-24T12:17:00Z")
            self._health(store, "2026-12-24T12:17:00Z", ["federal_register", "cpsc_recall"])
            st = watchdog_state(store, SCOPE)
            self.assertEqual(list(st["problems"]), ["ecfr"])  # 58 h without an eCFR success (limit 48 h)

    def test_watchdog_opens_the_health_issue(self):
        from monitor.watchdog import publish_watchdog
        with TempEnv("2026-12-25T01:00:00Z") as tmp:
            store = Store(tmp)
            gh = FakeGitHub()
            publish_watchdog(gh, watchdog_state(store, SCOPE))  # never ran at all
            self.assertEqual(len(gh.issues), 1)
            self.assertIn("看门狗", gh.issues[1]["body"])


if __name__ == "__main__":
    unittest.main()
