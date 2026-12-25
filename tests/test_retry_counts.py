"""批 3a 第 1 步：健康记录补结构化重试次数（看板「每天重试次数」用）。

- http.py 每次运行数一下自己的重试次数（HTTP 429/5xx、断流、HTML 验证页），写进运行记录 http_retries。
- 旧运行记录没有这个字段：retries_of 返回 None，看板显示「未记录」，不报错。
（召回请求各自的 attempts / query_attempts 随召回来源在 2026-12-25 移除。）
全部用假的网络层，不连外网。
"""
import unittest

from monitor.adapters.base import RunResult, retries_of
from monitor.config import load_scope

from .test_ops import Resp, client, http_error

SCOPE = load_scope()


class FakeHttpNoCounter:
    calls = []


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


class OldRecords(unittest.TestCase):
    def test_old_row_without_fields_is_not_recorded_not_an_error(self):
        old = {"source": "federal_register", "ok": True, "http_calls": 50, "http_errors": []}
        self.assertIsNone(retries_of(old))

    def test_new_row_counts_http_retries_only(self):
        self.assertEqual(retries_of({"http_retries": 2}), 2)
        # query_attempts only ever came from the removed recall source; it no longer adds anything
        self.assertEqual(retries_of({"http_retries": 2, "query_attempts": {"business": 3}}), 2)
        self.assertIsNone(retries_of({"query_attempts": {"business": 3}}))

    def test_run_result_has_no_recall_fields(self):
        row = RunResult("federal_register", "r").health_row(FakeHttpNoCounter())
        self.assertNotIn("query_attempts", row)


if __name__ == "__main__":
    unittest.main()
