"""批 2 JAX 加的一条：召回合理性查询判失败时（0 条、最新发布日超阈值、或条数少于 5）隔几秒重试一次，两次都失败才判失败。

saferproducts.gov 偶尔只返回 1 条旧记录（2026-12-25 本开发环境预览时出现两次，单独重跑即正常）。不重试时新鲜度检查会
判失败、开健康 issue，下轮再自动关，白白刷通知。带「合成」字样的用例改的是官方原始响应的副本。
"""
import copy
import unittest

from monitor.adapters import cpsc_recall
from monitor.config import load_scope
from monitor.store import Store
from monitor.util import today

from .helpers import FakeHttp, TempEnv, recall_routes, recalls

SCOPE = load_scope()


def one_old_record():
    """合成：合理性查询偶发只返回 1 条早已发布的召回。"""
    r = copy.deepcopy(recalls()[0])
    r["LastPublishDate"] = "2026-10-01T00:00:00"
    return [r]


def flaky_sanity(answers):
    """Serve the sanity query (RecallDateStart) from `answers` in turn; other recall requests go to recall_routes."""
    calls = []

    def route(path, p):
        if path.startswith("www.saferproducts.gov/RestWebServices/Recall") and "RecallDateStart" in p:
            calls.append(1)
            return answers[min(len(calls), len(answers)) - 1]
        return None
    return route, calls


class SanityRetry(unittest.TestCase):
    def test_one_bad_answer_then_a_good_one_is_not_a_failure(self):
        route, calls = flaky_sanity([one_old_record(), recalls()])
        with TempEnv("2026-12-25T01:00:00Z") as tmp:
            http = FakeHttp(route, recall_routes())
            res = cpsc_recall.run(SCOPE, Store(tmp), http, today(), "r")
            self.assertTrue(res.ok, res.problems)
            self.assertEqual(len(calls), 2)
            self.assertEqual(http.slept, [SCOPE.sources["cpsc_recall"]["sanity_retry_seconds"]])
            self.assertEqual(res.sanity["attempts"], 2)
            self.assertTrue(any("重试" in w for w in res.warnings))
            self.assertTrue(res.freshness["ok"])

    def test_two_bad_answers_fail(self):
        route, calls = flaky_sanity([one_old_record(), one_old_record()])
        with TempEnv("2026-12-25T01:00:00Z") as tmp:
            store = Store(tmp)
            res = cpsc_recall.run(SCOPE, store, FakeHttp(route, recall_routes()), today(), "r")
            self.assertFalse(res.ok)
            self.assertEqual(len(calls), 2)
            self.assertEqual(res.sanity["attempts"], 2)
            self.assertTrue(any("新鲜度" in p or "少于" in p for p in res.problems))
            self.assertNotIn("cursor_date", store.state("cpsc_recall"))

    def test_fewer_than_five_recent_recalls_counts_as_a_bad_answer(self):
        few = copy.deepcopy(recalls()[:3])  # 合成：只回 3 条，日期都新
        route, calls = flaky_sanity([few, few])
        with TempEnv("2026-12-25T01:00:00Z") as tmp:
            res = cpsc_recall.run(SCOPE, Store(tmp), FakeHttp(route, recall_routes()), today(), "r")
            self.assertFalse(res.ok)
            self.assertEqual(len(calls), 2)
            self.assertTrue(any("少于 5" in p for p in res.problems))

    def test_good_first_answer_is_not_retried(self):
        route, calls = flaky_sanity([recalls()])
        with TempEnv("2026-12-25T01:00:00Z") as tmp:
            http = FakeHttp(route, recall_routes())
            res = cpsc_recall.run(SCOPE, Store(tmp), http, today(), "r")
            self.assertTrue(res.ok, res.problems)
            self.assertEqual(len(calls), 1)
            self.assertEqual(http.slept, [])


if __name__ == "__main__":
    unittest.main()
