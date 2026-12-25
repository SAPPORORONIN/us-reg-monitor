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


if __name__ == "__main__":
    unittest.main()
