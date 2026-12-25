"""故障注入：来源返回空、字段改名、金丝雀不符、接口报错、数据过期时，系统必须判失败、隔离数据、不并入正式记录。"""
import copy
import unittest

from monitor.adapters import cpsc_recall, ecfr, federal_register
from monitor.cli import run_sources
from monitor.config import load_scope
from monitor.http import FetchError
from monitor.store import Store
from monitor.util import today

from .helpers import ECFR_FULL, FakeHttp, TempEnv, ecfr_routes, fr_doc, fr_routes, fr_search_row, recall_routes, recalls, scope_with_canary

SCOPE = load_scope()


def cpsc_rows(p):
    return [fr_search_row("2026-23435")] if p.get("conditions[agencies][]") == "consumer-product-safety-commission" else []


class FrHealth(unittest.TestCase):
    def test_healthy_run_records_evidence(self):
        with TempEnv("2026-12-25T01:00:00Z") as tmp:
            store = Store(tmp)
            res = federal_register.run(SCOPE, store, FakeHttp(fr_routes(cpsc_rows)), today(), "r")
            self.assertTrue(res.ok)
            self.assertEqual(res.sanity["count"], 948)
            self.assertTrue(res.canary["ok"])
            self.assertEqual(res.freshness["business_days_behind"], 1)
            self.assertEqual(store.state("federal_register")["cursor_date"], "2026-12-25")

    def test_empty_sanity_query_fails_and_quarantines(self):
        with TempEnv("2026-12-25T01:00:00Z") as tmp:
            store = Store(tmp)
            res = federal_register.run(SCOPE, store, FakeHttp(fr_routes(cpsc_rows, sanity_count=0)), today(), "r")
            self.assertFalse(res.ok)
            self.assertTrue(any("合理性查询为 0" in p for p in res.problems))
            self.assertIsNotNone(res.quarantined)
            self.assertEqual(list(store.iter_latest("federal_register")), [])  # nothing merged
            self.assertEqual(store.state("federal_register"), {})               # cursor not advanced

    def test_renamed_field_breaks_contract(self):
        def rows(p):
            r = fr_search_row("2026-23435")
            r["doc_title"] = r.pop("title")  # source renamed a field
            return [r] if p.get("conditions[agencies][]") == "consumer-product-safety-commission" else []
        with TempEnv("2026-12-25T01:00:00Z") as tmp:
            store = Store(tmp)
            res = federal_register.run(SCOPE, store, FakeHttp(fr_routes(rows)), today(), "r")
            self.assertFalse(res.ok)
            self.assertTrue(any("字段契约失败" in p for p in res.problems))
            self.assertEqual(list(store.iter_latest("federal_register")), [])

    def test_canary_mismatch(self):
        canary = fr_doc("2026-23435")
        canary["action"] = "Final rule."
        with TempEnv("2026-12-25T01:00:00Z") as tmp:
            res = federal_register.run(SCOPE, Store(tmp), FakeHttp(fr_routes(cpsc_rows, canary=canary)), today(), "r")
            self.assertFalse(res.ok)
            self.assertFalse(res.canary["ok"])
            self.assertIn("action", res.canary["mismatch"])

    def test_stale_register(self):
        with TempEnv("2026-12-25T01:00:00Z") as tmp:
            res = federal_register.run(SCOPE, Store(tmp), FakeHttp(fr_routes(cpsc_rows, sanity_date="2026-12-15")), today(), "r")
            self.assertFalse(res.ok)
            self.assertTrue(any("新鲜度告警" in p for p in res.problems))

    def test_api_down_is_reported_not_silent(self):
        def down(path, p):
            return FetchError("https://www.federalregister.gov" + path, 503, "Service Unavailable")
        with TempEnv("2026-12-25T01:00:00Z") as tmp:
            rows, _ = run_sources(["fr"], data_dir=tmp / "data", calendar_dir=tmp / "cal", http_factory=lambda: FakeHttp(down))
            self.assertFalse(rows[0]["ok"])
            self.assertIn("运行异常", rows[0]["problems"][0])
            latest = Store(tmp / "data").health_latest()
            self.assertFalse(latest["federal_register"]["ok"])
            self.assertNotIn("last_success_at", latest["federal_register"])


class RecallHealth(unittest.TestCase):
    def test_backfill_and_relevance(self):
        with TempEnv("2026-12-25T01:00:00Z") as tmp:
            store = Store(tmp)
            res = cpsc_recall.run(SCOPE, store, FakeHttp(recall_routes()), today(), "r")
            self.assertTrue(res.ok, res.problems)
            self.assertEqual(res.records_seen, len(recalls()))
            ev = {e["record_id"]: e for e in res.events}
            pj = ev["cpsc-recall:27147"]
            self.assertEqual((pj["event_type"], pj["severity"]), ("recall.published", "P1"))
            self.assertEqual(pj["categories"], ["apparel"])
            self.assertTrue(pj["backfill"])
            self.assertEqual(ev["cpsc-recall:27088"]["categories"], ["home_textiles"])  # rugs
            self.assertEqual(ev["cpsc-recall:27137"]["severity"], "P3")  # swing seat: not in scope

    def test_update_is_detected(self):
        with TempEnv("2026-12-25T01:00:00Z") as tmp:
            store = Store(tmp)
            cpsc_recall.run(SCOPE, store, FakeHttp(recall_routes()), today(), "r1")
            rows = copy.deepcopy(recalls())
            target = next(r for r in rows if r["RecallNumber"] == "27147")
            target["Products"][0]["NumberOfUnits"] = "About 9,999"
            res = cpsc_recall.run(SCOPE, store, FakeHttp(recall_routes(rows=rows)), today(), "r2")
            self.assertEqual([e["event_type"] for e in res.events], ["recall.updated"])
            self.assertEqual(res.events[0]["severity"], "P1")  # a change in units widens the recall: stays P1 (第 1 步 1.5)
            self.assertFalse(res.events[0]["backfill"])
            self.assertEqual(res.events[0]["diff"][0]["field"], "products")

    def test_empty_results_are_not_trusted(self):
        with TempEnv("2026-12-25T01:00:00Z") as tmp:
            store = Store(tmp)
            res = cpsc_recall.run(SCOPE, store, FakeHttp(recall_routes(rows=[], sanity=[])), today(), "r")
            self.assertFalse(res.ok)
            self.assertTrue(any("合理性查询为 0" in p for p in res.problems))

    def test_canary(self):
        with TempEnv("2026-12-25T01:00:00Z") as tmp:
            res = cpsc_recall.run(SCOPE, Store(tmp), FakeHttp(recall_routes(canary=[])), today(), "r")
            self.assertFalse(res.ok)
            self.assertFalse(res.canary["ok"])


class EcfrHealth(unittest.TestCase):
    def test_stale_title_and_empty_part(self):
        with TempEnv("2026-12-25T01:00:00Z") as tmp:
            res = ecfr.run(SCOPE, Store(tmp), FakeHttp(ecfr_routes("2026-11-18", ECFR_FULL, up_to_date_as_of="2026-12-01")), today(), "r")
            self.assertFalse(res.ok)
            self.assertTrue(any("新鲜度告警" in p for p in res.problems))

            def empty_part(path, p):
                if "/versions/" in path and p.get("part") == "1610":
                    return {"content_versions": []}
                return None
            routes = FakeHttp(empty_part, ecfr_routes("2026-11-18", ECFR_FULL))
            res2 = ecfr.run(SCOPE, Store(tmp / "b"), routes, today(), "r")
            self.assertFalse(res2.ok)
            self.assertTrue(any("16/1610" in p for p in res2.problems))

    def test_canary_mismatch_quarantines(self):
        with TempEnv("2026-12-25T01:00:00Z") as tmp:
            store = Store(tmp)
            res = ecfr.run(scope_with_canary("2099-01-01"), store, FakeHttp(ecfr_routes("2026-11-18", ECFR_FULL)), today(), "r")
            self.assertFalse(res.ok)
            self.assertIsNotNone(res.quarantined)
            self.assertEqual(list(store.iter_latest("ecfr")), [])


if __name__ == "__main__":
    unittest.main()
