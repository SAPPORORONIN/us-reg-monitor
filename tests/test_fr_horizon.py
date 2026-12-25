"""批 2 第 1 步：FR 补抓长合规期规则（延后项 L1）。

FR 的常规查询只按发布日回看（首跑 90 天、之后游标前 3 天）。发布早于这个窗口、但生效日或意见截止还在以后的规则，
要靠 conditions[effective_date][gte] 和 conditions[comment_date][gte] 两个条件补抓（comments_close_date 参数不存在，
FR API 返回 400）。补抓查询的范围和常规查询一致（机构 + CFR 部分 + 重点案卷），每条查询只在第一次出现时跑一次。

带「合成」字样的用例改的是官方原始响应的副本，fixture 文件本身不改。
"""
import copy
import unittest

from monitor import calendar as cal_mod
from monitor.adapters import federal_register
from monitor.cli import run_sources
from monitor.config import load_scope
from monitor.http import FetchError
from monitor.issues import health_state, issue_title, publish
from monitor.store import Store
from monitor.util import today, utcnow

from .helpers import FakeGitHub, FakeHttp, TempEnv, fr_routes, fr_search_row

SCOPE = load_scope()
HORIZON_KEYS = ("conditions[effective_date][gte]", "conditions[comment_date][gte]")


def long_horizon_rule(number="2026-09901", published="2026-08-03", effective="2027-08-03"):
    """合成：以真实的 2026-23435（16 CFR 1263）为底，改成一份发布早于 90 天窗口、生效日在一年以后的终版规则。"""
    row = fr_search_row("2026-23435")
    row = copy.deepcopy(row)
    row.update({"document_number": number, "type": "Rule", "action": "Final rule.", "publication_date": published,
                "effective_on": effective, "comments_close_on": None,
                "dates": f"This rule is effective {effective}.", "docket_ids": ["Docket No. CPSC-2025-9901"],
                "html_url": f"https://www.federalregister.gov/documents/x/{number}",
                "json_url": f"https://www.federalregister.gov/api/v1/documents/{number}.json"})
    return row


def is_horizon(p):
    return any(k in p for k in HORIZON_KEYS)


def seed_incremental_state(store, cursor="2026-12-24"):
    """A source that already had its first run: the normal query only looks back overlap_days from the cursor."""
    store.save_state("federal_register", {"cursor_date": cursor, "last_success_at": f"{cursor}T12:17:00Z",
                                          "last_since": "2026-12-21"})


def horizon_1263(row):
    """Serve `row` only to a horizon query on 16 CFR 1263, like the real API would filter it."""
    def rows(p):
        if is_horizon(p) and p.get("conditions[cfr][part]") == "1263":
            return [row]
        return []
    return rows


class Horizon(unittest.TestCase):
    def test_old_rule_with_future_effective_date_is_found_and_opens_issue(self):
        with TempEnv("2026-12-25T01:00:00Z") as tmp:
            store = Store(tmp / "data")
            seed_incremental_state(store)
            http = FakeHttp(fr_routes(horizon_1263(long_horizon_rule())))
            res = federal_register.run(SCOPE, store, http, today(), "r")
            self.assertTrue(res.ok, res.problems)
            ev = {e["event_id"]: e for e in res.events}["fr:2026-09901/published"]
            self.assertEqual(ev["severity"], "P1")
            self.assertTrue(ev["backfill"])  # found by the catch-up query, not by the publication-date window
            self.assertEqual(ev["dates"]["effective"]["value"], "2027-08-03")
            rec = store.latest("federal_register", "fr:2026-09901")
            self.assertTrue(any(q.startswith("horizon_effective_date:") for q in rec["meta"]["matched_queries"]))
            cal = cal_mod.build(store, today())
            gh = FakeGitHub()
            store.write_health([res.health_row(http)])
            publish(store, cal, today(), health_state(store, utcnow()), client=gh)
            titles = [it["title"] for it in gh.issues.values()]
            self.assertEqual(len(titles), 1)
            self.assertIn("生效 2027-08-03", titles[0])
            self.assertEqual(titles[0], issue_title(ev))

    def test_horizon_queries_use_both_date_conditions_and_the_same_scope_as_normal_queries(self):
        with TempEnv("2026-12-25T01:00:00Z") as tmp:
            store = Store(tmp / "data")
            seed_incremental_state(store)
            http = FakeHttp(fr_routes())
            federal_register.run(SCOPE, store, http, today(), "r")
            searches = [p for path, p in http.requested if path.endswith("/documents.json") and p.get("per_page") != "1"]
            horizon = [p for p in searches if is_horizon(p)]
            normal = [p for p in searches if not is_horizon(p)]
            self.assertTrue(all("comments_close_date" not in k for p in searches for k in p))
            for p in horizon:
                self.assertNotIn("conditions[publication_date][gte]", p)  # unbounded by publication date ...
                self.assertIn(p.get("conditions[effective_date][gte]", p.get("conditions[comment_date][gte]")), ("2026-12-25",))
            scope_keys = lambda p: tuple(sorted((k, str(v)) for k, v in p.items() if k.startswith("conditions[")
                                                and "date]" not in k))
            # ... but bounded by exactly the agencies / CFR parts / dockets of the normal queries, once per condition
            self.assertEqual(sorted(map(scope_keys, horizon)), sorted(map(scope_keys, normal * 2)))
            self.assertEqual(len(horizon), 2 * len(federal_register.build_queries(SCOPE)))

    def test_horizon_runs_once_per_query_and_again_only_for_a_new_query(self):
        with TempEnv("2026-12-25T01:00:00Z") as tmp:
            store = Store(tmp / "data")
            seed_incremental_state(store)
            self.assertTrue(federal_register.run(SCOPE, store, FakeHttp(fr_routes()), today(), "r1").ok)
            again = FakeHttp(fr_routes())
            federal_register.run(SCOPE, store, again, today(), "r2")
            self.assertEqual([p for _, p in again.requested if is_horizon(p)], [])
            # a query added to the config later gets its own catch-up, the old ones do not run again
            scope = load_scope()
            scope.sources["federal_register"]["queries"].append({"id": "cpsc_new_term", "agencies": ["CPSC"], "term": "quilt"})
            third = FakeHttp(fr_routes())
            federal_register.run(scope, store, third, today(), "r3")
            hz = [p for _, p in third.requested if is_horizon(p)]
            self.assertEqual(len(hz), 2)
            self.assertTrue(all(p.get("conditions[term]") == "quilt" for p in hz))

    def test_stored_record_found_again_by_catch_up_is_not_duplicated(self):
        with TempEnv("2026-12-01T01:00:00Z") as tmp:
            store = Store(tmp / "data")
            dfr = lambda p: [fr_search_row("2026-23435")] if p.get("conditions[docket_id]") == "CPSC-2023-0004" else []
            first = federal_register.run(SCOPE, store, FakeHttp(fr_routes(dfr)), today(), "r1")
            gh = FakeGitHub()
            cal = cal_mod.build(store, today())
            store.add_events(cal_mod.reminder_events(store, cal))
            store.write_health([first.health_row(FakeHttp())])
            publish(store, cal, today(), health_state(store, utcnow()), client=gh)
            self.assertEqual(len(gh.issues), 1)
            n_events = len(list(store.iter_events()))
            # simulate a query whose catch-up has not run yet and that returns the stored record
            st = store.state("federal_register")
            st["horizon_done"] = {}
            store.save_state("federal_register", st)
            hz = lambda p: [fr_search_row("2026-23435")] if is_horizon(p) else []
            second = federal_register.run(SCOPE, store, FakeHttp(fr_routes(hz)), today(), "r2")
            self.assertTrue(second.ok, second.problems)
            self.assertEqual(second.events, [])
            self.assertEqual(len(list(store.iter_events())), n_events)
            cal = cal_mod.build(store, today())
            publish(store, cal, today(), health_state(store, utcnow()), client=gh)
            self.assertEqual(len(gh.issues), 1)

    def test_catch_up_record_without_future_date_gets_no_issue(self):
        # 合成：接口给回一份日期都已过去的规则（不应出现，但出现了也不能补开 issue）
        with TempEnv("2026-12-25T01:00:00Z") as tmp:
            store = Store(tmp / "data")
            seed_incremental_state(store)
            old = long_horizon_rule(number="2026-09902", published="2026-07-01", effective="2026-09-01")
            res = federal_register.run(SCOPE, store, FakeHttp(fr_routes(horizon_1263(old))), today(), "r")
            ev = {e["event_id"]: e for e in res.events}["fr:2026-09902/published"]
            self.assertEqual(ev["severity"], "P1")
            self.assertTrue(ev["backfill"])
            cal = cal_mod.build(store, today())
            self.assertEqual(publish(store, cal, today(), None, client=FakeGitHub()), [])

    def test_catch_up_query_failure_does_not_advance_cursor_or_mark_done(self):
        def down(path, p):
            if path.endswith("/documents.json") and "conditions[comment_date][gte]" in p:
                return FetchError("https://www.federalregister.gov/api/v1/documents.json", 503, "Service Unavailable")
            return None
        with TempEnv("2026-12-25T01:00:00Z") as tmp:
            store = Store(tmp / "data")
            seed_incremental_state(store)
            rows, _ = run_sources(["fr"], data_dir=tmp / "data", calendar_dir=tmp / "cal",
                                  http_factory=lambda: FakeHttp(down, fr_routes(horizon_1263(long_horizon_rule()))))
            self.assertFalse(rows[0]["ok"])
            st = Store(tmp / "data").state("federal_register")
            self.assertEqual(st["cursor_date"], "2026-12-24")
            self.assertEqual(st.get("horizon_done", {}), {})
            self.assertIsNone(Store(tmp / "data").latest("federal_register", "fr:2026-09901"))

    def test_catch_up_truncation_fails_quarantines_and_is_retried(self):
        # 合成：补抓查询每一页都给 next_page_url，翻页超过上限。
        def endless(path, p):
            if path.endswith("/documents.json") and "conditions[effective_date][gte]" in p and p.get("conditions[cfr][part]") == "1263":
                return {"count": 9999, "results": [long_horizon_rule()],
                        "next_page_url": "https://www.federalregister.gov/api/v1/documents.json?page=2&conditions%5Beffective_date%5D%5Bgte%5D=2026-12-25&conditions%5Bcfr%5D%5Bpart%5D=1263"}
            return None
        with TempEnv("2026-12-25T01:00:00Z") as tmp:
            store = Store(tmp / "data")
            seed_incremental_state(store)
            res = federal_register.run(SCOPE, store, FakeHttp(endless, fr_routes()), today(), "r1")
            self.assertFalse(res.ok)
            self.assertTrue(any("页上限" in p for p in res.problems))
            self.assertIsNotNone(res.quarantined)
            self.assertEqual(store.state("federal_register")["cursor_date"], "2026-12-24")
            self.assertNotIn("horizon_done", store.state("federal_register"))
            self.assertIsNone(store.latest("federal_register", "fr:2026-09901"))
            # next healthy run retries the catch-up and finds the rule
            ok = federal_register.run(SCOPE, store, FakeHttp(fr_routes(horizon_1263(long_horizon_rule()))), today(), "r2")
            self.assertTrue(ok.ok, ok.problems)
            self.assertIsNotNone(store.latest("federal_register", "fr:2026-09901"))


class HorizonConfig(unittest.TestCase):
    def test_config_rejects_comments_close_date(self):
        import shutil
        import tempfile
        from pathlib import Path

        from monitor.config import ROOT, ConfigError
        with tempfile.TemporaryDirectory() as d:
            shutil.copytree(ROOT / "scope", Path(d) / "scope")
            src = Path(d) / "scope" / "sources.toml"
            src.write_text(src.read_text(encoding="utf-8").replace('horizon_conditions = ["effective_date", "comment_date"]',
                                                                    'horizon_conditions = ["comments_close_date"]'), encoding="utf-8")
            with self.assertRaises(ConfigError) as cm:
                load_scope(Path(d) / "scope")
            self.assertIn("comments_close_date", str(cm.exception))
        self.assertEqual(load_scope().sources["federal_register"]["horizon_conditions"], ["effective_date", "comment_date"])


if __name__ == "__main__":
    unittest.main()
