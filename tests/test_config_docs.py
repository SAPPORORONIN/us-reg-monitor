"""第 5 步：配置校验、FR 金丝雀、schema 覆盖 eCFR 和提醒事件。

配置用例都是在临时目录里改 scope/*.toml 的副本，仓库里的配置文件不改。
"""
import copy
import tempfile
import unittest
from pathlib import Path

from monitor import calendar as cal_mod
from monitor.adapters import ecfr, federal_register
from monitor.config import ConfigError, load_scope
from monitor.store import Store
from monitor.util import today

from .helpers import ECFR_FULL, FakeHttp, TempEnv, ecfr_routes, fr_doc, fr_routes, fr_search_row, scope_with_canary
from .test_schema import check

SRC = Path(__file__).resolve().parent.parent / "scope"
SCOPE = load_scope()


def load_with(cat_edit=None, src_edit=None):
    with tempfile.TemporaryDirectory() as tmp:
        cats = (SRC / "categories.toml").read_text(encoding="utf-8")
        srcs = (SRC / "sources.toml").read_text(encoding="utf-8")
        (Path(tmp) / "categories.toml").write_text(cat_edit(cats) if cat_edit else cats, encoding="utf-8")
        (Path(tmp) / "sources.toml").write_text(src_edit(srcs) if src_edit else srcs, encoding="utf-8")
        return load_scope(Path(tmp))


class ConfigValidation(unittest.TestCase):
    def test_current_config_loads(self):
        load_with()

    def test_misspelled_key_is_rejected(self):
        with self.assertRaises(ConfigError):  # "keyword" instead of "keywords": the whole list would silently vanish
            load_with(lambda s: s.replace('[categories.apparel]\nlabel = "服装"', '[categories.apparel]\nlabel = "服装"\nkeyword = ["x"]'))
        with self.assertRaises(ConfigError):
            load_with(lambda s: s.replace("{ title = 16, part = 1610,", "{ titel = 16, title = 16, part = 1610,"))
        with self.assertRaises(ConfigError):
            load_with(src_edit=lambda s: s.replace("backfill_days = 90", "backfill_days = 90\nbackfil_days = 30"))
        with self.assertRaises(ConfigError):
            load_with(lambda s: s + '\n[exclusion]\nkeywords = ["x"]\n')

    def test_applies_to_and_states(self):
        with self.assertRaises(ConfigError):
            load_with(lambda s: s.replace('applies_to = ["apparel",', 'applies_to = ["shoes", "apparel",'))
        with self.assertRaises(ConfigError):
            load_with(lambda s: s.replace('"CA", "NY"]', '"CA", "XX"]'))

    def test_fr_list_errors_are_config_errors(self):
        with self.assertRaises(ConfigError):
            load_with(lambda s: s.replace('event_type = "fr.list_update"\n', ''))
        with self.assertRaises(ConfigError):
            load_with(lambda s: s.replace('title_regex = "(?=', 'title_regex = "((?='))
        with self.assertRaises(ConfigError):
            load_with(lambda s: s.replace('event_type = "fr.list_update"', 'event_type = "fr.listupdate"'))

    def test_sources_checks(self):
        with self.assertRaises(ConfigError):  # duplicate query id
            load_with(src_edit=lambda s: s.replace('id = "ftc_all"', 'id = "cpsc_all"'))
        with self.assertRaises(ConfigError):
            load_with(src_edit=lambda s: s.replace("backfill_days = 90", "backfill_days = -1"))
        with self.assertRaises(ConfigError):
            load_with(src_edit=lambda s: s.replace('FTC = "federal-trade-commission"', 'FTC = "Federal Trade Commission"'))


class FrCanary(unittest.TestCase):
    def _run(self, canary):
        rows = lambda p: [fr_search_row("2026-23435")] if p.get("conditions[docket_id]") == "CPSC-2023-0004" else []
        with TempEnv("2026-12-25T01:00:00Z") as tmp:
            return federal_register.run(SCOPE, Store(tmp), FakeHttp(fr_routes(rows, canary=canary)), today(), "r")

    def test_canary_checks_comment_deadline_docket_and_agency(self):
        self.assertTrue(self._run(None).canary["ok"])
        for key, value in (("comments_close_on", "2026-12-19"), ("docket_ids", ["CPSC-2023-0004"]),
                           ("agencies", [{"slug": "federal-trade-commission"}])):
            c = copy.deepcopy(fr_doc("2026-23435"))
            c[key] = value  # 合成：来源改版或改写字段
            res = self._run(c)
            self.assertFalse(res.canary["ok"], key)


class SchemaCoverage(unittest.TestCase):
    def test_ecfr_and_reminder_events_match_schema(self):
        with TempEnv("2026-11-17T12:00:00Z") as tmp:
            env = TempEnv.current
            store = Store(tmp)
            env.set_now("2026-11-18T12:00:00Z")
            rows = lambda p: [fr_search_row("2026-23435")] if p.get("conditions[docket_id]") == "CPSC-2023-0004" else []
            federal_register.run(SCOPE, store, FakeHttp(fr_routes(rows)), today(), "fr")
            env.set_now("2026-11-17T12:00:00Z")
            ecfr.run(scope_with_canary("2024-01-01"), store, FakeHttp(ecfr_routes("2026-11-17", ECFR_FULL, up_to_date_as_of="2026-11-15")), today(), "e0")
            env.set_now("2026-11-19T12:00:00Z")
            evs = ecfr.run(SCOPE, store, FakeHttp(ecfr_routes("2026-11-18", ECFR_FULL, up_to_date_as_of="2026-11-18")), today(), "e1").events
            env.set_now("2027-02-16T12:00:00Z")
            evs += ecfr.run(SCOPE, store, FakeHttp(ecfr_routes("2026-11-18", ECFR_FULL, up_to_date_as_of="2027-02-15")), today(), "e2").events
            env.set_now("2026-12-01T12:00:00Z")
            evs += cal_mod.reminder_events(store, cal_mod.build(store, today()))
            types = {e["event_type"] for e in evs}
            self.assertTrue({"ecfr.pending_amendment_noted", "ecfr.expected_change_missing"} <= types, types)
            self.assertTrue(any(t.startswith("date.") for t in types), types)
            for ev in evs:
                self.assertEqual(check(ev), [], ev["event_id"])


if __name__ == "__main__":
    unittest.main()
