"""批 3b：月度汇总（JAX 2026-12-25 07:30Z「按每月」：月初发，上月 P2 + 未来 90 天关键日期，没有内容就不发；P1 照旧即时开 issue）。

覆盖：只收上月新出现的 P2（P1、P3、别的月份、日历提醒都不收）；已作为评论发在 P1 issue 上的 P2 不重复列；首跑补历史和
「未归类」分组；未来 90 天日期里 P1 指向已有 issue；空月不发；同一个月只开一个 issue；预览不写记录；开 issue 失败记 error；
看门狗查每个到期月份的记录、开和关月度汇总健康 issue；工作流闸门和手动试跑默认只预览。全部用假的 GitHub，不连外网。
"""
import io
import json
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from monitor import cli
from monitor.config import ROOT, load_scope
from monitor.issues import HEALTH_MARKER, MONTHLY_MARKER, SUMMARY_HEALTH_MARKER, health_state, publish_health
from monitor.store import Store
from monitor.summary import build_summary, previous_month, run_summary, summary_body, summary_title
from monitor.util import append_jsonl, read_json, today, utcnow, write_json
from monitor.watchdog import publish_summary_health, summary_state

from .helpers import FakeGitHub, TempEnv

SCOPE = load_scope()
WF = ROOT / ".github" / "workflows"


def ev(event_id, severity, first_seen, *, adapter="federal_register", backfill=False, tier="B", rules=None, cats=None,
       title="Some Official Title", event_type="fr.notice", dates=None, related=None, status="published"):
    record_id = event_id.split("/")[0]
    return {"event_id": event_id, "record_id": record_id, "event_type": event_type, "severity": severity,
            "source": {"adapter": adapter, "native_id": record_id, "fetched_at": first_seen}, "first_seen_at": first_seen,
            "backfill": backfill, "type_label_zh": "通知", "title": title, "agency": ["CPSC"] if adapter != "ecfr" else [],
            "cfr_refs": [{"title": 16, "part": "1610"}], "docket_ids": ["CPSC-2099-0001"], "categories": cats if cats is not None else ["apparel"],
            "relevance": {"tier": tier, "rules_fired": rules or [], "explanation": "x"}, "dates": dates or {},
            "official_urls": {"html": f"https://www.federalregister.gov/d/{record_id}"}, "related": related or [],
            "status": status, "notes": []}


def fr_record(store, number, *, event_type="fr.final_rule", effective=None, comments_close=None, title="Rule Title"):
    rid = f"fr:{number}"
    store.upsert("federal_register", rid, {"event_type": event_type, "effective_on": effective, "comments_close_on": comments_close,
                                          "title": title, "agency_codes": ["CPSC"], "cfr_refs": [[16, "1610"]], "docket_ids": [],
                                          "html_url": f"https://www.federalregister.gov/d/{number}", "publication_date": "2026-12-01"})
    return rid


def seed(store):
    store.add_events([
        ev("fr:2099-0001/published", "P2", "2026-12-10T00:00:00Z", title="Normal P2"),
        ev("fr:2099-0002/published", "P2", "2026-12-25T04:39:21Z", backfill=True, title="Backfill P2"),
        ev("fr:2099-0003/published", "P2", "2026-12-11T00:00:00Z", tier="C", cats=[], title="Unclassified P2",
           rules=[{"rule": "R3_cpsc_rule_unmatched"}]),
        ev("fr:2099-0004/published", "P1", "2026-12-12T00:00:00Z", title="P1 goes to its own issue"),
        ev("fr:2099-0005/published", "P3", "2026-12-12T00:00:00Z", title="P3 stays in data"),
        ev("fr:2099-0006/published", "P2", "2027-01-02T00:00:00Z", title="Next month P2"),
        ev("fr:2099-0007/published", "P2", "2026-11-30T23:59:59Z", title="Previous month P2"),
        ev("ecfr:16/1610.1/section_amended:2026-12-20", "P2", "2026-12-21T00:00:00Z", adapter="ecfr", title="§ 1610.1 eCFR change",
           related=["fr:2099-0004"]),
    ])


class Build(unittest.TestCase):
    def test_only_last_months_p2(self):
        with TempEnv("2027-01-01T03:23:00Z") as tmp:
            store = Store(tmp)
            seed(store)
            s = build_summary(store, "2026-12", today())
            ids = [r["event_id"] for r in s["p2"]]
            self.assertEqual(sorted(ids), sorted(["fr:2099-0001/published", "fr:2099-0002/published", "fr:2099-0003/published",
                                                  "ecfr:16/1610.1/section_amended:2026-12-20"]))
            self.assertEqual(ids[-1], "fr:2099-0002/published")  # first-run history last
            self.assertFalse(s["empty"])

    def test_p2_already_sent_as_comment_is_not_listed_again(self):
        with TempEnv("2027-01-01T03:23:00Z") as tmp:
            store = Store(tmp)
            seed(store)
            append_jsonl(store.root / "outbox" / "published.jsonl",
                         [{"event_id": "ecfr:16/1610.1/section_amended:2026-12-20", "action": "comment", "issue": 7,
                           "record_id": "fr:2099-0004"}])
            s = build_summary(store, "2026-12", today())
            self.assertNotIn("ecfr:16/1610.1/section_amended:2026-12-20", [r["event_id"] for r in s["p2"]])
            self.assertEqual([(r["event_id"], r["issue"]) for r in s["p2_already_on_issue"]],
                             [("ecfr:16/1610.1/section_amended:2026-12-20", 7)])
            body = summary_body(s)
            self.assertIn("已作为评论发在对应 P1 规则的 issue 上", body)
            self.assertIn("#7", body)

    def test_calendar_dates_point_to_existing_issue(self):
        with TempEnv("2027-01-01T03:23:00Z") as tmp:
            store = Store(tmp)
            p1 = fr_record(store, "2099-0010", effective="2027-02-13", title="P1 rule with an issue")
            p2 = fr_record(store, "2099-0011", event_type="fr.proposed_rule", comments_close="2027-02-01", title="P2 proposal")
            store.add_events([ev(f"{p1}/published", "P1", "2026-11-18T00:00:00Z"),
                              ev(f"{p2}/published", "P2", "2026-11-20T00:00:00Z")])
            append_jsonl(store.root / "outbox" / "published.jsonl",
                         [{"event_id": f"{p1}/published", "action": "create", "issue": 1, "record_id": p1}])
            s = build_summary(store, "2026-12", today())
            self.assertEqual(s["p2"], [])  # both events are from November
            self.assertEqual({e["record_id"]: e["issue"] for e in s["upcoming"]}, {p1: 1, p2: None})
            self.assertFalse(s["empty"])  # key dates ahead are content
            body = summary_body(s)
            self.assertIn("已有 issue #1", body)
            self.assertIn("P2 记录，不开 issue", body)

    def test_body_title_and_marker(self):
        with TempEnv("2027-01-01T03:23:00Z") as tmp:
            store = Store(tmp)
            seed(store)
            s = build_summary(store, "2026-12", today())
            body, title = summary_body(s), summary_title(s)
            self.assertTrue(title.startswith("[月度汇总] 2026-12：上月 P2 4 条"))
            self.assertTrue(body.rstrip().endswith(MONTHLY_MARKER.format("2026-12")))
            for text in ("官方英文标题：Normal P2", "### 未归类", "### 首跑补入的历史记录（1 条）", "https://www.federalregister.gov/d/fr:2099-0001"):
                self.assertIn(text, body)
            for text in ("P1 goes to its own issue", "P3 stays in data", "Next month P2", "Previous month P2"):
                self.assertNotIn(text, body)
            self.assertNotIn("<!-- record:", body)  # must never look like a monitoring issue
            self.assertNotIn(HEALTH_MARKER, body)

    def test_previous_month(self):
        import datetime as dt
        self.assertEqual(previous_month(dt.date(2027, 1, 1)), "2026-12")
        self.assertEqual(previous_month(dt.date(2027, 3, 31)), "2027-02")


class Publish(unittest.TestCase):
    def test_creates_once_then_exists(self):
        with TempEnv("2027-01-01T03:23:00Z") as tmp:
            store = Store(tmp)
            seed(store)
            gh = FakeGitHub()
            out = run_summary(store, "2026-12", today(), client=gh, issues_enabled=True)
            self.assertEqual((out["status"], out["issue"]), ("created", 1))
            self.assertEqual(sorted(gh.issues[1]["labels"]), ["monitor", "summary"])
            self.assertEqual(read_json(store.root / "summary" / "2026-12.json")["status"], "created")
            again = run_summary(store, "2026-12", today(), client=gh, issues_enabled=True)
            self.assertEqual((again["status"], again["issue"]), ("exists", 1))
            self.assertEqual(len(gh.issues), 1)

    def test_summary_issue_is_not_taken_for_a_record_or_health_issue(self):
        with TempEnv("2027-01-01T03:23:00Z") as tmp:
            store = Store(tmp)
            seed(store)
            gh = FakeGitHub()
            run_summary(store, "2026-12", today(), client=gh, issues_enabled=True)
            self.assertEqual(sorted(gh.find_issues()), ["__monthly__:2026-12"])

    def test_empty_month_sends_nothing(self):
        with TempEnv("2027-02-01T03:23:00Z") as tmp:
            store = Store(tmp)
            gh = FakeGitHub()
            out = run_summary(store, "2027-01", today(), client=gh, preview_dir=Path(tmp) / "pv", issues_enabled=True)
            self.assertEqual(out["status"], "skipped_empty")
            self.assertEqual(gh.issues, {})
            self.assertEqual(read_json(store.root / "summary" / "2027-01.json")["status"], "skipped_empty")
            self.assertIn("空月，不会发", (Path(tmp) / "pv" / "monthly-2027-01.md").read_text(encoding="utf-8"))

    def test_preview_records_nothing(self):
        with TempEnv("2027-01-01T03:23:00Z") as tmp:
            store = Store(tmp)
            seed(store)
            out = run_summary(store, "2026-12", today(), client=None, preview_dir=Path(tmp) / "pv", record=False)
            self.assertEqual(out["status"], "preview")
            self.assertFalse((store.root / "summary").exists())
            self.assertTrue((Path(tmp) / "pv" / "monthly-2026-12.md").exists())

    def test_publish_with_issues_disabled_is_recorded_as_preview(self):
        with TempEnv("2027-01-01T03:23:00Z") as tmp:
            store = Store(tmp)
            seed(store)
            out = run_summary(store, "2026-12", today(), client=None, record=True, issues_enabled=False)
            self.assertEqual(out["status"], "preview_issues_disabled")

    def test_github_error_is_recorded_and_the_command_fails(self):
        class Broken(FakeGitHub):
            def create_issue(self, *a):
                raise RuntimeError("422 Unprocessable")
        with TempEnv("2027-01-01T03:23:00Z") as tmp:
            store = Store(tmp)
            seed(store)
            with mock.patch.object(cli, "client_from_env", return_value=Broken()), redirect_stdout(io.StringIO()):
                code = cli.main(["--data-dir", str(tmp), "summary", "--mode", "publish", "--preview-dir", str(Path(tmp) / "pv")])
            self.assertEqual(code, 1)
            rec = read_json(store.root / "summary" / "2026-12.json")
            self.assertEqual(rec["status"], "error")
            self.assertIn("422", rec["error"])

    def test_created_record_is_not_overwritten_by_a_later_preview_only_run(self):
        with TempEnv("2027-01-01T03:23:00Z") as tmp:
            store = Store(tmp)
            seed(store)
            run_summary(store, "2026-12", today(), client=FakeGitHub(), issues_enabled=True)
            out = run_summary(store, "2026-12", today(), client=None, record=True, issues_enabled=False)
            self.assertTrue(out.get("kept_previous_record"))
            self.assertEqual(read_json(store.root / "summary" / "2026-12.json")["status"], "created")

    def test_cli_preview_by_default_and_rejects_unfinished_month(self):
        with TempEnv("2027-01-01T03:23:00Z") as tmp:
            Store(tmp)
            gh = FakeGitHub()
            with mock.patch.object(cli, "client_from_env", return_value=gh), redirect_stdout(io.StringIO()):
                self.assertEqual(cli.main(["--data-dir", str(tmp), "summary", "--preview-dir", str(Path(tmp) / "pv")]), 0)
            self.assertEqual(gh.issues, {})
            self.assertFalse((Path(tmp) / "summary").exists())
            with redirect_stdout(io.StringIO()), mock.patch("sys.stderr", io.StringIO()):
                with self.assertRaises(SystemExit):
                    cli.main(["--data-dir", str(tmp), "summary", "--month", "2027-01"])
                with self.assertRaises(SystemExit):
                    cli.main(["--data-dir", str(tmp), "summary", "--month", "2026-13"])

    def test_repo_data_december_includes_the_four_ecfr_tce_changes(self):
        """仓库里的真实数据：2027-01-01 那次会汇总 12 月，包括 12-29 eCFR 抓到的 40 CFR 751 四条 P2。"""
        with TempEnv("2027-01-01T03:23:00Z"):
            s = build_summary(Store(ROOT / "data"), "2026-12", today())
        ecfr = sorted(r["record_id"] for r in s["p2"] if r["adapter"] == "ecfr")
        for sec in ("751.305", "751.307", "751.313", "751.321"):
            self.assertIn(f"ecfr:40/{sec}", ecfr)


class WatchdogSummary(unittest.TestCase):
    def test_not_due_yet(self):
        with TempEnv("2027-01-02T23:00:00Z") as tmp:
            st = summary_state(Store(tmp), SCOPE)
            self.assertTrue(st["ok"])
            self.assertEqual(st["months_checked"], [])

    def test_missing_record_after_grace_is_a_problem(self):
        with TempEnv("2027-01-03T00:00:00Z") as tmp:
            st = summary_state(Store(tmp), SCOPE)
            self.assertFalse(st["ok"])
            self.assertEqual(st["months_checked"], ["2026-12"])
            self.assertIn("2026-12", st["problems"][0])

    def test_error_record_is_a_problem_done_records_are_fine(self):
        with TempEnv("2027-01-03T06:53:00Z") as tmp:
            store = Store(tmp)
            write_json(store.root / "summary" / "2026-12.json", {"status": "error", "error": "boom", "run_at": "x"})
            self.assertFalse(summary_state(store, SCOPE)["ok"])
            for status in ("created", "exists", "skipped_empty"):
                write_json(store.root / "summary" / "2026-12.json", {"status": status})
                self.assertTrue(summary_state(store, SCOPE)["ok"], status)
            write_json(store.root / "summary" / "2026-12.json", {"status": "preview_issues_disabled"})
            st = summary_state(store, SCOPE)
            self.assertTrue(st["ok"])
            self.assertTrue(st["warnings"])

    def test_every_due_month_is_checked(self):
        with TempEnv("2027-03-05T00:00:00Z") as tmp:
            store = Store(tmp)
            write_json(store.root / "summary" / "2026-12.json", {"status": "created"})
            write_json(store.root / "summary" / "2027-02.json", {"status": "created"})
            st = summary_state(store, SCOPE)
            self.assertEqual(st["months_checked"], ["2026-12", "2027-01", "2027-02"])
            self.assertEqual(len(st["problems"]), 1)
            self.assertIn("2027-01", st["problems"][0])

    def test_summary_health_issue_open_close_and_separate_from_monitor_health(self):
        with TempEnv("2027-01-03T06:53:00Z") as tmp:
            store = Store(tmp)
            gh = FakeGitHub()
            bad = summary_state(store, SCOPE)
            self.assertEqual(publish_summary_health(gh, bad)[0]["summary_health"], "created")
            it = gh.issues[1]
            self.assertIn(SUMMARY_HEALTH_MARKER, it["body"])
            self.assertEqual(sorted(it["labels"]), ["health", "monitor"])
            found = gh.find_issues()
            self.assertIn("__summary_health__", found)
            self.assertNotIn("__health__", found)
            # the monitor closing its own health issue (all sources fine) must not touch this one
            store.write_health([{"run_at": "2027-01-03T06:50:00Z", "run_id": "r-fr", "source": "federal_register", "ok": True,
                                 "records_seen": 1, "problems": []},
                                {"run_at": "2027-01-03T06:50:00Z", "run_id": "r-ecfr", "source": "ecfr", "ok": True,
                                 "records_seen": 1, "problems": []}])
            publish_health(gh, found.get("__health__"), health_state(store, utcnow()))
            self.assertEqual(it["state"], "open")
            self.assertEqual(publish_summary_health(gh, bad)[0]["summary_health"], "commented")
            write_json(store.root / "summary" / "2026-12.json", {"status": "created"})
            self.assertEqual(publish_summary_health(gh, summary_state(store, SCOPE))[0]["summary_health"], "closed")
            self.assertEqual(it["state"], "closed")


class Config(unittest.TestCase):
    def test_summary_section_is_validated(self):
        import copy
        import tomllib
        from monitor.config import ConfigError, _check_sources
        src = tomllib.loads((ROOT / "scope" / "sources.toml").read_text(encoding="utf-8"))
        self.assertEqual(src["summary"]["first_month"], "2026-12")
        for bad in ({"first_month": "2026-13"}, {"first_month": "2026-12", "grace_hours": 0}, {"first_month": "2026-12", "typo": 1}):
            s2 = copy.deepcopy(src)
            s2["summary"] = bad
            with self.assertRaises(ConfigError):
                _check_sources(s2)


class Workflow(unittest.TestCase):
    def test_summary_workflow(self):
        s = (WF / "summary.yml").read_text(encoding="utf-8")
        self.assertIn("if: github.ref == 'refs/heads/main' && vars.MONITOR_ENABLED == 'true'", s)
        self.assertIn('cron: "23 3 1 * *"', s)
        self.assertIn("workflow_dispatch:", s)
        dispatch = s[s.index("workflow_dispatch:"):s.index("\npermissions:")]
        self.assertRegex(dispatch, r"options: \[preview, publish\]\s+default: preview")  # a manual trial opens nothing
        self.assertIn('mode="publish"', s)  # the scheduled run is the real one
        self.assertIn("python -m monitor summary --mode", s)
        self.assertIn("ISSUES_ENABLED: ${{ vars.ISSUES_ENABLED }}", s)
        self.assertIn("git add data/summary", s)
        self.assertNotIn("git add data calendar", s)
        self.assertIn("steps.run.outputs.mode == 'publish'", s)
        self.assertIn("group: summary", s)  # own group: never cancels a queued monitor run
        self.assertIn("steps.run.outputs.code != '0'", s)

    def test_existing_schedules_unchanged(self):
        self.assertIn('cron: "17 0,12 * * *"', (WF / "monitor.yml").read_text(encoding="utf-8"))
        self.assertIn('cron: "37 1 * * *"', (WF / "monitor.yml").read_text(encoding="utf-8"))
        self.assertIn('cron: "53 6 * * *"', (WF / "watchdog.yml").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
