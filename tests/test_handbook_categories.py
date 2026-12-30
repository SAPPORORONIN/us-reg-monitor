"""101 handbook step 2: category page bodies (handbook/categories/<CAT>.toml) — validator rules (check 12)."""
from __future__ import annotations

import copy
import unittest

from monitor.config import load_scope
from monitor.handbook.data import load_handbook
from monitor.handbook.validate import validate

SCOPE = load_scope()


def with_page(mutate, code="AP"):
    """Problems after mutating a copy of one category page (the repo data itself validates clean)."""
    hb = copy.deepcopy(load_handbook())
    page = hb.category_pages[code]
    mutate(hb, page)
    hb.__post_init__()
    return validate(hb, SCOPE)


class RepoCategoryPages(unittest.TestCase):
    def test_apparel_page_filled(self):
        hb = load_handbook()
        self.assertEqual(set(hb.category_pages), {"AP", "HT", "AC", "TY"})
        self.assertEqual(hb.category_page_files["AP"], "AP.toml")
        self.assertEqual(hb.category_page_files["HT"], "HT.toml")
        self.assertEqual(hb.category_pages["HT"]["batch"], "101 第二步 C 批")
        self.assertEqual(hb.category_page_files["AC"], "AC.toml")
        self.assertEqual(hb.category_pages["AC"]["batch"], "101 第二步 D 批")
        self.assertEqual(hb.category_page_files["TY"], "TY.toml")
        self.assertEqual(hb.category_pages["TY"]["batch"], "101 第二步 E 批")

    def test_one_quickref_per_textile_toy_subcategory(self):
        hb = load_handbook()
        own = [s["id"] for s in hb.subcategories if s["category"] == "TY"]
        self.assertEqual([it["subcat"] for it in hb.category_pages["TY"]["quickref"]], own)
        # E 批按冻结版 v10 在配饰页儿童首饰速查补邻苯一句
        ac02 = {x["subcat"]: x["text"] for x in hb.category_pages["AC"]["quickref"]}["AC-02"]
        self.assertIn("C-PHTH 卡", ac02)

    def test_one_quickref_per_accessory_subcategory(self):
        hb = load_handbook()
        own = [s["id"] for s in hb.subcategories if s["category"] == "AC"]
        self.assertEqual([it["subcat"] for it in hb.category_pages["AC"]["quickref"]], own)

    def test_one_quickref_per_home_textile_subcategory(self):
        hb = load_handbook()
        own = [s["id"] for s in hb.subcategories if s["category"] == "HT"]
        self.assertEqual([it["subcat"] for it in hb.category_pages["HT"]["quickref"]], own)
        self.assertIn("HT-10", own)

    def test_one_quickref_per_apparel_subcategory(self):
        hb = load_handbook()
        own = [s["id"] for s in hb.subcategories if s["category"] == "AP"]
        self.assertEqual([it["subcat"] for it in hb.category_pages["AP"]["quickref"]], own)

    def test_misclass_names_existing_entries(self):
        hb = load_handbook()
        for it in [m for code in ("AP", "HT", "AC", "TY") for m in hb.category_pages[code]["misclass"]]:
            self.assertTrue(set(it["subcats"]) <= set(hb.sub_by_id), it["title"])
            self.assertTrue(set(it["regs"]) <= set(hb.reg_by_id), it["title"])


class CategoryPageValidator(unittest.TestCase):
    def assertProblem(self, mutate, fragment):
        probs = with_page(mutate)
        self.assertTrue(any(fragment in p for p in probs), probs)

    def test_subcategory_without_quickref(self):
        def m(hb, p):
            p["quickref"] = [it for it in p["quickref"] if it["subcat"] != "AP-06"]
        self.assertProblem(m, "子品类 AP-06 没有速查要点")

    def test_quickref_twice(self):
        def m(hb, p):
            p["quickref"].append(copy.deepcopy(p["quickref"][0]))
        self.assertProblem(m, "每个子品类一条速查")

    def test_quickref_other_category(self):
        def m(hb, p):
            p["quickref"].append({"subcat": "HT-01", "text": "示例。", "sources": ["S1"]})
        self.assertProblem(m, "子品类 HT-01 不属于类目 AP")

    def test_cited_source_must_exist(self):
        def m(hb, p):
            p["misclass"][0]["sources"] = ["S99"]
        self.assertProblem(m, "引用的来源 S99 不在本页来源登记里")

    def test_registered_source_must_be_cited(self):
        def m(hb, p):
            p["sources"].append(dict(copy.deepcopy(p["sources"][0]), id="S99"))
        self.assertProblem(m, "来源 S99 登记了但没有被任何一条引用")

    def test_source_link_whitelist(self):
        def m(hb, p):
            p["sources"][0]["url"] = "https://example.com/1610"
        self.assertProblem(m, "主机不在 sources.toml 的 official_hosts 里")

    def test_unknown_regulation_in_misclass(self):
        def m(hb, p):
            p["misclass"][0]["regs"].append("C-9999")
        self.assertProblem(m, "法规 C-9999 不在 registry.json 里")

    def test_unknown_subcategory_in_misclass(self):
        def m(hb, p):
            p["misclass"][0]["subcats"].append("AP-99")
        self.assertProblem(m, "子品类 AP-99 不存在")

    def test_never_write_does_not_exist(self):
        def m(hb, p):
            p["misclass"][0]["text"] = "这类豁免不存在。"
        self.assertProblem(m, "不写「不存在」")

    def test_no_proposal_on_category_page(self):
        def m(hb, p):
            p["quickref"][0]["text"] = "拟议把睡衣标准改为……"
        self.assertProblem(m, "类目页只写现行要求")

    def test_text_length_cap(self):
        def m(hb, p):
            p["misclass"][0]["text"] = "长" * 401
        self.assertProblem(m, "超过 400 字")

    def test_file_name_must_match(self):
        def m(hb, p):
            hb.category_page_files["AP"] = "apparel.toml"
        self.assertProblem(m, "文件名应为 AP.toml")

    def test_unknown_field(self):
        def m(hb, p):
            p["strengths"] = {"AP-01": "explicit"}
        self.assertProblem(m, "多了未定义的字段 strengths")

    def test_strength_not_written_on_the_page(self):
        def m(hb, p):
            p["quickref"][0]["strength"] = "explicit"
        self.assertProblem(m, "多了未定义的字段 strength")


if __name__ == "__main__":
    unittest.main()
