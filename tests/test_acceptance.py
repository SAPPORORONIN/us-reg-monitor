"""验收回测 A / B / C（批 1）。数据是 2026-12-25 从官方 API 取回的原始响应（tests/fixtures/，来源见 docs/sources.md）。

A  FR 规则 2026-23435（91 FR 74086–74090）被抓到，归为直接终版规则，日历里有撤回截止和生效日。
B  eCFR 16 CFR 1263.3 的变化：2026-11-18 eCFR 加了「Link to an amendment published at 91 FR 74090」，
   系统要识别为「待生效修订」并关联到 FR 2026-23435；2027-02-13 生效后条文真的变化（这部分用合成数据模拟，
   因为 eCFR 现在还查不到未来日期），以及「生效日已到条文没变」的意外提醒。
C  DHS UFLPA 实体清单通知 2026-15628 在 FR 里被抓到，归为清单更新、P1，没有 CFR 引用。
"""
import copy
import json
import unittest

from monitor import calendar as cal_mod
from monitor.adapters import ecfr, federal_register
from monitor.config import load_scope
from monitor.issues import issue_title, publish
from monitor.store import Store
from monitor.util import today

from .helpers import FIX, FakeHttp, TempEnv, fr_routes, fr_search_row

SCOPE = load_scope()


def run_fr(store, rows_for):
    http = FakeHttp(fr_routes(rows_for))
    res = federal_register.run(SCOPE, store, http, today(), "test-fr")
    return res, http


def dfr_rows(p):
    # The doc is returned by the queries that would really match it: CPSC agency, 16 CFR 1263, docket watch.
    if p.get("conditions[agencies][]") == "consumer-product-safety-commission" or p.get("conditions[cfr][part]") == "1263" \
            or p.get("conditions[docket_id]") == "CPSC-2023-0004":
        return [fr_search_row("2026-23435")]
    return []


class AcceptanceA(unittest.TestCase):
    def test_a_dfr_captured_and_classified(self):
        with TempEnv("2026-12-25T01:00:00Z") as tmp:
            store = Store(tmp / "data")
            res, http = run_fr(store, dfr_rows)
            self.assertTrue(res.ok, res.problems)
            ev = next(e for e in res.events if e["record_id"] == "fr:2026-23435")
            self.assertEqual(ev["event_id"], "fr:2026-23435/published")
            self.assertEqual(ev["event_type"], "fr.direct_final_rule")
            self.assertEqual(ev["severity"], "P1")
            self.assertEqual(ev["agency"], ["CPSC"])
            self.assertEqual(ev["cfr_refs"], [{"title": 16, "part": "1263"}])
            self.assertEqual(ev["docket_ids"], ["CPSC-2023-0004"])
            self.assertEqual(ev["fr_citation"], "91 FR 74086")
            self.assertEqual(ev["fr_pages"], [74086, 74090])
            self.assertEqual(ev["dates"]["effective"]["value"], "2027-02-13")
            self.assertEqual(ev["dates"]["dfr_withdrawal_deadline"]["value"], "2026-12-18")
            self.assertIn("significant adverse comment by December 18, 2026", ev["dates"]["dfr_withdrawal_deadline"]["excerpt"])
            self.assertEqual(ev["dates"]["ibr_approval"]["value"], "2027-02-13")
            rules = {h["rule"] for h in ev["relevance"]["rules_fired"]}
            self.assertTrue({"R0_watch_docket", "R1_cfr_part"} <= rules)
            self.assertIn("16 CFR 1263", ev["relevance"]["explanation"])
            self.assertEqual(ev["status"], "dfr_deadline_passed_no_withdrawal_seen")

            # Calendar on 2026-12-25: deadline passed -> "past deadline, unconfirmed"; effective date upcoming.
            cal = cal_mod.build(store, today())
            up = [(e["date"], e["kind"]) for e in cal["upcoming"] if e["record_id"] == "fr:2026-23435"]
            self.assertIn(("2027-02-13", "effective"), up)
            od = [(e["date"], e["effective"]) for e in cal["past_deadline_unconfirmed"] if e["record_id"] == "fr:2026-23435"]
            self.assertEqual(od, [("2026-12-18", "2027-02-13")])
            ics = cal_mod.to_ics(cal)
            self.assertIn("DTSTART;VALUE=DATE:20270213", ics)

            # Title of the issue that would be opened (preview only)
            title = issue_title(ev)
            self.assertIn("撤回截止 2026-12-18", title)
            self.assertIn("生效 2027-02-13", title)
            self.assertTrue(title.startswith("[P1][CPSC][DFR] 16 CFR 1263"))
            preview = publish(store, cal, today(), None, client=None, preview_dir=tmp / "preview")
            self.assertIn("fr:2026-23435/published", [a["event_id"] for a in preview if a["kind"] == "issue"])

    def test_a_calendar_before_deadline(self):
        # Same document seen on 2026-12-01: both the withdrawal deadline and the effective date are ahead.
        with TempEnv("2026-12-01T01:00:00Z") as tmp:
            store = Store(tmp / "data")
            run_fr(store, dfr_rows)
            cal = cal_mod.build(store, today())
            up = [(e["date"], e["kind"]) for e in cal["upcoming"] if e["record_id"] == "fr:2026-23435"]
            self.assertEqual(up, [("2026-12-18", "dfr_withdrawal_deadline"), ("2027-02-13", "effective")])
            # comments_close_on equals the DFR deadline: merged into one entry with a note
            self.assertTrue(any(e["note"] for e in cal["upcoming"] if e["kind"] == "dfr_withdrawal_deadline"))
            rem = cal_mod.reminder_events(store, cal)
            self.assertEqual([r["event_id"] for r in rem], ["fr:2026-23435/reminder:dfr_withdrawal_deadline:T-30"])

    def test_a_withdrawal_is_linked(self):
        # Real CPSC pair: DFR 2026-14822 (2026-07-22) withdrawn by 2026-19065 (2026-09-17), docket CPSC-2026-0298.
        with TempEnv("2026-09-18T01:00:00Z") as tmp:
            store = Store(tmp / "data")
            rows = lambda p: [fr_search_row("2026-14822"), fr_search_row("2026-19065")] \
                if p.get("conditions[agencies][]") == "consumer-product-safety-commission" else []
            res, _ = run_fr(store, rows)
            types = {e["event_id"]: e for e in res.events}
            self.assertEqual(types["fr:2026-19065/published"]["event_type"], "fr.dfr_withdrawal")
            st = types["fr:2026-14822/status:dfr_withdrawal:2026-19065"]
            self.assertEqual(st["event_type"], "fr.dfr_status_changed")
            self.assertEqual(st["status"], "dfr_withdrawn")
            self.assertEqual(st["severity"], "P1")
            cal = cal_mod.build(store, today())
            self.assertFalse([e for e in cal["upcoming"] + cal["past_deadline_unconfirmed"] if e["record_id"] == "fr:2026-14822"])


def ecfr_routes(versions_upto: str, full_by_date: dict[str, str], *, extra_versions=None, up_to_date_as_of="2026-12-22"):
    titles = json.loads((FIX / "ecfr" / "titles.json").read_text())
    for t in titles["titles"]:
        t["up_to_date_as_of"] = up_to_date_as_of
    v1263 = json.loads((FIX / "ecfr" / "versions-16-1263.json").read_text())

    def route(path, p):
        if not path.startswith("www.ecfr.gov/api/versioner/v1/"):
            return None
        if path.endswith("/titles.json"):
            return titles
        if "/versions/title-" in path:
            title = int(path.rsplit("title-", 1)[1].removesuffix(".json"))
            if title == 16 and p.get("part") == "1263":
                data = copy.deepcopy(v1263)
                data["content_versions"] = [v for v in data["content_versions"] if v["date"] <= versions_upto]
                if p.get("part") == "1263" and extra_versions:
                    data["content_versions"] += extra_versions
                return data
            # every other in-scope part: one stable synthetic section so the part is not empty
            return {"content_versions": [{"date": "2020-01-01", "amendment_date": "2020-01-01", "issue_date": "2020-01-01",
                                          "identifier": f"{p['part']}.1", "name": f"§ {p['part']}.1 Scope.",
                                          "part": p["part"], "substantive": True, "removed": False, "subpart": None,
                                          "title": str(title), "type": "section"}]}
        if "/full/" in path:
            date = path.split("/full/")[1].split("/")[0]
            return full_by_date.get(date)
        return None
    return route


def scope_with_canary(date: str):
    """The eCFR canary expects the real 2026-11-18 version; a baseline 'as of 2026-11-17' cannot see it yet."""
    s = copy.deepcopy(SCOPE)
    s.sources["ecfr"]["canary"]["expect_version_date"] = date
    return s


class AcceptanceB(unittest.TestCase):
    # The 2026-11-17 text is the version in force since 2024-01-01, so it also serves the 2024-01-01 request.
    full = {"2024-01-01": (FIX / "ecfr" / "full-16-1263.3-2026-11-17.xml").read_text(),
            "2026-11-17": (FIX / "ecfr" / "full-16-1263.3-2026-11-17.xml").read_text(),
            "2026-11-18": (FIX / "ecfr" / "full-16-1263.3-2026-11-18.xml").read_text()}

    def _baseline_then_change(self, with_fr: bool):
        env = TempEnv("2026-11-17T12:00:00Z")
        tmp = env.__enter__()
        self.addCleanup(env.__exit__)
        store = Store(tmp / "data")
        if with_fr:
            env.set_now("2026-11-18T12:00:00Z")
            run_fr(store, dfr_rows)
            env.set_now("2026-11-17T12:00:00Z")
        base = ecfr.run(scope_with_canary("2024-01-01"), store,
                        FakeHttp(ecfr_routes("2026-11-17", self.full, up_to_date_as_of="2026-11-15")), today(), "b0")
        self.assertTrue(base.ok, base.problems)
        self.assertEqual(base.events, [])  # baseline is silent
        env.set_now("2026-11-19T12:00:00Z")
        res = ecfr.run(SCOPE, store, FakeHttp(ecfr_routes("2026-11-18", self.full, up_to_date_as_of="2026-11-18")), today(), "b1")
        self.assertTrue(res.ok, res.problems)
        return store, res, env

    def test_b_pending_amendment_linked_to_fr(self):
        store, res, _ = self._baseline_then_change(with_fr=True)
        ev = next(e for e in res.events if e["record_id"] == "ecfr:16/1263.3")
        self.assertEqual(ev["event_id"], "ecfr:16/1263.3/pending_amendment_noted:2026-11-18")
        self.assertEqual(ev["event_type"], "ecfr.pending_amendment_noted")
        self.assertEqual(ev["related"], ["fr:2026-23435"])
        self.assertEqual(ev["severity"], "P2")  # expected: the FR rule was already alerted as P1
        self.assertIn("91 FR 74090", " ".join(ev["notes"]))
        self.assertEqual(ev["dates"]["amended"]["value"], "2026-11-18")
        self.assertEqual(ev["previous_version_date"], "2024-01-01")
        from .test_schema import check
        self.assertEqual(check(ev), [])
        # history answers "which day, from what to what"
        hist = store.history("ecfr", "ecfr:16/1263.3")
        self.assertEqual([h["fields"]["latest_date"] for h in hist], ["2024-01-01", "2026-11-18"])

    def test_b_pending_amendment_without_fr_is_surprise(self):
        _, res, _ = self._baseline_then_change(with_fr=False)
        ev = next(e for e in res.events if e["record_id"] == "ecfr:16/1263.3")
        self.assertEqual(ev["severity"], "P1")
        self.assertIn("意外", " ".join(ev["notes"]))

    def test_b_text_change_on_effective_date(self):
        # SYNTHETIC: what eCFR is expected to show on 2027-02-13 (UL 4200A-2026 replaces the 2023 edition).
        store, _, env = self._baseline_then_change(with_fr=True)
        new_xml = self.full["2026-11-18"].replace(
            '<XREF ID="20261118" REFID="2" AMDINSN="2">Link to an amendment published at 91 FR 74090, Nov. 18, 2026.</XREF>', "") \
            .replace("approved on August 30, 2023", "Revised July 22, 2026")
        full = dict(self.full, **{"2027-02-13": new_xml})
        extra = [{"date": "2027-02-13", "amendment_date": "2027-02-13", "issue_date": "2027-02-13", "identifier": "1263.3",
                  "name": "§ 1263.3   Requirements for consumer products containing button cell or coin batteries.",
                  "part": "1263", "substantive": True, "removed": False, "subpart": None, "title": "16", "type": "section"}]
        env.set_now("2027-02-14T12:00:00Z")
        res = ecfr.run(SCOPE, store, FakeHttp(ecfr_routes("2026-11-18", full, extra_versions=extra, up_to_date_as_of="2027-02-13")), today(), "b2")
        self.assertTrue(res.ok, res.problems)
        ev = next(e for e in res.events if e["record_id"] == "ecfr:16/1263.3")
        self.assertEqual(ev["event_type"], "ecfr.section_amended")
        self.assertEqual(ev["related"], ["fr:2026-23435"])
        self.assertEqual(ev["severity"], "P2")
        diff = {d["field"]: d for d in ev["diff"]}
        self.assertIn("Revised July 22, 2026", diff["text_diff"]["after"])

    def test_b_expected_change_missing(self):
        # SYNTHETIC clock: 2027-02-16, eCFR still shows no version dated 2027-02-13 for part 1263.
        store, _, env = self._baseline_then_change(with_fr=True)
        env.set_now("2027-02-16T12:00:00Z")
        res = ecfr.run(SCOPE, store, FakeHttp(ecfr_routes("2026-11-18", self.full, up_to_date_as_of="2027-02-15")), today(), "b3")
        ids = [e["event_id"] for e in res.events]
        self.assertIn("fr:2026-23435/ecfr-missing:16/1263:2027-02-13", ids)
        ev = next(e for e in res.events if e["event_type"] == "ecfr.expected_change_missing")
        self.assertEqual(ev["severity"], "P1")

    def test_b_no_missing_alarm_before_ecfr_catches_up(self):
        # SYNTHETIC: clock 2027-02-16 but eCFR title 16 only up to date as of 2027-02-12 -> too early to judge.
        store, _, env = self._baseline_then_change(with_fr=True)
        env.set_now("2027-02-16T12:00:00Z")
        res = ecfr.run(SCOPE, store, FakeHttp(ecfr_routes("2026-11-18", self.full, up_to_date_as_of="2027-02-12")), today(), "b4")
        self.assertNotIn("ecfr.expected_change_missing", [e["event_type"] for e in res.events])
        # eCFR caught up to the effective date itself (same-day loading grace) -> still no alarm
        res2 = ecfr.run(SCOPE, store, FakeHttp(ecfr_routes("2026-11-18", self.full, up_to_date_as_of="2027-02-13")), today(), "b5")
        self.assertNotIn("ecfr.expected_change_missing", [e["event_type"] for e in res2.events])


class AcceptanceC(unittest.TestCase):
    def test_c_uflpa_entity_list(self):
        with TempEnv("2026-08-04T01:00:00Z") as tmp:
            store = Store(tmp / "data")
            rows = lambda p: [fr_search_row("2026-15628")] if p.get("conditions[agencies][]") == "homeland-security-department" else []
            res, _ = run_fr(store, rows)
            self.assertTrue(res.ok, res.problems)
            ev = next(e for e in res.events if e["record_id"] == "fr:2026-15628")
            self.assertEqual(ev["event_type"], "fr.list_update")
            self.assertEqual(ev["severity"], "P1")
            self.assertEqual(ev["cfr_refs"], [])
            self.assertEqual(ev["agency"], ["DHS"])
            self.assertEqual(ev["fr_citation"], "91 FR 48913")
            self.assertIn("R6_watch_list", [h["rule"] for h in ev["relevance"]["rules_fired"]])
            self.assertEqual(ev["categories"], ["apparel", "home_textiles", "accessories", "textile_toys"])
            self.assertTrue(issue_title(ev).startswith("[P1][DHS][清单]"))


if __name__ == "__main__":
    unittest.main()
