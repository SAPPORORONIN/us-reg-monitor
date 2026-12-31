"""Page upgrade (2026-12-31, JAX: 视觉升级，不对现有内容做任何更改): the comparison tool that proves only the
presentation changed, and the new navigation pieces (本页目录, folded 来源登记, matrix band row) that must not
break any jump."""
import importlib.util
import re
import shutil
import unittest
from pathlib import Path

from monitor.handbook.data import load_handbook
from monitor.site.model import build_model
from monitor.site.render import build_site

from .helpers import TempEnv
from .site_fixture import build

NOW = "2026-12-25T01:00:00Z"
ROOT = Path(__file__).resolve().parent.parent


def _tool():
    spec = importlib.util.spec_from_file_location("site_text_diff", ROOT / "tools" / "site_text_diff.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class SiteUpgrade(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.env = TempEnv(NOW)
        cls.tmp = cls.env.__enter__()
        cls.data, cls.cal = build(cls.tmp)
        cls.out = cls.tmp / "site"
        build_site(build_model(cls.data, cls.cal), cls.out, cls.cal)
        cls.hb = load_handbook()
        cls.diff = _tool()

    @classmethod
    def tearDownClass(cls):
        cls.env.__exit__(None, None, None)

    def page(self, rel: str) -> str:
        return (self.out / rel).read_text(encoding="utf-8")

    def copy(self, name: str) -> Path:
        dst = self.tmp / name
        if dst.exists():
            shutil.rmtree(dst)
        shutil.copytree(self.out, dst)
        return dst

    # ---------------------------------------------------------------- the comparison tool
    def test_same_build_passes_with_nothing_new(self):
        res = self.diff.compare(self.out, self.copy("same"))
        text, ok = self.diff.report(res)
        self.assertTrue(ok, text)
        self.assertFalse(res["added"] or res["added_links"] or res["added_titles"] or res["lost"])

    def test_lost_or_changed_text_fails(self):
        new = self.copy("lost")
        p = new / "handbook" / "reg" / "C-1263.html"
        reg = next(r for r in self.hb.regs if r["id"] == "C-1263")
        core = reg["core_obligation"].replace("'", "&#x27;").replace('"', "&quot;")
        html = p.read_text(encoding="utf-8")
        self.assertIn(core, html)
        p.write_text(html.replace(core, core[:-2], 1), encoding="utf-8")
        res = self.diff.compare(self.out, new)
        self.assertFalse(self.diff.report(res)[1])
        self.assertEqual({(rel, kind) for rel, kind, _ in res["lost"]}, {("handbook/reg/C-1263.html", "文字")})

    def test_moved_block_passes_and_added_text_is_listed(self):
        new = self.copy("moved")
        p = new / "index.html"
        html = p.read_text(encoding="utf-8")
        foot = re.search(r"<footer>.*?</footer>", html, re.S).group(0)
        html = html.replace(foot, "").replace("<main>", "<main>" + foot + "<p>新加的说明</p>", 1)
        p.write_text(html, encoding="utf-8")
        res = self.diff.compare(self.out, new)
        text, ok = self.diff.report(res)
        self.assertTrue(ok, text)
        self.assertEqual(dict(res["added"]), {"新加的说明": 1})

    def test_data_file_change_fails(self):
        new = self.copy("data")
        (new / "data" / "build.json").write_text("{}\n", encoding="utf-8")
        res = self.diff.compare(self.out, new)
        self.assertEqual(res["other_changed"], ["data/build.json"])
        self.assertFalse(self.diff.report(res)[1])

    # ---------------------------------------------------------------- new navigation pieces
    def test_every_jump_link_has_its_target(self):
        """本页目录 links, 来源登记 [S1] refs and every other #link on a page land on an id of that page."""
        for p in sorted(self.out.rglob("*.html")):
            html = p.read_text(encoding="utf-8")
            ids = set(re.findall(r'\bid="([^"]+)"', html))
            for target in re.findall(r'href="#([^"=]+)"', html):
                self.assertIn(target, ids, f"{p.relative_to(self.out)} #{target}")

    def test_toc_on_cards_category_pages_and_notfound(self):
        for rel in ["handbook/reg/C-1263.html", "handbook/AP.html", "handbook/notfound.html"]:
            self.assertEqual(self.page(rel).count('<nav class="toc" aria-label="本页目录"><b>本页目录</b>'), 1, rel)
        self.assertNotIn('class="toc"', self.page("handbook/matrix.html"))

    def test_source_register_is_folded_with_its_count_in_view(self):
        card = self.page("handbook/reg/C-1107.html")
        self.assertIn('<details class="srcreg"><summary><h3 id="sources">来源登记（3 条）</h3></summary>', card)
        self.assertNotIn('<details class="srcreg" open', card)

    def test_matrix_band_covers_every_column(self):
        mx = self.page("handbook/matrix.html")
        band = re.search(r'<tr class="band">(.*?)</tr>', mx).group(1)
        spans = [int(n) for n in re.findall(r'colspan="(\d+)"', band)]
        self.assertEqual(sum(spans), len(self.hb.subcategories))
        self.assertEqual(len(spans), 4)


if __name__ == "__main__":
    unittest.main()
