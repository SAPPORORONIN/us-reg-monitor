"""第 1 步：数据不丢。快照只在事件写好之后才落盘；来源不健康时游标不前进；事件 ID 不会因为 A→B→A→B 振荡被去重吞掉。

带「合成」字样的用例改的是官方原始响应的副本，用来模拟故障或未来的变化，fixture 文件本身不改。
"""
import copy
import unittest
from unittest import mock

from monitor.adapters import cpsc_recall, ecfr, federal_register
from monitor.config import load_scope
from monitor.events import change_event_id
from monitor.http import FetchError
from monitor.store import Store
from monitor.util import today

from .helpers import ECFR_FULL, FakeHttp, TempEnv, ecfr_routes, fr_routes, fr_search_row, recall_routes, recalls, scope_with_canary

SCOPE = load_scope()


def dfr_rows(p):
    if p.get("conditions[docket_id]") == "CPSC-2023-0004":
        return [fr_search_row("2026-23435")]
    return []


class EcfrSnapshotAfterEvent(unittest.TestCase):
    def _baseline(self, tmp, env):
        store = Store(tmp)
        env.set_now("2026-11-18T12:00:00Z")
        federal_register.run(SCOPE, store, FakeHttp(fr_routes(dfr_rows)), today(), "fr")
        env.set_now("2026-11-17T12:00:00Z")
        base = ecfr.run(scope_with_canary("2024-01-01"), store,
                        FakeHttp(ecfr_routes("2026-11-17", ECFR_FULL, up_to_date_as_of="2026-11-15")), today(), "b0")
        self.assertTrue(base.ok, base.problems)
        return store

    def test_full_text_failure_is_retried_next_run(self):
        # 合成故障：新版本出现的那次运行，/full/ 取 2026-11-18 全文返回 503。
        def full_503(path, p):
            if "/full/2026-11-18/" in path:
                return FetchError("https://www.ecfr.gov" + path, 503, "Service Unavailable")
            return None
        with TempEnv("2026-11-17T12:00:00Z") as tmp:
            env = TempEnv.current
            store = self._baseline(tmp, env)
            env.set_now("2026-11-19T12:00:00Z")
            bad = ecfr.run(SCOPE, store, FakeHttp(full_503, ecfr_routes("2026-11-18", ECFR_FULL, up_to_date_as_of="2026-11-18")), today(), "b1")
            self.assertFalse(bad.ok)
            self.assertEqual([e for e in bad.events if e["record_id"] == "ecfr:16/1263.3"], [])
            # the new version must NOT be stored yet, otherwise the next run sees "same" and the change is lost forever
            self.assertEqual(store.latest("ecfr", "ecfr:16/1263.3")["fields"]["latest_date"], "2024-01-01")
            env.set_now("2026-11-20T12:00:00Z")
            good = ecfr.run(SCOPE, store, FakeHttp(ecfr_routes("2026-11-18", ECFR_FULL, up_to_date_as_of="2026-11-19")), today(), "b2")
            self.assertTrue(good.ok, good.problems)
            ev = [e for e in good.events if e["record_id"] == "ecfr:16/1263.3"]
            self.assertEqual([e["event_type"] for e in ev], ["ecfr.pending_amendment_noted"])
            self.assertEqual(store.latest("ecfr", "ecfr:16/1263.3")["fields"]["latest_date"], "2026-11-18")

    def test_event_build_crash_keeps_old_snapshot(self):
        with TempEnv("2026-11-17T12:00:00Z") as tmp:
            env = TempEnv.current
            store = self._baseline(tmp, env)
            env.set_now("2026-11-19T12:00:00Z")
            with mock.patch.object(ecfr, "classify_change", side_effect=RuntimeError("boom")):
                bad = ecfr.run(SCOPE, store, FakeHttp(ecfr_routes("2026-11-18", ECFR_FULL, up_to_date_as_of="2026-11-18")), today(), "b1")
            self.assertFalse(bad.ok)
            self.assertTrue(any("事件生成失败" in p for p in bad.problems))
            self.assertEqual(store.latest("ecfr", "ecfr:16/1263.3")["fields"]["latest_date"], "2024-01-01")
            good = ecfr.run(SCOPE, store, FakeHttp(ecfr_routes("2026-11-18", ECFR_FULL, up_to_date_as_of="2026-11-18")), today(), "b2")
            self.assertIn("ecfr:16/1263.3/pending_amendment_noted:2026-11-18", [e["event_id"] for e in good.events])


class EcfrPartialFailure(unittest.TestCase):
    def test_first_run_part_failure_does_not_count_as_success_and_recovery_is_silent(self):
        # 合成故障：首跑时 16 CFR 1610 的版本列表取不到。
        def part_down(path, p):
            if "/versions/" in path and p.get("part") == "1610":
                return FetchError("https://www.ecfr.gov" + path, 503, "Service Unavailable")
            return None
        with TempEnv("2026-12-25T01:00:00Z") as tmp:
            store = Store(tmp)
            first = ecfr.run(SCOPE, store, FakeHttp(part_down, ecfr_routes("2026-11-18", ECFR_FULL)), today(), "e1")
            self.assertFalse(first.ok)
            self.assertNotIn("last_success_at", store.state("ecfr"))
            self.assertNotIn("16/1610", store.state("ecfr").get("baselined_parts", []))
            self.assertIn("16/1263", store.state("ecfr").get("baselined_parts", []))
            second = ecfr.run(SCOPE, store, FakeHttp(ecfr_routes("2026-11-18", ECFR_FULL)), today(), "e2")
            self.assertTrue(second.ok, second.problems)
            self.assertEqual(second.events, [])  # the recovered part is baselined silently, not 'section_added'
            self.assertIn("last_success_at", store.state("ecfr"))

    def test_part_added_to_config_later_is_baselined_silently(self):
        with TempEnv("2026-12-25T01:00:00Z") as tmp:
            store = Store(tmp)
            small = copy.deepcopy(SCOPE)
            small.categories["apparel"].cfr = [e for e in small.categories["apparel"].cfr if e.part != "1610"]
            self.assertTrue(ecfr.run(small, store, FakeHttp(ecfr_routes("2026-11-18", ECFR_FULL)), today(), "e1").ok)
            res = ecfr.run(SCOPE, store, FakeHttp(ecfr_routes("2026-11-18", ECFR_FULL)), today(), "e2")
            self.assertTrue(res.ok, res.problems)
            self.assertEqual(res.events, [])

    def test_new_section_in_known_part_still_reported(self):
        with TempEnv("2026-12-25T01:00:00Z") as tmp:
            store = Store(tmp)
            ecfr.run(SCOPE, store, FakeHttp(ecfr_routes("2026-11-18", ECFR_FULL)), today(), "e1")
            extra = [{"date": "2026-12-20", "amendment_date": "2026-12-20", "issue_date": "2026-12-20", "identifier": "1263.9",
                      "name": "§ 1263.9 Synthetic.", "part": "1263", "substantive": True, "removed": False, "subpart": None,
                      "title": "16", "type": "section"}]  # 合成：一个新小节
            res = ecfr.run(SCOPE, store, FakeHttp(ecfr_routes("2026-11-18", ECFR_FULL, extra_versions=extra)), today(), "e2")
            self.assertEqual([e["event_type"] for e in res.events], ["ecfr.section_added"])


class FrCursor(unittest.TestCase):
    def test_freshness_failure_merges_but_does_not_advance_cursor(self):
        with TempEnv("2026-12-25T01:00:00Z") as tmp:
            store = Store(tmp)
            res = federal_register.run(SCOPE, store, FakeHttp(fr_routes(dfr_rows, sanity_date="2026-12-15")), today(), "r")
            self.assertFalse(res.ok)
            st = store.state("federal_register")
            self.assertNotIn("cursor_date", st)
            self.assertNotIn("last_success_at", st)
            self.assertIsNotNone(store.latest("federal_register", "fr:2026-23435"))  # valid official data still kept

    def test_pagination_truncation_fails_and_quarantines(self):
        # 合成：每一页都给 next_page_url，翻页超过上限。
        def endless(path, p):
            if path.endswith("/documents.json") and p.get("per_page") != "1" and p.get("conditions[docket_id]") == "CPSC-2023-0004":
                return {"count": 9999, "results": [fr_search_row("2026-23435")],
                        "next_page_url": "https://www.federalregister.gov/api/v1/documents.json?page=2&conditions%5Bdocket_id%5D=CPSC-2023-0004"}
            return None
        with TempEnv("2026-12-25T01:00:00Z") as tmp:
            store = Store(tmp)
            res = federal_register.run(SCOPE, store, FakeHttp(endless, fr_routes(dfr_rows)), today(), "r")
            self.assertFalse(res.ok)
            self.assertTrue(any("页上限" in p for p in res.problems))
            self.assertIsNotNone(res.quarantined)
            self.assertEqual(store.state("federal_register"), {})
            self.assertEqual(list(store.iter_latest("federal_register")), [])

    def test_event_build_crash_keeps_record_unmerged(self):
        with TempEnv("2026-12-25T01:00:00Z") as tmp:
            store = Store(tmp)
            real = federal_register.build_event
            with mock.patch.object(federal_register, "build_event", side_effect=RuntimeError("boom")):
                bad = federal_register.run(SCOPE, store, FakeHttp(fr_routes(dfr_rows)), today(), "r1")
            self.assertFalse(bad.ok)
            self.assertIsNone(store.latest("federal_register", "fr:2026-23435"))
            self.assertNotIn("cursor_date", store.state("federal_register"))
            self.assertIs(federal_register.build_event, real)
            good = federal_register.run(SCOPE, store, FakeHttp(fr_routes(dfr_rows)), today(), "r2")
            self.assertIn("fr:2026-23435/published", [e["event_id"] for e in good.events])


class RecallSafety(unittest.TestCase):
    def test_freshness_failure_does_not_advance_cursor(self):
        rows = copy.deepcopy(recalls())
        for r in rows:  # 合成：所有召回的最近发布日都在 60 天前
            r["LastPublishDate"] = "2026-10-01T00:00:00"
        with TempEnv("2026-12-25T01:00:00Z") as tmp:
            store = Store(tmp)
            res = cpsc_recall.run(SCOPE, store, FakeHttp(recall_routes(rows=rows, sanity=rows)), today(), "r")
            self.assertFalse(res.ok)
            self.assertNotIn("cursor_date", store.state("cpsc_recall"))
            self.assertNotIn("last_success_at", store.state("cpsc_recall"))

    def test_event_build_crash_keeps_record_unmerged(self):
        with TempEnv("2026-12-25T01:00:00Z") as tmp:
            store = Store(tmp)
            with mock.patch.object(cpsc_recall, "build_event", side_effect=RuntimeError("boom")):
                bad = cpsc_recall.run(SCOPE, store, FakeHttp(recall_routes()), today(), "r1")
            self.assertFalse(bad.ok)
            self.assertEqual(list(store.iter_latest("cpsc_recall")), [])
            good = cpsc_recall.run(SCOPE, store, FakeHttp(recall_routes()), today(), "r2")
            self.assertIn("cpsc-recall:27147/published", [e["event_id"] for e in good.events])

    def test_model_and_upc_change_is_an_update_and_stays_p1(self):
        with TempEnv("2026-12-25T01:00:00Z") as tmp:
            store = Store(tmp)
            cpsc_recall.run(SCOPE, store, FakeHttp(recall_routes()), today(), "r1")
            rows = copy.deepcopy(recalls())
            target = next(r for r in rows if r["RecallNumber"] == "27147")
            target["Products"][0]["Model"] = "FW25PJ-B"            # 合成：扩围，加型号
            target["ProductUPCs"] = [{"UPC": "000000000017"}]       # 合成：加 UPC
            res = cpsc_recall.run(SCOPE, store, FakeHttp(recall_routes(rows=rows)), today(), "r2")
            self.assertEqual([e["event_type"] for e in res.events], ["recall.updated"])
            self.assertEqual(res.events[0]["severity"], "P1")
            self.assertEqual({d["field"] for d in res.events[0]["diff"]}, {"products", "upcs"})

    def test_contact_change_is_an_update_but_p2(self):
        with TempEnv("2026-12-25T01:00:00Z") as tmp:
            store = Store(tmp)
            cpsc_recall.run(SCOPE, store, FakeHttp(recall_routes()), today(), "r1")
            rows = copy.deepcopy(recalls())
            next(r for r in rows if r["RecallNumber"] == "27147")["ConsumerContact"] = "synthetic contact"  # 合成
            res = cpsc_recall.run(SCOPE, store, FakeHttp(recall_routes(rows=rows)), today(), "r2")
            self.assertEqual([(e["event_type"], e["severity"]) for e in res.events], [("recall.updated", "P2")])

    def test_oscillation_a_b_a_b_is_not_swallowed(self):
        with TempEnv("2026-12-25T01:00:00Z") as tmp:
            store = Store(tmp)
            cpsc_recall.run(SCOPE, store, FakeHttp(recall_routes()), today(), "r0")  # A
            seen = []
            for i, units in enumerate(["About 9,999", "About 831", "About 9,999"]):  # 合成：B, A, B
                rows = copy.deepcopy(recalls())
                next(r for r in rows if r["RecallNumber"] == "27147")["Products"][0]["NumberOfUnits"] = units
                res = cpsc_recall.run(SCOPE, store, FakeHttp(recall_routes(rows=rows)), today(), f"r{i + 1}")
                seen += [e["event_id"] for e in res.events]
            self.assertEqual(len(seen), 3)
            self.assertEqual(len(set(seen)), 3)

    def test_change_event_id_carries_both_fingerprints(self):
        a, b = "sha256:" + "a" * 64, "sha256:" + "b" * 64
        self.assertNotEqual(change_event_id("r:1", "content", b, a), change_event_id("r:1", "content", b, "sha256:" + "c" * 64))
        self.assertEqual(change_event_id("r:1", "content", b, a), change_event_id("r:1", "content", b, a))


if __name__ == "__main__":
    unittest.main()
