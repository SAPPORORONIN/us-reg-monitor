"""101 handbook (step 2): the validator (python -m monitor check-handbook, also part of check-config and CI)."""
from __future__ import annotations

import copy
import unittest

from monitor.config import load_scope
from monitor.handbook.data import load_handbook, parse_monitor_keys
from monitor.handbook.validate import validate

SCOPE = load_scope()


def hb_copy():
    return copy.deepcopy(load_handbook())


def new_problems(mutate) -> list[str]:
    """Problems the mutation adds on top of whatever the current data already reports."""
    base = set(validate(load_handbook(), SCOPE))
    hb = hb_copy()
    mutate(hb)
    hb.__post_init__()
    if hasattr(hb, "_cells"):
        del hb._cells
    return [p for p in validate(hb, SCOPE) if p not in base]


class RepoData(unittest.TestCase):
    def test_repo_handbook_validates(self):
        self.assertEqual(validate(load_handbook(), SCOPE), [])


class Validator(unittest.TestCase):
    def assertProblem(self, mutate, fragment):
        probs = new_problems(mutate)
        self.assertTrue(any(fragment in p for p in probs), probs)

    def test_duplicate_regulation_id(self):
        self.assertProblem(lambda hb: hb.regs.append(copy.deepcopy(hb.regs[0])), "法规 id 重复")

    def test_matrix_unknown_regulation(self):
        def m(hb):
            hb.matrix[0]["reg_id"] = "C-9999"
        self.assertProblem(m, "不存在的法规 C-9999")

    def test_illegal_strength(self):
        def m(hb):
            hb.matrix[0]["strength"] = "probably"
        self.assertProblem(m, "不在允许值")

    def test_missing_cell(self):
        self.assertProblem(lambda hb: hb.matrix.pop(), "格，实有")

    def test_duplicate_cell(self):
        self.assertProblem(lambda hb: hb.matrix.append(dict(hb.matrix[0])), "重复格")

    def test_boundary_note_needs_marker(self):  # 数据小批 5：依据写了 † 却没有边界记号
        def m(hb):
            c = next(c for c in hb.matrix if c["note"].startswith("看成分：") and "†" in c["note"])
            c["markers"] = []
        self.assertProblem(m, "没有边界记号")

    def test_boundary_note_misplaced_dagger(self):
        def m(hb):
            c = next(c for c in hb.matrix if c["strength"] == "explicit" and "†" not in c["note"])
            c["note"] = c["note"] + "；†某条件"
        self.assertProblem(m, "依据里的 † 不在开头")

    def test_boundary_material_link_checked(self):
        def m(hb):
            hb.material_links[0]["note"] = "†某条件"
            hb.material_links[0]["markers"] = []
        self.assertProblem(m, "materials.csv")

    def test_count_both_ways(self):
        for key, label in (("applies", "明推兜"), ("material_trigger", "材"), ("unverified", "待核实")):
            def m(hb, key=key):
                hb.regs[0]["subcat_counts"][key] += 1
            self.assertProblem(m, f"registry 写{label}子品类")

        def tags(hb):
            hb.regs[0]["category_tags"] = ["apparel"]
        self.assertProblem(tags, "品类标签")

    def test_unverified_needs_reason(self):
        def m(hb):
            c = next(c for c in hb.matrix if c["strength"] == "unverified")
            c["note"] = ""
        self.assertProblem(m, "待核实的格必须写缺什么原文")

    def test_material_trigger_cell_needs_reason(self):
        def m(hb):
            next(c for c in hb.matrix if c["strength"] == "material_trigger")["note"] = ""
        self.assertProblem(m, "适用的格和「材」格必须写依据")

    def test_material_layer_needs_material_link(self):
        def m(hb):
            rid = next(r["id"] for r in hb.regs if r["layer"] == "material")
            hb.material_links[:] = [x for x in hb.material_links if x["reg_id"] != rid]
        self.assertProblem(m, "材料层法规，但 materials.csv 没有任何材料触发它")

    def test_key_format(self):
        def m(hb):
            r = next(r for r in hb.regs if r["id"] == "C-1263")
            r["monitor_keys"][1]["id"] = "CPSC 2023/4"
        self.assertProblem(m, "监测编号格式不对")

    def test_keys_text_out_of_step(self):
        def m(hb):
            next(r for r in hb.regs if r["id"] == "C-1610")["monitor_key_text"] = "16 CFR 1611"
        self.assertProblem(m, "解析结果不一致")

    def test_in_scope_needs_watched_key(self):
        def m(hb):
            r = next(r for r in hb.regs if r["id"] == "C-1610")
            r["monitor_key_text"] = "16 CFR 1699"
            r["monitor_keys"] = parse_monitor_keys("16 CFR 1699")
        probs = new_problems(m)
        self.assertTrue(any("没有一个监测编号在 scope/categories.toml 里" in p for p in probs), probs)
        self.assertTrue(any("16 CFR 1610 没有对应的「已在监测」法规" in p for p in probs), probs)

    def test_not_in_scope_must_not_be_watched(self):
        def m(hb):
            r = next(r for r in hb.regs if r["monitor_status"] == "config_only")
            r["monitor_key_text"] += "；16 CFR 1610"
            r["monitor_keys"] = parse_monitor_keys(r["monitor_key_text"])
        self.assertProblem(m, "但监测配置已经在看 16 CFR 1610")

    def test_weak_marker_matches_scope(self):
        def m(hb):
            r = next(r for r in hb.regs if r["id"] == "L-1304")
            r["monitor_key_text"] = r["monitor_key_text"].replace("（弱匹配）", "")
            r["monitor_keys"] = parse_monitor_keys(r["monitor_key_text"])
        self.assertProblem(m, "19 CFR 134 在监测配置里是宽口径")

    def test_gap_need_required(self):
        def m(hb):
            next(r for r in hb.regs if r["monitor_status"] == "no_source")["monitor_gap_need"] = ""
        self.assertProblem(m, "缺「扩监测需要什么」")

    def test_link_whitelist(self):
        def m(hb):
            hb.regs[0]["official_url"] = "https://www.example.com/law"
        self.assertProblem(m, "不在 sources.toml 的 official_hosts")

        def http(hb):
            hb.regs[0]["official_url"] = hb.regs[0]["official_url"].replace("https://", "http://")
        self.assertProblem(http, "official_url")

        def other(hb):
            hb.regs[0]["other_official_urls"] = ["https://www.example.com/x"]
        self.assertProblem(other, "https://www.example.com/x")

        def host(hb):
            hb.sources["official_hosts"].append({"host": "lawfirm.com", "why": "x"})
        self.assertProblem(host, "只收 .gov")

    def test_deep_handbook_reference(self):
        def m(hb):
            hb.matrix[0]["note"] += "（→另一本手册）"
        self.assertProblem(m, "不在 sources.toml 的 deep_handbooks 里")

    def test_ack_entries(self):
        def m(hb):
            hb.acks.append({"reg_id": "C-1263", "record_id": "fr:2026-23435", "stage": "done", "batch": "x",
                            "reviewed_on": "2026-12-25"})
        self.assertProblem(m, "不在允许值")

        def unknown(hb):
            hb.acks.append({"reg_id": "C-0000", "record_id": "fr:2026-23435", "stage": "published", "batch": "x",
                            "reviewed_on": "2026-12-25"})
        self.assertProblem(unknown, "法规 C-0000 不存在")

    def test_check_config_runs_the_handbook_validation(self):
        from monitor import cli
        from unittest import mock
        with mock.patch("monitor.handbook.validate.validate", return_value=["假问题"]):
            self.assertIn("101 手册：假问题", cli.check_config(False))


if __name__ == "__main__":
    unittest.main()
