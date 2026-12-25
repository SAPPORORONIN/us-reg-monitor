"""批 2 JAX 加的一条，以及复核查明的真实原因：召回合理性查询判失败时（0 条、最新发布日超阈值、或条数少于 5）最多重试 3 次（间隔 2/5/10 秒），4 次都不通过才判失败（JAX 2026-12-25 定）。

saferproducts.gov 偶尔只返回 1 条旧记录（2026-12-25 本开发环境预览时出现两次，单独重跑即正常）。不重试时新鲜度检查会
判失败、开健康 issue，下轮再自动关，白白刷通知。

复核查明：那「1 条」其实是接口返回的错误行（HTTP 200，RecallID 0，Title「Error retrieving Recalls: The underlying
provider failed on Open.」，LastPublishDate 为空）。fixtures/recall/error-row-2026-12-25.json 是 2026-12-25 原样取回的
这一行。三个召回请求（业务查询、合理性查询、金丝雀）碰到它都最多重试 3 次（间隔 2/5/10 秒，JAX 定），4 次都是错误行才判失败，失败信息写明
「接口返回错误行」，业务查询的错误行不进字段契约隔离。带「合成」字样的用例改的是官方原始响应的副本。
"""
import copy
import unittest

from monitor.adapters import cpsc_recall
from monitor.config import load_scope
from monitor.store import Store
from monitor.util import today

from .helpers import FIX, FakeHttp, TempEnv, recall_routes, recalls

import json

ERROR_ROW = json.loads((FIX / "recall" / "error-row-2026-12-25.json").read_text(encoding="utf-8"))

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


DELAYS = SCOPE.sources["cpsc_recall"]["retry_delays_seconds"]


class SanityRetry(unittest.TestCase):
    def test_one_bad_answer_then_a_good_one_is_not_a_failure(self):
        route, calls = flaky_sanity([one_old_record(), recalls()])
        with TempEnv("2026-12-25T01:00:00Z") as tmp:
            http = FakeHttp(route, recall_routes())
            res = cpsc_recall.run(SCOPE, Store(tmp), http, today(), "r")
            self.assertTrue(res.ok, res.problems)
            self.assertEqual(len(calls), 2)
            self.assertEqual(http.slept, [2])
            self.assertEqual(res.sanity["attempts"], 2)
            self.assertTrue(any("重试" in w for w in res.warnings))
            self.assertTrue(res.freshness["ok"])

    def test_four_bad_answers_fail(self):
        route, calls = flaky_sanity([one_old_record()] * 4)
        with TempEnv("2026-12-25T01:00:00Z") as tmp:
            store = Store(tmp)
            res = cpsc_recall.run(SCOPE, store, FakeHttp(route, recall_routes()), today(), "r")
            self.assertFalse(res.ok)
            self.assertEqual(len(calls), 4)
            self.assertEqual(res.sanity["attempts"], 4)
            self.assertTrue(any("新鲜度" in p or "少于" in p for p in res.problems))
            self.assertNotIn("cursor_date", store.state("cpsc_recall"))

    def test_fewer_than_five_recent_recalls_counts_as_a_bad_answer(self):
        few = copy.deepcopy(recalls()[:3])  # 合成：只回 3 条，日期都新
        route, calls = flaky_sanity([few] * 4)
        with TempEnv("2026-12-25T01:00:00Z") as tmp:
            res = cpsc_recall.run(SCOPE, Store(tmp), FakeHttp(route, recall_routes()), today(), "r")
            self.assertFalse(res.ok)
            self.assertEqual(len(calls), 4)
            self.assertTrue(any("少于 5" in p for p in res.problems))

    def test_good_first_answer_is_not_retried(self):
        route, calls = flaky_sanity([recalls()])
        with TempEnv("2026-12-25T01:00:00Z") as tmp:
            http = FakeHttp(route, recall_routes())
            res = cpsc_recall.run(SCOPE, Store(tmp), http, today(), "r")
            self.assertTrue(res.ok, res.problems)
            self.assertEqual(len(calls), 1)
            self.assertEqual(http.slept, [])


def flaky(kind, answers):
    """Serve one kind of recall request ('business' | 'sanity' | 'canary') from `answers` in turn."""
    calls = []

    def route(path, p):
        if not path.startswith("www.saferproducts.gov/RestWebServices/Recall"):
            return None
        k = "canary" if "RecallNumber" in p else "sanity" if "RecallDateStart" in p else "business"
        if k != kind:
            return None
        calls.append(1)
        a = answers[min(len(calls), len(answers)) - 1]
        return a() if callable(a) else a
    return route, calls


def canary_row():
    return [r for r in recalls() if r["RecallNumber"] == "27147"]


class ErrorRow(unittest.TestCase):
    def test_error_row_fixture_is_the_official_shape(self):
        self.assertEqual(len(ERROR_ROW), 1)
        self.assertEqual(ERROR_ROW[0]["RecallID"], 0)
        self.assertTrue(ERROR_ROW[0]["Title"].startswith("Error retrieving Recalls"))
        self.assertIsNone(ERROR_ROW[0]["LastPublishDate"])
        self.assertTrue(cpsc_recall.is_error_response(ERROR_ROW))
        self.assertFalse(cpsc_recall.is_error_response(recalls()))

    def test_delays_are_2_5_10_seconds(self):
        self.assertEqual(DELAYS, [2, 5, 10])  # JAX 2026-12-25：最多重试 3 次，间隔递增

    def test_each_request_succeeds_after_error_rows_within_three_retries(self):
        good = {"business": recalls(), "sanity": recalls(), "canary": canary_row()}
        for kind in ("business", "sanity", "canary"):
            with self.subTest(kind), TempEnv("2026-12-25T01:00:00Z") as tmp:
                route, calls = flaky(kind, [ERROR_ROW, ERROR_ROW, ERROR_ROW, good[kind]])
                http = FakeHttp(route, recall_routes())
                res = cpsc_recall.run(SCOPE, Store(tmp), http, today(), "r")
                self.assertTrue(res.ok, res.problems)
                self.assertEqual(len(calls), 4)
                self.assertEqual(http.slept, [2, 5, 10])
                self.assertTrue(any("接口返回错误行" in w for w in res.warnings))

    def test_error_row_recognised_by_recall_id_or_by_title_alone(self):
        by_id = [dict(ERROR_ROW[0], Title="something else")]
        by_title = [dict(ERROR_ROW[0], RecallID=11111)]
        self.assertTrue(cpsc_recall.is_error_response(by_id))
        self.assertTrue(cpsc_recall.is_error_response(by_title))

    def test_four_error_rows_fail_with_a_clear_message_and_no_contract_quarantine(self):
        for kind in ("business", "sanity", "canary"):
            with self.subTest(kind), TempEnv("2026-12-25T01:00:00Z") as tmp:
                store = Store(tmp)
                route, calls = flaky(kind, [ERROR_ROW] * 4)
                res = cpsc_recall.run(SCOPE, store, FakeHttp(route, recall_routes()), today(), "r")
                self.assertFalse(res.ok)
                self.assertEqual(len(calls), 4)
                self.assertTrue(any("接口返回错误行" in p for p in res.problems), res.problems)
                self.assertFalse(any("字段契约" in p for p in res.problems), res.problems)
                self.assertNotIn("cursor_date", store.state("cpsc_recall"))
                if kind == "business":
                    self.assertIsNone(res.quarantined)
                    self.assertEqual(list(store.iter_latest("cpsc_recall")), [])


if __name__ == "__main__":
    unittest.main()
