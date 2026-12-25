"""批 3a 第 1 步：健康记录补结构化重试次数（看板「每天重试次数」用）。

- http.py 每次运行数一下自己的重试次数（HTTP 429/5xx、断流、HTML 验证页），写进运行记录 http_retries。
- 召回三个请求（业务查询、合理性查询、金丝雀）各记 attempts，写进运行记录 query_attempts。
- 旧运行记录没有这两个字段：retries_of 返回 None，看板显示「未记录」，不报错。
全部用假的网络层，不连外网。
"""
import unittest

from monitor.adapters import cpsc_recall
from monitor.adapters.base import RunResult, retries_of
from monitor.config import load_scope
from monitor.store import Store
from monitor.util import today

from .helpers import FakeHttp, TempEnv, recall_routes, recalls
from .test_ops import Resp, client, http_error
from .test_recall_sanity_retry import ERROR_ROW, canary_row, flaky

SCOPE = load_scope()


class HttpRetryCount(unittest.TestCase):
    def test_503_once_then_success_counts_one_retry(self):
        c, _ = client(http_error(503), Resp(b'{"ok": 1}'))
        self.assertEqual(c.get_json("https://x.test/a"), {"ok": 1})
        self.assertEqual(c.retries_done, 1)
        row = RunResult("federal_register", "r").health_row(c)
        self.assertEqual(row["http_retries"], 1)
        self.assertEqual(retries_of(row), 1)

    def test_no_retry_counts_zero(self):
        c, _ = client(Resp(b'{"ok": 1}'))
        c.get_json("https://x.test/a")
        self.assertEqual(c.retries_done, 0)
        self.assertEqual(RunResult("ecfr", "r").health_row(c)["http_retries"], 0)

    def test_html_page_retry_in_get_text_is_counted(self):
        page = b"<!DOCTYPE html><html><body>verify</body></html>"
        c, _ = client(Resp(page), Resp(b"<?xml version='1.0'?><x/>"))
        c.get_text("https://www.ecfr.gov/api/versioner/v1/full/x.xml")
        self.assertEqual(c.retries_done, 1)


class RecallAttempts(unittest.TestCase):
    def test_error_row_once_then_success_records_attempts_2(self):
        good = {"business": recalls(), "sanity": recalls(), "canary": canary_row()}
        for kind in ("business", "sanity", "canary"):
            with self.subTest(kind), TempEnv("2026-12-25T01:00:00Z") as tmp:
                route, _ = flaky(kind, [ERROR_ROW, good[kind]])
                http = FakeHttp(route, recall_routes())
                res = cpsc_recall.run(SCOPE, Store(tmp), http, today(), "r")
                self.assertTrue(res.ok, res.problems)
                expected = {"business": 1, "sanity": 1, "canary": 1, kind: 2}
                self.assertEqual(res.query_attempts, expected)
                row = res.health_row(http)
                self.assertEqual(row["query_attempts"], expected)
                # FakeHttp has no retry counter: the HTTP part is not recorded, the query retries still are
                self.assertNotIn("http_retries", row)
                self.assertEqual(retries_of(row), 1)

    def test_clean_run_records_attempts_1_each(self):
        with TempEnv("2026-12-25T01:00:00Z") as tmp:
            res = cpsc_recall.run(SCOPE, Store(tmp), FakeHttp(recall_routes()), today(), "r")
            self.assertEqual(res.query_attempts, {"business": 1, "sanity": 1, "canary": 1})


class OldRecords(unittest.TestCase):
    def test_old_row_without_fields_is_not_recorded_not_an_error(self):
        old = {"source": "federal_register", "ok": True, "http_calls": 50, "http_errors": []}
        self.assertIsNone(retries_of(old))
        old_recall = {"source": "cpsc_recall", "ok": True, "sanity": {"attempts": 2}}
        self.assertIsNone(retries_of(old_recall))

    def test_new_row_sums_http_and_query_retries(self):
        row = {"http_retries": 2, "query_attempts": {"business": 1, "sanity": 3, "canary": 1}}
        self.assertEqual(retries_of(row), 4)


if __name__ == "__main__":
    unittest.main()
