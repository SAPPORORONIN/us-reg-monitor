"""CPSC 召回移出本仓库（JAX 2026-12-25 定案：召回提醒和统计交给 CPSC 召回看板项目，本仓库只管法规变化）。

data/ 里召回留下的历史（事件、快照、状态、健康记录）可能还在，这里用 tests/site_fixture.py 合成的同样形状的数据检查：
- 不再抓召回：没有召回适配器，run 默认只跑 fr,ecfr，要 recall 时直接报错说明原因；
- 召回历史进不了 issue、日历、看板；
- 健康 issue 不会因为召回来源消失而误开，也不会被 latest.json 里一条旧的召回失败记录卡住不关；看门狗不再查召回；
- 配置里再写回召回的键会报未知键。
"""
import importlib.util
import json
import unittest
from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path

from monitor import calendar as cal_mod
from monitor.adapters import federal_register
from monitor.cli import ADAPTERS, main as cli_main
from monitor.config import ConfigError, load_scope
from monitor.issues import health_state, publish
from monitor.store import RETIRED_SOURCES, Store
from monitor.util import read_json, today, utcnow
from monitor.watchdog import SOURCE_KEYS, watchdog_state

from .helpers import FakeGitHub, FakeHttp, TempEnv, fr_routes, fr_search_row
from .site_fixture import LEGACY_RECALL_ID, add_legacy_recall
from .test_config_docs import load_with

SCOPE = load_scope()
ROOT = Path(__file__).resolve().parent.parent


def dfr_rows(p):
    return [fr_search_row("2026-23435")] if p.get("conditions[docket_id]") == "CPSC-2023-0004" else []


def healthy(store, run_at="2026-12-25T01:00:00Z"):
    store.write_health([{"run_at": run_at, "run_id": f"{run_at}-{src}", "source": src, "ok": True, "records_seen": 1,
                         "problems": []} for src in ("federal_register", "ecfr")])


def legacy_store(tmp: Path) -> Store:
    """A data/ dir with the FR DFR (healthy run) plus the history the removed recall source left behind."""
    store = Store(tmp)
    federal_register.run(SCOPE, store, FakeHttp(fr_routes()), today(), "fr0")
    federal_register.run(SCOPE, store, FakeHttp(fr_routes(dfr_rows)), today(), "fr1")
    healthy(store)
    add_legacy_recall(tmp)
    return Store(tmp)  # fresh instance: no cached event ids


class NoRecallSource(unittest.TestCase):
    def test_no_recall_adapter(self):
        self.assertEqual(set(ADAPTERS), {"fr", "ecfr"})
        self.assertIsNone(importlib.util.find_spec("monitor.adapters.cpsc_recall"))
        self.assertEqual(RETIRED_SOURCES, {"cpsc_recall"})

    def test_run_refuses_recall_and_says_why(self):
        for sources in ("recall", "fr,recall", "fr,ecfr,recall"):
            err = StringIO()
            with redirect_stderr(err), self.assertRaises(SystemExit) as cm:
                cli_main(["run", "--sources", sources])
            self.assertEqual(cm.exception.code, 2)
            self.assertIn("2026-12-25", err.getvalue(), sources)
            self.assertIn("召回看板", err.getvalue(), sources)

    def test_default_sources_are_fr_and_ecfr(self):
        wf = (ROOT / ".github" / "workflows" / "monitor.yml").read_text(encoding="utf-8")
        self.assertIn('default: "fr,ecfr"', wf)
        self.assertIn('else list="fr"; fi', wf)
        mentions = [line.strip() for line in wf.splitlines() if "recall" in line.lower() or "召回" in line]
        self.assertEqual(len(mentions), 1, mentions)  # only the comment that says recalls were removed
        self.assertTrue(mentions[0].startswith("# CPSC 召回已于 2026-12-25 移除"), mentions)


class LegacyHistoryIsInert(unittest.TestCase):
    def test_events_of_the_removed_source_are_skipped(self):
        with TempEnv("2026-12-25T01:00:00Z") as tmp:
            store = legacy_store(tmp)
            on_disk = [json.loads(line) for line in (tmp / "events" / "2026-12.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertIn(f"{LEGACY_RECALL_ID}/published", [e["event_id"] for e in on_disk])
            self.assertNotIn(LEGACY_RECALL_ID, {e["record_id"] for e in store.iter_events()})
            self.assertFalse(store.has_event(f"{LEGACY_RECALL_ID}/published"))
            self.assertNotIn(LEGACY_RECALL_ID, cal_mod.record_severity(store))
            cal = cal_mod.build(store, today())
            self.assertNotIn(LEGACY_RECALL_ID, {e["record_id"] for e in cal["upcoming"] + cal["past_deadline_unconfirmed"]})

    def test_a_recent_p1_recall_event_opens_no_issue_and_issue_1_is_untouched(self):
        with TempEnv("2026-12-25T01:00:00Z") as tmp:
            store = legacy_store(tmp)
            gh = FakeGitHub()
            log = publish(store, cal_mod.build(store, today()), today(), health_state(store, utcnow()), client=gh)
            self.assertFalse([r for r in log if "cpsc-recall" in json.dumps(r)])
            self.assertEqual([i["title"] for i in gh.issues.values() if "召回" in i["title"]], [])
            dfr = [i for i in gh.issues.values() if "<!-- record: fr:2026-23435 -->" in i["body"]]
            self.assertEqual(len(dfr), 1)  # the FR rule still gets its one issue, nothing else
            self.assertEqual([i for i in gh.issues.values() if i not in dfr], [])


class HealthWithoutRecall(unittest.TestCase):
    def test_old_failed_recall_entry_neither_opens_nor_holds_the_health_issue(self):
        with TempEnv("2026-12-25T01:00:00Z") as tmp:
            store = legacy_store(tmp)  # latest.json now holds a failed, long-ago cpsc_recall entry
            self.assertIn("cpsc_recall", read_json(tmp / "health" / "latest.json"))
            health = health_state(store, utcnow())
            self.assertTrue(health["all_ok"], health["problems"])
            self.assertEqual(set(health["sources"]), {"federal_register", "ecfr"})
            gh = FakeGitHub()
            gh.create_issue("[health] 监测系统运行异常", "旧的健康 issue\n\n<!-- health -->", ["monitor", "health"])
            publish(store, cal_mod.build(store, today()), today(), health, client=gh)
            self.assertEqual(gh.issues[1]["state"], "closed")  # closed, not held open by the recall entry

    def test_next_run_drops_the_recall_entry_from_latest_json(self):
        with TempEnv("2026-12-25T01:00:00Z") as tmp:
            store = legacy_store(tmp)
            healthy(store, "2026-12-25T12:17:00Z")
            self.assertEqual(set(read_json(tmp / "health" / "latest.json")), {"federal_register", "ecfr"})

    def test_watchdog_no_longer_watches_recalls(self):
        self.assertEqual(set(SOURCE_KEYS), {"federal_register", "ecfr"})
        with TempEnv("2026-12-25T01:00:00Z") as tmp:
            store = legacy_store(tmp)  # recall: last success 2026-12-01, far past any threshold
            st = watchdog_state(store, SCOPE)
            self.assertEqual(st["problems"], {})
            self.assertTrue(st["all_ok"])


class ConfigWithoutRecall(unittest.TestCase):
    def test_recall_section_in_sources_is_an_unknown_key(self):
        with self.assertRaises(ConfigError):
            load_with(src_edit=lambda s: s + '\n[cpsc_recall]\nbase_url = "https://www.saferproducts.gov/RestWebServices/Recall"\n')

    def test_recall_keys_in_categories_are_unknown(self):
        for key in ('recall_product_types = ["Nightwear"]', 'strong_keywords = ["pajama"]', 'recall_type_tier = "B"',
                    'recall_title_keywords = ["bag"]'):
            with self.assertRaises(ConfigError, msg=key):
                load_with(lambda s, k=key: s.replace('[categories.apparel]\nlabel = "服装"', f'[categories.apparel]\nlabel = "服装"\n{k}'))

    def test_shipped_config_has_no_recall(self):
        for name in ("categories.toml", "sources.toml"):
            text = (ROOT / "scope" / name).read_text(encoding="utf-8")
            code = "\n".join(line.split("#", 1)[0] for line in text.splitlines())
            self.assertNotIn("recall", code, name)
            self.assertNotIn("saferproducts", code, name)


if __name__ == "__main__":
    unittest.main()
