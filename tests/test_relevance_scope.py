"""第 2 步：相关度和范围。排除词只降关键词类命中；召回看描述但描述命中最多 B 级；
FR 撤回/推迟/确认的分类；eCFR 待生效链接被删、条文与注释同时变；UFLPA 标题变体；新增 CFR 部分。

带「合成」字样的用例是在官方原始响应副本上改出来的，fixture 文件本身不改。
"""
import copy
import unittest

from monitor import fr_rules
from monitor.adapters import cpsc_recall, ecfr, federal_register
from monitor.config import load_scope
from monitor.relevance import find_keyword, score_fr, score_recall
from monitor.status import fr_status, link_dfr_actions
from monitor.store import Store
from monitor.util import parse_date, today

from .helpers import ECFR_FULL, FakeHttp, TempEnv, ecfr_routes, fr_doc, fr_routes, fr_search_row

SCOPE = load_scope()


def recall_event(title, *, types=("",), description="", names=None):
    """合成召回：只用来测相关度。"""
    raw = {"RecallID": 1, "RecallNumber": "99999", "RecallDate": "2026-12-20T00:00:00", "LastPublishDate": "2026-12-20T00:00:00",
           "Title": title, "Description": description, "URL": "https://www.cpsc.gov/x",
           "Products": [{"Name": n, "Type": t, "CategoryID": "", "NumberOfUnits": "1"} for n, t in zip(names or [title] * len(types), types)]}
    f = cpsc_recall.normalize(raw)
    return cpsc_recall.build_event(SCOPE, f, "x", kind="published", diff=None, backfill=False)


class Exclusions(unittest.TestCase):
    def test_exclusion_does_not_downgrade_docket_or_strong_cfr(self):
        doc = copy.deepcopy(fr_search_row("2026-23435"))
        doc["abstract"] = (doc.get("abstract") or "") + " The rule excludes medical devices and motor vehicles."  # 合成
        fields = federal_register.normalize(doc, SCOPE)
        ev = federal_register.build_event(SCOPE, fields, "x", kind="published", today=parse_date("2026-12-25"), linked=None,
                                          diff=None, backfill=False, record_id="fr:2026-23435")
        self.assertEqual(ev["relevance"]["tier"], "A")
        self.assertEqual(ev["severity"], "P1")
        self.assertIn(ev["relevance"]["excluded_by"], ("medical devices", "motor vehicles"))

    def test_exclusion_still_downgrades_keyword_hits(self):
        dresser = score_recall(SCOPE, product_types=[""], text="Recalls 8-Drawer Fabric Dressers clothing storage")
        self.assertNotEqual(dresser.tier, "A")
        water = score_fr(SCOPE, agency_codes=["EPA"], cfr_refs=[], dockets=[], title="PFAS in drinking water; approval",
                         abstract="", is_rule_type=True)
        self.assertEqual(water.tier, "C")  # PFAS keyword (B) downgraded by "drinking water"

    def test_exclusion_downgrades_weak_cfr(self):
        r = score_fr(SCOPE, agency_codes=["CBP"], cfr_refs=[(19, "12")], dockets=[],
                     title="Import Restrictions on Archaeological Material", abstract="", is_rule_type=True)
        self.assertEqual(r.tier, "C")


class RecallKeywords(unittest.TestCase):
    def test_new_apparel_words(self):
        for title in ("Recalls Women's Socks", "Recalls Children's Underwear", "Recalls Girls' Swimwear",
                      "Recalls Boys' Shirts", "Recalls Toddler Dresses"):
            self.assertIn("apparel", recall_event(title)["categories"], title)

    def test_bags_only_in_title_or_product_name(self):
        ev = recall_event("Recalls Canvas Tote Bags")
        self.assertEqual(ev["categories"], ["accessories"])
        self.assertEqual(ev["severity"], "P2")
        desc_only = recall_event("Recalls Laundry Pods", description="Sold in a resealable bag of 40 pods.")
        self.assertNotIn("accessories", desc_only["categories"])

    def test_description_counts_but_only_up_to_b(self):
        ev = recall_event("Recalls Baby Bouncers", description="The seat has a fabric cover and a plush toy bar.")
        self.assertIsNotNone(ev["relevance"]["tier"])
        self.assertEqual(ev["severity"], "P2")
        self.assertIn("Description", ev["relevance"]["explanation"])
        # a toy type plus a textile word only in the description is not upgraded to A
        toy = recall_event("Recalls Activity Centers", types=("Toys",), description="fabric cover")
        self.assertEqual(toy["relevance"]["tier"], "B")

    def test_common_keywords_apply_to_recalls(self):
        ev = recall_event("Recalls Textile Wall Hangings")
        self.assertEqual(ev["relevance"]["tier"], "B")
        self.assertEqual(ev["categories"], ["apparel", "home_textiles", "accessories", "textile_toys"])

    def test_hyphenated_forms_match(self):
        self.assertEqual(find_keyword(["button cell"], "Button-Cell Batteries"), "button cell")
        self.assertEqual(find_keyword(["stuffed toy"], "stuffed-toy"), "stuffed toy")
        self.assertEqual(find_keyword(["care labeling"], "Care-Labeling Rule"), "care labeling")

    def test_battery_words_do_not_pull_every_battery_recall_into_accessories(self):
        ev = recall_event("Recalls Digital Calipers Due to Ingestion Hazard", description="contains coin batteries")
        self.assertNotIn("accessories", ev["categories"])
        fr = score_fr(SCOPE, agency_codes=["CPSC"], cfr_refs=[], dockets=[], title="Button-cell batteries; notice", abstract="",
                      is_rule_type=False)
        self.assertIn("accessories", fr.categories)  # still a keyword for FR documents

    def test_heating_pads_are_not_home_textile_p1(self):
        warmer = recall_event("Recalls Rechargeable Hand Warmers", types=("Electric Heating Pads",))
        self.assertEqual(warmer["severity"], "P2")
        blanket = recall_event("Recalls Electric Blankets", types=("Electric Blankets/Warmers",))
        self.assertEqual(blanket["severity"], "P1")
        rugs = recall_event("Recalls Area Rugs", types=("Carpets/Rugs",))
        self.assertEqual(rugs["severity"], "P1")


class FrClassification(unittest.TestCase):
    def test_withdrawal_postponement_confirmation_variants(self):
        cases = {
            ("Rule", "Final rule; withdrawal."): "fr.rule_withdrawal",
            ("Rule", "Interim final rule; withdrawal."): "fr.rule_withdrawal",
            ("Rule", "Withdrawal of interim final rule."): "fr.rule_withdrawal",
            ("Rule", "Final rule; postponement of effective date."): "fr.effective_date_delay",
            ("Rule", "Postponement of effective date."): "fr.effective_date_delay",
            ("Rule", "Final rule; confirmation of effective date."): "fr.dfr_confirmation",
            ("Rule", "Confirmation of effective date."): "fr.dfr_confirmation",
            ("Proposed Rule", "Advance notice of proposed rulemaking."): "fr.anprm",
            ("Rule", "Final rule."): "fr.final_rule",
        }
        for (t, a), want in cases.items():
            self.assertEqual(fr_rules.classify(t, a), want, (t, a))

    def test_generic_withdrawal_with_same_docket_withdraws_the_dfr(self):
        wd = copy.deepcopy(fr_search_row("2026-19065"))
        wd["action"] = "Final rule; withdrawal."  # 合成：其他机构常见的写法
        rows = [federal_register.normalize(fr_search_row("2026-14822"), SCOPE), federal_register.normalize(wd, SCOPE)]
        latest = [{"record_id": f"fr:{f['document_number']}", "fields": f} for f in rows]
        links = link_dfr_actions(latest)
        self.assertEqual([x["record_id"] for x in links["fr:2026-14822"]], ["fr:2026-19065"])
        self.assertEqual(fr_status(rows[0], parse_date("2026-09-18"), links["fr:2026-14822"]), "dfr_withdrawn")


class UflpaVariants(unittest.TestCase):
    def _ev(self, title, agency="homeland-security-department"):
        doc = copy.deepcopy(fr_search_row("2026-15628"))
        doc["title"] = title  # 合成标题变体
        doc["agencies"] = [{"slug": agency, "name": agency}]
        f = federal_register.normalize(doc, SCOPE)
        return federal_register.build_event(SCOPE, f, "x", kind="published", today=parse_date("2026-08-04"), linked=None,
                                            diff=None, backfill=False, record_id="fr:x")

    def test_title_variants(self):
        for title in ("Notice Regarding the Uyghur Forced Labor Prevention Act Entity List",
                      "Addition of Entities to the UFLPA Entity List",
                      "Entity List; Additions Under the Uyghur Forced Labor Prevention Act"):
            ev = self._ev(title)
            self.assertEqual((ev["event_type"], ev["severity"]), ("fr.list_update", "P1"), title)

    def test_not_a_uflpa_list(self):
        self.assertNotEqual(self._ev("Entity List Additions")["event_type"], "fr.list_update")
        other = self._ev("Addition of Entities to the UFLPA Entity List", agency="commerce-department")
        self.assertNotEqual(other["event_type"], "fr.list_update")


class EcfrClassification(unittest.TestCase):
    sec = {"title": 16, "part": "1263", "section": "1263.3"}
    fields = {"name": "§ 1263.3", "latest_date": "2027-01-10"}

    def _fr(self, store):
        rows = lambda p: [fr_search_row("2026-23435")] if p.get("conditions[docket_id]") == "CPSC-2023-0004" else []
        federal_register.run(SCOPE, store, FakeHttp(fr_routes(rows)), today(), "fr")
        return list(store.iter_latest("federal_register"))

    def _classify(self, old, new, fr_latest):
        return ecfr.classify_change(SCOPE, "ecfr:16/1263.3", self.sec, self.fields, "2026-11-18", "2027-01-10", old, new,
                                    ecfr.relevance_for_part(SCOPE, 16, "1263"), fr_latest, "x")

    def test_pending_link_removed_is_its_own_p1_event(self):
        # 合成：条文不变，eCFR 把 2026-11-18 加的待生效链接删了（DFR 被撤回时会这样）
        with TempEnv("2026-12-25T01:00:00Z") as tmp:
            ev = self._classify(ECFR_FULL["2026-11-18"], ECFR_FULL["2026-11-17"], self._fr(Store(tmp)))
            self.assertEqual(ev["event_type"], "ecfr.pending_amendment_removed")
            self.assertEqual(ev["severity"], "P1")
            self.assertEqual(ev["related"], ["fr:2026-23435"])
            self.assertNotIn("意外：条文变了", " ".join(ev["notes"]))

    def test_text_change_and_new_link_are_both_reported(self):
        # 合成：条文改了，同时又加了一条待生效链接
        new = ECFR_FULL["2026-11-18"].replace("approved on August 30, 2023", "Revised July 22, 2026")
        with TempEnv("2026-12-25T01:00:00Z") as tmp:
            ev = self._classify(ECFR_FULL["2026-11-17"], new, self._fr(Store(tmp)))
            self.assertEqual(ev["event_type"], "ecfr.section_amended")
            fields = {d["field"] for d in ev["diff"]}
            self.assertTrue({"text_diff", "amendment_notes"} <= fields)
            self.assertIn("91 FR 74090", " ".join(ev["notes"]))

    def test_new_version_without_any_change_is_not_p1(self):
        with TempEnv("2026-12-25T01:00:00Z") as tmp:
            ev = self._classify(ECFR_FULL["2026-11-18"], ECFR_FULL["2026-11-18"], self._fr(Store(tmp)))
            self.assertEqual(ev["event_type"], "ecfr.version_no_text_change")
            self.assertEqual(ev["severity"], "P3")

    def test_bad_version_field_types_fail_without_crashing(self):
        def bad(path, p):  # 合成：removed 变成字符串、日期格式错
            if "/versions/" in path and p.get("part") == "1610":
                return {"content_versions": [{"date": "2020-13-45", "identifier": "1610.1", "name": "x", "part": "1610",
                                              "type": "section", "removed": "no", "substantive": True}]}
            return None
        with TempEnv("2026-12-25T01:00:00Z") as tmp:
            res = ecfr.run(SCOPE, Store(tmp), FakeHttp(bad, ecfr_routes("2026-11-18", ECFR_FULL)), today(), "r")
            self.assertFalse(res.ok)
            self.assertTrue(any("字段契约失败" in p for p in res.problems))


class ScopeAdditions(unittest.TestCase):
    def test_new_cfr_parts(self):
        want = {(16, "24"): ("A", "accessories"), (16, "260"): ("A", "apparel"), (16, "323"): ("A", "apparel"),
                (16, "1241"): ("A", "home_textiles"), (40, "751"): ("B", "apparel")}
        for ref, (tier, cat) in want.items():
            r = score_fr(SCOPE, agency_codes=["FTC"], cfr_refs=[ref], dockets=[], title="x", abstract="", is_rule_type=True)
            self.assertEqual(r.tier, tier, ref)
            self.assertIn(cat, r.categories, ref)
            self.assertIn(ref, SCOPE.unique_cfr_parts())

    def test_made_in_usa_and_green_guides_titles(self):
        for title in ("Made in USA Labeling Rule; enforcement policy", "Guides for the Use of Environmental Marketing Claims (Green Guides)"):
            r = score_fr(SCOPE, agency_codes=["FTC"], cfr_refs=[], dockets=[], title=title, abstract="", is_rule_type=False)
            self.assertIsNotNone(r.tier, title)


if __name__ == "__main__":
    unittest.main()


class ApparelStrongWords(unittest.TestCase):
    """第二轮复核必须改：产品类型为空的童睡衣、浴袍、抽绳童装召回要到 P1。数据是官方原始召回，未改动。"""

    def _events(self):
        import json
        from .helpers import FIX
        rows = json.loads((FIX / "recall" / "recalls-review2-26567-26275-26053-24109.json").read_text(encoding="utf-8"))
        out = {}
        for r in rows:
            f = cpsc_recall.normalize(r)
            out[f["recall_number"]] = cpsc_recall.build_event(SCOPE, f, "x", kind="published", diff=None, backfill=False)
        return out

    def test_untyped_sleepwear_and_drawstring_recalls_are_p1(self):
        ev = self._events()
        for n in ("26567", "26275", "26053"):
            self.assertEqual(ev[n]["severity"], "P1", (n, ev[n]["relevance"]["explanation"]))
            self.assertIn("apparel", ev[n]["categories"])

    def test_garment_steamer_stays_p2(self):
        self.assertEqual(self._events()["24109"]["severity"], "P2")


class JewelryStrongWord(unittest.TestCase):
    """JAX 2026-12-25 定案：配饰只把 jewelry 设为强关键词。数据是官方原始召回，未改动。"""

    def test_untyped_childrens_jewelry_recalls_are_p1(self):
        import json
        from .helpers import FIX
        rows = json.loads((FIX / "recall" / "recalls-review3-24366-25082.json").read_text(encoding="utf-8"))
        self.assertEqual({r["RecallNumber"] for r in rows}, {"24366", "25082"})
        for r in rows:
            f = cpsc_recall.normalize(r)
            ev = cpsc_recall.build_event(SCOPE, f, "x", kind="published", diff=None, backfill=False)
            self.assertEqual(ev["severity"], "P1", (r["RecallNumber"], ev["relevance"]["explanation"]))
            self.assertIn("accessories", ev["categories"])

    def test_other_accessory_words_stay_b(self):
        self.assertEqual(recall_event("Recalls Children's Backpacks")["severity"], "P2")
