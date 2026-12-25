"""批 3a 第 3 步：渲染静态网站（monitor/site/render.py、assets/、python -m monitor site）。

数据同 tests/site_fixture.py，另加两条合成的「坏」事件：标题带 <script>、链接指向非官方网站和 http。
检查：转义；链接白名单；不出现 consumer_contact；没有外部资源（无 CDN）；内部链接都能找到文件；同一份数据两次构建逐字节相同；
健康横条阈值等于 scope/sources.toml；默认「只看相关」、召回默认隐藏旧召回；P1 待跟进写明口径。
"""
import re
import unittest
from pathlib import Path

from monitor.cli import main as cli_main
from monitor.config import load_scope
from monitor.site.model import build_model
from monitor.site.render import build_site, check_site

from .helpers import TempEnv
from .site_fixture import build, load
from monitor.util import read_jsonl

NOW = "2026-12-25T01:00:00Z"


def all_text(out: Path) -> str:
    return "\n".join(p.read_text(encoding="utf-8") for p in sorted(out.rglob("*")) if p.is_file() and p.suffix in (".html", ".json", ".js", ".css"))


class SiteFromFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.env = TempEnv(NOW)
        cls.tmp = cls.env.__enter__()
        cls.data, cls.cal = build(cls.tmp, hostile=True)
        cls.model = build_model(cls.data, cls.cal, commit="0123456789abcdef")
        cls.out = cls.tmp / "site"
        cls.files = build_site(cls.model, cls.out, cls.cal)
        cls.text = all_text(cls.out)

    @classmethod
    def tearDownClass(cls):
        cls.env.__exit__(None, None, None)

    def test_pages_exist(self):
        for name in ("index.html", "events.html", "calendar.html", "recalls.html", "cfr.html", "health.html", "scope.html",
                     "assets/site.css", "assets/site.js", "data/build.json", "data/index.json", "calendar/upcoming.ics",
                     "r/fr_2026-23435.html", ".nojekyll"):
            self.assertTrue((self.out / name).exists(), name)
        self.assertEqual(len(list((self.out / "r").glob("*.html"))), len(self.model["records"]))

    def test_self_check_passes(self):
        self.assertEqual(check_site(self.out), [])

    def test_text_is_escaped(self):
        self.assertFalse("<script>alert" in self.text)
        self.assertFalse("<img src=x" in self.text)
        page = (self.out / "r" / "cpsc-recall_99999.html").read_text(encoding="utf-8")
        self.assertIn("&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt; &amp; &quot;quoted&quot;", page)
        self.assertIn("&lt;img src=x onerror=alert(1)&gt;", page)

    def test_only_whitelisted_links(self):
        self.assertFalse("evil.example.com" in self.text)
        self.assertFalse("http://www.cpsc.gov/insecure" in self.text)
        hrefs = re.findall(r'(?:href|src)="([^"]+)"', self.text)
        external = [h for h in hrefs if re.match(r"[a-z]+:", h)]
        self.assertTrue(external)
        for h in external:
            self.assertTrue(h.startswith("https://"), h)

    def test_no_consumer_contact(self):
        contacts = [r["fields"]["consumer_contact"] for p in (self.data / "records" / "cpsc_recall").glob("*.jsonl")
                    for r in read_jsonl(p) if r["fields"].get("consumer_contact")]
        self.assertTrue(contacts)
        self.assertFalse("consumer_contact" in self.text)
        # company names are in official titles; what must not appear are the contact details themselves
        details = {m for c in contacts for m in re.findall(r"[\w.+-]+@[\w-]+\.[\w.]+|\(?\d{3}\)?[-. ]\d{3}[-. ]\d{4}", c)}
        self.assertTrue(details)
        for d in details:
            self.assertFalse(d in self.text, d)

    def test_no_external_resources(self):
        for p in self.out.rglob("*.html"):
            s = p.read_text(encoding="utf-8")
            for tag in re.findall(r"<(?:script|link|img|iframe)\b[^>]*>", s):
                self.assertNotRegex(tag, r'(?:src|href)="(?:https?:)?//', (p.name, tag))
            self.assertIn("Content-Security-Policy", s)
        js = (self.out / "assets" / "site.js").read_text(encoding="utf-8")
        for word in ("fetch(", "XMLHttpRequest", "http://", "https://", "WebSocket", "import("):
            self.assertFalse(word in js, word)
        self.assertNotRegex((self.out / "assets" / "site.css").read_text(encoding="utf-8"), r"url\(|@import")

    def test_internal_links_resolve(self):
        for p in self.out.rglob("*.html"):
            for h in re.findall(r'(?:href|src)="([^"]+)"', p.read_text(encoding="utf-8")):
                if re.match(r"[a-z]+:", h) or h.startswith("#"):
                    continue
                target = (p.parent / h.split("#")[0]).resolve()
                self.assertTrue(target.exists(), (p.name, h))

    def test_same_input_same_bytes(self):
        out2 = self.tmp / "site2"
        build_site(build_model(self.data, self.cal, commit="0123456789abcdef"), out2, self.cal)
        a = {p.relative_to(self.out): p.read_bytes() for p in self.out.rglob("*") if p.is_file()}
        b = {p.relative_to(out2): p.read_bytes() for p in out2.rglob("*") if p.is_file()}
        self.assertEqual(a, b)

    def test_health_bar_thresholds_equal_sources_toml(self):
        cfg = load_scope().sources
        bar = (self.out / "index.html").read_text(encoding="utf-8")
        found = re.findall(r'class="src" data-ts="[^"]*" data-limit="([\d.]+)" data-display="[^"]*"><span class="dot"></span>([^<]+?) <', bar)
        self.assertEqual({name: float(limit) for limit, name in found},
                         {"Federal Register": float(cfg["federal_register"]["watchdog_hours"]), "eCFR": float(cfg["ecfr"]["watchdog_hours"]),
                          "CPSC 召回": float(cfg["cpsc_recall"]["watchdog_hours"])})

    def test_defaults_relevant_only_and_hide_old_recalls(self):
        ev = (self.out / "events.html").read_text(encoding="utf-8")
        self.assertIn('name="rel" value="rel" checked', ev)
        rc = (self.out / "recalls.html").read_text(encoding="utf-8")
        self.assertIn('name="hide-old" value="1" checked', rc)
        self.assertIn('data-old="1"', rc)   # the 1999 recall
        self.assertIn("旧召回重新发布", rc)

    def test_default_view_is_pre_rendered(self):
        """JAX 2026-12-25 08:09Z：生成页面时按默认把不相关和旧召回先藏好，脚本只管切换，本地预览和线上一致。"""
        ev = (self.out / "events.html").read_text(encoding="utf-8")
        rows = re.findall(r"<tr data-sev=[^>]*>", ev)
        self.assertTrue(rows)
        for tr in rows:
            self.assertEqual('class="hidden"' in tr, 'data-rel="0"' in tr, tr)
        shown = sum(1 for e in self.model["events"] if e["relevant"])
        self.assertIn(f"显示 {shown} 条（共 {len(rows)} 条）", ev)
        rc = (self.out / "recalls.html").read_text(encoding="utf-8")
        rrows = re.findall(r"<tr data-sev=[^>]*>", rc)
        for tr in rrows:
            self.assertEqual('class="hidden"' in tr, 'data-rel="0"' in tr or 'data-old="1"' in tr, tr)
        old = [tr for tr in rrows if 'data-old="1"' in tr]
        self.assertTrue(old and all('class="hidden"' in tr for tr in old))
        self.assertIn("显示 ", rc)

    def test_every_event_is_on_the_events_page(self):
        ev = (self.out / "events.html").read_text(encoding="utf-8")
        self.assertEqual(ev.count("<tr data-sev="), self.model["meta"]["event_count"])

    def test_p1_follow_up_states_its_rule(self):
        idx = (self.out / "index.html").read_text(encoding="utf-8")
        self.assertIn("P1 待跟进", idx)
        self.assertIn("不是 GitHub issue 开着的数量", idx)
        self.assertNotIn("P1 未结", idx)

    def test_auto_close_from_closed_jsonl_is_shown(self):
        page = (self.out / "r" / "fr_2026-15628.html").read_text(encoding="utf-8")
        self.assertIn("已由监测自动关闭", page)
        self.assertIn("/issues/7", page)

    def test_build_json(self):
        b = load(self.out / "data" / "build.json")
        self.assertEqual(b["data_as_of"], self.model["meta"]["generated_at"])
        self.assertEqual(b["commit"], "0123456789abcdef")
        self.assertEqual(b["format_version"], 1)

    def test_old_health_rows_show_not_recorded(self):
        h = (self.out / "health.html").read_text(encoding="utf-8")
        self.assertIn("未记录", h)  # FakeHttp has no HTTP retry counter, like rows written before batch 3a


class Cli(unittest.TestCase):
    def test_site_command_builds_and_checks(self):
        with TempEnv(NOW) as tmp:
            data, cal = build(tmp)
            out = tmp / "out"
            code = cli_main(["--data-dir", str(data), "--calendar-dir", str(cal), "site", "--out", str(out), "--commit", "abc1234", "--check"])
            self.assertEqual(code, 0)
            self.assertTrue((out / "index.html").exists())
            self.assertEqual(load(out / "data" / "build.json")["commit"], "abc1234")

    def test_check_site_finds_problems(self):
        with TempEnv(NOW) as tmp:
            data, cal = build(tmp)
            out = tmp / "out"
            build_site(build_model(data, cal), out, cal)
            p = out / "index.html"
            p.write_text(p.read_text(encoding="utf-8").replace("</main>", '<a href="https://evil.example.com/">x</a><a href="nope.html">y</a>'
                                                               '<script src="https://cdn.example.com/x.js"></script></main>'), encoding="utf-8")
            problems = "\n".join(check_site(out))
            self.assertIn("evil.example.com", problems)
            self.assertIn("nope.html", problems)
            self.assertIn("cdn.example.com", problems)


if __name__ == "__main__":
    unittest.main()
