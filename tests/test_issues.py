"""Issue publishing: one issue per record, follow-ups as comments, no duplicates, health issue opens and closes."""
import unittest

from monitor import calendar as cal_mod
from monitor.adapters import federal_register
from monitor.config import load_scope
from monitor.issues import HEALTH_MARKER, _MARKER_RE, health_state, publish
from monitor.util import utcnow
from monitor.store import Store
from monitor.util import today

from .helpers import FakeHttp, TempEnv, fr_routes, fr_search_row

SCOPE = load_scope()


class FakeGitHub:
    def __init__(self):
        self.issues, self.comments, self.labels = {}, [], set()

    def find_issues(self):
        out = {}
        for it in self.issues.values():
            m = _MARKER_RE.search(it["body"])
            if m:
                out[m.group(1)] = it
            if HEALTH_MARKER in it["body"]:
                out["__health__"] = it
        return out

    def ensure_labels(self, names):
        self.labels |= set(names)

    def create_issue(self, title, body, labels):
        n = len(self.issues) + 1
        self.issues[n] = {"number": n, "title": title, "body": body, "labels": labels, "state": "open"}
        return self.issues[n]

    def comment(self, number, body):
        self.comments.append((number, body))

    def set_state(self, number, state):
        self.issues[number]["state"] = state


def health_row(ok, source="federal_register", run_id="2026-12-25T01:00:00Z-fr"):
    return {"run_at": "2026-12-25T01:00:00Z", "run_id": run_id, "source": source, "ok": ok, "records_seen": 1,
            "sanity": {"count": 1}, "canary": {"ok": ok}, "problems": [] if ok else ["合理性查询为 0"]}


def record_run(store, rows):
    """What `monitor run` does at the end: write health rows, latest.json and last_run.json."""
    store.write_health(rows)
    return health_state(store, utcnow())


class Publishing(unittest.TestCase):
    def test_issue_once_then_comments(self):
        with TempEnv("2026-12-01T01:00:00Z") as tmp:
            store = Store(tmp / "data")
            rows = lambda p: [fr_search_row("2026-23435")] if p.get("conditions[docket_id]") == "CPSC-2023-0004" else []
            federal_register.run(SCOPE, store, FakeHttp(fr_routes(rows)), today(), "r")
            cal = cal_mod.build(store, today())
            store.add_events(cal_mod.reminder_events(store, cal))
            gh = FakeGitHub()
            log = publish(store, cal, today(), record_run(store, [health_row(True)]), client=gh)
            self.assertEqual(len(gh.issues), 1)
            issue = gh.issues[1]
            self.assertIn("sev:p1", issue["labels"])
            self.assertIn("type:dfr", issue["labels"])
            self.assertIn("<!-- record: fr:2026-23435 -->", issue["body"])
            self.assertIn("为什么判为相关", issue["body"])
            self.assertIn("2026-12-18", issue["body"])
            # the T-30 reminder for the withdrawal deadline went in as a comment on the same issue
            self.assertEqual([c[0] for c in gh.comments], [1])
            self.assertIn("T-30", gh.comments[0][1])
            self.assertEqual({r["action"] for r in log if "action" in r}, {"create", "comment"})
            # running publish again creates nothing new
            again = publish(store, cal, today(), health_state(store, utcnow()), client=gh)
            self.assertEqual(again, [])
            self.assertEqual(len(gh.issues), 1)

    def test_backfill_history_without_live_dates_gets_no_issue(self):
        with TempEnv("2026-12-25T01:00:00Z") as tmp:
            store = Store(tmp / "data")
            rows = lambda p: [fr_search_row("2026-22094")] if p.get("conditions[agencies][]") == "homeland-security-department" else []
            res = federal_register.run(SCOPE, store, FakeHttp(fr_routes(rows)), today(), "r")
            self.assertEqual(res.events[0]["severity"], "P1")
            cal = cal_mod.build(store, today())
            self.assertEqual(publish(store, cal, today(), None, client=FakeGitHub()), [])

    def test_health_issue_open_and_close(self):
        with TempEnv("2026-12-25T01:00:00Z") as tmp:
            store = Store(tmp / "data")
            gh = FakeGitHub()
            cal = cal_mod.build(store, today())
            publish(store, cal, today(), record_run(store, [health_row(False)]), client=gh)
            self.assertEqual(len(gh.issues), 1)
            self.assertIn("health", gh.issues[1]["labels"])
            publish(store, cal, today(), record_run(store, [health_row(False)]), client=gh)
            self.assertEqual(len(gh.issues), 1)  # same issue, new comment
            publish(store, cal, today(), record_run(store, [health_row(True)]), client=gh)
            self.assertEqual(gh.issues[1]["state"], "closed")

    def test_ecfr_failure_keeps_issue_open_when_fr_and_recall_recover(self):
        with TempEnv("2026-12-25T01:40:00Z") as tmp:
            store = Store(tmp / "data")
            gh = FakeGitHub()
            cal = cal_mod.build(store, today())
            # 01:37 eCFR run fails (eCFR runs once a day)
            publish(store, cal, today(), record_run(store, [health_row(False, "ecfr", "2026-12-25T01:37:00Z-ecfr")]), client=gh)
            self.assertEqual(gh.issues[1]["state"], "open")
            # 12:17 FR + recall run passes: the issue must stay open and say eCFR has not recovered
            env_now = "2026-12-25T12:20:00Z"
            import os
            os.environ["MONITOR_NOW"] = env_now
            health = record_run(store, [health_row(True, "federal_register", "2026-12-25T12:17:00Z-fr"),
                                        health_row(True, "cpsc_recall", "2026-12-25T12:17:00Z-recall")])
            self.assertFalse(health["all_ok"])
            self.assertEqual(list(health["problems"]), ["ecfr"])
            publish(store, cal, today(), health, client=gh)
            self.assertEqual(gh.issues[1]["state"], "open")
            self.assertIn("仍未恢复：`ecfr`", gh.comments[-1][1])
            # next day eCFR passes -> closed
            os.environ["MONITOR_NOW"] = "2026-12-26T01:40:00Z"
            publish(store, cal, today(), record_run(store, [health_row(True, "ecfr", "2026-12-26T01:37:00Z-ecfr")]), client=gh)
            self.assertEqual(gh.issues[1]["state"], "closed")

    def test_missing_health_record_of_this_run_counts_as_failure(self):
        with TempEnv("2026-12-25T01:00:00Z") as tmp:
            store = Store(tmp / "data")
            gh = FakeGitHub()
            cal = cal_mod.build(store, today())
            h0 = health_state(store, utcnow())  # run crashed before writing anything
            self.assertFalse(h0["all_ok"])
            self.assertIn("(本次运行)", h0["problems"])
            record_run(store, [health_row(True)])
            import os
            os.environ["MONITOR_NOW"] = "2026-12-25T04:00:00Z"  # 3 h later, the next run left no record
            h1 = health_state(store, utcnow())
            self.assertEqual(list(h1["problems"]), ["(本次运行)"])
            publish(store, cal, today(), h1, client=gh)
            self.assertEqual(len(gh.issues), 1)
            self.assertIn("运行可能中途崩溃", gh.issues[1]["body"])

    def test_dry_run_writes_previews_only(self):
        with TempEnv("2026-12-25T01:00:00Z") as tmp:
            store = Store(tmp / "data")
            rows = lambda p: [fr_search_row("2026-23435")] if p.get("conditions[docket_id]") == "CPSC-2023-0004" else []
            federal_register.run(SCOPE, store, FakeHttp(fr_routes(rows)), today(), "r")
            cal = cal_mod.build(store, today())
            out = publish(store, cal, today(), record_run(store, [health_row(True)]), client=None, preview_dir=tmp / "preview")
            self.assertTrue(all(a["dry_run"] for a in out))
            self.assertTrue((tmp / "preview" / "fr_2026-23435_published.md").exists())
            self.assertFalse((tmp / "data" / "outbox").exists())


if __name__ == "__main__":
    unittest.main()
