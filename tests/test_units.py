"""Unit tests: FR classification and date parsing, docket normalisation, relevance rules, store history, config."""
import tempfile
import unittest
from pathlib import Path

from monitor import fr_rules
from monitor.config import ConfigError, load_scope
from monitor.events import change_event_id
from monitor.relevance import find_keyword, score_fr, score_recall
from monitor.store import Store
from monitor.util import business_days_between, parse_date

from .helpers import fr_doc

SCOPE = load_scope()


class FrRules(unittest.TestCase):
    def test_classify_real_actions(self):
        # action strings copied from real FR API records (2026)
        cases = {
            ("Rule", "Direct final rule."): "fr.direct_final_rule",
            ("Rule", "Withdrawal of direct final rule."): "fr.dfr_withdrawal",
            ("Rule", "Direct final rule; withdrawal."): "fr.dfr_withdrawal",
            ("Rule", "Withdrawal of direct final rule (DFR)."): "fr.dfr_withdrawal",
            ("Rule", "Direct final rule (DFR); confirmation of effective date."): "fr.dfr_confirmation",
            ("Rule", "Direct final rule; confirmation of effective date; partial withdrawal."): "fr.dfr_confirmation",
            ("Rule", "Direct final rule; correction."): "fr.correction",
            ("Rule", "Final rule."): "fr.final_rule",
            ("Rule", "Final rule; correction."): "fr.correction",
            ("Rule", "Final rule; interpretation."): "fr.final_rule",
            ("Rule", "Interim final rule."): "fr.interim_final_rule",
            ("Rule", "Final rule; delay of effective date."): "fr.effective_date_delay",
            ("Proposed Rule", "Notice of proposed rulemaking (NPR)."): "fr.proposed_rule",
            ("Proposed Rule", "Notice of availability and request for comment."): "fr.notice_of_availability",
            ("Proposed Rule", "Advance notice of proposed rulemaking."): "fr.anprm",
            ("Proposed Rule", "Proposed rule; extension of comment period."): "fr.comment_period_change",
            ("Proposed Rule", "Proposed rule; withdrawal."): "fr.proposed_rule_withdrawal",
            ("Notice", "Notice."): "fr.notice",
            ("Weird", "x"): "fr.unknown",
        }
        for (t, a), want in cases.items():
            self.assertEqual(fr_rules.classify(t, a), want, (t, a))
        self.assertEqual(fr_rules.classify("Notice", None, "Sunshine Act Meetings"), "fr.meeting")

    def test_dfr_deadline_from_official_text(self):
        d, ex = fr_rules.parse_dfr_deadline(fr_doc("2026-23435")["dates"])
        self.assertEqual(d.isoformat(), "2026-12-18")
        self.assertTrue(ex.startswith("The rule is effective on February 13, 2027"))
        d2, _ = fr_rules.parse_dfr_deadline(fr_doc("2026-14822")["dates"])
        self.assertEqual(d2.isoformat(), "2026-08-21")
        self.assertIsNone(fr_rules.parse_dfr_deadline("This rule is effective January 1, 2027."))
        self.assertEqual(fr_rules.parse_dfr_deadline("effective unless significant adverse comments are received on or before Sept. 3, 2026.")[0].isoformat(), "2026-09-03")

    def test_ibr_date(self):
        self.assertEqual(fr_rules.parse_ibr_date(fr_doc("2026-23435")["dates"]).isoformat(), "2027-02-13")

    def test_docket_normalisation(self):
        self.assertEqual(fr_rules.normalize_docket("Docket No. CPSC-2023-0004"), "CPSC-2023-0004")
        self.assertEqual(fr_rules.normalize_docket("CPSC Docket No. 2023-0004"), "CPSC-2023-0004")
        self.assertEqual(fr_rules.normalize_docket("CPSC Docket No. 27-1"), "CPSC Docket No. 27-1")

    def test_citation(self):
        self.assertEqual(fr_rules.parse_fr_citation("Link to an amendment published at 91 FR 74090, Nov. 18, 2026."), (91, 74090))


class RelevanceRules(unittest.TestCase):
    def test_keyword_whole_word(self):
        self.assertIsNone(find_keyword(["hat"], "Hatchets or Axes"))
        self.assertEqual(find_keyword(["children's product"], "Children’s Product Certificates"), "children's product")
        self.assertEqual(find_keyword(["stuffed toy"], "a STUFFED   toy"), "stuffed toy")

    def test_cfr_strong_and_weak(self):
        r = score_fr(SCOPE, agency_codes=["CPSC"], cfr_refs=[(16, "1610")], dockets=[], title="x", abstract="", is_rule_type=True)
        self.assertEqual(r.tier, "A")
        self.assertEqual(r.categories, ["apparel"])
        w = score_fr(SCOPE, agency_codes=["CBP"], cfr_refs=[(19, "12")], dockets=[], title="Import restrictions", abstract="", is_rule_type=True)
        self.assertEqual(w.tier, "B")

    def test_cpsc_unmatched_rule_goes_to_unclassified(self):
        r = score_fr(SCOPE, agency_codes=["CPSC"], cfr_refs=[(16, "1211")], dockets=[], title="Garage Door Operators", abstract="", is_rule_type=True)
        self.assertEqual(r.tier, "C")
        self.assertEqual(r.hits[0].rule, "R3_cpsc_rule_unmatched")

    def test_keyword_only_outside_agencies(self):
        r = score_fr(SCOPE, agency_codes=["NHTSA"], cfr_refs=[], dockets=[], title="Children's sleepwear study", abstract="", is_rule_type=False)
        self.assertEqual(r.tier, "C")
        self.assertEqual(r.hits[0].rule, "R4_keyword_only")

    def test_exclusion_downgrades_not_deletes(self):
        r = score_fr(SCOPE, agency_codes=["CBP"], cfr_refs=[(19, "12")], dockets=[],
                     title="Extension of Import Restrictions Imposed on Archaeological Material", abstract="", is_rule_type=True)
        self.assertEqual(r.tier, "C")
        self.assertEqual(r.excluded_by, "archaeological")

    def test_recall_rules(self):
        r = score_recall(SCOPE, product_types=["Nightwear"], text="Recalls Children's Pajama Sets")
        self.assertEqual(r.tier, "A")
        toy = score_recall(SCOPE, product_types=["Toys"], text="Recalls Squishy Toys")
        self.assertEqual(toy.tier, "B")  # toy type alone is not textile
        plush = score_recall(SCOPE, product_types=["Toys"], text="Recalls Plush Toys")
        self.assertEqual(plush.tier, "A")
        dresser = score_recall(SCOPE, product_types=[""], text="Recalls 8-Drawer Fabric Dressers clothing storage")
        self.assertNotEqual(dresser.tier, "A")
        self.assertEqual(dresser.excluded_by, "clothing storage")


class StoreHistory(unittest.TestCase):
    def test_snapshots_only_on_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            s = Store(Path(tmp))
            self.assertEqual(s.upsert("x", "fr:1", {"a": 1}).status, "new")
            self.assertEqual(s.upsert("x", "fr:1", {"a": 1}).status, "same")
            r = s.upsert("x", "fr:1", {"a": 2})
            self.assertEqual(r.status, "changed")
            self.assertEqual(r.previous["fields"], {"a": 1})
            self.assertEqual([h["fields"]["a"] for h in s.history("x", "fr:1")], [1, 2])

    def test_event_dedupe(self):
        with tempfile.TemporaryDirectory() as tmp:
            s = Store(Path(tmp))
            ev = {"event_id": "fr:1/published", "first_seen_at": "2026-12-25T00:00:00Z", "record_id": "fr:1"}
            self.assertEqual(len(s.add_events([ev])), 1)
            self.assertEqual(len(Store(Path(tmp)).add_events([ev])), 0)

    def test_change_event_ids_are_stable(self):
        self.assertEqual(change_event_id("fr:2026-23435", "effective_on", "2027-03-15"), "fr:2026-23435/changed:effective_on:2027-03-15")
        a = change_event_id("fr:1", "content", "sha256:" + "a" * 64)
        self.assertEqual(a, change_event_id("fr:1", "content", "sha256:" + "a" * 64))


class Config(unittest.TestCase):
    def test_scope_loads(self):
        self.assertEqual(set(SCOPE.categories), {"apparel", "home_textiles", "accessories", "textile_toys"})
        self.assertIn((16, "1263"), SCOPE.unique_cfr_parts())
        self.assertEqual(SCOPE.agencies["CPSC"], "consumer-product-safety-commission")

    def test_bad_category_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(__file__).resolve().parent.parent / "scope"
            (Path(tmp) / "sources.toml").write_text((src / "sources.toml").read_text())
            (Path(tmp) / "categories.toml").write_text((src / "categories.toml").read_text() + '\n[categories.shoes]\nlabel = "x"\n')
            with self.assertRaises(ConfigError):
                load_scope(Path(tmp))


class Utils(unittest.TestCase):
    def test_business_days(self):
        self.assertEqual(business_days_between(parse_date("2026-12-24"), parse_date("2026-12-28")), 2)  # Fri + Mon
        self.assertEqual(business_days_between(parse_date("2026-12-28"), parse_date("2026-12-24")), 0)


if __name__ == "__main__":
    unittest.main()
