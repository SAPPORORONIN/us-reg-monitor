"""101 handbook (step 1): the data in handbook/, its loader, monitor-key parsing and the import tool."""
from __future__ import annotations

import csv
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from monitor.handbook.data import CELL_VALUES, load_handbook, parse_monitor_keys

ROOT = Path(__file__).resolve().parent.parent


def undo_batch8(got):
    """数据小批 8（v16，JAX 2026-12-31 02:37Z）改了 1 格的强度：C-1110 × HT-04 推→材。扣掉后核对数据小批 7 写下的总数。"""
    got["material_trigger"] -= 1
    got["presumed"] += 1
    return got


def undo_batch7(got):
    """数据小批 7（v15，JAX 2026-12-30 09:45Z）改了 7 格的强度：材 +4、— −2、待 −2。先扣数据小批 8，再扣本批，
    核对数据小批 6 写下的总数。"""
    undo_batch8(got)
    got["material_trigger"] -= 4
    got["not_applicable"] += 2
    got["unverified"] += 2
    return got


def undo_batch6(got):
    """数据小批 6（v13、v14）改了 22 格的强度：明 +10、材 +6、待 +1、— −17。先扣数据小批 7，再扣本批，
    核对数据小批 5 写下的总数。"""
    undo_batch7(got)
    got["explicit"] -= 10
    got["material_trigger"] -= 6
    got["unverified"] -= 1
    got["not_applicable"] += 17
    return got


def undo_batch5(got):
    """数据小批 5（v12）改了 9 格的强度：明 +1、推 +1、材 +6、待 −2、— −6。先扣数据小批 6（v13），再扣本批，
    核对前几批写下的总数。"""
    undo_batch6(got)
    got["explicit"] -= 1
    got["presumed"] -= 1
    got["material_trigger"] -= 6
    got["unverified"] += 2
    got["not_applicable"] += 6
    return got


class RepoData(unittest.TestCase):
    def test_shape(self):
        hb = load_handbook()
        self.assertEqual(len(hb.matrix), len(hb.regs) * len(hb.subcategories))
        self.assertEqual({c["code"] for c in hb.categories}, {"AP", "HT", "AC", "TY"})
        self.assertTrue(set(c["strength"] for c in hb.matrix) <= set(CELL_VALUES))

    def test_keys_stored_equal_parse(self):
        for r in load_handbook().regs:
            self.assertEqual(parse_monitor_keys(r["monitor_key_text"]), r["monitor_keys"], r["id"])



class MatrixDataBatch(unittest.TestCase):
    """101 数据小批（handbook-101-v3，JAX 2026-12-25 定案）：复核方 9 处矩阵意见和 HT-03 拆分。"""

    @classmethod
    def setUpClass(cls):
        cls.hb = load_handbook()
        cls.cell = {(c["reg_id"], c["subcat_id"]): c for c in cls.hb.matrix}

    def test_mattress_split(self):
        subs = {s["id"]: s for s in self.hb.subcategories}
        self.assertEqual(len(subs), 29)
        self.assertEqual(subs["HT-03"]["name"], "床垫本体（成人）")
        self.assertEqual((subs["HT-10"]["category"], subs["HT-10"]["name"]), ("HT", "床垫护垫、褥垫（成人）"))
        self.assertEqual(len(self.hb.matrix), 80 * 29)  # 79 部（v3）；数据小批 4（v8）加 L-NGSSA 一行 29 格
        expect = {("T-303", "HT-10"): "explicit", ("T-303", "HT-03"): "material_trigger",
                  ("C-1632", "HT-03"): "explicit", ("C-1632", "HT-10"): "explicit",
                  ("C-1633", "HT-03"): "explicit", ("C-1633", "HT-10"): "not_applicable",
                  ("L-TFPIA", "HT-10"): "presumed", ("L-TFPIA", "HT-03"): "material_trigger"}
        for k, v in expect.items():
            self.assertEqual(self.cell[k]["strength"], v, k)
        self.assertIn("303.32", self.cell[("T-303", "HT-03")]["note"])  # 含再用填充物的床垫须挂标签

    def test_review_items(self):
        c = self.cell
        self.assertNotIn("帽", c[("T-303", "AC-04")]["note"].split("帽类按")[0])  # 1：帽按 70j(a)(11) 豁免，不写成明文
        self.assertIn("70j(a)(11)", c[("T-303", "AC-05")]["note"])
        for k in (("C-1109", "TY-05"), ("C-1109", "AC-04"), ("C-1110", "AC-04")):  # 2、1
            self.assertEqual((c[k]["strength"], "boundary" in c[k]["markers"]), ("presumed", True), k)
        self.assertEqual(c[("C-1109", "HT-06")]["strength"], "not_applicable")
        self.assertEqual([c[("L-TFPIA", s)]["strength"] for s in ("HT-04", "AC-06", "TY-06")],
                         ["presumed", "not_applicable", "presumed"])  # 3；AC-06 数据小批 7（v15）待→—
        self.assertEqual([c[("B-102", s)]["strength"] for s in ("HT-03", "HT-04", "HT-10", "AC-06", "TY-06")],
                         ["presumed"] * 5)  # 6
        self.assertEqual(c[("L-CPSIA", "AP-01")]["strength"], "not_applicable")  # 7：只改卡上说明
        self.assertEqual({c[("C-1200", s)]["strength"] for s in ("TY-01", "TY-02", "TY-03", "TY-04")}, {"explicit"})  # 8
        for s in ("AP-03", "HT-08", "AC-02"):  # 9
            self.assertIn("15 U.S.C. 1278a", c[("C-1500", s)]["note"])
            self.assertNotIn("（1500.91(d)(7) 染色纺织品认定）", c[("C-1500", s)]["note"])

    def test_source_version(self):
        import tomllib
        src = tomllib.loads((ROOT / "handbook" / "sources.toml").read_text(encoding="utf-8"))
        self.assertEqual(src["meta"]["source_version"], "handbook-101-v16")
        hosts = [h["host"] for h in src["official_hosts"]]
        for h in ("cbp.gov", "cpsc.gov", "ftc.gov"):
            self.assertIn(h, hosts)

    def test_reused_stuffing_basis(self):  # JAX 2026-12-25 接受床垫本体记「材†」，依据写清
        for r in ("T-303", "L-TFPIA"):
            note = self.cell[(r, "HT-03")]["note"]
            self.assertIn("303.32", note, r)
            self.assertIn("70b(h)", note, r)
            self.assertIn("专门的再用填充物标签", note, r)

class MatrixDataBatch2(unittest.TestCase):
    """101 数据小批 2（handbook-101-v6，JAX 2026-12-25 定案）：复核方对服装 B 批的 4 处矩阵意见。"""

    @classmethod
    def setUpClass(cls):
        cls.cell = {(c["reg_id"], c["subcat_id"]): c for c in load_handbook().matrix}

    def sm(self, reg, sub):
        c = self.cell[(reg, sub)]
        return c["strength"], "boundary" in c["markers"]

    def test_1610_sleepwear_explicit_only_snug_and_infant(self):  # 1：待 → 明†
        self.assertEqual(self.sm("C-1610", "AP-05"), ("explicit", True))
        note = self.cell[("C-1610", "AP-05")]["note"]
        for k in ("紧身款", "9 个月及以下婴儿服装", "1615.1(c)(3)", "1616.2(m)(8)", "1615.2(c)", "1616.1(e)"):
            self.assertIn(k, note)

    def test_1611_sleepwear_supersession(self):  # 2：依据补取代关系，含乙烯薄膜时
        note = self.cell[("C-1611", "AP-05")]["note"]
        for k in ("1615.2(c)", "1616.1(e)", "紧身款", "乙烯塑料薄膜"):
            self.assertIn(k, note)

    def test_1611_ten_cells_material_trigger(self):  # 3：10 格统一材†，依据区分服装明文和按服装
        aps = ["AP-01", "AP-02", "AP-03", "AP-04", "AP-05", "AP-06", "AP-07"]
        for s in aps + ["AC-04", "AC-05", "TY-06"]:
            self.assertEqual(self.sm("C-1611", s), ("material_trigger", True), s)
        for s in aps:
            self.assertIn("服装明文", self.cell[("C-1611", s)]["note"], s)
        for s in ("AC-04", "AC-05", "TY-06"):
            self.assertIn("按服装", self.cell[("C-1611", s)]["note"], s)
        others = [k for k, c in self.cell.items() if k[0] == "C-1611" and c["strength"] != "not_applicable"]
        self.assertEqual(len(others), 10)

    def test_1610_costume_explicit(self):  # 4：推 → 明†，玩偶服装、安抚巾不在内
        self.assertEqual(self.sm("C-1610", "TY-06"), ("explicit", True))
        note = self.cell[("C-1610", "TY-06")]["note"]
        for k in ("1610.1(e)", "玩偶服装", "安抚巾"):
            self.assertIn(k, note)
        self.assertIn("玩偶服装", self.cell[("C-1611", "TY-06")]["note"])

    def test_cpsc_pages_filled_cards(self):  # 仓库主人下载的 cpsc.gov 页面补卡；补不上的继续记查不到
        import tomllib
        c1120 = tomllib.loads((ROOT / "handbook" / "cards" / "C-1120.toml").read_text(encoding="utf-8"))
        text = " ".join(o["text"] for o in c1120["obligations"])
        self.assertIn("3 英寸", text)
        self.assertIn("加固缝死", text)
        self.assertTrue(any("Drawstrings-in-Childrens-Upper-Outerwear" in s["url"] for s in c1120["sources"]))
        self.assertNotIn("腰部、下摆抽绳的具体要求", " ".join(n["what"] for n in c1120["not_found"]))
        c1610 = tomllib.loads((ROOT / "handbook" / "cards" / "C-1610.toml").read_text(encoding="utf-8"))
        self.assertNotIn("免检织物制成的儿童服装", " ".join(n["what"] for n in c1610.get("not_found", [])))
        pts = " ".join(p["text"] for p in c1610["points"])
        self.assertIn("1110.11(c)", pts)  # 免检织物儿童服装：第 2 项列 1610，第 6 项写豁免，其他规则照常第三方检测
        self.assertIn("第 6 项", pts)
        self.assertIn("第 2 项（section 2）", pts)
        self.assertNotIn("第 2 栏", pts)
        urls = {s["url"] for s in c1610["sources"]}
        self.assertIn("https://www.cpsc.gov/FAQ/Clothing", urls)
        self.assertTrue(any("Flammable-Fabrics-Act" in u for u in urls))

    def test_robe_stays_unverified_with_faq_definition(self):  # JAX 2026-12-25：浴袍维持待，依据写进 FAQ 定义（v6）
        c = {(x["reg_id"], x["subcat_id"]): x for x in load_handbook().matrix}[("C-1120", "AP-05")]
        self.assertEqual(c["strength"], "unverified")
        self.assertIn("upper outerwear", c["note"])
        self.assertIn("FAQ 未提浴袍", c["note"])



class MatrixDataBatch3(unittest.TestCase):
    """101 数据小批 3（handbook-101-v7，JAX 2026-12-25 定案）：复核方对家纺 C 批的矩阵和登记表意见。"""

    @classmethod
    def setUpClass(cls):
        cls.hb = load_handbook()
        cls.cell = {(c["reg_id"], c["subcat_id"]): c for c in cls.hb.matrix}
        cls.reg = {r["id"]: r for r in cls.hb.regs}

    def sm(self, reg, sub):
        c = self.cell[(reg, sub)]
        return c["strength"], "boundary" in c["markers"]

    def test_1640_bedding_not_applicable_and_seat_cushions(self):  # 1：HT-02 待 → —，供坐坐垫写进 HT-04
        self.assertEqual(self.sm("C-1640", "HT-02"), ("not_applicable", False))
        note = self.cell[("C-1640", "HT-02")]["note"]
        for k in ("1640.3(e)(3)(iii)", "1640.3(a)", "软垫家具 FAQ", "不供坐"):
            self.assertIn(k, note)
        self.assertEqual(self.sm("C-1640", "HT-04"), ("explicit", False))
        self.assertIn("供室内坐的坐垫", self.cell[("C-1640", "HT-04")]["note"])
        self.assertIn("1374.2", self.cell[("C-1640", "HT-04")]["note"])
        card = self.hb.cards["C-1640"]
        self.assertFalse(card.get("not_found"))
        self.assertIn("https://www.cpsc.gov/FAQ/Upholstered-Furniture", {x["url"] for x in card["sources"]})

    def test_robe_belts_not_drawstrings(self):  # 2：浴袍格仍待，依据补腰带不算抽绳
        c = self.cell[("C-1120", "AP-05")]
        self.assertEqual(c["strength"], "unverified")
        self.assertIn("腰带不算抽绳", c["note"])
        self.assertIn("FAQ 未提浴袍", c["note"])

    def test_rug_curtain_chemical_layer_hint(self):  # 3：HT-05、HT-06 速查提化学物质层；材料层批填了 E-721、E-751 两张卡
        import tomllib
        page = tomllib.loads((ROOT / "handbook" / "categories" / "HT.toml").read_text(encoding="utf-8"))
        q = {x["subcat"]: x["text"] for x in page["quickref"]}
        for sub, reg in (("HT-05", "E-721"), ("HT-06", "E-751")):
            self.assertIn("化学物质层", q[sub])
            self.assertIn(f"见 {reg} 卡", q[sub])
            self.assertNotIn("随材料层批次", q[sub])
            self.assertEqual(self.hb.cards[reg]["batch"], "101 第二步材料层批")

    def test_inf_two_cells_explicit_boundary(self):  # 4：C-INF HT-08、AC-06 推† → 明†
        self.assertEqual(self.sm("C-INF", "HT-08"), ("explicit", True))
        self.assertEqual(self.sm("C-INF", "AC-06"), ("explicit", True))
        for k in ("1130.1(c)", "1235", "其他纺织部件"):
            self.assertIn(k, self.cell[("C-INF", "HT-08")]["note"])
        for k in ("1230", "1225", "C-1226", "C-1228"):
            self.assertIn(k, self.cell[("C-INF", "AC-06")]["note"])

    def test_registry_three_updates(self):  # 5：L-UPH 法典位置、C-1242/C-1243 层级、C-INF 证据
        self.assertIn("15 U.S.C. 1191 note", self.reg["L-UPH"]["citation"])
        self.assertEqual(self.reg["C-1242"]["level"], "法规")
        self.assertEqual(self.reg["C-1243"]["level"], "法规")
        self.assertIn("已读 eCFR", self.reg["C-INF"]["evidence"])
        self.assertNotIn("只从 eCFR 目录确认存在", self.reg["C-INF"]["evidence"])

    def test_cell_totals(self):  # 明 163→165、推 329→327、待 9→8、— 1,142→1,143
        from collections import Counter
        # v7 的总数：去掉数据小批 4（v8）新增的 L-NGSSA 一行，C-1501 AC-05 按 v7 记「不适用」
        got = Counter(c["strength"] for c in self.hb.matrix if c["reg_id"] != "L-NGSSA")
        self.assertEqual(self.cell[("C-1501", "AC-05")]["strength"], "presumed")
        got["presumed"] -= 1
        got["not_applicable"] += 1
        got["material_trigger"] -= 3  # 配饰补批（v9）T-23 AC-03～AC-05 — → 材†
        got["not_applicable"] += 3
        got["material_trigger"] -= 1  # E 批（v10）C-PHTH AC-02 — → 材†
        got["not_applicable"] += 1
        undo_batch5(got)  # 数据小批 5（v12）
        self.assertEqual(got, Counter(explicit=165, presumed=327, catch_all=145, material_trigger=503,
                                      not_applicable=1143, unverified=8))


class MatrixDataBatch4(unittest.TestCase):
    """101 数据小批 4（handbook-101-v8，JAX 2026-12-25 14:42Z 定案）：配饰 D 批的 4 条疑问。"""

    @classmethod
    def setUpClass(cls):
        cls.hb = load_handbook()
        cls.cell = {(c["reg_id"], c["subcat_id"]): c for c in cls.hb.matrix}
        cls.reg = {r["id"]: r for r in cls.hb.regs}

    def sm(self, reg, sub):
        c = self.cell[(reg, sub)]
        return c["strength"], "boundary" in c["markers"]

    def test_magnet_and_leather_now_specific_layer(self):  # 1：层改专属，矩阵格不变，卡随配饰补批
        self.assertEqual(self.reg["C-1262"]["layer"], "specific")
        self.assertEqual(self.reg["T-24"]["layer"], "specific")
        self.assertEqual(self.sm("C-1262", "AC-01"), ("explicit", True))
        self.assertEqual(self.sm("C-1262", "AC-02"), ("explicit", True))
        self.assertEqual(self.sm("C-1262", "TY-05"), ("material_trigger", True))
        self.assertEqual(self.sm("T-24", "AC-03"), ("explicit", True))
        self.assertEqual(self.sm("T-24", "AC-05"), ("explicit", True))
        for rid in ("C-1262", "T-24"):
            self.assertEqual(self.reg[rid]["subcat_counts"], {"applies": 2, "material_trigger": 1 if rid == "C-1262" else 0,
                                                              "unverified": 0})
            self.assertIn(rid, self.hb.cards)  # 配饰补批已填

    def test_1501_child_accessories_presumed_boundary(self):  # 2：AC-05 — → 推†
        self.assertEqual(self.sm("C-1501", "AC-05"), ("presumed", True))
        note = self.cell[("C-1501", "AC-05")]["note"]
        for k in ("1501.2(a) 末句", "1501.3(d)", "1501.3(e)", "幼儿背包", "3 岁以下"):
            self.assertIn(k, note)
        scope = [x for x in self.hb.cards["C-1501"]["scope"] if "AC-05" in x["subcats"]]
        self.assertEqual([x["strength"] for x in scope], ["presumed"])
        self.assertIn("幼儿背包", scope[0]["text"])

    def test_gold_silver_stamping_act_registered(self):  # 3：国家金银印记法入登记表，推†，没有来源
        r = self.reg["L-NGSSA"]
        self.assertEqual((r["level"], r["layer"], r["monitor_status"]), ("法律", "specific", "no_source"))
        self.assertEqual([(k["kind"], k["title"], k["section"]) for k in r["monitor_keys"]],
                         [("usc", 15, str(n)) for n in range(294, 301)])
        self.assertEqual(r["official_url"], "https://uscode.house.gov/us/usc/t15/s294/")
        self.assertIn("297(b)", r["core_obligation"])
        self.assertTrue(r["monitor_gap_need"])  # 进缺口表
        self.assertEqual(self.sm("L-NGSSA", "AC-01"), ("presumed", True))
        self.assertEqual(self.sm("L-NGSSA", "AC-02"), ("presumed", True))
        for sub in ("AC-03", "AC-04", "AC-05"):
            self.assertEqual(self.sm("L-NGSSA", sub), ("material_trigger", True))
        other = {c["strength"] for (rid, sub), c in self.cell.items()
                 if rid == "L-NGSSA" and sub not in ("AC-01", "AC-02", "AC-03", "AC-04", "AC-05")}
        self.assertEqual(other, {"not_applicable"})
        self.assertIn(("M-12", "L-NGSSA"), {(m["material_id"], m["reg_id"]) for m in self.hb.material_links})
        self.assertIn("L-NGSSA", self.hb.cards)  # 配饰补批已填

    def test_1640_evidence_full_read(self):  # 4：C-1640 证据说明改「已读全文」
        self.assertIn("1640.3 已读全文", self.reg["C-1640"]["evidence"])
        self.assertNotIn("已读开头", self.reg["C-1640"]["evidence"])

    def test_phthalate_accessory_cells_untouched(self):  # 5：C-PHTH 配饰格随纺织玩具批次，本批不动
        # 纺织玩具 E 批（v10）按定案改：儿童首饰材†，其余五格仍不适用，补依据（见 MatrixDataBatchE）
        for sub in ("AC-01", "AC-03", "AC-04", "AC-05", "AC-06"):
            self.assertEqual(self.cell[("C-PHTH", sub)]["strength"], "not_applicable")

    def test_ac_page_points_to_accessory_followup(self):
        # 数据小批 4 写「卡片随配饰补批」；配饰补批三张卡填好后改为指向卡片
        import tomllib
        page = tomllib.loads((ROOT / "handbook" / "categories" / "AC.toml").read_text(encoding="utf-8"))
        text = " ".join(x["text"] for x in page["quickref"] + page["misclass"])
        self.assertNotIn("材料层批次", text)
        self.assertNotIn("随配饰补批", text)
        for k in ("见 C-1262 卡", "见 T-24 卡", "见 L-NGSSA 卡", "详见 C-1262 卡", "详见 T-24 卡"):
            self.assertIn(k, text)
        self.assertIn("幼儿背包", {x["subcat"]: x["text"] for x in page["quickref"]}["AC-05"])

    def test_cell_totals(self):  # 推 327→330、材 503→506、— 1,143→1,166，格数 2,291→2,320
        from collections import Counter
        self.assertEqual(len(self.hb.regs), 80)
        self.assertEqual(len(self.hb.matrix), 80 * 29)
        got = Counter(c["strength"] for c in self.hb.matrix)
        got["material_trigger"] -= 3  # 配饰补批（v9）T-23 AC-03～AC-05 — → 材†，扣掉后核对 v8 总数
        got["not_applicable"] += 3
        got["material_trigger"] -= 1  # E 批（v10）C-PHTH AC-02 — → 材†
        got["not_applicable"] += 1
        undo_batch5(got)  # 数据小批 5（v12）
        self.assertEqual(got, Counter(explicit=165, presumed=330, catch_all=145, material_trigger=506,
                                      not_applicable=1166, unverified=8))
        self.assertEqual(Counter(r["layer"] for r in self.hb.regs), Counter(crosscut=26, specific=41, material=13))


class MatrixDataAccessoryBatch(unittest.TestCase):
    """101 配饰补批（handbook-101-v9，JAX 2026-12-26）：首饰指南包袋、成人纺织配饰、儿童配饰三格与国家金银印记法对齐。"""

    @classmethod
    def setUpClass(cls):
        cls.hb = load_handbook()
        cls.cell = {(c["reg_id"], c["subcat_id"]): c for c in cls.hb.matrix}
        cls.reg = {r["id"]: r for r in cls.hb.regs}

    def test_jewelry_guides_three_cells_material_boundary(self):
        for sub in ("AC-03", "AC-04", "AC-05"):
            c = self.cell[("T-23", sub)]
            self.assertEqual((c["strength"], "boundary" in c["markers"]), ("material_trigger", True))
            self.assertEqual(self.cell[("L-NGSSA", sub)]["strength"], "material_trigger")
            for k in ("23.0(a)", "贵金属", "锡镴", "宣称"):
                self.assertIn(k, c["note"])
        self.assertEqual(self.cell[("T-23", "AC-06")]["strength"], "not_applicable")
        self.assertEqual(self.reg["T-23"]["subcat_counts"], {"applies": 2, "material_trigger": 3, "unverified": 0})

    def test_cell_totals(self):  # 材 506→509、— 1,166→1,163，其余不变
        from collections import Counter
        self.assertEqual(len(self.hb.matrix), 80 * 29)
        got = Counter(c["strength"] for c in self.hb.matrix)
        got["material_trigger"] -= 1  # E 批（v10）C-PHTH AC-02 — → 材†，扣掉后核对 v9 总数
        got["not_applicable"] += 1
        undo_batch5(got)  # 数据小批 5（v12）
        self.assertEqual(got, Counter(explicit=165, presumed=330, catch_all=145, material_trigger=509,
                                      not_applicable=1163, unverified=8))


class MatrixDataBatchE(unittest.TestCase):
    """101 第二步 E 批（handbook-101-v10，JAX 2026-12-25 14:42Z 定案 (3)、2026-12-27 开工）：C-PHTH 配饰 6 格补依据，
    背带记—、儿童首饰记材†。"""

    @classmethod
    def setUpClass(cls):
        cls.hb = load_handbook()
        cls.cell = {(c["reg_id"], c["subcat_id"]): c for c in cls.hb.matrix}
        cls.reg = {r["id"]: r for r in cls.hb.regs}

    def test_phthalate_accessory_cells(self):
        c = self.cell[("C-PHTH", "AC-02")]
        self.assertEqual((c["strength"], "boundary" in c["markers"]), ("material_trigger", True))
        for k in ("1307.2(a)", "儿童玩具", "可塑化", "1307.3(c)"):
            self.assertIn(k, c["note"])
        for sub in ("AC-01", "AC-03", "AC-04", "AC-05", "AC-06"):
            c = self.cell[("C-PHTH", sub)]
            self.assertEqual((c["strength"], c["markers"]), ("not_applicable", []))
            self.assertIn("1307.2", c["note"])  # 每格都写依据
        self.assertIn("背带不在内", self.cell[("C-PHTH", "AC-06")]["note"])
        # v11（复核建议，JAX 2026-12-30）：儿童配饰格依据写「一般不是」，兼作玩具的按法定因素判断
        for k in ("一般不是", "毛绒造型背包", "2057c(g)(2)(A)"):
            self.assertIn(k, self.cell[("C-PHTH", "AC-05")]["note"])
        # 数据小批 5（v12）C-PHTH AP-05、AP-04 待 → 材†：材 4 → 6、待 2 → 0
        self.assertEqual(self.reg["C-PHTH"]["subcat_counts"], {"applies": 4, "material_trigger": 6, "unverified": 0})
        self.assertIn("accessories", self.reg["C-PHTH"]["category_tags"])

    def test_cell_totals(self):  # 材 509→510、— 1,163→1,162，其余不变
        from collections import Counter
        self.assertEqual(undo_batch5(Counter(c["strength"] for c in self.hb.matrix)),
                         Counter(explicit=165, presumed=330, catch_all=145, material_trigger=510,
                                 not_applicable=1162, unverified=8))


class MatrixDataBatch5(unittest.TestCase):
    """101 数据小批 5（handbook-101-v12，JAX 2026-12-30 定案）：E 批写作方 7 条矩阵疑问按复核意见改，
    导入工具漏标的 9 格边界记号恢复；JAX 02:21Z 定围嘴归 AP-04，C-PHTH AP-04 记材†。"""

    @classmethod
    def setUpClass(cls):
        cls.hb = load_handbook()
        cls.cell = {(c["reg_id"], c["subcat_id"]): c for c in cls.hb.matrix}
        cls.reg = {r["id"]: r for r in cls.hb.regs}

    def sm(self, reg, sub):
        c = self.cell[(reg, sub)]
        return c["strength"], "boundary" in c["markers"]

    def test_seven_cells(self):
        self.assertEqual(self.sm("C-1510", "TY-03"), ("explicit", True))  # 1：明 → 明†
        for k in ("1510.2", "毛绒动物", "1501.3(i)"):
            self.assertIn(k, self.cell[("C-1510", "TY-03")]["note"])
        for rid in ("C-1199", "C-DET"):  # 2：— → 材†，与 C-PHTH 同两格对齐
            for sub in ("TY-05", "TY-06"):
                self.assertEqual(self.sm(rid, sub), ("material_trigger", True), (rid, sub))
                self.assertEqual(self.cell[("C-PHTH", sub)]["strength"], "material_trigger")
                self.assertIn("作儿童玩具定位", self.cell[(rid, sub)]["note"])
        self.assertEqual(self.sm("C-1117", "TY-06"), ("presumed", True))  # 3：— → 推†
        self.assertEqual(self.sm("C-1117", "TY-05"), ("not_applicable", False))
        for k in ("1117.2(h)", "1117.2(g)", "角色服装"):
            self.assertIn(k, self.cell[("C-1117", "TY-06")]["note"])
        self.assertEqual(self.sm("L-1278", "TY-06"), ("explicit", True))  # 4：— → 明†
        for k in ("1278(a)", "3 至 6 岁", "小部件"):
            self.assertIn(k, self.cell[("L-1278", "TY-06")]["note"])
        self.assertEqual(self.sm("C-PHTH", "AP-05"), ("material_trigger", True))  # 6：待 → 材†
        for k in ("3 岁及以下", "1307.2(b)", "FAQ", "1307.3(c)"):
            self.assertIn(k, self.cell[("C-PHTH", "AP-05")]["note"])
        self.assertEqual(self.sm("C-PHTH", "AP-04"), ("material_trigger", True))  # 7：围嘴归 AP-04，待 → 材†
        for k in ("仅围嘴", "喂食", "1307.2(b)", "日常服装不在", "1307.3(c)", "待核实"):
            self.assertIn(k, self.cell[("C-PHTH", "AP-04")]["note"])
        subs = {s["id"]: s for s in self.hb.subcategories}
        self.assertIn("含围嘴", subs["AP-04"]["boundary"])

    def test_lost_boundary_markers_restored(self):  # 5：导入工具认「看成分：…；†」，强度不变
        cells = [("C-1303", "TY-05"), ("C-1303", "TY-06"), ("C-PHTH", "TY-05"), ("C-PHTH", "TY-06"), ("S-PFAS", "TY-05"),
                 ("S-STUFF", "HT-08"), ("S-STUFF", "HT-09"), ("S-STUFF", "TY-06"), ("S-HM", "TY-05")]
        for k in cells:
            c = self.cell[k]
            self.assertEqual((c["strength"], c["markers"]), ("material_trigger", ["boundary"]), k)
            self.assertTrue(c["note"].startswith("看成分："), k)
        for c in self.hb.matrix + self.hb.material_links:  # 依据写了 † 的格都有边界记号
            if "†" in c["note"]:
                self.assertIn("boundary", c["markers"], c)
        self.assertEqual(sum(1 for c in self.hb.matrix if "boundary" in c["markers"]), 105 + 9 + 9 + 21 + 2)  # 数据小批 6 +21，数据小批 7 +2

    def test_registry_counts(self):
        expect = {"C-1199": (0, 7, 0), "C-DET": (0, 7, 0), "C-1117": (5, 0, 0), "L-1278": (3, 0, 0),
                  "C-PHTH": (4, 6, 0), "C-1510": (1, 0, 0)}
        for rid, (a, m, u) in expect.items():
            self.assertEqual(self.reg[rid]["subcat_counts"], {"applies": a, "material_trigger": m, "unverified": u}, rid)

    def test_cards_follow_matrix(self):
        def scope_of(rid, sub):
            return [x for x in self.hb.cards[rid]["scope"] if sub in x["subcats"]]
        for rid, sub, strength in (("C-1199", "TY-05", "material_trigger"), ("C-1199", "TY-06", "material_trigger"),
                                   ("C-DET", "TY-05", "material_trigger"), ("C-DET", "TY-06", "material_trigger"),
                                   ("C-1117", "TY-06", "presumed"), ("L-1278", "TY-06", "explicit"),
                                   ("C-PHTH", "AP-05", "material_trigger"), ("C-PHTH", "AP-04", "material_trigger"),
                                   ("C-1510", "TY-03", "explicit")):
            got = scope_of(rid, sub)
            self.assertEqual([x["strength"] for x in got], [strength], (rid, sub))
            self.assertIn("冻结版 v12", got[0]["text"], (rid, sub))
        self.assertNotIn("本批疑问已列", scope_of("C-1510", "TY-03")[0]["text"])
        self.assertIn("围嘴", scope_of("C-PHTH", "AP-04")[0]["text"])

    def test_cell_totals(self):  # 明 165→166、推 330→331、材 510→516、— 1,162→1,156、待 8→6
        from collections import Counter
        self.assertEqual(len(self.hb.regs), 80)
        self.assertEqual(len(self.hb.matrix), 80 * 29)
        self.assertEqual(undo_batch6(Counter(c["strength"] for c in self.hb.matrix)),
                         Counter(explicit=166, presumed=331, catch_all=145, material_trigger=516,
                                 not_applicable=1156, unverified=6))


class MatrixDataBatch6(unittest.TestCase):
    """101 数据小批 6（handbook-101-v13、v14，JAX 2026-12-30 07:30Z、08:09Z 定案）：F 批写作方 7 项州层矩阵疑问全按复核意见改，
    6 格「本条依据待补原文」用仓库主人补下载的犹他、罗得岛、马萨诸塞、加州、纽约原文补齐。"""

    @classmethod
    def setUpClass(cls):
        cls.hb = load_handbook()
        cls.cell = {(c["reg_id"], c["subcat_id"]): c for c in cls.hb.matrix}
        cls.reg = {r["id"]: r for r in cls.hb.regs}

    def sm(self, reg, sub):
        c = self.cell[(reg, sub)]
        return c["strength"], "boundary" in c["markers"]

    def note(self, reg, sub):
        return self.cell[(reg, sub)]["note"]

    def test_stuffed_toys_and_quilted_clothing(self):  # 1 和 6 格：S-STUFF
        for sub in ("TY-01", "TY-02", "TY-03", "TY-04"):
            self.assertEqual(self.sm("S-STUFF", sub), ("explicit", False))
            self.assertIn("加州不含毛绒玩具", self.note("S-STUFF", sub))
            self.assertNotIn("待核实", self.note("S-STUFF", sub))
        for k in ("105 CMR 620.001", "infants or children"):
            self.assertIn(k, self.note("S-STUFF", "TY-05"))
        self.assertIn("3713.021", self.note("S-STUFF", "HT-08"))
        self.assertEqual(self.sm("S-STUFF", "HT-08"), ("material_trigger", True))
        for sub in ("AP-01", "AP-02", "AP-03", "AP-04", "AP-05", "AP-06", "AP-07"):  # v14：犹他法典 4-10-102(9) 不分品类
            self.assertEqual(self.sm("S-STUFF", sub), ("explicit", True))
            for k in ("R70-101", "4-10-102(9)", "4-10-107(2)(c)"):
                self.assertIn(k, self.note("S-STUFF", sub))
        self.assertIn("垫杯", self.note("S-STUFF", "AP-07"))
        for sub in ("AC-04", "AC-05"):  # JAX 08:09Z：只记疑问，不改强度
            self.assertEqual(self.sm("S-STUFF", sub), ("not_applicable", False))
        self.assertIn("quilted pad", self.note("S-STUFF", "HT-10"))

    def test_chem_carrier_unverified(self):  # 2：S-CHEM
        self.assertEqual(self.sm("S-CHEM", "AC-06"), ("unverified", False))
        for sub in ("AP-03", "AP-04", "AP-05", "AC-05"):
            self.assertEqual(self.sm("S-CHEM", sub), ("material_trigger", False))
            self.assertIn("431A.253(3)(b)(O)", self.note("S-CHEM", sub))
        self.assertEqual(self.reg["S-CHEM"]["subcat_counts"], {"applies": 0, "material_trigger": 12, "unverified": 1})

    def test_heavy_metals(self):  # 3：S-HM
        for sub in ("AP-03", "AP-04", "AP-05"):
            self.assertIn("70A.430.010(4)(a)(iv)", self.note("S-HM", sub))
            self.assertNotIn("仅明尼苏达", self.note("S-HM", sub))
        self.assertIn("25214.1(f)(1)(H)", self.note("S-HM", "AC-04"))
        for k in ("加州", "华盛顿", "25214.1(f)(1)(H)"):
            self.assertIn(k, self.note("S-HM", "AC-05"))
        self.assertEqual(self.sm("S-HM", "AC-02"), ("explicit", True))
        self.assertIn("15 岁以下", self.note("S-HM", "AC-02"))
        self.assertIn("仅明尼苏达", self.note("S-HM", "AC-03"))  # 成人包袋只有 MN

    def test_pfas(self):  # 4：S-PFAS
        for k in ("ME", "MN", "CT", "VT", "NH", "CA"):
            self.assertIn(k, self.note("S-PFAS", "AC-06"))
        self.assertEqual(self.sm("S-PFAS", "TY-06"), ("explicit", True))
        self.assertIn("仅角色服装", self.note("S-PFAS", "TY-06"))
        for k in ("(a)(17)", "I(h)", "25258(b)", "§2494a"):
            self.assertIn(k, self.note("S-PFAS", "AP-07"))
        for sub in ("HT-01", "HT-02", "HT-04", "HT-05", "HT-06", "HT-07", "HT-08", "HT-09"):
            self.assertIn("只读到修正案", self.note("S-PFAS", sub))
        self.assertIn("crib mattress", self.note("S-PFAS", "HT-08"))
        self.assertIn("27-3313(2)", self.note("S-PFAS", "HT-05"))

    def test_flame_retardants(self):  # 5 和 6 格：S-FR
        for sub in ("AP-01", "AP-02", "AP-06", "AP-07", "HT-07", "AC-01", "AC-03", "AC-04", "TY-05"):
            self.assertEqual(self.sm("S-FR", sub), ("material_trigger", True))
            self.assertIn("deca-BDE 以外的全部 PBDE", self.note("S-FR", sub))
            self.assertNotIn("penta/octa", self.note("S-FR", sub))
        self.assertEqual(self.sm("S-FR", "TY-06"), ("material_trigger", True))
        self.assertEqual(self.sm("S-FR", "HT-10"), ("explicit", True))
        for k in ("70A.405.010(6)", "§23-26-1(1)", "bedpad"):
            self.assertIn(k, self.note("S-FR", "HT-10"))
        self.assertEqual(self.sm("S-FR", "HT-01"), ("explicit", True))  # v14：材 → 明†，仅马萨诸塞
        self.assertIn("仅马萨诸塞", self.note("S-FR", "HT-01"))
        for sub in ("AP-03", "AP-04", "AP-05", "AC-02", "AC-05", "AC-06", "HT-08", "HT-09"):
            self.assertIn("马萨诸塞儿童产品", self.note("S-FR", sub))
        for sub in ("TY-01", "TY-02", "TY-03", "TY-04"):
            self.assertIn("不作依据", self.note("S-FR", sub))
        self.assertEqual(self.sm("S-FR", "HT-02"), ("explicit", False))
        for k in ("§23-26-3.1", "§23-26-1(1)", "c.21A §28", "310 CMR 78.02"):
            self.assertIn(k, self.note("S-FR", "HT-02"))
        self.assertEqual(self.sm("S-FR", "HT-05"), ("explicit", False))
        self.assertIn("310 CMR 78.02", self.note("S-FR", "HT-05"))
        self.assertIn("BPC 19101.5", self.reg["S-FR"]["state_members"])
        ca = {x["id"]: x for x in self.hb.california["laws"]}
        self.assertTrue(ca["CA-14"]["placement"].startswith("进群 S-FR"))
        self.assertTrue(ca["CA-30"]["verification"].startswith("已读原文"))

    def test_epr(self):  # 6 和 6 格：S-EPR
        for sub in ("HT-08", "HT-09", "TY-06"):
            self.assertEqual(self.sm("S-EPR", sub), ("explicit", True))
        self.assertIn("婴儿床床垫不是 textile article", self.note("S-EPR", "HT-08"))
        self.assertIn("costumes", self.note("S-EPR", "TY-06"))
        self.assertEqual(self.sm("S-EPR", "HT-10"), ("unverified", False))
        self.assertIn("42986(g)(3)(A)", self.note("S-EPR", "HT-10"))
        self.assertIn("(a)(2)(C)", self.note("S-EPR", "AP-07"))
        self.assertIn("(i)(2)(D)", self.note("S-EPR", "HT-06"))
        self.assertEqual(self.sm("S-EPR", "HT-05"), ("explicit", True))
        for k in ("42971(d)", "27-3301(2)", "area rug", "42968.1", "90 天"):
            self.assertIn(k, self.note("S-EPR", "HT-05"))
        self.assertIn("2025-12-31 前提交计划", self.reg["S-EPR"]["core_obligation"])

    def test_registry_pkg_wording(self):  # 7
        o = self.reg["S-PKG"]["core_obligation"]
        for k in ("WA、NY 只按有意引入", "CA 禁止有意引入", "偶然存在"):
            self.assertIn(k, o)

    def test_no_pending_original_left(self):  # 6 格补完：卡片不再写「本条依据待补原文」
        for rid in ("S-STUFF", "S-FR", "S-EPR"):
            for x in self.hb.cards[rid]["scope"]:
                self.assertNotIn("本条依据待补原文", x["text"], rid)

    def test_cards_follow_matrix(self):
        def scope_of(rid, sub):
            return [x for x in self.hb.cards[rid]["scope"] if sub in x["subcats"]]
        for rid, sub in (("S-CHEM", "AC-06"), ("S-PFAS", "TY-06"), ("S-FR", "HT-10"), ("S-FR", "AP-01"), ("S-FR", "TY-06"),
                         ("S-EPR", "HT-08"), ("S-EPR", "HT-09"), ("S-EPR", "TY-06"), ("S-EPR", "HT-05"),
                         ("S-STUFF", "AP-01"), ("S-FR", "HT-02"), ("S-FR", "HT-05")):
            got = scope_of(rid, sub)
            self.assertEqual(len(got), 1, (rid, sub))
            self.assertRegex(got[0]["text"], "冻结版 v1[34]", (rid, sub))
        self.assertIn("冻结版 v14", scope_of("S-FR", "HT-01")[0]["text"])
        self.assertIn("冻结版 v14", scope_of("S-STUFF", "AP-02")[0]["text"])

    def test_cell_totals(self):  # v13 + v14：明 166→176、材 516→522、— 1,156→1,139、待 6→7
        from collections import Counter
        self.assertEqual(len(self.hb.regs), 80)
        self.assertEqual(len(self.hb.matrix), 80 * 29)
        self.assertEqual(undo_batch7(Counter(c["strength"] for c in self.hb.matrix)),
                         Counter(explicit=176, presumed=331, catch_all=145, material_trigger=522,
                                 not_applicable=1139, unverified=7))
        self.assertEqual(sum(1 for c in self.hb.matrix if "boundary" in c["markers"]) - 2, 144)  # 数据小批 7 +2


class Keys(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(parse_monitor_keys("15 U.S.C. 1191；16 CFR 1602/1605"), [
            {"kind": "usc", "title": 15, "section": "1191"},
            {"kind": "cfr", "title": 16, "part": "1602"}, {"kind": "cfr", "title": 16, "part": "1605"}])
        self.assertEqual(parse_monitor_keys("16 CFR 1218；1221"),
                         [{"kind": "cfr", "title": 16, "part": "1218"}, {"kind": "cfr", "title": 16, "part": "1221"}])
        self.assertEqual(parse_monitor_keys("19 CFR 102（弱匹配）；19 CFR 141.89"), [
            {"kind": "cfr", "title": 19, "part": "102", "weak": True},
            {"kind": "cfr", "title": 19, "part": "141", "section": "141.89"}])
        self.assertEqual(parse_monitor_keys("16 CFR 1263；案卷 CPSC-2023-0004")[1], {"kind": "docket", "id": "CPSC-2023-0004"})
        self.assertEqual(parse_monitor_keys("FR：DHS UFLPA 实体清单通知（fr_lists: uflpa_entity_list）"),
                         [{"kind": "fr_list", "id": "uflpa_entity_list", "label": "FR：DHS UFLPA 实体清单通知"}])
        self.assertEqual(parse_monitor_keys("Pub. L. 116-260 §2101（规则见 C-1640）"),
                         [{"kind": "public_law", "id": "116-260", "section": "2101", "note": "规则见 C-1640"}])
        self.assertEqual(parse_monitor_keys("FR 2017-20733；州法规标识见成员表"),
                         [{"kind": "fr_doc", "id": "2017-20733"}, {"kind": "text", "text": "州法规标识见成员表"}])


class ImportTool(unittest.TestCase):
    SKELETON = """# 骨架
## 1. 品类树
### 1.1 四类目
- **服装（AP）**
  - AP-01 成人日常服装：12 岁以上
- **家纺（HT）**
  - HT-01 非填充床品：床单
- **配饰（AC）**
  - AC-01 成人首饰：时尚首饰
- **纺织玩具（TY）**
  - TY-01 毛绒玩具：3 岁及以上
### 1.2 材料
- M-01 羊毛或含羊毛
- M-14 野生动植物材料（可选）
## 7. 缺口表
| ID | 名称 | 监测编号 | 状态 | 扩监测需要什么 |
|---|---|---|---|---|
| L-A | 某法 | 15 U.S.C. 1 | ✗ | 新增法典来源 |
| C-B | 撤销的规则 | 16 CFR 1 | ✗ | 不需扩范围 |
## 8. 自检
"""

    def _src(self, tmp: Path, strength="明†"):
        (tmp / "skeleton.md").write_text(self.SKELETON, encoding="utf-8")
        reg = ("id,名称,引用,机构,层级,层,监测编号,监测状态,核心义务,官方链接,其他官方链接,证据,深度手册,州成员,"
               "明推兜子品类数,材子品类数,待核实子品类数,品类标签\n"
               "L-A,某法,15 U.S.C. 1,CPSC,法律,横切,15 U.S.C. 1,✗,一句话。,https://uscode.house.gov/x,"
               "https://uscode.house.gov/y https://uscode.house.gov/z,已读原文,,,1,1,1,服装/家纺/纺织玩具\n"
               "C-B,撤销的规则,16 CFR 1,CPSC,法规,专属,16 CFR 1,✗,已撤销。,https://www.ecfr.gov/x,,已读原文,,,0,0,0,无现行适用\n")
        (tmp / "registry.csv").write_text(reg, encoding="utf-8")
        rows = ["reg_id,subcat_id,strength,note", f"L-A,AP-01,{strength},依据", "L-A,HT-01,材,见 M-01",
                "L-A,AC-01,—,", "L-A,TY-01,待,缺原文"] + [f"C-B,{s},—,已撤销" for s in ("AP-01", "HT-01", "AC-01", "TY-01")]
        (tmp / "matrix.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")
        (tmp / "material-matrix.csv").write_text("material_id,reg_id,strength,note\nM-01,L-A,明,羊毛\n", encoding="utf-8")
        (tmp / "california-list.csv").write_text("id,名称,引用,涉及子品类（参考）,状态与关键日期,核实,在骨架中的位置\n"
                                                 "CA-01,某法,HSC 1,全部,现行,已读原文,进群 S-P65\n", encoding="utf-8")

    def run_tool(self, src: Path, out: Path):
        return subprocess.run([sys.executable, "-I", str(ROOT / "tools" / "import_handbook.py"), str(src), "--out", str(out)],
                              capture_output=True, text=True)

    def test_converts_and_is_repeatable(self):
        with tempfile.TemporaryDirectory() as t:
            src, out = Path(t) / "src", Path(t) / "out"
            src.mkdir()
            self._src(src)
            res = self.run_tool(src, out)
            self.assertEqual(res.returncode, 0, res.stderr)
            regs = json.loads((out / "registry.json").read_text(encoding="utf-8"))
            self.assertEqual(regs[0]["monitor_keys"], [{"kind": "usc", "title": 15, "section": "1"}])
            self.assertEqual(regs[0]["monitor_status"], "no_source")
            self.assertEqual(regs[0]["monitor_gap_need"], "新增法典来源")
            self.assertEqual(regs[0]["category_tags"], ["apparel", "home_textiles", "textile_toys"])
            self.assertEqual(regs[0]["other_official_urls"], ["https://uscode.house.gov/y", "https://uscode.house.gov/z"])
            self.assertEqual(regs[0]["subcat_counts"], {"applies": 1, "material_trigger": 1, "unverified": 1})
            self.assertEqual(regs[1]["category_tags"], [])
            with open(out / "matrix.csv", encoding="utf-8") as fh:
                cells = list(csv.DictReader(fh))
            self.assertEqual([(c["strength"], c["markers"]) for c in cells][:4],
                             [("explicit", "boundary"), ("material_trigger", ""), ("not_applicable", ""), ("unverified", "")])
            cal = json.loads((out / "california.json").read_text(encoding="utf-8"))
            self.assertEqual(cal["laws"][0]["placement"], "进群 S-P65")
            first = {p.name: p.read_bytes() for p in out.iterdir()}
            self.assertEqual(self.run_tool(src, out).returncode, 0)
            self.assertEqual(first, {p.name: p.read_bytes() for p in out.iterdir()})
            self.assertIn('optional = true', (out / "taxonomy.toml").read_text(encoding="utf-8"))

    def test_unknown_registry_column_stops(self):
        with tempfile.TemporaryDirectory() as t:
            src, out = Path(t) / "src", Path(t) / "out"
            src.mkdir()
            self._src(src)
            p = src / "registry.csv"
            p.write_text(p.read_text(encoding="utf-8").replace("品类标签\n", "品类标签,新列\n", 1), encoding="utf-8")
            res = self.run_tool(src, out)
            self.assertEqual(res.returncode, 1)
            self.assertIn("registry.csv 的列和预期不同", res.stderr)

    def test_boundary_after_composition_prefix(self):  # 数据小批 5：「看成分：…；†」也是边界格
        with tempfile.TemporaryDirectory() as t:
            src, out = Path(t) / "src", Path(t) / "out"
            src.mkdir()
            self._src(src, strength="材")
            p = src / "matrix.csv"
            p.write_text(p.read_text(encoding="utf-8").replace("L-A,AP-01,材,依据", "L-A,AP-01,材,看成分：含某材料时；†作某种定位时"),
                         encoding="utf-8")
            res = self.run_tool(src, out)
            self.assertEqual(res.returncode, 0, res.stderr)
            with open(out / "matrix.csv", encoding="utf-8") as fh:
                first = next(csv.DictReader(fh))
            self.assertEqual((first["strength"], first["markers"]), ("material_trigger", "boundary"))
            self.assertEqual(first["note"], "看成分：含某材料时；†作某种定位时")  # 依据原样保留

    def test_misplaced_dagger_stops(self):  # † 在别处：导入工具认不出，停下报告，不猜
        with tempfile.TemporaryDirectory() as t:
            src, out = Path(t) / "src", Path(t) / "out"
            src.mkdir()
            self._src(src, strength="明")
            p = src / "matrix.csv"
            p.write_text(p.read_text(encoding="utf-8").replace("L-A,AP-01,明,依据", "L-A,AP-01,明,某依据；†某条件"),
                         encoding="utf-8")
            res = self.run_tool(src, out)
            self.assertEqual(res.returncode, 1)
            self.assertIn("依据里的 † 不在开头", res.stderr)
            self.assertIn("若是正文提到 † 记号，请改写措辞", res.stderr)
            self.assertFalse((out / "registry.json").exists())

    def test_unknown_marker_stops(self):
        with tempfile.TemporaryDirectory() as t:
            src, out = Path(t) / "src", Path(t) / "out"
            src.mkdir()
            self._src(src, strength="明※")
            res = self.run_tool(src, out)
            self.assertEqual(res.returncode, 1)
            self.assertIn("记号「※」不认识", res.stderr)
            self.assertFalse((out / "registry.json").exists())


if __name__ == "__main__":
    unittest.main()

class MatrixDataBatch7(unittest.TestCase):
    """101 数据小批 7（handbook-101-v15，JAX 2026-12-30 09:09Z 定案）：材料层批写作方矩阵疑问 2–6 只补依据、强度不变；
    疑问 7 材料轴加「添加型阻燃剂」（M-16）；疑问 1（阻燃剂指南的儿童配饰等格）只报意见，数据不改。"""

    @classmethod
    def setUpClass(cls):
        cls.hb = load_handbook()
        cls.cell = {(c["reg_id"], c["subcat_id"]): c for c in cls.hb.matrix}
        cls.links = {(m["material_id"], m["reg_id"]): m for m in cls.hb.material_links}

    def test_cell_totals(self):  # 材 522→526、— 1,139→1,137、待 7→5，边界格 144→146
        from collections import Counter
        got = undo_batch8(Counter(c["strength"] for c in self.hb.matrix))  # 数据小批 8（v16）
        self.assertEqual(dict(got), {"explicit": 176, "presumed": 331, "material_trigger": 526, "not_applicable": 1137,
                                     "unverified": 5, "catch_all": 145})
        self.assertEqual(sum("boundary" in c["markers"] for c in self.hb.matrix), 146)

    def test_flame_retardant_axis(self):  # 7
        mats = {m["id"]: m["name"] for m in self.hb.materials}
        self.assertEqual(len(mats), 16)
        self.assertEqual(mats["M-16"], "添加型阻燃剂")
        self.assertEqual({r for (m, r) in self.links if m == "M-16"}, {"E-751", "G-CPSC-OFR", "S-FR"})
        self.assertEqual(self.links[("M-16", "E-751")]["strength"], "explicit")
        self.assertIn("751.405(a)(1)(i)", self.links[("M-16", "E-751")]["note"])
        self.assertIn("非强制", self.links[("M-16", "G-CPSC-OFR")]["note"])
        self.assertIn("PIP (3:1)", self.links[("M-09", "E-751")]["note"])  # PIP (3:1) 也作增塑剂，留在 M-09
        for sub in ("AP-01", "HT-04", "TY-01"):
            self.assertIn("M-09、M-16", self.cell[("E-751", sub)]["note"])

    def test_basis_fixes(self):  # 2–6
        self.assertIn("1303.2(b)(1)", self.links[("M-08", "C-1303")]["note"])
        self.assertIn("C-1500", self.links[("M-08", "C-1303")]["note"])
        self.assertIn("721.9582(a)(2)(v)", self.cell[("E-721", "HT-05")]["note"])
        self.assertEqual(self.cell[("E-721", "HT-05")]["strength"], "explicit")
        note = self.links[("M-15", "X-FCC15")]["note"]
        for k in ("15.101", "15.201", "15.103(h)"):
            self.assertIn(k, note)
        self.assertNotIn("待核实", note)
        self.assertEqual(self.links[("M-15", "X-FCC15")]["strength"], "presumed")
        for sub in ("HT-03", "HT-10"):
            self.assertEqual(self.cell[("C-1303", sub)]["strength"], "not_applicable")
            self.assertIn("1303.2(b)(4)", self.cell[("C-1303", sub)]["note"])
        for reg in ("C-1263", "L-REESE"):
            for sub in ("TY-01", "TY-02", "TY-03", "TY-04"):
                self.assertEqual(self.cell[(reg, sub)]["strength"], "not_applicable")
                self.assertIn("16 CFR 1250 电池可触及性和标签要求", self.cell[(reg, sub)]["note"])

    def test_doubt_1_applied(self):  # 1：JAX 09:45Z 定案，按 FR 2017-20733 正文改 5 格
        def sm(reg, sub):
            c = self.cell[(reg, sub)]
            return c["strength"], "boundary" in c["markers"]
        for sub in ("AC-02", "AC-05", "AC-06"):
            self.assertEqual(sm("G-CPSC-OFR", sub), ("material_trigger", False))
            self.assertIn("82 FR 45268", self.cell[("G-CPSC-OFR", sub)]["note"])
        self.assertIn("2056a(f)(2)(H)", self.cell[("G-CPSC-OFR", "AC-06")]["note"])
        self.assertEqual(sm("G-CPSC-OFR", "TY-06"), ("material_trigger", True))
        self.assertIn("仅作儿童产品销售时", self.cell[("G-CPSC-OFR", "TY-06")]["note"])
        self.assertEqual(sm("G-CPSC-OFR", "HT-04"), ("material_trigger", True))
        self.assertIn("仅住宅用", self.cell[("G-CPSC-OFR", "HT-04")]["note"])
        self.assertEqual(sm("G-CPSC-OFR", "TY-05"), ("not_applicable", False))

    def test_carrier_fiber_labels(self):  # 背带新疑问：JAX 09:45Z 定案 待→—
        for reg in ("T-303", "L-TFPIA"):
            c = self.cell[(reg, "AC-06")]
            self.assertEqual(c["strength"], "not_applicable", reg)
            for k in ("指南意见，非条文", "303.1(j)", "条文未定"):
                self.assertIn(k, c["note"], reg)
        self.assertIn("EPA PBT 说明页", self.links[("M-16", "E-751")]["note"])


class MatrixDataBatch8(unittest.TestCase):
    """101 数据小批 8（handbook-101-v16，JAX 2026-12-31 02:37Z、02:48Z 定案，02:59Z 定案复核建议）：C-1110 × HT-04 推→材，依据 16 CFR 1640.4(a)
    和 CPSC eFiling 实施指南 CATAIR V2.5（只受 1640 约束的软垫家具不需要 GCC）；只改这一格。"""

    @classmethod
    def setUpClass(cls):
        cls.hb = load_handbook()
        cls.cell = {(c["reg_id"], c["subcat_id"]): c for c in cls.hb.matrix}
        cls.reg = {r["id"]: r for r in cls.hb.regs}

    def test_cell_totals(self):  # 推 331→330、材 526→527，其余和边界格 146 不变
        from collections import Counter
        got = Counter(c["strength"] for c in self.hb.matrix)
        self.assertEqual(dict(got), {"explicit": 176, "presumed": 330, "material_trigger": 527, "not_applicable": 1137,
                                     "unverified": 5, "catch_all": 145})
        self.assertEqual(sum("boundary" in c["markers"] for c in self.hb.matrix), 146)

    def test_upholstered_furniture_cell(self):
        c = self.cell[("C-1110", "HT-04")]
        self.assertEqual((c["strength"], c["markers"]), ("material_trigger", []))
        for k in ("看成分", "1640.4(a)", "第 14(a) 条", "CATAIR V2.5", "Disclaim A", "C-1303", "电子申报证书数据",
                  "个别款式按 16 CFR 1200 判为儿童产品的，另按 C-1200 处理"):
            self.assertIn(k, c["note"])
        self.assertNotIn("受成人强制规则约束的出 GCC", c["note"])
        self.assertNotIn("出 CPC", c["note"])  # JAX 02:59Z 定案：儿童产品句改写，不带 †
        self.assertEqual(self.reg["C-1110"]["subcat_counts"], {"applies": 22, "material_trigger": 1, "unverified": 0})

    def test_only_this_cell(self):  # 其余 C-1110 格的依据和强度不动
        for sub in ("HT-03", "HT-05", "AP-01"):
            self.assertEqual(self.cell[("C-1110", sub)]["strength"], "presumed")
            self.assertIn("受成人强制规则约束的出 GCC", self.cell[("C-1110", sub)]["note"])
        scope = [sc for sc in self.hb.cards["C-1110"]["scope"] if sc["subcats"] == ["HT-04"]]
        self.assertEqual([sc["strength"] for sc in scope], ["material_trigger"])
