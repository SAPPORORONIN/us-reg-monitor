"""101 收尾批 (JAX 2026-12-30 10:18Z): status says 填卡全部完成, one 查不到清单 page with every not_found item of every card
(grouped by layer, counted by the why code its writer set), the 待核实 cells explained one by one (handbook/unverified.toml),
and every regulation either filled or listed in sources.toml [[no_body]] with the reason."""
from __future__ import annotations

import copy
import re
import unittest
from collections import Counter

from monitor.config import load_scope
from monitor.handbook.data import NOT_FOUND_WHY, UNVERIFIED, load_handbook
from monitor.handbook.validate import validate
from monitor.site.model import build_model
from monitor.site.render import build_site

from .helpers import TempEnv
from .site_fixture import build

SCOPE = load_scope()
NOW = "2026-12-25T01:00:00Z"


def mutated(mutate):
    hb = copy.deepcopy(load_handbook())
    mutate(hb)
    hb.__post_init__()
    if hasattr(hb, "_cells"):
        del hb._cells
    return validate(hb, SCOPE)


def nf_items(hb):
    return [(rid, it) for rid, c in sorted(hb.cards.items()) for it in c.get("not_found", [])]


class ClosingData(unittest.TestCase):
    def setUp(self):
        self.hb = load_handbook()

    def test_repo_validates(self):
        self.assertEqual(validate(self.hb, SCOPE), [])

    def test_not_found_counts(self):
        # counted from the cards at 7c2baee (v15): state groups 78, material layer 5, other federal 20; JAX 2026-12-30
        # 11:00Z: S-PFAS 第 9 条拆成两条 (state 79, total 104)
        hb = self.hb
        items = nf_items(hb)
        # C-1260 短卡批 adds 1 (CPSC re-rulemaking = agency_status; the FR 2026-19579 full-text item was dropped after JAX
        # read the download, 2026-12-30 12:21Z): total 105
        # 查不到补原文批（JAX 2026-12-31 02:11Z）: C-1200, L-UFLPA, C-1110 and C-1115 (online channel) each lose one item;
        # S-P65, L-CPSIA and B-102 keep theirs, narrowed: total 101, crosscut 13, 27 cards
        self.assertEqual(len(items), 101)
        group = Counter("state" if rid.startswith("S-") else hb.reg_by_id[rid]["layer"] for rid, _ in items)
        self.assertEqual(group, Counter(state=79, material=5, crosscut=13, specific=4))
        self.assertEqual(len({rid for rid, _ in items}), 27)

    def test_review_suggestions(self):
        # JAX 2026-12-30 11:00Z: S-EPR 查不到不再把 HT-08（矩阵明†）写成待核实；S-PFAS 经期产品一条拆成定义和实施规则两条
        epr = [it["what"] for it in self.hb.cards["S-EPR"]["not_found"]]
        self.assertFalse(any("HT-08" in w for w in epr))
        self.assertTrue(any(w.startswith("成人床垫护垫（HT-10）是否属 SB 707") for w in epr))
        pf = [(it["what"], it["why"]) for it in self.hb.cards["S-PFAS"]["not_found"] if "§116.943" in it["what"]]
        self.assertEqual([w for _, w in pf], ["needs_interpretation", "missing_text"])

    def test_every_not_found_item_has_a_why(self):
        items = nf_items(self.hb)
        self.assertTrue(all(it["why"] in NOT_FOUND_WHY for _, it in items))
        self.assertEqual(Counter(it["why"] for _, it in items),
                         Counter(missing_text=78, needs_interpretation=11, agency_status=10, not_pursued=2))
        # T-423 小批（JAX 2026-12-31 03:21Z）: the T-423 petition item moved from missing_text to agency_status
        # the two the repo owner chose not to chase (fur, JAX 2026-12-30 09:13Z) carry not_pursued
        self.assertEqual({rid for rid, it in items if it["why"] == "not_pursued"}, {"L-1308", "T-301"})
        for rid, it in items:
            if it["why"] == "not_pursued":
                self.assertIn("先不追查", it["need"], rid)

    def test_unverified_one_by_one(self):
        hb = self.hb
        cells = {(c["reg_id"], c["subcat_id"]) for c in hb.matrix if c["strength"] == UNVERIFIED}
        self.assertEqual(cells, {("L-WPLA", "HT-04"), ("T-300", "HT-04"), ("C-1120", "AP-05"), ("S-CHEM", "AC-06"),
                                 ("S-EPR", "HT-10")})
        self.assertEqual({(u["reg_id"], u["subcat_id"]) for u in hb.unverified}, cells)
        self.assertEqual(len(hb.unverified), 5)
        for u in hb.unverified:
            ids = {s["id"] for s in hb.cards[u["reg_id"]]["sources"]}
            self.assertTrue(set(u["sources"]) <= ids, u)
            self.assertTrue(u["blocked_on"] and u["need"])

    def test_every_regulation_filled_or_no_body(self):
        # C-1260 短卡批: C-1260 got a short card, so nothing is listed as no-body any more (the mechanism stays)
        hb = self.hb
        self.assertEqual(hb.sources.get("no_body", []), [])
        self.assertEqual({r["id"] for r in hb.regs} - set(hb.cards), set())

    def test_status_text(self):
        meta = self.hb.sources["meta"]
        self.assertIn("填卡已全部完成", meta["step"])
        self.assertIn("C-1260", meta["step"])
        self.assertNotIn("排在后续批次", meta["step"])
        # the batch-by-batch account moved to history, unchanged
        self.assertTrue(meta["history"].startswith("第二步分批填卡：A 批已填横切层"))
        self.assertIn("冻结版 v15", meta["history"])
        # provenance names the same frozen version as source_version (was left at v12)
        self.assertIn("handbook-101-v16/", meta["imported_from"])  # 数据小批 8（2026-12-31）出 v16
        self.assertEqual(meta["source_version"], "handbook-101-v16")


class ClosingValidator(unittest.TestCase):
    def test_missing_unverified_entry(self):
        def m(hb):
            hb.unverified = [u for u in hb.unverified if u["reg_id"] != "C-1120"]
        self.assertIn("unverified.toml：矩阵里 C-1120 × AP-05 是「待核实」，没有写卡在哪、需要什么才能定", mutated(m))

    def test_entry_for_a_decided_cell(self):
        def m(hb):
            hb.unverified.append(dict(hb.unverified[0], reg_id="C-1107", subcat_id="AP-01", sources=["S1"]))
        self.assertTrue(any("矩阵里这一格不是「待核实」" in p for p in mutated(m)))

    def test_duplicate_entry(self):
        def m(hb):
            hb.unverified.append(copy.deepcopy(hb.unverified[0]))
        self.assertTrue(any("只应一条" in p for p in mutated(m)))

    def test_unknown_source(self):
        def m(hb):
            hb.unverified[0]["sources"] = ["S99"]
        self.assertTrue(any("引用的来源 S99 不在 cards/L-WPLA.toml 的来源登记里" in p for p in mutated(m)))

    def test_forbidden_word(self):
        def m(hb):
            hb.unverified[0]["need"] = "FTC 的解释不存在。"
        self.assertTrue(any("出现「不存在」" in p for p in mutated(m)))

    def test_no_card_needs_no_body(self):
        def m(hb):
            del hb.cards["C-1260"]
        self.assertIn("C-1260：没有卡片正文，也没有列进 sources.toml 的 no_body（填卡已全部完成，没有正文的卡要写明为什么）",
                      mutated(m))

    def test_no_body_for_a_filled_card(self):
        def m(hb):
            hb.sources.setdefault("no_body", []).append({"id": "C-1107", "why": "示例。"})
        self.assertTrue(any("C-1107 已有卡片正文" in p for p in mutated(m)))

    def test_no_body_listed_is_accepted(self):
        def m(hb):
            del hb.cards["C-1260"]
            hb.sources.setdefault("no_body", []).append({"id": "C-1260", "why": "示例：规则已被法院撤销。"})
        self.assertEqual(mutated(m), [])

    def test_no_body_for_the_short_card(self):
        def m(hb):
            hb.sources.setdefault("no_body", []).append({"id": "C-1260", "why": "示例。"})
        self.assertTrue(any("C-1260 已有卡片正文" in p for p in mutated(m)))

    def test_not_found_needs_why(self):
        def m(hb):
            del hb.cards["T-24"]["not_found"][0]["why"]
        self.assertTrue(any("not_found[0]：缺字段 why" in p for p in mutated(m)))

        def m2(hb):
            hb.cards["T-24"]["not_found"][0]["why"] = "blocked"
        self.assertTrue(any("'blocked' 不在允许值" in p for p in mutated(m2)))


class ClosingPages(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.env = TempEnv(NOW)
        cls.tmp = cls.env.__enter__()
        cls.data, cls.cal = build(cls.tmp)
        cls.model = build_model(cls.data, cls.cal)
        cls.out = cls.tmp / "site"
        build_site(cls.model, cls.out, cls.cal)
        cls.hb = load_handbook()

    @classmethod
    def tearDownClass(cls):
        cls.env.__exit__(None, None, None)

    def page(self, rel: str) -> str:
        return (self.out / rel).read_text(encoding="utf-8")

    def test_notfound_page(self):
        nf = self.page("handbook/notfound.html")
        self.assertIn("<h2 id=\"unverified\">待核实格（5 格）</h2>", nf)
        self.assertIn("查不到（101 处，27 张卡）", nf)
        self.assertIn("州层（8 个群） 79、材料层 5、联邦横切层 13、联邦专属层 4", nf)
        for u in self.hb.unverified:
            self.assertIn(u["blocked_on"], nf)  # 卡在哪, escaped text has no markup to change
        # one row per not_found item, with the card's own words
        body = nf[nf.index('id="notfound"'):nf.index('id="nobody"')]
        self.assertEqual(body.count("<td><a href=\"../handbook/reg/"), 101)
        for rid, it in nf_items(self.hb):
            self.assertIn(it["what"].replace("&", "&amp;"), body, rid)
        self.assertIn("HT-01/02/04–09、AC-01/02、TY-05", body)  # cells written in the item, shown as written
        self.assertIn("没有点名具体格", body)
        self.assertIn("仓库主人定案先不追查", body)
        self.assertIn("<ul><li>没有。</li></ul>", nf[nf.index('id="nobody"'):])
        self.assertIn('<a href="../handbook/reg/C-1260.html">C-1260', body)  # its not_found item
        self.assertNotIn("不存在", nf)

    def test_status_on_every_handbook_page(self):
        for rel in ("handbook/index.html", "handbook/HT.html", "handbook/reg/C-1263.html", "handbook/sub/AP-05.html"):
            p = self.page(rel)
            step = re.search(r'<p class="note step">(.*?)</p>', p, re.S).group(1)
            self.assertIn("填卡已全部完成", step, rel)
            self.assertIn("查不到清单</a>：查不到 101 处、待核实 5 格", step, rel)
            self.assertIn("handbook/notfound.html", step, rel)
        self.assertIn('href="../../handbook/notfound.html">查不到清单</a>', self.page("handbook/reg/C-1263.html"))

    def test_index_cards_and_history(self):
        idx = self.page("handbook/index.html")
        self.assertIn('<a class="card" href="notfound.html"><b>101</b><span>处查不到、5 格待核实（查不到清单）', idx)
        self.assertIn("<h2>填卡经过</h2>", idx)
        self.assertIn("数据小批 7 按复核方对材料层批的矩阵意见补写 5 处依据", idx)

    def test_homepage_box(self):
        home = self.page("index.html")
        self.assertIn("法规卡正文已全部填完（80 / 80 张）；查不到 101 处、待核实 5 格", home)
        self.assertIn('<a href="handbook/notfound.html">查不到清单</a>', home)


if __name__ == "__main__":
    unittest.main()
