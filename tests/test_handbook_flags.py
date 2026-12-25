"""101 handbook (step 3): monitor flags on regulation cards (only flags, never rewrites the card text)."""
from __future__ import annotations

import copy
import datetime as dt
import tempfile
import unittest
from pathlib import Path

from monitor.handbook.data import HANDBOOK_DIR, load_handbook
from monitor.handbook.flags import build_flags, flag_summary
from monitor.store import Store
from monitor.util import append_jsonl


def hb_copy():
    return copy.deepcopy(load_handbook())


def fr_event(doc, event_type, *, cfr=(), dockets=(), effective=None, comment_close=None, published="2026-12-01",
             rules=(), severity="P2"):
    dates = {k: None for k in ("published", "effective", "comment_close", "dfr_withdrawal_deadline", "amended")}
    dates["published"] = {"value": published, "from": "publication_date"}
    if effective:
        dates["effective"] = {"value": effective, "from": "effective_on"}
    if comment_close:
        dates["comment_close"] = {"value": comment_close, "from": "comments_close_on"}
    return {"event_id": f"fr:{doc}/published", "record_id": f"fr:{doc}", "event_type": event_type, "severity": severity,
            "title": f"Doc {doc}", "cfr_refs": [{"title": t, "part": p} for t, p in cfr], "docket_ids": list(dockets),
            "dates": dates, "official_urls": {"html": f"https://www.federalregister.gov/d/{doc}"},
            "relevance": {"rules_fired": [{"config_ref": r} for r in rules]}, "first_seen_at": "2026-12-02T00:00:00Z",
            "source": {"adapter": "federal_register"}}


def fr_record(store_root: Path, doc, event_type, *, cfr=(), dockets=(), effective=None, comment_close=None, extra=None):
    fields = {"event_type": event_type, "cfr_refs": [[t, p] for t, p in cfr], "docket_ids": list(dockets),
              "effective_on": effective, "comments_close_on": comment_close, "publication_date": "2026-12-01",
              "document_number": doc, **(extra or {})}
    append_jsonl(store_root / "records" / "federal_register" / f"fr_{doc}.jsonl",
                 [{"record_id": f"fr:{doc}", "fetched_at": "2026-12-02T00:00:00Z", "fields": fields}])


class Flags(unittest.TestCase):
    TODAY = dt.date(2026, 12, 25)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.store = Store(self.root)
        self.hb = hb_copy()

    def tearDown(self):
        self.tmp.cleanup()

    def add(self, doc, et, **kw):
        ev_kw = {k: v for k, v in kw.items() if k in ("cfr", "dockets", "effective", "comment_close", "rules", "severity")}
        rec_kw = {k: v for k, v in kw.items() if k in ("cfr", "dockets", "effective", "comment_close", "extra")}
        self.store.add_events([fr_event(doc, et, **ev_kw)])
        fr_record(self.root, doc, et, **rec_kw)

    def flags(self):
        return build_flags(self.hb, self.store, self.TODAY)

    def test_three_stages(self):
        self.add("2026-00001", "fr.proposed_rule", cfr=[(16, "1610")], comment_close="2027-01-30")
        self.add("2026-00002", "fr.final_rule", cfr=[(16, "1632")], effective="2027-03-01")
        self.add("2026-00003", "fr.final_rule", cfr=[(16, "1633")], effective="2026-12-01")
        f = self.flags()
        self.assertEqual([x["stage_label"] for x in f["C-1610"]["flags"]], ["拟议中，未生效"])
        self.assertEqual(f["C-1610"]["flags"][0]["change_type"], "拟议")
        self.assertEqual([x["stage_label"] for x in f["C-1632"]["flags"]], ["已发布，2027-03-01 生效，待更新"])
        self.assertEqual(f["C-1632"]["flags"][0]["change_type"], "终版")
        self.assertEqual([x["stage_label"] for x in f["C-1633"]["flags"]], ["已生效，待更新"])
        self.assertEqual(f["C-1633"]["flags"][0]["url"], "https://www.federalregister.gov/d/2026-00003")
        s = flag_summary(f)
        self.assertEqual(s["counts"], {"proposed": 1, "published": 1, "in_effect": 1})

    def test_final_rule_without_effective_date(self):
        self.add("2026-00004", "fr.final_rule", cfr=[(16, "1632")])
        self.assertEqual(self.flags()["C-1632"]["flags"][0]["stage_label"], "已发布，（生效日未注明）生效，待更新")

    def test_docket_and_dfr(self):
        self.add("2026-23435", "fr.direct_final_rule", cfr=[(16, "1263")], dockets=["CPSC-2023-0004"],
                 effective="2027-02-13", comment_close="2026-12-18")
        f = self.flags()["C-1263"]["flags"]
        self.assertEqual(len(f), 1)
        self.assertEqual(f[0]["matched_by"], ["16 CFR 1263", "案卷 CPSC-2023-0004"])
        self.assertEqual(f[0]["stage"], "published")

    def test_withdrawn_dfr_is_not_flagged(self):
        self.add("2026-23435", "fr.direct_final_rule", cfr=[(16, "1263")], dockets=["CPSC-2023-0004"],
                 effective="2027-02-13", comment_close="2026-12-18", extra={"citation": "91 FR 74086", "start_page": 74086,
                                                                             "end_page": 74090, "volume": 91})
        self.add("2026-29999", "fr.dfr_withdrawal", cfr=[(16, "1263")], dockets=["CPSC-2023-0004"],
                 extra={"publication_date": "2026-12-20", "abstract": "withdraws the direct final rule published at 91 FR 74086"})
        f = self.flags()["C-1263"]
        self.assertEqual(f["flags"], [])
        reasons = {x["record_id"]: x["reason"] for x in f["related"]}
        self.assertIn("DFR 已撤回", reasons["fr:2026-23435"])
        self.assertIn("DFR 撤回", reasons["fr:2026-29999"])

    def test_notices_and_list_updates_are_related_only(self):
        self.add("2026-00005", "fr.notice", dockets=["CPSC-2023-0004"])
        self.add("2026-00006", "fr.list_update", rules=["scope/categories.toml#watch.fr_lists.uflpa_entity_list"], severity="P1")
        f = self.flags()
        self.assertEqual(f["C-1263"]["flags"], [])
        self.assertEqual(f["C-1263"]["related"][0]["reason"], "通知：不改法规条文")
        self.assertEqual(f["L-UFLPA"]["flags"], [])
        self.assertIn("清单更新", f["L-UFLPA"]["related"][0]["reason"])

    def test_weak_part_only_is_related(self):
        self.add("2026-00007", "fr.final_rule", cfr=[(19, "12")], effective="2026-12-01", severity="P3")
        f = self.flags()["L-1307"]
        self.assertEqual(f["flags"], [])
        self.assertIn("宽口径", f["related"][0]["reason"])
        self.assertEqual(f["related"][0]["would_be"], "已生效，待更新")

    def test_text_keys_get_nothing(self):
        self.add("2026-00008", "fr.final_rule", cfr=[(16, "1610")], effective="2026-12-01")
        f = self.flags()
        self.assertEqual(f["S-PFAS"], {"flags": [], "cleared": [], "related": []})

    def test_ecfr_events(self):
        rid = "ecfr:16-1610.4"
        append_jsonl(self.root / "records" / "ecfr" / "ecfr_16_1610.4.jsonl",
                     [{"record_id": rid, "fetched_at": "2026-12-02T00:00:00Z", "fields": {"title": 16, "part": "1610", "section": "1610.4"}}])
        ev = {"event_id": f"{rid}/section_amended:2026-12-01", "record_id": rid, "event_type": "ecfr.section_amended",
              "cfr_refs": [{"title": 16, "part": "1610"}], "docket_ids": [], "dates": {"amended": {"value": "2026-12-01", "from": "x"}},
              "official_urls": {"html": "https://www.ecfr.gov/current/title-16/section-1610.4"}, "first_seen_at": "2026-12-02T00:00:00Z",
              "source": {"adapter": "ecfr"}, "title": "1610.4"}
        self.store.add_events([ev])
        f = self.flags()["C-1610"]["flags"]
        self.assertEqual((f[0]["stage"], f[0]["change_type"]), ("in_effect", "eCFR 条文变更"))

    def test_section_key_only_matches_its_section(self):
        self.add("2026-00009", "fr.final_rule", cfr=[(40, "721")], effective="2026-12-01")
        self.assertEqual(self.flags()["E-721"], {"flags": [], "cleared": [], "related": []})

    def test_ack_clears_and_flag_returns_at_a_later_stage(self):
        self.add("2026-00002", "fr.final_rule", cfr=[(16, "1632")], effective="2027-03-01")
        self.hb.acks.append({"reg_id": "C-1632", "record_id": "fr:2026-00002", "stage": "published", "batch": "b1",
                             "reviewed_on": "2026-12-25"})
        f = build_flags(self.hb, self.store, self.TODAY)["C-1632"]
        self.assertEqual((len(f["flags"]), len(f["cleared"])), (0, 1))
        later = build_flags(self.hb, self.store, dt.date(2027, 3, 2))["C-1632"]
        self.assertEqual([x["stage_label"] for x in later["flags"]], ["已生效，待更新"])

    def test_proposal_ack_does_not_clear_a_final_rule(self):
        self.add("2026-00002", "fr.final_rule", cfr=[(16, "1632")], effective="2027-03-01")
        self.hb.acks.append({"reg_id": "C-1632", "record_id": "fr:2026-00002", "stage": "proposed", "batch": "b1",
                             "reviewed_on": "2026-12-25"})
        self.assertEqual(len(build_flags(self.hb, self.store, self.TODAY)["C-1632"]["flags"]), 1)

    def test_flags_never_touch_handbook_files(self):
        before = {p.name: p.read_bytes() for p in HANDBOOK_DIR.iterdir() if p.is_file()}
        self.add("2026-00001", "fr.proposed_rule", cfr=[(16, "1610")])
        self.flags()
        self.assertEqual(before, {p.name: p.read_bytes() for p in HANDBOOK_DIR.iterdir() if p.is_file()})


if __name__ == "__main__":
    unittest.main()
