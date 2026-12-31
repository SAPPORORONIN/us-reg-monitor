"""101 查不到补原文批 (JAX 2026-12-31 02:11Z): the seven federal and California 查不到 items 002, 085, 088, 089, 092, 095
and 100 (numbered in 查不到清单 page order at d4c1093) worked from the repo owner's downloads. Four are gone (C-1200 age
guidelines, L-UFLPA FLETF strategy, C-1110 CATAIR, C-1115 online channel); three stay, narrowed (S-P65 official text of the
other Article 6 sections, L-CPSIA accepted-lab list, B-102 how CBP applies the uncodified 6201-6208 entry). The matrix and the
frozen data version stay as they were (v15)."""
from __future__ import annotations

import csv
import unittest
from pathlib import Path

from monitor.config import load_scope
from monitor.handbook.data import load_handbook
from monitor.handbook.validate import validate

HB = Path(__file__).resolve().parent.parent / "handbook"


def nf(hb, rid):
    return hb.cards[rid].get("not_found", [])


def src(hb, rid, sid):
    return next(s for s in hb.cards[rid]["sources"] if s["id"] == sid)


class SourcesBatch(unittest.TestCase):
    def setUp(self):
        self.hb = load_handbook()

    def test_repo_validates_and_matrix_untouched(self):
        self.assertEqual(validate(self.hb, load_scope()), [])
        # this batch left the data at v15; data batch 8 (JAX 2026-12-31 02:37Z) then moved to v16 and changed
        # C-1110 x HT-04 presumed -> material_trigger (the doubt this batch reported)
        self.assertEqual(self.hb.sources["meta"]["source_version"], "handbook-101-v16")
        with open(HB / "matrix.csv", encoding="utf-8") as f:
            row = next(r for r in csv.DictReader(f) if r["reg_id"] == "C-1110" and r["subcat_id"] == "HT-04")
        self.assertEqual(row["strength"], "material_trigger")

    def test_four_items_gone(self):
        self.assertFalse(any("年龄判定指南" in it["what"] for it in nf(self.hb, "C-1200")))
        self.assertEqual(nf(self.hb, "L-UFLPA"), [])
        self.assertEqual(nf(self.hb, "C-1110"), [])
        self.assertFalse(any("网上报告" in it["what"] for it in nf(self.hb, "C-1115")))
        self.assertEqual(len(nf(self.hb, "C-1115")), 2)

    def test_p65_dates_and_unofficial_compilation(self):
        card = self.hb.cards["S-P65"]
        self.assertIn("2024-11-26 批准、2025-01-01 生效", card["status"]["text"])
        self.assertIn("非官方汇编本", card["status"]["text"])
        items = nf(self.hb, "S-P65")
        art6 = [it for it in items if "Article 6" in it["what"]]
        self.assertEqual(len(art6), 1)
        self.assertIn("汇编本不当作官方现行 Article 6 全文", art6[0]["what"])
        self.assertNotIn("生效日期待核实", art6[0]["what"])
        self.assertEqual(art6[0]["why"], "missing_text")
        self.assertIn("仓库主人 2026-12-31 据 OEHHA 规章制定页给出的日期", src(self.hb, "S-P65", "S3")["note"])

    def test_cpsia_lab_list_stays_with_reason(self):
        items = nf(self.hb, "L-CPSIA")
        self.assertEqual(len(items), 1)
        self.assertIn("动态数据库", items[0]["what"])
        self.assertIn("没有完整名单", items[0]["what"])
        self.assertNotIn("年龄判定指南（2020 年 1 月版）原文", items[0]["what"])
        self.assertEqual(src(self.hb, "L-CPSIA", "S13")["url"], "https://www.cpsc.gov/cgi-bin/labsearch/")

    def test_uflpa_strategy_sources(self):
        urls = {s["id"]: s["url"] for s in self.hb.cards["L-UFLPA"]["sources"]}
        for sid in ("S7", "S8", "S9", "S10"):
            self.assertTrue(urls[sid].startswith("https://www.dhs.gov/sites/default/files/"), sid)
            self.assertEqual(src(self.hb, "L-UFLPA", sid)["channel"], "仓库主人下载件")
        text = " ".join(p["text"] for p in self.hb.cards["L-UFLPA"]["points"])
        for word in ("烧碱、铜、红枣、锂、钢", "身份保持", "清楚且令人信服"):
            self.assertIn(word, text)

    def test_catair_current_version_only(self):
        card = self.hb.cards["C-1110"]
        s9 = src(self.hb, "C-1110", "S9")
        self.assertIn("Version 2.5", s9["title"])
        self.assertEqual(s9["url"], "https://www.cbp.gov/document/guidance/cpsc-efiling-implementation-guide")
        text = " ".join(p["text"] for p in card["points"])
        self.assertIn("CATAIR V2.5", text)
        for old in ("V2.4", "V2.3", "V2.2", "Beta Pilot"):
            self.assertNotIn(old, text)
        ht04 = [sc for sc in card["scope"] if sc["subcats"] == ["HT-04"]]
        self.assertEqual(len(ht04), 1)
        self.assertIn("Disclaim A", ht04[0]["text"])

    def test_b102_entry_not_written_as_codified(self):
        card = self.hb.cards["B-102"]
        ob = next(o for o in card["obligations"] if o["text"].startswith("梭织服装"))
        self.assertIn("不是法典现行条文", ob["text"])
        items = [it for it in nf(self.hb, "B-102") if "6201–6208" in it["what"]]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["why"], "needs_interpretation")
        self.assertEqual(src(self.hb, "B-102", "S5")["url"], "https://www.federalregister.gov/d/2022-23329")

    def test_downloads_registered_not_copied(self):
        for rid in ("S-P65", "L-CPSIA", "C-1200", "L-UFLPA", "C-1110", "C-1115", "B-102"):
            new = [s for s in self.hb.cards[rid]["sources"] if s["accessed"] == "2026-12-31"]
            self.assertTrue(new, rid)
            for s in new:
                self.assertEqual(s["channel"], "仓库主人下载件", (rid, s["id"]))
                self.assertTrue("未在本环境" in s["note"] or "复核方 2026-12-31 已在线核对" in s["note"], (rid, s["id"]))
        repo = HB.parent
        for name in ("pdf", "pdf.txt"):
            self.assertEqual([p for p in repo.rglob(f"*.{name}") if ".git" not in p.parts], [])

    def test_review_suggestions_taken(self):
        # JAX 2026-12-31 02:37Z: suggestions 1-4 go into this batch, no re-review
        self.assertIn("有被扣的风险", " ".join(p["text"] for p in self.hb.cards["L-UFLPA"]["points"]))
        ob = next(o for o in self.hb.cards["B-102"]["obligations"] if o["text"].startswith("梭织服装"))
        self.assertIn("须从 6201–6208 这一组以外的品目改变而来，但不能从所列面料品目", ob["text"])
        self.assertTrue(src(self.hb, "S-P65", "S2")["title"].endswith("（非官方汇编）"))
        cpsc = [(rid, s) for rid in ("L-CPSIA", "C-1200", "C-1115", "C-1110") for s in self.hb.cards[rid]["sources"]
                if s["accessed"] == "2026-12-31" and "cpsc.gov" in s["url"]]
        self.assertEqual(len(cpsc), 8)  # six distinct addresses, the eFiling library page cited twice
        self.assertEqual(len({s["url"] for _, s in cpsc}), 6)
        for rid, s in cpsc:
            self.assertIn("复核方 2026-12-31 已在线核对", s["note"], (rid, s["id"]))
            self.assertNotIn("未在本环境打开核对", s["note"], (rid, s["id"]))


class T423PetitionBatch(unittest.TestCase):
    """T-423 小批 (JAX 2026-12-31 03:21Z): FR 2025-04295 (90 FR 12693, the repo owner's download) fills the T-423
    petition item, with the petition itself (the repo owner's download of the FTC-stamped public filing). The FR notice and
    the petitioner's proposal go in pending (proposed, not current law); the 查不到 item stays, narrowed to FTC's
    handling (agency_status). Only this card changes; the matrix and the frozen data version stay (v16)."""

    def setUp(self):
        self.hb = load_handbook()
        self.card = self.hb.cards["T-423"]

    def test_petition_in_pending_only(self):
        pend = self.card["pending"]
        self.assertEqual([(p["stage"], p["sources"]) for p in pend], [("proposed", ["S7"]), ("proposed", ["S8"])])
        # the petition's own proposal is marked as the petitioner's, not FTC's
        for frag in ("请愿方的提议，不是 FTC 的提案", "423.1(h)", "423.5(a)(6)", "不改标签内容要求", "不是现行要求"):
            self.assertIn(frag, pend[1]["text"])
        text = pend[0]["text"]
        for frag in ("FR 2025-04295", "90 FR 12693–12694", "R507003", "FTC-2025-0024", "2025-04-18", "数字标签",
                     "15 U.S.C. 68、70", "不是现行要求"):
            self.assertIn(frag, text)
        # the petition stays out of the current-law sections
        for sec in ("status", "obligations", "points"):
            items = [self.card[sec]] if sec == "status" else self.card[sec]
            self.assertFalse(any("2025-04295" in it["text"] for it in items), sec)

    def test_not_found_narrowed(self):
        items = nf(self.hb, "T-423")
        self.assertEqual(len(items), 1)
        it = items[0]
        self.assertEqual(it["why"], "agency_status")
        self.assertIn("处理结果查不到", it["what"])
        self.assertNotIn("机器人验证", it["what"])
        self.assertIn("请愿书本身已读", it["what"])
        self.assertIn("FTC-2025-0024", it["need"])

    def test_source_registered_as_download(self):
        s7 = src(self.hb, "T-423", "S7")
        self.assertEqual((s7["kind"], s7["channel"], s7["url"]),
                         ("FR 原文", "仓库主人下载件", "https://www.federalregister.gov/d/2025-04295"))
        self.assertIn("未在本环境打开核对", s7["note"])
        s8 = src(self.hb, "T-423", "S8")
        self.assertEqual((s8["kind"], s8["channel"], s8["url"]),
                         ("机构官网", "仓库主人下载件", "https://www.ftc.gov/system/files/ftc_gov/pdf/R507003-RULEMAKINGPETITION.pdf"))
        self.assertIn("不代表 FTC 的立场", s8["note"])
        # JAX opened the ftc.gov file himself (2026-12-31 03:39Z): the same 13-page petition
        self.assertIn("JAX 2026-12-31 已打开核对", s8["note"])
        self.assertEqual([s["id"] for s in self.card["sources"]], ["S1", "S2", "S3", "S4", "S5", "S6", "S7", "S8"])
        self.assertEqual(self.hb.sources["meta"]["source_version"], "handbook-101-v16")
