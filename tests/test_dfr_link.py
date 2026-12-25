"""批 2 复核必须改：撤回、确认文件和 DFR 的关联要靠原文引用，不能只看同案卷。

CPSC 长期沿用同一个案卷号。只按「同案卷 + 发布更晚」关联时，同案卷第二份 DFR 被撤回，会把第一份也判成已撤回：
状态错、日历条目被删、issue 被自动关闭。现在只有撤回或确认文件的 dates 或 abstract 引用了这份 DFR（FR 卷页，
例如「91 FR 45992」，或文件号）才算关联到它；同案卷撤回文件没引用、但发布在 DFR 生效日之前的，记为
「同案卷有撤回文件但未引用本 DFR，待人工核对」，不算撤回、不自动关、日历照留。

真实一对：DFR 2026-14822（91 FR 45992）被 2026-19065 撤回，19065 的 dates 原文写了「(91 FR 45992)」。
带「合成」字样的用例改的是官方原始响应的副本。
"""
import copy
import unittest

from monitor import calendar as cal_mod
from monitor.adapters import federal_register
from monitor.config import load_scope
from monitor.issues import close_candidates, live_records
from monitor.status import link_dfr_actions
from monitor.store import Store
from monitor.util import today

from .helpers import FakeHttp, TempEnv, fr_routes, fr_search_row

SCOPE = load_scope()
A = "fr:2026-14822"


def second_dfr():
    """合成：同案卷 CPSC-2026-0298 的第二份 DFR（91 FR 50000，2026-08-20 发布，2026-10-19 生效）。"""
    d = copy.deepcopy(fr_search_row("2026-14822"))
    d.update({"document_number": "2026-17000", "publication_date": "2026-08-20", "citation": "91 FR 50000",
              "start_page": 50000, "end_page": 50003, "effective_on": "2026-10-19", "comments_close_on": "2026-09-19",
              "title": "Second Direct Final Rule on the Same Docket",
              "dates": "The rule is effective on October 19, 2026, unless we receive a significant adverse comment by "
                       "September 19, 2026. If we receive timely significant adverse comments, we will publish notice "
                       "in the Federal Register, withdrawing this direct final rule before its effective date.",
              "html_url": "https://www.federalregister.gov/documents/x/2026-17000",
              "json_url": "https://www.federalregister.gov/api/v1/documents/2026-17000.json"})
    return d


def withdrawal_of_second(cite=True):
    """合成：以真实 2026-19065 为底，改成撤回第二份 DFR 的文件（cite=False 时原文不写引用）。"""
    w = copy.deepcopy(fr_search_row("2026-19065"))
    w.update({"document_number": "2026-19500", "publication_date": "2026-09-16",
              "dates": ("The direct final rule published on August 20, 2026 (91 FR 50000) is withdrawn effective September 16, 2026."
                        if cite else "The direct final rule is withdrawn effective September 16, 2026."),
              "abstract": "The Commission is withdrawing a direct final rule because it received a significant adverse comment.",
              "html_url": "https://www.federalregister.gov/documents/x/2026-19500",
              "json_url": "https://www.federalregister.gov/api/v1/documents/2026-19500.json"})
    return w


def run(store, docs):
    rows = lambda p: list(docs) if p.get("conditions[agencies][]") == "consumer-product-safety-commission" else []
    res = federal_register.run(SCOPE, store, FakeHttp(fr_routes(rows)), today(), "r")
    assert res.ok, res.problems
    return res


class DfrLink(unittest.TestCase):
    def test_real_pair_is_linked_by_its_fr_citation(self):
        with TempEnv("2026-09-18T01:00:00Z") as tmp:
            store = Store(tmp / "data")
            run(store, [fr_search_row("2026-14822"), fr_search_row("2026-19065")])
            links = link_dfr_actions(list(store.iter_latest("federal_register")))
            self.assertEqual([x["record_id"] for x in links[A]], ["fr:2026-19065"])
            self.assertEqual(close_candidates(store, today())[A]["reason"], "withdrawn")

    def test_withdrawing_the_second_dfr_on_a_docket_does_not_withdraw_the_first(self):
        with TempEnv("2026-09-18T01:00:00Z") as tmp:
            store = Store(tmp / "data")
            res = run(store, [fr_search_row("2026-14822"), second_dfr(), withdrawal_of_second()])
            links = link_dfr_actions(list(store.iter_latest("federal_register")))
            self.assertNotIn(A, links)
            self.assertEqual([x["record_id"] for x in links["fr:2026-17000"]], ["fr:2026-19500"])
            ids = [e["event_id"] for e in res.events]
            self.assertIn("fr:2026-17000/status:dfr_withdrawal:2026-19500", ids)
            self.assertFalse(any(i.startswith(f"{A}/status:") for i in ids))
            cands = close_candidates(store, today())
            self.assertNotIn(A, cands)
            self.assertEqual(cands["fr:2026-17000"]["reason"], "withdrawn")
            cal = cal_mod.build(store, today())
            self.assertIn((A, "2026-09-21"), [(e["record_id"], e["date"]) for e in cal["upcoming"]])  # first DFR keeps its date
            self.assertNotIn("fr:2026-17000", [e["record_id"] for e in cal["upcoming"]])
            self.assertIn(A, live_records(store, today()))

    def test_uncited_withdrawal_on_the_docket_is_flagged_for_a_person_not_treated_as_withdrawn(self):
        with TempEnv("2026-09-18T01:00:00Z") as tmp:
            store = Store(tmp / "data")
            res = run(store, [fr_search_row("2026-14822"), second_dfr(), withdrawal_of_second(cite=False)])
            for rid in (A, "fr:2026-17000"):
                st = {e["event_id"]: e for e in res.events}[f"{rid}/status:dfr_withdrawal-unconfirmed:2026-19500"]
                self.assertEqual(st["status"], "dfr_withdrawal_unconfirmed")
                self.assertTrue(any("人工核对" in n for n in st["notes"]))
            self.assertEqual(close_candidates(store, today()), {})
            cal = cal_mod.build(store, today())
            for rid, date in ((A, "2026-09-21"), ("fr:2026-17000", "2026-10-19")):
                entry = next(e for e in cal["upcoming"] if e["record_id"] == rid and e["date"] == date)
                self.assertEqual(entry["status"], "dfr_withdrawal_unconfirmed")

    def test_uncited_withdrawal_after_the_effective_date_is_not_linked_at_all(self):
        # 合成：没引用、而且发布在第一份 DFR 生效日（2026-09-21）之后 → 和第一份无关
        w = withdrawal_of_second(cite=False)
        w.update({"publication_date": "2026-10-01"})
        with TempEnv("2026-10-02T01:00:00Z") as tmp:
            store = Store(tmp / "data")
            run(store, [fr_search_row("2026-14822"), w])
            self.assertEqual(link_dfr_actions(list(store.iter_latest("federal_register"))), {})


if __name__ == "__main__":
    unittest.main()
