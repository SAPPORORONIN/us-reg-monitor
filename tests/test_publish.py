"""第 3 步：issue 发布。eCFR 转投 FR issue 用目标 marker、不重复建 issue；评论按事件 ID 回查去重；
一条坏事件不堵队列；提醒 ID 带日期；补历史只要有未来日期就开 issue，不限 90 天、不受 14 天窗口影响。

带「合成」字样的用例是在官方原始响应副本上改出来的，fixture 文件本身不改。
"""
import copy
import shutil
import unittest

from monitor import calendar as cal_mod
from monitor.adapters import ecfr, federal_register
from monitor.config import load_scope
from monitor.events import make_event
from monitor.issues import health_state, issue_body, issue_title, publish
from monitor.store import Store
from monitor.util import today, utcnow

from .helpers import ECFR_FULL, FakeGitHub, FakeHttp, TempEnv, ecfr_routes, fr_routes, fr_search_row, scope_with_canary

SCOPE = load_scope()


def docket_rows(*rows):
    return lambda p: list(rows) if p.get("conditions[docket_id]") == "CPSC-2023-0004" else []


def docket_and_uflpa(dfr_row):
    """The DFR on the watched docket plus the UFLPA entity list notice 2026-15628 (P1 list update, no key dates)."""
    def rows(p):
        if p.get("conditions[docket_id]") == "CPSC-2023-0004":
            return [dfr_row]
        if p.get("conditions[agencies][]") == "homeland-security-department":
            return [fr_search_row("2026-15628")]
        return []
    return rows


def final_rule_far_future():
    """合成：同一份 FR 文件改成终版规则、2027-09-01 生效（90 天日历窗口以外），没有意见截止。"""
    d = copy.deepcopy(fr_search_row("2026-23435"))
    d.update({"action": "Final rule.", "effective_on": "2027-09-01", "comments_close_on": None,
              "dates": "This rule is effective September 1, 2027."})
    return d


def publish_now(store, gh):
    cal = cal_mod.build(store, today())
    store.add_events(cal_mod.reminder_events(store, cal))
    return publish(store, cal, today(), None, client=gh)


class TargetMarker(unittest.TestCase):
    def test_backfill_fr_plus_related_ecfr_gives_one_issue_even_without_outbox(self):
        with TempEnv("2026-11-17T12:00:00Z") as tmp:
            env = TempEnv.current
            store = Store(tmp)
            env.set_now("2026-11-18T12:00:00Z")
            federal_register.run(SCOPE, store, FakeHttp(fr_routes(docket_rows(fr_search_row("2026-23435")))), today(), "fr")
            env.set_now("2026-11-17T12:00:00Z")
            ecfr.run(scope_with_canary("2024-01-01"), store, FakeHttp(ecfr_routes("2026-11-17", ECFR_FULL, up_to_date_as_of="2026-11-15")), today(), "e0")
            env.set_now("2026-11-19T12:00:00Z")
            ecfr.run(SCOPE, store, FakeHttp(ecfr_routes("2026-11-18", ECFR_FULL, up_to_date_as_of="2026-11-18")), today(), "e1")
            gh = FakeGitHub()
            publish_now(store, gh)
            publish_now(store, gh)
            shutil.rmtree(tmp / "outbox")  # 合成：数据提交失败，发布记录丢了
            publish_now(store, gh)
            self.assertEqual(len(gh.issues), 1)
            self.assertIn("<!-- record: fr:2026-23435 -->", gh.issues[1]["body"])
            ecfr_comments = [b for _, b in gh.comments if "ecfr:16/1263.3" in b]
            self.assertEqual(len(ecfr_comments), 1)

    def test_comment_whose_target_has_no_issue(self):
        with TempEnv("2026-12-25T01:00:00Z") as tmp:
            store = Store(tmp)
            base = dict(source={"adapter": "ecfr", "native_id": "16/1263.3", "fetched_at": "2026-12-25T01:00:00Z"}, jurisdiction="US-federal",
                        agency=[], title="§ 1263.3", summary_official=None, dates={}, cfr_refs=[], docket_ids=[], official_urls={},
                        content_fingerprint="x", fingerprint_fields=[], categories=["accessories"],
                        relevance={"tier": "A", "rules_fired": [], "explanation": "合成"}, related=["fr:2026-99999"])
            # 合成：FR 记录是 P1 但从没开过 issue；一条 P1 eCFR 事件和一条 P2 eCFR 事件都指向它
            store.add_events([make_event(event_id="fr:2026-99999/published", record_id="fr:2026-99999", event_type="fr.final_rule",
                                         severity="P1", backfill=True, **{k: v for k, v in base.items() if k != "related"}),
                              make_event(event_id="ecfr:16/1263.3/section_amended:2026-12-20", record_id="ecfr:16/1263.3",
                                         event_type="ecfr.section_amended", severity="P1", **base),
                              make_event(event_id="ecfr:16/1263.4/pending_amendment_noted:2026-12-20", record_id="ecfr:16/1263.4",
                                         event_type="ecfr.pending_amendment_noted", severity="P2", **base)])
            gh = FakeGitHub()
            log = publish_now(store, gh)
            self.assertEqual(len(gh.issues), 1)  # created by the P1 eCFR event, under the FR record's marker
            self.assertIn("<!-- record: fr:2026-99999 -->", gh.issues[1]["body"])
            self.assertNotIn("<!-- record: ecfr:16/1263.3 -->", gh.issues[1]["body"])
            waiting = [r for r in log if r.get("action") == "waiting_for_issue"]
            self.assertEqual([r["event_id"] for r in waiting], [])  # the P2 comment went onto the issue just created
            self.assertTrue(any("1263.4" in b for _, b in gh.comments))


class CommentDedupe(unittest.TestCase):
    def test_lost_outbox_does_not_repeat_comments(self):
        with TempEnv("2026-12-01T01:00:00Z") as tmp:
            store = Store(tmp)
            federal_register.run(SCOPE, store, FakeHttp(fr_routes(docket_rows(fr_search_row("2026-23435")))), today(), "r")
            gh = FakeGitHub()
            publish_now(store, gh)
            n_comments = len(gh.comments)
            self.assertGreater(n_comments, 0)  # the T-30 reminder
            shutil.rmtree(tmp / "outbox")
            again = publish_now(store, gh)
            self.assertEqual(len(gh.issues), 1)
            self.assertEqual(len(gh.comments), n_comments)
            self.assertTrue(all(r.get("action") == "already_published" for r in again if "event_id" in r))


class PoisonEvent(unittest.TestCase):
    def test_one_failing_create_does_not_block_the_rest_or_health(self):
        class Flaky(FakeGitHub):
            def create_issue(self, title, body, labels):
                if "Uyghur" in title:
                    raise RuntimeError("422 Validation Failed")  # 合成故障
                return super().create_issue(title, body, labels)
        with TempEnv("2026-12-25T01:00:00Z") as tmp:
            store = Store(tmp)
            # non-backfill FR events: run once on an empty slice so the source has a successful history first
            federal_register.run(SCOPE, store, FakeHttp(fr_routes()), today(), "fr0")
            federal_register.run(SCOPE, store, FakeHttp(fr_routes(docket_and_uflpa(fr_search_row("2026-23435")))), today(), "fr1")
            store.write_health([{"run_at": "2026-12-25T01:00:00Z", "run_id": "2026-12-25T01:00:00Z-fr", "source": "ecfr",
                                 "ok": False, "records_seen": 0, "problems": ["合成故障"]}])
            gh = Flaky()
            cal = cal_mod.build(store, today())
            log = publish(store, cal, today(), health_state(store, utcnow()), client=gh)
            errors = [r for r in log if r.get("error")]
            self.assertEqual(len(errors), 1)
            self.assertEqual(errors[0]["event_id"], "fr:2026-15628/published")
            titles = [i["title"] for i in gh.issues.values()]
            self.assertTrue(any(t.startswith("[health]") for t in titles))
            self.assertTrue(any("1263" in t for t in titles))  # the next P1 is still published
            published = {r["event_id"] for r in log if r.get("action") in ("create", "comment")}
            self.assertNotIn("fr:2026-15628/published", published)

    def test_body_and_title_fit_github_limits(self):
        with TempEnv("2026-12-25T01:00:00Z") as tmp:
            store = Store(tmp)
            d = copy.deepcopy(fr_search_row("2026-23435"))
            d["abstract"] = "x " * 50000  # 合成：超长摘要
            d["title"] = "T" * 400
            res = federal_register.run(SCOPE, store, FakeHttp(fr_routes(docket_rows(d))), today(), "r")
            ev = res.events[0]
            body = issue_body(ev)
            self.assertLessEqual(len(body), 65536)
            self.assertTrue(body.rstrip().endswith("<!-- record: fr:2026-23435 -->"))
            self.assertLessEqual(len(issue_title(ev)), 256)

    def test_ecfr_title_without_cfr_refs(self):
        ev = {"severity": "P1", "agency": [], "source": {"adapter": "ecfr"}, "cfr_refs": [], "type_label_zh": "x",
              "dates": {}, "title": "§ x", "record_id": "ecfr:16/x", "event_type": "ecfr.section_amended"}
        self.assertIn("[eCFR]", issue_title(ev))


class Reminders(unittest.TestCase):
    def test_postponed_date_gets_its_own_reminder_and_stale_one_is_skipped(self):
        with TempEnv("2027-01-20T01:00:00Z") as tmp:
            env = TempEnv.current
            store = Store(tmp)
            fr = final_rule_far_future()
            fr["effective_on"], fr["dates"] = "2027-02-13", "This rule is effective February 13, 2027."
            federal_register.run(SCOPE, store, FakeHttp(fr_routes(docket_rows(fr))), today(), "r1")
            cal = cal_mod.build(store, today())
            first = cal_mod.reminder_events(store, cal)
            self.assertEqual([r["event_id"] for r in first], ["fr:2026-23435/reminder:effective:2027-02-13:T-30"])
            store.add_events(first)
            # 合成：2027-02-14 发现生效日推迟到 2027-03-15
            env.set_now("2027-02-14T01:00:00Z")
            fr2 = dict(fr, effective_on="2027-03-15", dates="This rule is effective March 15, 2027.")
            federal_register.run(SCOPE, store, FakeHttp(fr_routes(docket_rows(fr2))), today(), "r2")
            cal = cal_mod.build(store, today())
            second = cal_mod.reminder_events(store, cal)
            self.assertEqual([r["event_id"] for r in second], ["fr:2026-23435/reminder:effective:2027-03-15:T-30"])
            store.add_events(second)
            gh = FakeGitHub()
            log = publish(store, cal, today(), None, client=gh)
            sent = [r["event_id"] for r in log if r.get("action") in ("create", "comment")]
            self.assertIn("fr:2026-23435/reminder:effective:2027-03-15:T-30", sent)
            self.assertNotIn("fr:2026-23435/reminder:effective:2027-02-13:T-30", sent)  # that date is gone
            self.assertTrue(any("还有 29 天" in b for _, b in gh.comments))  # days recomputed at publish time


class BackfillWindow(unittest.TestCase):
    def test_backfill_p1_beyond_90_days_gets_an_issue(self):
        with TempEnv("2026-12-25T01:00:00Z") as tmp:
            store = Store(tmp)
            res = federal_register.run(SCOPE, store, FakeHttp(fr_routes(docket_rows(final_rule_far_future()))), today(), "r")
            self.assertTrue(res.events[0]["backfill"])
            self.assertEqual(res.events[0]["severity"], "P1")
            gh = FakeGitHub()
            publish_now(store, gh)
            self.assertEqual(len(gh.issues), 1)
            self.assertIn("2027-09-01", gh.issues[1]["title"])

    def test_live_p1_survives_the_14_day_window_but_old_p1_without_dates_does_not(self):
        with TempEnv("2026-12-01T01:00:00Z") as tmp:
            env = TempEnv.current
            store = Store(tmp)
            federal_register.run(SCOPE, store, FakeHttp(fr_routes()), today(), "r0")
            federal_register.run(SCOPE, store, FakeHttp(fr_routes(docket_and_uflpa(final_rule_far_future()))), today(), "r1")
            env.set_now("2026-12-25T01:00:00Z")  # ISSUES_ENABLED switched on 24 days after MONITOR_ENABLED
            gh = FakeGitHub()
            publish_now(store, gh)
            self.assertEqual([i["body"].rsplit("<!-- record: ", 1)[1].split(" ")[0] for i in gh.issues.values()], ["fr:2026-23435"])


if __name__ == "__main__":
    unittest.main()


class FreshCalendar(unittest.TestCase):
    def test_publish_rebuilds_the_calendar_instead_of_trusting_upcoming_json(self):
        import json
        from monitor.cli import main
        with TempEnv("2026-12-01T01:00:00Z") as tmp:
            store = Store(tmp / "data")
            federal_register.run(SCOPE, store, FakeHttp(fr_routes(docket_rows(fr_search_row("2026-23435")))), today(), "r")
            (tmp / "cal").mkdir()
            # 合成：上一次运行中途崩溃，留下一份旧的、空的日历
            (tmp / "cal" / "upcoming.json").write_text(json.dumps({"today": "2026-11-01", "upcoming": [], "past_deadline_unconfirmed": []}))
            main(["--data-dir", str(tmp / "data"), "--calendar-dir", str(tmp / "cal"), "publish", "--preview-dir", str(tmp / "pv")])
            names = sorted(p.name for p in (tmp / "pv").iterdir())
            self.assertIn("fr_2026-23435_reminder_dfr_withdrawal_deadline_2026-12-18_T-30.md", names)
            self.assertEqual(json.loads((tmp / "cal" / "upcoming.json").read_text())["today"], "2026-12-01")
