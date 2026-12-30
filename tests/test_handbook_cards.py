"""101 handbook step 2: card bodies (handbook/cards/<REG>.toml) — validator rules and how a card body is shown."""
from __future__ import annotations

import copy
import unittest

from monitor.config import load_scope
from monitor.handbook.data import load_handbook
from monitor.handbook.validate import validate

SCOPE = load_scope()
BATCH_B = {"C-1610", "C-1611", "C-SLEEP", "C-1120"}
BATCH_C = {"C-1632", "C-1633", "C-1640", "L-UPH", "C-RUG", "C-1241", "C-1236", "C-1242", "C-1243", "C-1309", "C-1310",
           "L-SSBA", "C-1130", "C-INF", "C-1501"}
BATCH_D = {"C-1226", "C-1228", "T-23"}
BATCH_ACC = {"C-1262", "T-24", "L-NGSSA"}  # 配饰补批（JAX 2026-12-26）
BATCH_E = {"C-1250", "C-PHTH", "L-1278", "C-1117", "C-1505", "C-1510", "C-1199", "C-DET"}  # 纺织玩具（JAX 2026-12-27）
BATCH_F = {"S-P65", "S-PFAS", "S-CHEM", "S-PKG", "S-HM", "S-STUFF", "S-FR", "S-EPR"}  # 州层 8 群（JAX 2026-12-30）
BATCH_MAT_EXTRA = {"C-1303", "G-CPSC-OFR"}  # 材料层批另加的两部 specific 层法规（JAX 2026-12-25 定案并入）


def with_card(mutate, reg_id="C-1107"):
    """Problems after mutating a copy of one filled card (the repo data itself validates clean)."""
    hb = copy.deepcopy(load_handbook())
    card = hb.cards[reg_id]
    mutate(hb, card)
    hb.__post_init__()
    return validate(hb, SCOPE)


class RepoCards(unittest.TestCase):
    def test_repo_cards_validate(self):
        self.assertEqual(validate(load_handbook(), SCOPE), [])

    def test_batch_a_cards_filled(self):
        hb = load_handbook()
        crosscut = {r["id"] for r in hb.regs if r["layer"] == "crosscut"}
        state = {r for r in crosscut if r.startswith("S-")}
        material = {r["id"] for r in hb.regs if r["layer"] == "material"}  # C-1611 在 BATCH_B 里，这里重复无妨
        self.assertEqual(set(hb.cards), (crosscut - state) | {"L-FFA", "C-1500"} | BATCH_B | BATCH_C | BATCH_D | BATCH_ACC | BATCH_E
                         | BATCH_F | material | BATCH_MAT_EXTRA | {"C-1260"})
        # C-1260 短卡批 (JAX 2026-12-30 11:00Z): the court-vacated window-covering rule got a short card; every regulation has one
        self.assertEqual({r["id"] for r in hb.regs} - set(hb.cards), set())

    def test_material_batch_cards(self):
        """Material-layer batch (JAX 2026-12-30 08:31Z) = every material-layer regulation in the registry (12, fur law and
        rule included) plus C-1303 and G-CPSC-OFR. Sources are official originals read online (eCFR, U.S. Code, FR API,
        cpsc.gov) or the owner's download; what could not be read is listed as not found; a guidance card says it is not
        binding."""
        hb = load_handbook()
        material = {r["id"] for r in hb.regs if r["layer"] == "material"} - {"C-1611"}  # C-1611 乙烯薄膜 B 批已填
        self.assertEqual(len(material), 12)
        self.assertTrue({"L-FPLA", "T-301", "E-721", "E-751"} <= material)
        for rid in material | BATCH_MAT_EXTRA:
            card = hb.cards[rid]
            self.assertEqual(card["batch"], "101 第二步材料层批", rid)
            for s in card["sources"]:
                self.assertIn(s["channel"], ("在线读取", "仓库主人下载件"), (rid, s["id"]))
        self.assertIn("非强制", hb.cards["G-CPSC-OFR"]["status"]["text"])
        # explicit cells the batch was asked about: carpets (E-721) and hospitality curtains (E-751)
        e721 = next(it for it in hb.cards["E-721"]["scope"] if it["strength"] == "explicit")
        self.assertEqual(e721["subcats"], ["HT-05"])
        e751 = next(it for it in hb.cards["E-751"]["scope"] if it["strength"] == "explicit")
        self.assertEqual(e751["subcats"], ["HT-06"])
        self.assertIn("酒店业", e751["text"])
        # the button-cell direct final rule is a pending change, never the current requirement
        pend = [p for p in hb.cards["C-1263"]["pending"] if p["stage"] == "published"]
        self.assertTrue(pend and "2027-02-13" in pend[0]["text"] and "4200A-2026" in pend[0]["text"])
        self.assertNotIn("4200A-2026", " ".join(o["text"] for o in hb.cards["C-1263"]["obligations"]))

    def test_batch7_downloads_fill_not_found(self):
        """Data batch 7 (JAX 2026-12-30 09:09Z): the owner's downloads and epa.gov fill the material cards' not-found
        items. Downloaded documents are cited by their official URL with channel 仓库主人下载件 and never stored; what is
        still missing (fur review status, FCC KDB, dog and cat fur lab rules, upholstery definition) stays listed."""
        hb = load_handbook()
        material = {r["id"] for r in hb.regs if r["layer"] == "material"} - {"C-1611"}
        left = {rid: len(hb.cards[rid].get("not_found", [])) for rid in material | BATCH_MAT_EXTRA}
        self.assertEqual({k for k, v in left.items() if v}, {"L-1308", "L-WPLA", "T-300", "T-301", "X-FCC15"})
        self.assertEqual(sum(left.values()), 5)
        g = hb.cards["G-CPSC-OFR"]
        self.assertEqual(next(s for s in g["sources"] if s["id"] == "S1")["channel"], "仓库主人下载件")
        self.assertIn("儿童汽车座椅除外", " ".join(it["text"] for it in g["scope"]))
        for rid, url in (("E-152", "https://www.epa.gov/"), ("E-721", "https://www.epa.gov/"), ("E-751", "https://www.epa.gov/"),
                         ("L-REESE", "https://www.cpsc.gov/"), ("L-FPLA", "https://www.ftc.gov/"), ("T-312", "https://www.ftc.gov/")):
            self.assertTrue(any(s["url"].startswith(url) for s in hb.cards[rid]["sources"]), rid)
        for rid in ("T-301", "L-1308"):  # 毛皮类：仓库主人 2026-12-30 定先不追查，如实记缺口
            self.assertIn("先不追查", hb.cards[rid]["not_found"][0]["need"], rid)
        # FTC's textile guide lists baby carriers as not needing labels; JAX 09:45Z: AC-06 待→— on both cards
        self.assertEqual(hb.cell("T-303", "AC-06")["strength"], "not_applicable")
        self.assertFalse(hb.cards["L-TFPIA"].get("not_found"))
        self.assertEqual(len(hb.cards["T-303"]["not_found"]), 1)
        self.assertIn("16 CFR 301.20(c)", " ".join(p["text"] for p in hb.cards["L-FPLA"]["points"]))
        for rid, sid in (("L-WPLA", "S10"), ("T-300", "S7"), ("L-TFPIA", "S11"), ("T-303", "S5"), ("L-FPLA", "S8"),
                         ("T-312", "S5"), ("L-1308", "S4")):
            note = next(s["note"] for s in hb.cards[rid]["sources"] if s["id"] == sid)
            self.assertIn("网址未在本环境打开核对", note, rid)

    def test_batch_f_state_cards(self):
        """Batch F (JAX 2026-12-30) = every state group in the registry, 8 of them (S-FR is the eighth). State sites are
        blocked here, so every state source is the owner's download (eCFR excepted); the state layer is incomplete, so
        every card lists what was not read; guidance pages are agency pages, never statute text."""
        hb = load_handbook()
        self.assertEqual({r["id"] for r in hb.regs if r["id"].startswith("S-")}, BATCH_F)
        for rid in BATCH_F:
            card = hb.cards[rid]
            self.assertEqual(card["batch"], "101 第二步 F 批（州层）", rid)
            self.assertTrue(card.get("not_found"), rid)
            for s in card["sources"]:
                if "ecfr.gov" in s["url"]:
                    continue
                self.assertEqual(s["channel"], "仓库主人下载件", (rid, s["id"]))
                if any(k in s["title"] for k in ("FAQ", "指南", "说明页")):
                    self.assertEqual(s["kind"], "机构官网", (rid, s["id"]))

    def test_batch_b_apparel_cards(self):
        """Batch B = the federal regulations specific to apparel: some 明/推/兜 cell in AP, outside the crosscut layer,
        not shared by all four categories (L-FFA, C-1500 were batch A) and not a state group (state batch)."""
        hb = load_handbook()
        cells = {(c["reg_id"], c["subcat_id"]): c["strength"] for c in hb.matrix}
        applying = {r["id"] for r in hb.regs if r["layer"] != "crosscut" and not r["id"].startswith("S-")
                    and any(cells[(r["id"], s["id"])] in ("explicit", "presumed", "catch_all")
                            for s in hb.subcategories if s["category"] == "AP")}
        # C-1611 was filled in batch B; since handbook-101-v5 (JAX 2026-12-25) all its 10 cells are 材† (it applies only
        # when vinyl film is used), so it no longer counts as 明/推/兜 but keeps its batch-B card.
        self.assertEqual(applying - {"L-FFA", "C-1500"}, BATCH_B - {"C-1611"})
        self.assertEqual({cells[("C-1611", s["id"])] for s in hb.subcategories if s["category"] == "AP"},
                         {"material_trigger"})
        for rid in BATCH_B:
            self.assertEqual(hb.cards[rid]["batch"], "101 第二步 B 批")

    def test_batch_c_home_textile_cards(self):
        """Batch C = the federal regulations specific to home textiles: some 明/推/兜 cell in HT, outside the crosscut
        and material layers (E-721 HT-05 and E-751 HT-06 stay with the material batch), not a state group, not already
        filled (L-FFA, C-1500 batch A; C-1120 batch B), and not C-1303, which JAX 2026-12-25 put in the material batch
        with fur and G-CPSC-OFR."""
        hb = load_handbook()
        cells = {(c["reg_id"], c["subcat_id"]): c["strength"] for c in hb.matrix}
        applying = {r["id"] for r in hb.regs if r["layer"] == "specific" and not r["id"].startswith("S-")
                    and any(cells[(r["id"], s["id"])] in ("explicit", "presumed", "catch_all")
                            for s in hb.subcategories if s["category"] == "HT")}
        self.assertEqual(applying - {"L-FFA", "C-1500", "C-1120", "C-1303"}, BATCH_C)
        self.assertEqual(hb.cards["C-1303"]["batch"], "101 第二步材料层批")
        for rid in BATCH_C:
            self.assertEqual(hb.cards[rid]["batch"], "101 第二步 C 批")

    def test_batch_d_accessory_cards(self):
        """Batch D = the federal regulations specific to accessories, by the batch-C rule: specific layer, some 明/推/兜
        cell in AC, not a state group, not already filled (L-FFA, C-1500 batch A; C-1610 batch B; C-1130, C-INF, C-1501
        batch C). C-1262 (magnets) and T-24 (leather guides) are 明† in AC; in batch D they sat in the material layer and
        were listed as a question. Data batch 4 (v8) moved both to the specific layer and added the National Gold and
        Silver Stamping Act (L-NGSSA); the three cards come in the accessory follow-up batch."""
        hb = load_handbook()
        cells = {(c["reg_id"], c["subcat_id"]): c["strength"] for c in hb.matrix}
        ac = [s["id"] for s in hb.subcategories if s["category"] == "AC"]

        def applying(layer):
            return {r["id"] for r in hb.regs if r["layer"] == layer and not r["id"].startswith("S-")
                    and any(cells[(r["id"], s)] in ("explicit", "presumed", "catch_all") for s in ac)}

        # 数据小批 4（v8，JAX 2026-12-25 14:42Z）：C-1262、T-24 改记专属层，登记表加国家金银印记法（L-NGSSA）；
        # 三部的卡在配饰补批（JAX 2026-12-26）填
        followup = BATCH_ACC
        self.assertEqual(applying("specific") - {"L-FFA", "C-1500", "C-1610", "C-1130", "C-INF", "C-1501"} - followup,
                         BATCH_D)
        self.assertEqual(applying("material") - {"C-1611"}, set())
        self.assertLessEqual(followup, applying("specific"))
        for rid in followup:
            self.assertEqual(hb.cards[rid]["batch"], "101 配饰补批")
        for rid in BATCH_D:
            self.assertEqual(hb.cards[rid]["batch"], "101 第二步 D 批")

    def test_batch_e_textile_toy_cards(self):
        """Batch E = the federal regulations specific to textile toys, by the batch-C rule: specific layer, some 明/推/兜
        cell in TY, not a state group, not already filled (L-FFA, C-1500 batch A; C-1610 batch B; C-1501 batch C;
        C-1262 accessory follow-up) and not C-1303 (material batch, JAX 2026-12-25). That gives six; C-1199 (phthalate
        inaccessibility guidance) and C-DET (testing determinations) are specific-layer too but have only 材 cells (TY,
        HT-08), so no other batch would pick them up; they go with the phthalate card in this batch."""
        hb = load_handbook()
        cells = {(c["reg_id"], c["subcat_id"]): c["strength"] for c in hb.matrix}
        ty = [s["id"] for s in hb.subcategories if s["category"] == "TY"]
        applying = {r["id"] for r in hb.regs if r["layer"] == "specific" and not r["id"].startswith("S-")
                    and any(cells[(r["id"], s)] in ("explicit", "presumed", "catch_all") for s in ty)}
        filled_before = {"L-FFA", "C-1500", "C-1610", "C-1501", "C-1262"}
        self.assertEqual(applying - filled_before - {"C-1303"}, BATCH_E - {"C-1199", "C-DET"})
        material_only = {r["id"] for r in hb.regs if r["layer"] == "specific" and not r["id"].startswith("S-")
                         and r["id"] not in applying | filled_before and r["id"] != "G-CPSC-OFR"
                         and any(cells[(r["id"], s)] == "material_trigger" for s in ty)}
        self.assertEqual(material_only, {"C-1199", "C-DET"})
        self.assertEqual(hb.cards["C-1303"]["batch"], "101 第二步材料层批")
        for rid in BATCH_E:
            self.assertEqual(hb.cards[rid]["batch"], "101 第二步 E 批")
        # E 批之后剩下的是州层群（F 批）和材料层批次（材料层 12 部 + C-1303 + G-CPSC-OFR），材料层批之后只剩被法院撤销的 C-1260，C-1260 短卡批补上后没有剩下的
        left = {r["id"] for r in hb.regs} - set(hb.cards)
        self.assertEqual(left, set())

    def test_batch_e_facts_from_official_text(self):
        hb = load_handbook()
        txt = lambda rid: " ".join([hb.cards[rid]["status"]["text"]] + [x["text"] for sec in ("scope", "obligations", "points",
                                    "pending") for x in hb.cards[rid].get(sec, [])])
        # 邻苯：8 种、0.1%、部件、儿童睡衣在 CPSC FAQ 举例（待核实格写明 FAQ 不是规则）、配饰按 v10
        ph = txt("C-PHTH")
        for k in ("DEHP", "DCHP", "0.1%", "1307.3(c)", "2057c(d)", "1308.2", "儿童睡衣", "不是委员会规则", "2022-25811"):
            self.assertIn(k, ph)
        scope = {s: x["strength"] for x in hb.cards["C-PHTH"]["scope"] for s in x["subcats"]}
        self.assertEqual(scope["AC-02"], "material_trigger")
        self.assertEqual({scope[s] for s in ("AC-01", "AC-03", "AC-04", "AC-05", "AC-06")}, {"not_applicable"})
        # 不可接触：织物包覆、5 厘米例外，涂层不算阻隔
        self.assertIn("5 厘米", txt("C-1199"))
        self.assertIn("1199.1(i)", txt("C-1199"))
        # 认定：染色或阻燃纤维不算未处理；聚酯只在邻苯一项
        det = txt("C-DET")
        for k in ("1253.2(a)", "聚酯", "染色"):
            self.assertIn(k, det)
        # 玩具标准：F963-23、2024-04-20、水珠 2026-03-12、颈圈浮具 2026-06-15；电池玩具只在拟议阶段
        toy = txt("C-1250")
        for k in ("F963-23", "2024-04-20", "2026-03-12", "2026-06-15", "1112.15(b)(32)", "4.27"):
            self.assertIn(k, toy)
        self.assertEqual([(p["stage"], p["sources"]) for p in hb.cards["C-1250"]["pending"]], [("proposed", ["S7", "S8", "S9"])])
        # 摇铃定义排除毛绒动物；电动玩具只管 120 伏市电；窒息报告 24 小时
        self.assertIn("毛绒动物", txt("C-1510"))
        self.assertIn("120 伏", txt("C-1505"))
        self.assertIn("24 小时", txt("C-1117"))
        self.assertIn("1500.20", txt("L-1278"))
        # 年龄判定指南（2020 年 1 月，工作人员指引）按复核方给的 cpsc.gov PDF 读入补上，查不到项清零（JAX 2026-12-30）
        for rid in BATCH_E:
            self.assertEqual(hb.cards[rid].get("not_found", []), [], rid)
        age = "https://www.cpsc.gov/s3fs-public/2020%20Age%20Determination%20Guidelines.pdf"
        for rid in ("C-1250", "C-PHTH"):
            s = next(x for x in hb.cards[rid]["sources"] if x["url"] == age)
            self.assertEqual(s["kind"], "机构官网")
            self.assertIn("不是委员会规则", s["note"])
        self.assertIn("第 83、90 页", txt("C-1250"))
        # 复核 4 条建议改（JAX 2026-12-30）
        self.assertIn("FR 2024-00741", hb.cards["C-1250"]["status"]["text"])
        self.assertIn("只管可以放进儿童口中的儿童玩具和儿童护理用品", ph)
        self.assertIn("床垫和睡眠表面算可接触", hb.cards["C-1199"]["obligations"][0]["text"])
        ac05 = next(x for x in hb.cards["C-PHTH"]["scope"] if x["subcats"] == ["AC-05"])
        self.assertIn("一般不是", ac05["text"])

    def test_batch_d_carrier_versions_from_official_text(self):
        """The carrier cards follow eCFR (F2236-24, F2907-22) and FR effective dates; where the CPSC guidance page gives
        a different start date for the oldest sling version (2018-01-20), the card says FR wins (2018-01-30)."""
        hb = load_handbook()
        soft = " ".join(o["text"] for o in hb.cards["C-1226"]["obligations"])
        self.assertIn("F2236-24", soft)
        self.assertIn("2025-02-22", soft)
        sling = " ".join(o["text"] for o in hb.cards["C-1228"]["obligations"])
        self.assertIn("F2907-22", sling)
        self.assertIn("1228.2(b)(1)(ii)", sling)
        self.assertIn("以 FR 为准", sling)
        # 配饰补批用仓库主人交来的 FR 2023-26064 全文补了审查年份，查不到项清零
        self.assertEqual(hb.cards["T-23"].get("not_found", []), [])

    def test_accessory_followup_cards(self):
        """Accessory follow-up batch (JAX 2026-12-26): C-1262, T-24 and L-NGSSA cards from eCFR, the FR API and
        uscode.house.gov; T-23 gets the review year from the FR 2023-26064 full text JAX supplied ("计划 2028 年启动审查")
        and its AC-03..AC-05 cells line up with L-NGSSA (材†, handbook-101-v9)."""
        hb = load_handbook()
        t23 = hb.cards["T-23"]
        self.assertIn("计划 2028 年启动审查", t23["status"]["text"])
        s9 = next(s for s in t23["sources"] if s["id"] == "S9")
        self.assertEqual((s9["url"], s9["channel"]), ("https://www.federalregister.gov/d/2023-26064", "仓库主人下载件"))
        self.assertEqual([(x["strength"], x["subcats"]) for x in t23["scope"]],
                         [("explicit", ["AC-01", "AC-02"]), ("material_trigger", ["AC-03", "AC-04", "AC-05"]),
                          ("not_applicable", ["AC-06"])])
        # 磁铁：50 kG²mm²、2022-10-21、儿童首饰第三方检测范围 1112.15(b)(52)；诉讼结论按仓库主人交来的判决全文写
        # （JAX 2026-12-26），查不到项删除
        mag = hb.cards["C-1262"]
        text = " ".join(x["text"] for x in mag["obligations"] + mag["points"]) + mag["status"]["text"]
        for k in ("50 kG²mm²", "2022-10-21", "1112.15(b)(52)", "2063(a)(2)", "22-9578", "2025-03-03", "驳回",
                  "129 F.4th 1253", "维持有效"):
            self.assertIn(k, text)
        self.assertEqual(mag.get("not_found", []), [])
        s7 = next(s for s in mag["sources"] if s["id"] == "S7")
        self.assertEqual((s7["kind"], s7["channel"]), ("法院判决", "仓库主人下载件"))
        self.assertIn("CCH", s7["note"])
        # 皮革：再生皮写明「看起来像皮革时」二选一的前提（复核建议 1）；产品列举加「等」（建议 2）
        f = next(o["text"] for o in hb.cards["T-24"]["obligations"] if "24.2(f)" in o["text"])
        self.assertIn("看起来像皮革时", f)
        self.assertIn("按 (a) 标明不是皮革", f)
        self.assertIn("手包等", hb.cards["T-24"]["scope"][0]["text"])
        g = next(o["text"] for o in hb.cards["T-24"]["obligations"] if "24.3" in o["text"])
        for k in ("Dustproof」须构造上关上后灰尘进不去", "Warpproof」须不会翘曲", "(d)"):
            self.assertIn(k, g)
        # 皮革：审查中（2019 征求意见，2023 审查表 Currently Under Review），bonded leather 百分比
        lea = hb.cards["T-24"]
        self.assertIn("2019-03970", lea["status"]["text"])
        self.assertTrue(any("24.2(f)" in o["text"] for o in lea["obligations"]))
        # 金银印记法：公差按法典原文
        ng = " ".join(o["text"] for o in hb.cards["L-NGSSA"]["obligations"])
        for k in ("千分之三", "千分之七", "925/1000", "900/1000", "千分之十", "297(a)"):
            self.assertIn(k, ng)
        self.assertEqual({len(hb.cards[r]["sources"]) for r in ("C-1262", "T-24", "L-NGSSA")}, {6, 7})

    def test_batch_c_faq_printouts(self):
        """JAX's expanded-FAQ printouts (2026-12-25): the drawstring answers used by C-1120 (upper outerwear; belts, data
        batch 3) are printed, so its source is the owner's download; data batch 3 added the printed exempt-fabric answer,
        so C-1610's Clothing FAQ source is the owner's download too."""
        hb = load_handbook()
        s7 = next(s for s in hb.cards["C-1120"]["sources"] if s["id"] == "S7")
        self.assertEqual(s7["channel"], "仓库主人下载件")
        self.assertIn("Are belts considered drawstrings?", s7["note"])
        s14 = next(s for s in hb.cards["C-1610"]["sources"] if s["id"] == "S14")
        self.assertEqual(s14["channel"], "仓库主人下载件")
        self.assertNotIn("仍以复核方在线读取为据", s14["note"])

    def test_batch_c_upholstery_law_located(self):
        """The card and (since data batch 3, handbook-101-v7) the registry cite the statutory note under 15 U.S.C. 1191
        where the law's full text is printed."""
        hb = load_handbook()
        reg = next(r for r in hb.regs if r["id"] == "L-UPH")
        self.assertIn("15 U.S.C. 1191 note", reg["citation"])
        self.assertNotIn("待核实", reg["citation"])
        urls = [s["url"] for s in hb.cards["L-UPH"]["sources"]]
        self.assertIn("https://uscode.house.gov/us/usc/t15/s1191/", urls)

    def test_every_line_cites_a_registered_source(self):
        for rid, card in load_handbook().cards.items():
            ids = {s["id"] for s in card["sources"]}
            for sec in ("scope", "obligations", "points", "pending"):
                for it in card.get(sec, []):
                    self.assertTrue(it["sources"] and set(it["sources"]) <= ids, (rid, sec, it["text"][:30]))


    def test_c1260_short_card(self):
        """C-1260 短卡批 (JAX 2026-12-30 11:00Z / 11:10Z): the court-vacated custom window-covering cord rule gets a short card:
        vacated by the D.C. Circuit in 2023, eCFR still carries the text, not a current obligation, whether CPSC re-ran the
        rulemaking (FR) and where FR 2026-19579 stands; matrix untouched (every cell 「—」)."""
        hb = load_handbook()
        c = hb.cards["C-1260"]
        self.assertEqual(c["batch"], "101 C-1260 短卡批")
        st = c["status"]["text"]
        for s in ("已被法院撤销，不是现行义务", "2023-09-12", "No. 22-1300", "eCFR 截至 2026-12-28 仍收录", "没有就 part 1260 删除条文或重新立规"):
            self.assertIn(s, st)
        self.assertEqual({(it["strength"], tuple(it["subcats"])) for it in c["scope"]}, {("not_applicable", ("HT-06",))})
        self.assertEqual({x["strength"] for x in hb.matrix if x["reg_id"] == "C-1260"}, {"not_applicable"})
        ob = " ".join(x["text"] for x in c["obligations"])
        for s in ("不是现行义务", "1112.15(b)(53)", "C-1120", "1120.3(f)", "第 31 页"):
            self.assertIn(s, ob)
        self.assertEqual([p["stage"] for p in c["pending"]], ["proposed"])
        self.assertIn("FR 2026-19579", c["pending"][0]["text"])
        self.assertIn("未见终版", c["pending"][0]["text"])
        self.assertEqual([n["why"] for n in c["not_found"]], ["agency_status"])
        # JAX 2026-12-30 12:21Z read the FR 2026-19579 download: no mention of 1260 or the vacatur
        self.assertIn("没有提到 part 1260", c["pending"][0]["text"])
        src = {x["id"]: x for x in c["sources"]}
        self.assertEqual((src["S5"]["kind"], src["S5"]["channel"]), ("法院判决", "仓库主人下载件"))
        self.assertTrue(src["S5"]["url"].startswith("https://www.cadc.uscourts.gov/"))
        self.assertEqual((src["S10"]["channel"], src["S10"]["kind"]), ("仓库主人下载件", "FR 原文"))
        self.assertTrue(c["points_none"])


class CardValidator(unittest.TestCase):
    def assertProblem(self, mutate, fragment, reg_id="C-1107"):
        probs = with_card(mutate, reg_id)
        self.assertTrue(any(fragment in p for p in probs), probs)

    def test_strength_must_match_matrix(self):
        def m(hb, c):
            c["scope"][0]["strength"] = "explicit"
        self.assertProblem(m, "卡片不改矩阵强度")

    def test_every_applying_cell_covered(self):
        def m(hb, c):
            c["scope"][0]["subcats"].remove("AP-03")
        self.assertProblem(m, "AP-03 在矩阵里是 presumed，卡片的适用范围没有写到")

    def test_subcategory_only_once(self):
        def m(hb, c):
            c["scope"][1]["subcats"].append("AP-03")
        self.assertProblem(m, "一个子品类只归一档")

    def test_unknown_subcategory(self):
        def m(hb, c):
            c["scope"][0]["subcats"].append("AP-99")
        self.assertProblem(m, "子品类 AP-99 不存在")

    def test_cited_source_must_exist(self):
        def m(hb, c):
            c["obligations"][0]["sources"] = ["S9"]
        self.assertProblem(m, "引用的来源 S9 不在本卡来源登记里")

    def test_registered_source_must_be_cited(self):
        def m(hb, c):
            c["sources"].append(dict(c["sources"][0], id="S8"))
        self.assertProblem(m, "来源 S8 登记了但没有被任何一条引用")

    def test_duplicate_source_id(self):
        def m(hb, c):
            c["sources"].append(dict(c["sources"][0]))
        self.assertProblem(m, "来源编号 S1 重复")

    def test_line_without_source(self):
        def m(hb, c):
            c["obligations"][0]["sources"] = []
        self.assertProblem(m, "至少要 1 项")

    def test_source_link_whitelist(self):
        def m(hb, c):
            c["sources"][0]["url"] = "https://example.com/1107"
        self.assertProblem(m, "主机不在 sources.toml 的 official_hosts 里")

    def test_source_kind_and_channel(self):
        def m(hb, c):
            c["sources"][0]["kind"] = "二手汇总"
        self.assertProblem(m, "不在允许值")

    def test_never_write_does_not_exist(self):
        def m(hb, c):
            c["obligations"][0]["text"] = "这类豁免不存在。"
        self.assertProblem(m, "不写「不存在」")

    def test_proposal_only_under_pending(self):
        def m(hb, c):
            c["obligations"][0]["text"] = "拟议把定期检测改为每两年一次。"
        self.assertProblem(m, "拟议内容只写在 pending")

    def test_proposal_allowed_under_pending(self):
        def m(hb, c):
            c["pending"] = [{"stage": "proposed", "text": "拟议修订（示例）。", "sources": ["S1"]}]
        self.assertEqual(with_card(m), [])

    def test_points_or_reason(self):
        def m(hb, c):
            c["points"] = []
        self.assertProblem(m, "也没有写 points_none")

    def test_text_length_cap(self):
        def m(hb, c):
            c["obligations"][0]["text"] = "长" * 401
        self.assertProblem(m, "超过 400 字")

    def test_card_for_unknown_regulation(self):
        def m(hb, c):
            hb.cards["C-9999"] = dict(copy.deepcopy(c), reg_id="C-9999")
            hb.card_files["C-9999"] = "C-9999.toml"
        self.assertProblem(m, "法规 C-9999 不在 registry.json 里")

    def test_file_name_must_match(self):
        def m(hb, c):
            hb.card_files["C-1107"] = "c1107.toml"
        self.assertProblem(m, "文件名应为 C-1107.toml")

    def test_unknown_field(self):
        def m(hb, c):
            c["deep_handbook_link"] = "https://github.com/SAPPORORONIN/us-toy-compliance"
        self.assertProblem(m, "多了未定义的字段 deep_handbook_link")


if __name__ == "__main__":
    unittest.main()
