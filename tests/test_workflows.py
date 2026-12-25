"""第 4 步：工作流文本检查（标准库，不解析 YAML）。闸门、整轮时限、预览产物、推送重试、看门狗。"""
import re
import unittest
from pathlib import Path

WF = Path(__file__).resolve().parent.parent / ".github" / "workflows"


class Workflows(unittest.TestCase):
    def test_monitor_gates_budget_preview_and_push_loop(self):
        s = (WF / "monitor.yml").read_text(encoding="utf-8")
        self.assertIn("if: github.ref == 'refs/heads/main' && vars.MONITOR_ENABLED == 'true'", s)
        self.assertIn("--budget-seconds", s)
        self.assertIn("actions/upload-artifact@v4", s)
        loop = s[s.index("for i in 1 2 3 4"):]
        self.assertIn("git rebase --abort", loop)
        # after the loop's last pull there must be one more push before giving up
        self.assertRegex(loop, re.compile(r"done\s+git push && exit 0", re.S))
        self.assertIn("未验证", s)  # the 60-day note must not claim bot commits keep the repo active

    def test_watchdog_workflow(self):
        s = (WF / "watchdog.yml").read_text(encoding="utf-8")
        self.assertIn("if: github.ref == 'refs/heads/main' && vars.MONITOR_ENABLED == 'true'", s)
        self.assertIn("python -m monitor watchdog", s)
        self.assertIn("schedule:", s)
        self.assertIn("issues: write", s)


    def test_pages_workflow(self):
        """批 3a 第 4 步：看板发布工作流。只在 main 部署；权限只有 contents read、pages write、id-token write；
        接在 monitor 和 watchdog 后面（机器人用 GITHUB_TOKEN 的数据提交不会触发 push）；构建时跑自检；网站不提交进仓库。"""
        s = (WF / "pages.yml").read_text(encoding="utf-8")
        on = s[s.index("\non:"):s.index("\npermissions:")]
        self.assertIn("workflow_run:", on)
        self.assertRegex(on, r"workflows:\s*\[monitor, watchdog\]")
        self.assertIn("types: [completed]", on)
        self.assertRegex(on, r"workflow_run:[\s\S]*branches: \[main\]")
        self.assertRegex(on, r"push:\s*\n\s*branches: \[main\]")
        self.assertIn("workflow_dispatch:", on)
        perms = s[s.index("\npermissions:"):s.index("\nconcurrency:")]
        lines = sorted(x.strip() for x in perms.splitlines()[2:] if x.strip() and not x.strip().startswith("#"))
        self.assertEqual(lines, ["contents: read", "id-token: write", "pages: write"])
        self.assertNotIn("contents: write", s)
        self.assertIn("cancel-in-progress: false", s)
        self.assertGreaterEqual(s.count("if: github.ref == 'refs/heads/main'"), 2)  # build and deploy
        self.assertIn("ref: main", s)  # newest main, with the data commit the monitor just pushed
        self.assertIn("python -m monitor site --out site", s)
        self.assertIn("--check", s)
        self.assertIn("actions/upload-pages-artifact@", s)
        self.assertIn("actions/deploy-pages@", s)
        self.assertNotIn("git push", s)
        self.assertNotIn("git commit", s)

    def test_ci_builds_the_site_with_the_self_check(self):
        s = (WF / "ci.yml").read_text(encoding="utf-8")
        self.assertIn("python -m monitor site --out site --check", s)


if __name__ == "__main__":
    unittest.main()
