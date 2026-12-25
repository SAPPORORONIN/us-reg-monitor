"""批 3a 第 2 步：看板数据模型（monitor/site/model.py）。

数据来自 tests/site_fixture.py：用 tests/fixtures 里的官方原始响应跑真适配器，再加几行合成数据（见那个文件的说明）。
统计数和手算对比；每条事件都出现；未知事件类型归「其他」；两行快照能列出变化字段；
首页「P1 待跟进」口径不是 issue 开着的数量；已移除的召回来源留在 data/ 里的历史（2026-12-25 JAX 定案移除）不出现在看板上。
"""
import unittest

from monitor.site import model as m
from monitor.site.model import build_model

from .helpers import TempEnv
from .site_fixture import LEGACY_RECALL_ID, build, events_on_disk

NOW = "2026-12-25T01:00:00Z"


class ModelFromFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.env = TempEnv(NOW)
        tmp = cls.env.__enter__()
        cls.data, cls.cal = build(tmp)
        cls.model = build_model(cls.data, cls.cal)
        # what the dashboard should show: every event on disk except the removed recall source's history
        cls.raw = [e for e in events_on_disk(cls.data) if e["source"]["adapter"] != "cpsc_recall"]

    @classmethod
    def tearDownClass(cls):
        cls.env.__exit__(None, None, None)

    def test_every_event_appears_once(self):
        self.assertEqual(sorted(e["event_id"] for e in self.model["events"]), sorted(e["event_id"] for e in self.raw))
        self.assertEqual(self.model["meta"]["event_count"], len(self.raw))

    def test_counts_equal_hand_counts(self):
        sev = {s: sum(1 for e in self.raw if e["severity"] == s) for s in ("P1", "P2", "P3")}
        self.assertEqual({f["value"]: f["count"] for f in self.model["facets"]["severity"]}, sev)
        relevant = [e for e in self.raw if e["severity"] in ("P1", "P2") or e.get("categories")]
        self.assertEqual(sum(1 for e in self.model["events"] if e["relevant"]), len(relevant))
        for cat in ("apparel", "home_textiles", "accessories", "textile_toys"):
            for s in ("P1", "P2", "P3"):
                hand = sum(1 for e in relevant if cat in (e.get("categories") or []) and e["severity"] == s)
                self.assertEqual(self.model["matrix"][cat][s], hand, (cat, s))

    def test_unknown_event_type_goes_to_other(self):
        odd = next(e for e in self.model["events"] if e["event_id"] == "fr:2026-15628/odd")
        self.assertEqual(odd["type_group"], "other")
        self.assertEqual(m.type_group("something.never.seen"), ("other", "其他"))
        other = next(f for f in self.model["facets"]["type_group"] if f["value"] == "other")
        self.assertEqual(other["count"], 1)

    def test_known_groups(self):
        self.assertEqual(m.type_group("fr.direct_final_rule")[0], "rulemaking")
        self.assertEqual(m.type_group("ecfr.section_amended")[0], "text_change")
        self.assertEqual(m.type_group("date.effective_approaching")[0], "date_reminder")
        self.assertEqual(m.type_group("fr.list_update")[0], "list_update")
        self.assertEqual(m.type_group("recall.published")[0], "other")  # no recall group any more
        self.assertEqual(m.type_group("fr.meeting")[0], "notice")

    def test_removed_recall_history_is_not_shown(self):
        on_disk = events_on_disk(self.data)
        self.assertIn(f"{LEGACY_RECALL_ID}/published", [e["event_id"] for e in on_disk])  # the history is still there
        self.assertFalse([e for e in self.model["events"] if e["record_id"].startswith("cpsc-recall:")])
        self.assertNotIn(LEGACY_RECALL_ID, self.model["records"])
        self.assertNotIn("cpsc_recall", [s["key"] for s in self.model["sources"]])
        self.assertNotIn("cpsc_recall", [r["source"] for r in self.model["runs"]])
        self.assertNotIn("recall", [f["value"] for f in self.model["facets"]["type_group"]])
        self.assertNotIn("cpsc_recall", [s["key"] for s in self.model["scope"]["sources"]])
        self.assertNotIn("consumer_contact", repr(self.model))

    def test_two_snapshots_list_changed_fields(self):
        rec = self.model["records"]["fr:2026-23435"]
        self.assertEqual(len(rec["history"]), 2)
        self.assertTrue(rec["history"][0]["first"])
        changed = {c["field"]: c for c in rec["history"][1]["changes"]}
        self.assertEqual(set(changed), {"effective_on", "abstract"})
        self.assertEqual(changed["effective_on"]["before"], "2027-02-13")
        self.assertEqual(changed["effective_on"]["after"], "2027-03-01")
        self.assertIn(["ins", "newly"], [[op, t.strip()] for op, t in changed["abstract"]["words"]])

    def test_single_snapshot_has_no_changes(self):
        rec = self.model["records"]["fr:2026-15628"]
        self.assertEqual(len(rec["history"]), 1)
        self.assertEqual(rec["history"][0]["changes"], [])

    def test_issue_number_from_outbox(self):
        self.assertEqual(self.model["records"]["fr:2026-23435"]["issue"], 1)
        self.assertIsNone(self.model["records"]["fr:2026-15628"]["issue"])

    def test_p1_follow_up_is_status_and_future_date_not_issue_count(self):
        h = self.model["headline"]
        # the DFR (P1, effective date ahead) counts; the UFLPA list update (P1, no dates) does not
        self.assertEqual(h["p1_follow_up_records"], ["fr:2026-23435"])
        self.assertIn("不是 GitHub issue", h["p1_follow_up_rule"])

    def test_current_status_is_derived_at_reference_time(self):
        rec = self.model["records"]["fr:2026-23435"]
        self.assertEqual(rec["status"], "dfr_deadline_passed_no_withdrawal_seen")
        self.assertEqual(self.model["meta"]["today"], "2026-12-25")

    def test_uncategorized_and_out_of_scope_buckets(self):
        p3 = next(e for e in self.model["events"] if e["severity"] == "P3" and not e["relevant"])
        self.assertEqual(p3["categories"], ["out_of_scope"])
        self.assertEqual(m._category_keys({"categories": [], "relevance": {"tier": "C"}}), ["uncategorized"])

    def test_calendar_and_cfr_parts(self):
        kinds = {(e["record_id"], e["kind"]) for e in self.model["calendar"]["upcoming"]}
        self.assertIn(("fr:2026-23435", "effective"), kinds)
        p1263 = next(p for p in self.model["cfr_parts"] if p["name"] == "16 CFR 1263")
        self.assertEqual(p1263["latest_date"], "2026-11-18")
        self.assertIn("fr:2026-23435", p1263["related"])
        self.assertEqual({w["category"] for w in p1263["why"]}, {"配饰", "纺织玩具"})

    def test_health_sources_and_retry_fields(self):
        by = {s["key"]: s for s in self.model["sources"]}
        self.assertEqual(set(by), {"federal_register", "ecfr"})
        self.assertEqual(by["federal_register"]["watchdog_hours"], 36)
        self.assertEqual(by["ecfr"]["watchdog_hours"], 48)
        # FakeHttp has no HTTP retry counter: 未记录 (None)
        self.assertIsNone(by["federal_register"]["retries_7d"])
        self.assertTrue(all(s["ok"] for s in self.model["sources"]))  # the failed recall entry is not counted

    def test_deterministic(self):
        again = build_model(self.data, self.cal)
        self.assertEqual(again, self.model)


class Helpers(unittest.TestCase):
    def test_safe_url_whitelist(self):
        ok = ["https://www.federalregister.gov/documents/x", "https://www.govinfo.gov/a.pdf", "https://cpsc.gov/x",
              "https://www.ecfr.gov/current/title-16",
              "https://www.regulations.gov/docket/X", "https://github.com/SAPPORORONIN/us-reg-monitor/issues/1"]
        bad = ["http://www.cpsc.gov/x", "https://evil.example.com/", "https://cpsc.gov.evil.com/", "javascript:alert(1)",
               "https://github.com/other/repo/issues/1", "https://user@www.cpsc.gov/",
               "https://www.saferproducts.gov/RestWebServices/Recall?x=1", None, ""]  # recall API host dropped 2026-12-25
        for u in ok:
            self.assertEqual(m.safe_url(u), u, u)
        for u in bad:
            self.assertIsNone(m.safe_url(u), u)

    def test_old_exclusion_wording_is_shown_without_recall(self):
        old = "相关度 C 级：……；命中排除词，关键词类命中降一级（案卷、强 CFR、清单、召回产品类型不降）（title/abstract = drinking water）。"
        self.assertEqual(m.current_wording(old), "相关度 C 级：……；命中排除词，关键词类命中降一级（案卷、强 CFR、清单不降）（title/abstract = drinking water）。")
        self.assertEqual(m.current_wording("没有命中任何相关度规则，只入库。"), "没有命中任何相关度规则，只入库。")

    def test_display_time_is_utc_plus_8(self):
        self.assertEqual(m.to_display("2026-12-25T05:35:18Z"), "2026-12-25 13:35")


if __name__ == "__main__":
    unittest.main()
