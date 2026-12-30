"""101 handbook pages inside the dashboard (monitor/site/handbook.py): built from handbook/ only, same constraints as
the monitor pages (pre-rendered, no library, no outside request, whitelist links), monitor flags on the cards."""
import re
import unittest

from monitor.handbook.data import load_handbook
from monitor.site.model import build_model, safe_url
from monitor.site.render import build_site, check_site

from .helpers import TempEnv
from .site_fixture import build

NOW = "2026-12-25T01:00:00Z"


class HandbookPages(unittest.TestCase):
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

    def test_one_page_per_regulation_subcategory_category(self):
        hb, h = self.hb, self.out / "handbook"
        self.assertEqual(sorted(p.stem for p in (h / "reg").glob("*.html")), sorted(r["id"] for r in hb.regs))
        self.assertEqual(sorted(p.stem for p in (h / "sub").glob("*.html")), sorted(s["id"] for s in hb.subcategories))
        for name in ("index", "AP", "HT", "AC", "TY", "regs", "matrix", "crosscut", "materials", "california", "gaps",
                     "notfound"):  # 查不到清单: 101 收尾批
            self.assertTrue((h / f"{name}.html").exists(), name)
        self.assertEqual(len(list(h.rglob("*.html"))), 12 + len(hb.regs) + len(hb.subcategories))

    def test_self_check_covers_handbook_pages(self):
        self.assertEqual(check_site(self.out), [])

    def test_navigation(self):
        self.assertIn('href="handbook/index.html">101 手册</a>', self.page("index.html"))
        reg = self.page("handbook/reg/C-1263.html")
        self.assertIn('href="../../handbook/index.html" class="on">101 手册</a>', reg)
        for target in ("matrix.html", "gaps.html", "california.html", "crosscut.html", "AP.html"):
            self.assertIn(f'href="../../handbook/{target}"', reg)

    def test_matrix_has_every_cell(self):
        mx = self.page("handbook/matrix.html")
        self.assertEqual(len(re.findall(r'<td data-col="[A-Z]{2}"><span class="st st-', mx)), len(self.hb.matrix))
        self.assertNotIn("st-missing", mx)

    def test_strengths_shown_apart(self):
        sub = self.page("handbook/sub/AP-04.html")
        for label in ("明文适用（", "通用范围推定适用（", "兜底条款（", "不适用（"):
            self.assertIn(f"<h2>{label}", sub)
        unverified = [c for c in self.hb.matrix if c["subcat_id"] == "AP-04" and c["strength"] == "unverified"]
        if unverified:
            self.assertIn("<h2>待核实（强度未定）（", sub)

    def test_legend_definitions_match_the_decision(self):
        """JAX 2026-12-25 09:24Z：「推」只管落入通用定义或作声明时；含材料、部件或化学物质才适用的记「材」。"""
        page = self.page("handbook/index.html")
        legend = page[page.index('<details class="legend">'):page.index("</details>", page.index('<details class="legend">'))]
        self.assertIn("通用范围推定适用（条文没点名，落入通用定义，或只在作某种声明时适用）", legend)
        presumed = re.search(r"通用范围推定适用（[^）]*）", legend).group(0)
        self.assertNotIn("材料", presumed)
        self.assertIn("产品含某种材料、部件或化学物质时才适用", legend)

    def test_card_skeleton_fields(self):
        reg = next(r for r in self.hb.regs if r["id"] == "C-1263")
        card = self.page("handbook/reg/C-1263.html")
        for text in (reg["core_obligation"], "已在监测", "16 CFR 1263", "案卷 CPSC-2023-0004", "联动键（为 cpsc-cases 预留",
                     "textile_toys（纺织玩具）", "<h3>现行状态</h3>"):
            self.assertIn(text.replace("'", "&#x27;").replace('"', "&quot;"), card)

    def test_card_body_from_cards_file(self):
        card = self.page("handbook/reg/C-1107.html")
        for text in ("<h3>现行状态</h3>", "<h3>适用品类与边界条件</h3>", "<h3>核心义务</h3>", "<h3>检测、认证、标签要点</h3>",
                     "<h3>官方链接</h3>", "来源登记（3 条）", 'id="src-S1"', 'href="#src-S1"', "Meets CPSC Safety Requirements",
                     "条文原文", "在线读取"):
            self.assertIn(text, card)
        # 推 and 不适用 shown as separate rows, never merged; no deep handbook link slot on a card body
        body = card[card.index('id="body"'):card.index("<h2>监测</h2>")]
        self.assertEqual(body.count('class="st st-presumed"'), 2)
        self.assertEqual(body.count('class="st st-not_applicable"'), 1)
        self.assertNotIn("github.com", body)

    def test_no_deep_handbook_link_anywhere(self):
        text = "\n".join(p.read_text(encoding="utf-8") for p in (self.out / "handbook").rglob("*.html"))
        for d in self.hb.deep_handbooks().values():
            self.assertNotIn(d["url"], text)
        self.assertNotIn("<th>深度手册</th>", text)

    def test_unfilled_card_says_so(self):
        # C-1260 短卡批：C-1260（被法院撤销）有了短卡，不再显示「不写正文」
        card = self.page("handbook/reg/C-1260.html")
        self.assertNotIn("本卡不写正文", card)
        self.assertIn("No. 22-1300", card)
        self.assertNotIn("排在后续批次", card)
        # the no-body path still works: a regulation listed as no-body says why; one not listed says it is not filled yet
        import copy
        from monitor.site.handbook import card_body
        model = copy.deepcopy(self.model)
        reg = model["handbook"]["reg_by_id"]["C-1260"]
        reg["card"] = None
        model["handbook"]["no_body"] = {"C-1260": "示例：规则已被法院撤销。"}
        self.assertIn("本卡不写正文：示例：规则已被法院撤销。", card_body(model, reg))
        model["handbook"]["no_body"] = {}
        self.assertIn("本卡正文还没有填，排在后续批次", card_body(model, reg))

    def test_category_page_quickref_and_misclass(self):
        ap = self.page("handbook/AP.html")
        self.assertIn('id="quickref"', ap)
        self.assertIn('id="misclass"', ap)
        self.assertIn("本页来源登记（11 条）", ap)  # 数据小批 5 加 1307.2、邻苯 FAQ
        self.assertIn("儿童浴袍当家居服或普通服装", ap)
        self.assertNotIn("第二步填（如成人/儿童边界", ap)
        # the strength column comes from the matrix: AP-05 lists C-SLEEP under 明, never as text from the page file
        row = ap[ap.index('<a href="sub/AP-05.html">AP-05</a> 儿童睡衣'):]
        row = row[:row.index("</tr>")]
        self.assertIn('st-explicit', row)
        self.assertIn("C-SLEEP 儿童睡衣易燃性标准", row)
        self.assertIn("st-unverified", row)  # C-1120 is 待 for AP-05 (C-1610 is 明† since handbook-101-v5)

    def test_category_page_without_file_says_so(self):
        # 101 第二步 E 批起四个类目页都已填；去掉一个类目页文件后，页面要写明还没有写
        import copy
        from monitor.site.handbook import page_category
        model = copy.deepcopy(self.model)
        del model["handbook"]["category_pages"]["TY"]
        cat = next(c for c in self.hb.categories if c["code"] == "TY")
        ty = page_category(model, cat)
        self.assertIn("还没有写，排在本类目的填卡批次", ty)
        self.assertNotIn('id="quickref"', ty)

    def test_textile_toy_page_filled(self):
        ty = self.page("handbook/TY.html")
        self.assertIn('id="quickref"', ty)
        self.assertNotIn("还没有写，排在本类目的填卡批次", ty)
        self.assertIn("带响铃的毛绒动物按摇铃标准判", ty)
        self.assertIn("本页来源登记（15 条）", ty)

    def test_accessory_page_filled(self):
        ac = self.page("handbook/AC.html")
        self.assertIn('id="quickref"', ac)
        self.assertNotIn("还没有写，排在本类目的填卡批次", ac)
        self.assertIn("软体背带、背巾、框架背架用同一个标准", ac)
        self.assertIn("本页来源登记（21 条）", ac)

    def test_home_textile_page_filled(self):
        ht = self.page("handbook/HT.html")
        self.assertIn('id="quickref"', ht)
        self.assertNotIn("还没有写，排在本类目的填卡批次", ht)
        self.assertIn("床垫护垫、顶垫照床垫测", ht)

    def test_category_table_shows_body_state(self):
        ap = self.page("handbook/AP.html")
        self.assertIn("专属 · 正文已填", ap)
        self.assertNotIn("正文待填", ap)  # F batch filled the state groups; no unfilled law has an AP cell shown here
        ht = self.page("handbook/HT.html")
        self.assertNotIn("正文待填", ht)
        self.assertNotIn("不写正文", ht)  # C-1260 短卡批：C-1260 (court-vacated) now has a short card

    def test_pending_kept_apart_from_current(self):
        card = self.page("handbook/reg/C-1119.html")
        body = card[card.index('id="body"'):card.index("<h2>监测</h2>")]
        self.assertIn("已发布未生效、拟议中的变化（不是现行要求）", body)
        self.assertLess(body.index("不是现行要求"), body.index("<h3>核心义务</h3>"))

    def test_flag_line_next_to_status(self):
        from monitor.site.handbook import _flag_line
        flagged = {"flags": [{"stage": "published", "stage_label": "已发布，2027-03-01 生效，待更新", "record_id": "fr:2026-23435"}],
                   "monitor_status": "in_scope"}
        self.assertIn("正文还没按这项变化改写", _flag_line(flagged))
        self.assertIn("目前没有待更新的标记", _flag_line({"flags": [], "monitor_status": "in_scope"}))
        self.assertIn("缺口表", _flag_line({"flags": [], "monitor_status": "no_source"}))

    def test_crosscut_and_regs_show_body_state(self):
        cross = self.page("handbook/crosscut.html")
        self.assertIn("正文已填 26 / 26 部", cross)
        self.assertNotIn("排在后续批次", cross)  # all crosscut cards filled
        regs = self.page("handbook/regs.html")
        self.assertIn("<th>正文</th>", regs)
        self.assertNotIn("<td>不写正文</td>", regs)
        self.assertNotIn("<td>未填</td>", regs)
        self.assertIn("<b>80</b><span>张法规卡已填正文（共 80 张）", self.page("handbook/index.html"))

    def test_flag_lands_on_card_and_record_page(self):
        card = self.page("handbook/reg/C-1263.html")
        # the fixture's second snapshot moves the DFR effective date to 2027-03-01
        self.assertIn("已发布，2027-03-01 生效，待更新", card)
        self.assertIn('href="../../r/fr_2026-23435.html"', card)
        rec = self.page("r/fr_2026-23435.html")
        self.assertIn("落到 101 法规卡", rec)
        self.assertIn('href="../handbook/reg/C-1263.html"', rec)
        index = self.page("handbook/index.html")
        self.assertIn('<a href="../handbook/reg/C-1263.html">C-1263', index)
        self.assertIn("生效 2027-03-01", index)  # dates from the record's latest snapshot, same as the flag label
        self.assertNotIn("生效 2027-02-13", index)
        self.assertIn('<a href="handbook/reg/C-1263.html">C-1263</a>', self.page("cfr.html"))

    def test_gap_and_california_pages_follow_the_data(self):
        gaps = self.page("handbook/gaps.html")
        n = sum(1 for r in self.hb.regs if r["monitor_status"] != "in_scope")
        self.assertEqual(gaps.count('<tr><td><a href="../handbook/reg/'), n)
        cal = self.page("handbook/california.html")
        self.assertEqual(len(re.findall(r"<tr><td>CA-\d{2}</td>", cal)), len(self.hb.california["laws"]))

    def test_links_whitelist(self):
        self.assertEqual(safe_url("https://www.ecfr.gov/current/title-16/part-1263"), "https://www.ecfr.gov/current/title-16/part-1263")
        self.assertEqual(safe_url("https://www.revisor.mn.gov/statutes/cite/325F.071"), "https://www.revisor.mn.gov/statutes/cite/325F.071")
        self.assertIsNone(safe_url("https://www.example-lawfirm.com/pfas"))
        self.assertIsNone(safe_url("https://github.com/SAPPORORONIN/some-other-repo"))
        for d in self.hb.deep_handbooks().values():  # 101 自成完整，暂不对链: never linked, not on the whitelist
            self.assertIsNone(safe_url(d["url"]))
        text = "\n".join(p.read_text(encoding="utf-8") for p in (self.out / "handbook").rglob("*.html"))
        for href in re.findall(r'href="(https?://[^"]+)"', text):
            self.assertIsNotNone(safe_url(href.replace("&amp;", "&")), href)

    def test_mattress_split_and_cbp_pages(self):
        self.assertIn("床垫护垫、褥垫（成人）", self.page("handbook/sub/HT-10.html"))
        self.assertIn("床垫本体（成人）", self.page("handbook/sub/HT-03.html"))
        self.assertIn("HT-10", self.page("handbook/matrix.html"))
        url = "https://www.cbp.gov/sites/default/files/2025-12/withhold-release-orders-findings-fy26-oct%201.csv"
        self.assertEqual(safe_url(url), url)
        self.assertIn('href="%s"' % url, self.page("handbook/reg/L-1307.html"))

    def test_same_bytes_twice(self):
        out2 = self.tmp / "site2"
        build_site(build_model(self.data, self.cal), out2, self.cal)
        for p in sorted((self.out / "handbook").rglob("*.html")):
            self.assertEqual(p.read_bytes(), (out2 / p.relative_to(self.out)).read_bytes(), p)

    def test_no_script_or_style_inline(self):
        for p in (self.out / "handbook").rglob("*.html"):
            t = p.read_text(encoding="utf-8")
            self.assertEqual(len(re.findall(r"<script", t)), 1, p)
            self.assertNotIn("style=", t, p)
            self.assertNotIn("<style", t, p)


if __name__ == "__main__":
    unittest.main()
