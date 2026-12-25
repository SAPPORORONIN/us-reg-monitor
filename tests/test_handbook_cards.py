"""101 handbook step 2: card bodies (handbook/cards/<REG>.toml) — validator rules and how a card body is shown."""
from __future__ import annotations

import copy
import unittest

from monitor.config import load_scope
from monitor.handbook.data import load_handbook
from monitor.handbook.validate import validate

SCOPE = load_scope()
BATCH_B = {"C-1610", "C-1611", "C-SLEEP", "C-1120"}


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
        self.assertEqual(set(hb.cards), (crosscut - state) | {"L-FFA", "C-1500"} | BATCH_B)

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

    def test_every_line_cites_a_registered_source(self):
        for rid, card in load_handbook().cards.items():
            ids = {s["id"] for s in card["sources"]}
            for sec in ("scope", "obligations", "points", "pending"):
                for it in card.get(sec, []):
                    self.assertTrue(it["sources"] and set(it["sources"]) <= ids, (rid, sec, it["text"][:30]))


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
