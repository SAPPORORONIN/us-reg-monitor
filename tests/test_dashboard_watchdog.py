"""批 3a 第 5 步：看门狗每天读一次线上看板的 data/build.json。

看板的数据（build.json 的 data_as_of）比仓库里最近一次运行（data/health/last_run.json）落后超过 24 小时：
开（或评论、重开）一个单独的看板健康 issue（标记 <!-- dashboard -->，标签 monitor + health），看门狗以失败结束。
[dashboard].expect_live = true（本批设定，JAX 合并前开 Pages）时 404 也算问题；false 时 404 只记警告。其他取不到的情况（网络错误、5xx、不是 JSON）算问题。追上以后看门狗自己评论并关闭。
全部用假的网络层，不连外网。
"""
import copy
import unittest

from monitor.config import load_scope
from monitor.http import FetchError
from monitor.issues import DASHBOARD_MARKER
from monitor.store import Store
from monitor.watchdog import dashboard_state, publish_dashboard

from .helpers import FakeGitHub, FakeHttp, TempEnv

SCOPE = load_scope()
URL = SCOPE.sources["dashboard"]["build_json_url"]


def live(data_as_of):
    def route(path, p):
        if path.endswith("/data/build.json"):
            return data_as_of if isinstance(data_as_of, Exception) else {"data_as_of": data_as_of, "format_version": 1}
        return None
    return FakeHttp(route)


def record_run(store, run_at):
    store.write_health([{"run_at": run_at, "run_id": f"{run_at}-fr", "source": "federal_register", "ok": True,
                         "records_seen": 1, "problems": []}])


class DashboardLag(unittest.TestCase):
    def test_config(self):
        self.assertEqual(URL, "https://sappororonin.github.io/us-reg-monitor/data/build.json")
        self.assertEqual(SCOPE.sources["dashboard"]["max_lag_hours"], 24)

    def test_30_hours_behind_alerts(self):
        with TempEnv("2026-12-26T12:20:00Z") as tmp:
            store = Store(tmp)
            record_run(store, "2026-12-26T12:17:00Z")
            st = dashboard_state(store, SCOPE, live("2026-12-25T06:17:00Z"))
            self.assertFalse(st["ok"])
            self.assertIn("落后", st["problems"][0])
            self.assertTrue(30 <= st["lag_hours"] < 31, st["lag_hours"])  # last_run.json is written at "now" (12:20)

    def test_recent_build_is_fine(self):
        with TempEnv("2026-12-26T12:20:00Z") as tmp:
            store = Store(tmp)
            record_run(store, "2026-12-26T12:17:00Z")
            st = dashboard_state(store, SCOPE, live("2026-12-26T00:17:00Z"))
            self.assertTrue(st["ok"], st)
            self.assertEqual(st["problems"], [])

    def test_expect_live_is_on_in_this_batch(self):
        self.assertIs(SCOPE.sources["dashboard"]["expect_live"], True)  # JAX turns Pages on before the merge

    def test_404_with_expect_live_opens_the_dashboard_issue(self):
        """复核必须改：上线后 Pages 被关或部署被删也要告警，不能悄悄失效。"""
        with TempEnv("2026-12-26T12:20:00Z") as tmp:
            store = Store(tmp)
            record_run(store, "2026-12-26T12:17:00Z")
            st = dashboard_state(store, SCOPE, live(FetchError(URL, 404, "Not Found")))
            self.assertFalse(st["ok"])
            self.assertIn("404", st["problems"][0])
            gh = FakeGitHub()
            self.assertEqual(publish_dashboard(gh, st)[0]["dashboard"], "created")

    def test_404_site_not_enabled_is_only_a_warning(self):
        with TempEnv("2026-12-26T12:20:00Z") as tmp:
            store = Store(tmp)
            record_run(store, "2026-12-26T12:17:00Z")
            scope = copy.deepcopy(SCOPE)
            scope.sources["dashboard"]["expect_live"] = False
            st = dashboard_state(store, scope, live(FetchError(URL, 404, "Not Found")))
            self.assertTrue(st["ok"])
            self.assertEqual(st["problems"], [])
            self.assertTrue(any("404" in w for w in st["warnings"]))
            gh = FakeGitHub()
            self.assertEqual(publish_dashboard(gh, st), [])
            self.assertEqual(gh.issues, {})

    def test_other_fetch_errors_and_bad_json_are_problems(self):
        for answer in (FetchError(URL, 503, "unavailable"), FetchError(URL, None, "URLError"), "<html>not json</html>", {"x": 1}):
            with self.subTest(answer=str(answer)[:30]), TempEnv("2026-12-26T12:20:00Z") as tmp:
                store = Store(tmp)
                record_run(store, "2026-12-26T12:17:00Z")
                http = FakeHttp(lambda path, p, a=answer: a if path.endswith("/data/build.json") else None)
                st = dashboard_state(store, SCOPE, http)
                self.assertFalse(st["ok"])


class DashboardIssue(unittest.TestCase):
    def test_open_comment_reopen_and_close(self):
        with TempEnv("2026-12-26T12:20:00Z") as tmp:
            store = Store(tmp)
            record_run(store, "2026-12-26T12:17:00Z")
            gh = FakeGitHub()
            bad = dashboard_state(store, SCOPE, live("2026-12-25T06:17:00Z"))
            self.assertEqual(publish_dashboard(gh, bad)[0]["dashboard"], "created")
            it = gh.issues[1]
            self.assertIn(DASHBOARD_MARKER, it["body"])
            self.assertEqual(sorted(it["labels"]), ["health", "monitor"])
            self.assertTrue(it["title"].startswith("[health]"))
            self.assertEqual(publish_dashboard(gh, bad)[0]["dashboard"], "commented")
            good = dashboard_state(store, SCOPE, live("2026-12-26T12:17:00Z"))
            self.assertEqual(publish_dashboard(gh, good)[0]["dashboard"], "closed")
            self.assertEqual(it["state"], "closed")
            self.assertEqual(publish_dashboard(gh, good), [])  # nothing to do once closed
            self.assertEqual(publish_dashboard(gh, bad)[0]["dashboard"], "commented")
            self.assertEqual(it["state"], "open")  # reopened

    def test_dashboard_issue_is_separate_from_the_monitor_health_issue(self):
        """The monitor closes its own health issue when every source is healthy; a stale dashboard must not be
        closed by that, so it has its own marker."""
        with TempEnv("2026-12-26T12:20:00Z") as tmp:
            store = Store(tmp)
            record_run(store, "2026-12-26T12:17:00Z")
            gh = FakeGitHub()
            publish_dashboard(gh, dashboard_state(store, SCOPE, live("2026-12-25T06:17:00Z")))
            found = gh.find_issues()
            self.assertIn("__dashboard__", found)
            self.assertNotIn("__health__", found)


if __name__ == "__main__":
    unittest.main()
