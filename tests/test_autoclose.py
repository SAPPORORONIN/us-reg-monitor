"""批 2 第 2 步：规则撤回或生效后自动关闭监测 issue（延后项 L5）。

只关带监测 record marker 的 FR 规则 issue；关之前留一条评论写明原因和依据（撤回文件号，或生效日期和出处）。
健康 issue、人工开的 issue 不关。关闭后收到 P1 跟进照旧自动重开，重开后不再自动关闭（留给人工）。

撤回用真实的 CPSC 一对文件：DFR 2026-14822（2026-07-22）被 2026-19065（2026-09-17）撤回，案卷 CPSC-2026-0298。
生效用真实的 2026-23435（16 CFR 1263，2027-02-13 生效）；2027 年的日期和 eCFR 版本是合成的。
"""
import copy
import unittest

from monitor import calendar as cal_mod
from monitor.adapters import federal_register
from monitor.issues import HEALTH_MARKER, close_candidates, publish
from monitor.store import Store
from monitor.util import today

from monitor.config import load_scope

from .helpers import FakeGitHub, FakeHttp, TempEnv, fr_routes, fr_search_row

SCOPE = load_scope()
RID = "fr:2026-23435"


def run_and_publish(store, rows, gh, *, health=None):
    res = federal_register.run(SCOPE, store, FakeHttp(fr_routes(rows)), today(), "r")
    assert res.ok, res.problems
    return publish_now(store, gh, health=health)


def publish_now(store, gh, *, health=None):
    cal = cal_mod.build(store, today())
    store.add_events(cal_mod.reminder_events(store, cal))
    return publish(store, cal, today(), health, client=gh)


def dfr_1263(p):
    return [fr_search_row("2026-23435")] if p.get("conditions[docket_id]") == "CPSC-2023-0004" else []


def ecfr_section(store, version_dates, title=16, part="1263", section="1263.3"):
    """合成：eCFR 该小节的版本列表（真实的 2026-11-18 之后再加一个合成的 2027 年版本）。"""
    store.upsert("ecfr", f"ecfr:{title}/{section}", {"title": title, "part": part, "section": section,
                                                     "name": f"§ {section}", "removed": False,
                                                     "version_dates": version_dates, "latest_date": version_dates[-1]})


def opened_1263(tmp):
    """2026-12-01: the 1263 DFR is published and gets issue #1."""
    store = Store(tmp / "data")
    gh = FakeGitHub()
    run_and_publish(store, dfr_1263, gh)
    assert len(gh.issues) == 1 and gh.issues[1]["state"] == "open"
    ecfr_section(store, ["2024-01-01", "2026-11-18"])
    return store, gh


def close_comments(gh, number):
    return [b for n, b in gh.comments if n == number and "自动关闭" in b]


class AutoClose(unittest.TestCase):
    def test_withdrawn_rule_issue_is_closed_with_the_withdrawal_document_as_basis(self):
        cpsc = lambda docs: (lambda p: [fr_search_row(d) for d in docs]
                             if p.get("conditions[agencies][]") == "consumer-product-safety-commission" else [])
        with TempEnv("2026-07-23T01:00:00Z") as tmp:
            store = Store(tmp / "data")
            gh = FakeGitHub()
            run_and_publish(store, cpsc(["2026-14822"]), gh)
            num = next(n for n, it in gh.issues.items() if "fr:2026-14822" in it["body"])
            self.assertEqual(gh.issues[num]["state"], "open")
            TempEnv.current.set_now("2026-09-18T01:00:00Z")
            log = run_and_publish(store, cpsc(["2026-14822", "2026-19065"]), gh)
            self.assertEqual(gh.issues[num]["state"], "closed")
            notes = close_comments(gh, num)
            self.assertEqual(len(notes), 1)
            self.assertIn("已撤回", notes[0])
            self.assertIn("2026-19065", notes[0])
            self.assertIn("2026-09-17", notes[0])
            self.assertIn({"action": "auto_close", "record_id": "fr:2026-14822", "issue": num, "reason": "withdrawn"},
                          [{k: r.get(k) for k in ("action", "record_id", "issue", "reason")} for r in log])
            # the status-change comment went out before the close comment
            bodies = [b for n, b in gh.comments if n == num]
            self.assertLess(next(i for i, b in enumerate(bodies) if "status:dfr_withdrawal:2026-19065" in b),
                            next(i for i, b in enumerate(bodies) if "自动关闭" in b))

    def test_withdrawal_notice_issue_closes_with_the_rule_and_the_comments_cross_reference(self):
        # JAX 2026-12-25 定案：撤回通知自己的 issue 随原规则 issue 一起自动关闭，两条关闭评论互相引用。
        cpsc = lambda docs: (lambda p: [fr_search_row(d) for d in docs]
                             if p.get("conditions[agencies][]") == "consumer-product-safety-commission" else [])
        with TempEnv("2026-07-23T01:00:00Z") as tmp:
            store = Store(tmp / "data")
            gh = FakeGitHub()
            run_and_publish(store, cpsc(["2026-14822"]), gh)
            TempEnv.current.set_now("2026-09-18T01:00:00Z")
            log = run_and_publish(store, cpsc(["2026-14822", "2026-19065"]), gh)
            rule = next(n for n, it in gh.issues.items() if "<!-- record: fr:2026-14822 -->" in it["body"])
            notice = next(n for n, it in gh.issues.items() if "<!-- record: fr:2026-19065 -->" in it["body"])
            self.assertEqual(gh.issues[rule]["state"], "closed")
            self.assertEqual(gh.issues[notice]["state"], "closed")
            rule_note, = close_comments(gh, rule)
            notice_note, = close_comments(gh, notice)
            self.assertIn(f"#{notice}", rule_note)
            self.assertIn(f"#{rule}", notice_note)
            self.assertIn("2026-14822", notice_note)
            self.assertIn("2026-19065", notice_note)
            self.assertIn({"action": "auto_close", "record_id": "fr:2026-19065", "issue": notice, "reason": "withdrawal_notice"},
                          [{k: r.get(k) for k in ("action", "record_id", "issue", "reason")} for r in log])

    def test_withdrawal_notice_stays_open_while_the_rule_issue_stays_open(self):
        # 原规则 issue 以前自动关过、被重开（不再自动关）→ 撤回通知也不单独关，两个都留给人工。
        cpsc = lambda docs: (lambda p: [fr_search_row(d) for d in docs]
                             if p.get("conditions[agencies][]") == "consumer-product-safety-commission" else [])
        with TempEnv("2026-07-23T01:00:00Z") as tmp:
            store = Store(tmp / "data")
            gh = FakeGitHub()
            run_and_publish(store, cpsc(["2026-14822"]), gh)
            rule = next(n for n, it in gh.issues.items() if "<!-- record: fr:2026-14822 -->" in it["body"])
            gh.comment(rule, "<!-- autoclose: fr:2026-14822 in_effect -->")  # 合成：以前自动关过、已被重开
            TempEnv.current.set_now("2026-09-18T01:00:00Z")
            run_and_publish(store, cpsc(["2026-14822", "2026-19065"]), gh)
            notice = next(n for n, it in gh.issues.items() if "<!-- record: fr:2026-19065 -->" in it["body"])
            self.assertEqual(gh.issues[rule]["state"], "open")
            self.assertEqual(gh.issues[notice]["state"], "open")
            self.assertEqual(close_comments(gh, notice), [])

    def test_effective_date_passed_with_nothing_pending_closes_the_issue(self):
        with TempEnv("2026-12-01T01:00:00Z") as tmp:
            store, gh = opened_1263(tmp)
            TempEnv.current.set_now("2027-02-20T01:00:00Z")
            ecfr_section(store, ["2024-01-01", "2026-11-18", "2027-02-13"])  # eCFR text changed on the effective date
            log = publish_now(store, gh)
            self.assertEqual(gh.issues[1]["state"], "closed")
            notes = close_comments(gh, 1)
            self.assertEqual(len(notes), 1)
            self.assertIn("2027-02-13", notes[0])
            self.assertIn("effective_on", notes[0])
            self.assertIn("16 CFR 1263", notes[0])
            self.assertTrue(any(r.get("action") == "auto_close" and r.get("reason") == "in_effect" for r in log))
            # a second publish does nothing more
            self.assertEqual([r for r in publish_now(store, gh) if r.get("action") == "auto_close"], [])
            self.assertEqual(len(close_comments(gh, 1)), 1)

    def test_not_closed_before_the_date_or_while_something_is_pending(self):
        with TempEnv("2026-12-01T01:00:00Z") as tmp:
            store, gh = opened_1263(tmp)
            # 1) effective date still ahead (the real situation of issue #1 today)
            for now in ("2026-12-25T01:00:00Z", "2027-02-13T01:00:00Z"):
                TempEnv.current.set_now(now)
                publish_now(store, gh)
                self.assertEqual(gh.issues[1]["state"], "open", now)
            self.assertNotIn(RID, close_candidates(store, today()))
            # 2) date passed, but eCFR has no version on 2027-02-13 yet (not caught up, or the change is missing)
            TempEnv.current.set_now("2027-02-20T01:00:00Z")
            publish_now(store, gh)
            self.assertEqual(gh.issues[1]["state"], "open")
            self.assertEqual(close_comments(gh, 1), [])
            # 3) eCFR shows the change, but an eCFR "expected change missing" alert was raised for this rule earlier
            ecfr_section(store, ["2024-01-01", "2026-11-18", "2027-02-13"])
            ev = copy.deepcopy(next(e for e in store.iter_events() if e["event_id"] == f"{RID}/published"))
            ev.update({"event_id": f"{RID}/ecfr-missing:16/1263:2027-02-13", "event_type": "ecfr.expected_change_missing",
                       "related": [RID], "severity": "P1"})
            ev["source"] = dict(ev["source"], adapter="ecfr")
            store.add_events([ev])
            publish_now(store, gh)
            self.assertEqual(gh.issues[1]["state"], "open")
            self.assertEqual(close_comments(gh, 1), [])

    def test_later_postponement_on_the_same_docket_keeps_the_issue_open(self):
        # 合成：同案卷后来出现一份「推迟生效」文件，原规则记录里的生效日已经不可信，留给人工。
        delay = copy.deepcopy(fr_search_row("2026-23435"))
        delay.update({"document_number": "2027-00001", "action": "Final rule; delay of effective date.",
                      "publication_date": "2027-02-01", "effective_on": "2027-02-01", "comments_close_on": None,
                      "dates": "The effective date is delayed to August 13, 2027."})
        with TempEnv("2026-12-01T01:00:00Z") as tmp:
            store, gh = opened_1263(tmp)
            TempEnv.current.set_now("2027-02-02T01:00:00Z")
            rows = lambda p: [fr_search_row("2026-23435"), delay] if p.get("conditions[docket_id]") == "CPSC-2023-0004" else []
            federal_register.run(SCOPE, store, FakeHttp(fr_routes(rows)), today(), "r")
            TempEnv.current.set_now("2027-02-20T01:00:00Z")
            ecfr_section(store, ["2024-01-01", "2026-11-18", "2027-02-13"])
            self.assertNotIn(RID, close_candidates(store, today()))
            publish_now(store, gh)
            self.assertEqual(close_comments(gh, 1), [])

    def test_correction_on_the_same_docket_keeps_the_issue_open(self):
        # 建议一（JAX 2026-12-25 定案）：更正可能改了生效日，FR 接口不会回写原文件，留给人工。
        corr = copy.deepcopy(fr_search_row("2026-23435"))
        corr.update({"document_number": "2027-00002", "action": "Direct final rule; correction.",
                     "publication_date": "2026-12-20", "effective_on": None, "comments_close_on": None,
                     "dates": "Effective December 20, 2026.", "title": "Safety Standard for Button Cell or Coin Batteries; Correction"})
        with TempEnv("2026-12-01T01:00:00Z") as tmp:
            store, gh = opened_1263(tmp)
            TempEnv.current.set_now("2026-12-21T01:00:00Z")
            rows = lambda p: [fr_search_row("2026-23435"), corr] if p.get("conditions[docket_id]") == "CPSC-2023-0004" else []
            federal_register.run(SCOPE, store, FakeHttp(fr_routes(rows)), today(), "r")
            TempEnv.current.set_now("2027-02-20T01:00:00Z")
            ecfr_section(store, ["2024-01-01", "2026-11-18", "2027-02-13"])
            self.assertNotIn(RID, close_candidates(store, today()))
            publish_now(store, gh)
            self.assertEqual(close_comments(gh, 1), [])

    def test_corrections_listed_on_the_rule_itself_keep_the_issue_open(self):
        # 合成：FR API 在原文件的 corrections 字段里列出了更正文件
        row = copy.deepcopy(fr_search_row("2026-23435"))
        row["corrections"] = ["https://www.federalregister.gov/api/v1/documents/2027-00002"]
        with TempEnv("2026-12-01T01:00:00Z") as tmp:
            store, gh = opened_1263(tmp)
            federal_register.run(SCOPE, store, FakeHttp(fr_routes(
                lambda p: [row] if p.get("conditions[docket_id]") == "CPSC-2023-0004" else [])), today(), "r")
            TempEnv.current.set_now("2027-02-20T01:00:00Z")
            ecfr_section(store, ["2024-01-01", "2026-11-18", "2027-02-13"])
            self.assertNotIn(RID, close_candidates(store, today()))

    def test_later_date_or_unparsed_date_in_the_dates_text_keeps_the_issue_open(self):
        # 建议二（JAX 2026-12-25 定案）：dates 原文里有晚于今天的后续日期，或解析不确定，都不关。
        base = fr_search_row("2026-23435")["dates"]
        cases = {
            "future compliance date": base + " Compliance with the labeling requirement is required by August 13, 2027.",
            "relative date": base + " Manufacturers must comply 18 months after the effective date.",
            "month without full date": base + " Reports are due in March 2027.",
        }
        for label, text in cases.items():
            with self.subTest(label), TempEnv("2026-12-01T01:00:00Z") as tmp:
                row = copy.deepcopy(fr_search_row("2026-23435"))
                row["dates"] = text
                store = Store(tmp / "data")
                federal_register.run(SCOPE, store, FakeHttp(fr_routes(
                    lambda p, row=row: [row] if p.get("conditions[docket_id]") == "CPSC-2023-0004" else [])), today(), "r")
                ecfr_section(store, ["2024-01-01", "2026-11-18", "2027-02-13"])
                TempEnv.current.set_now("2027-02-20T01:00:00Z")
                self.assertNotIn(RID, close_candidates(store, today()))
        # the verb "may" is not a month, and the real 1263 text reads with certainty
        from monitor.fr_rules import dates_in_text
        self.assertEqual(dates_in_text("CPSC may publish a notice. The rule is effective on February 13, 2027.")[1], [])
        written, unsure = dates_in_text(base)
        self.assertEqual(unsure, [])
        self.assertEqual(sorted({d.isoformat() for d in written}), ["2026-12-18", "2027-02-13"])
        # control: the real dates text only names past dates, so the rule closes
        with TempEnv("2026-12-01T01:00:00Z") as tmp:
            store = Store(tmp / "data")
            federal_register.run(SCOPE, store, FakeHttp(fr_routes(dfr_1263)), today(), "r")
            ecfr_section(store, ["2024-01-01", "2026-11-18", "2027-02-13"])
            TempEnv.current.set_now("2027-02-20T01:00:00Z")
            self.assertIn(RID, close_candidates(store, today()))

    def test_health_and_manual_issues_are_never_closed(self):
        with TempEnv("2026-12-01T01:00:00Z") as tmp:
            store, gh = opened_1263(tmp)
            health = gh.create_issue("[health] 监测系统运行异常", "## 系统健康\n\n" + HEALTH_MARKER, ["monitor", "health"])
            manual = gh.create_issue("人工记录：1263 过渡期问题", "我自己开的，跟踪 16 CFR 1263 的过渡期。", ["monitor"])
            TempEnv.current.set_now("2027-02-20T01:00:00Z")
            ecfr_section(store, ["2024-01-01", "2026-11-18", "2027-02-13"])
            publish_now(store, gh)  # health=None: this run does not touch the health issue at all
            self.assertEqual(gh.issues[1]["state"], "closed")
            self.assertEqual(gh.issues[health["number"]]["state"], "open")
            self.assertEqual(gh.issues[manual["number"]]["state"], "open")
            self.assertEqual([n for n, _ in gh.comments if n in (health["number"], manual["number"])], [])

    def test_p1_follow_up_reopens_an_auto_closed_issue_and_it_stays_open(self):
        with TempEnv("2026-12-01T01:00:00Z") as tmp:
            store, gh = opened_1263(tmp)
            TempEnv.current.set_now("2027-02-20T01:00:00Z")
            ecfr_section(store, ["2024-01-01", "2026-11-18", "2027-02-13"])
            publish_now(store, gh)
            self.assertEqual(gh.issues[1]["state"], "closed")
            # 合成：一条 P1 跟进（例如官方改了这份文件的日期）
            ev = copy.deepcopy(next(e for e in store.iter_events() if e["event_id"] == f"{RID}/published"))
            ev.update({"event_id": f"{RID}/changed:content:v3:hA~hB", "event_type": "fr.document_changed",
                       "first_seen_at": "2027-02-20T01:00:00Z", "backfill": False,
                       "diff": [{"field": "dates_text", "before": "a", "after": "b"}]})
            store.add_events([ev])
            publish_now(store, gh)
            self.assertEqual(gh.issues[1]["state"], "open")
            self.assertTrue(any(f"{RID}/changed:content:v3:hA~hB" in b for n, b in gh.comments if n == 1))
            # still qualifies on dates, but it was auto-closed once and reopened: leave it to a person
            TempEnv.current.set_now("2027-02-21T01:00:00Z")
            publish_now(store, gh)
            self.assertEqual(gh.issues[1]["state"], "open")
            self.assertEqual(len(close_comments(gh, 1)), 1)

    def test_dry_run_lists_issues_that_would_be_closed(self):
        with TempEnv("2026-12-01T01:00:00Z") as tmp:
            store, gh = opened_1263(tmp)
            TempEnv.current.set_now("2027-02-20T01:00:00Z")
            ecfr_section(store, ["2024-01-01", "2026-11-18", "2027-02-13"])
            cal = cal_mod.build(store, today())
            out = publish(store, cal, today(), None, client=None, preview_dir=tmp / "preview")
            self.assertIn({"kind": "close", "record_id": RID, "reason": "in_effect", "dry_run": True},
                          [{k: r.get(k) for k in ("kind", "record_id", "reason", "dry_run")} for r in out])
            self.assertTrue((tmp / "preview" / "close-fr_2026-23435.md").exists())
            self.assertEqual(gh.issues[1]["state"], "open")


if __name__ == "__main__":
    unittest.main()
