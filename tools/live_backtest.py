"""Live acceptance backtest against the official APIs (not part of the offline test suite).

Usage: MONITOR_NOW=2026-12-25T03:00:00Z python -I tools/live_backtest.py   (run from the repo root)
Prints one line per check and exits 1 if any check fails.
"""
from __future__ import annotations

import datetime as dt
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from monitor import calendar as cal_mod  # noqa: E402
from monitor.adapters import ecfr, federal_register  # noqa: E402
from monitor.config import load_scope  # noqa: E402
from monitor.http import HttpClient  # noqa: E402
from monitor.store import Store  # noqa: E402
from monitor.util import today  # noqa: E402

FR = "https://www.federalregister.gov/api/v1"
EC = "https://www.ecfr.gov/api/versioner/v1"
results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok, detail))
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail else ""))


def main() -> int:
    scope = load_scope()
    http = HttpClient()
    t = today()
    with tempfile.TemporaryDirectory() as tmp:
        store = Store(Path(tmp))
        # --- A: FR 2026-23435 through the real search path (docket watch query) ---
        rows = federal_register._paginate(http, FR, federal_register._search_params(
            dt.date(2026, 11, 1), 50, [("conditions[docket_id]", "CPSC-2023-0004")]), 2, federal_register.RunResult("x", "x"), "a")
        doc = next((r for r in rows if r["document_number"] == "2026-23435"), None)
        check("A1 docket query finds 2026-23435", doc is not None)
        f = federal_register.normalize(doc, scope)
        store.upsert("federal_register", "fr:2026-23435", f)
        ev = federal_register.build_event(scope, f, "x", kind="published", today=t, linked=None, diff=None, backfill=False,
                                          record_id="fr:2026-23435")
        check("A2 classified as direct final rule", ev["event_type"] == "fr.direct_final_rule", ev["official_action"])
        check("A3 severity P1 with R0+R1", ev["severity"] == "P1" and {"R0_watch_docket", "R1_cfr_part"} <=
              {h["rule"] for h in ev["relevance"]["rules_fired"]}, ev["relevance"]["explanation"][:80])
        check("A4 effective 2027-02-13", (ev["dates"]["effective"] or {}).get("value") == "2027-02-13")
        check("A5 withdrawal deadline 2026-12-18 parsed from dates text",
              (ev["dates"]["dfr_withdrawal_deadline"] or {}).get("value") == "2026-12-18")
        store.add_events([ev])
        cal = cal_mod.build(store, t)
        kinds = {(e["date"], e["kind"]) for e in cal["upcoming"] if e["record_id"] == "fr:2026-23435"}
        od = [e["date"] for e in cal["past_deadline_unconfirmed"] if e["record_id"] == "fr:2026-23435"]
        check("A6 calendar has effective date and the withdrawal deadline",
              ("2027-02-13", "effective") in kinds and (od == ["2026-12-18"] or ("2026-12-18", "dfr_withdrawal_deadline") in kinds),
              f"upcoming={sorted(kinds)} past_deadline={od}")
        # withdrawal status today
        later = federal_register._paginate(http, FR, federal_register._search_params(
            dt.date(2026, 11, 19), 50, [("conditions[docket_id]", "CPSC-2023-0004")]), 2, federal_register.RunResult("x", "x"), "w")
        later += federal_register._paginate(http, FR, federal_register._search_params(
            dt.date(2026, 11, 19), 50, [("conditions[cfr][title]", "16"), ("conditions[cfr][part]", "1263")]), 2,
            federal_register.RunResult("x", "x"), "w2")
        wd = [r["document_number"] for r in later if "withdraw" in (r.get("action") or "").lower()]
        check("A7 no withdrawal notice for docket CPSC-2023-0004 / 16 CFR 1263 after 2026-11-18", not wd,
              f"later documents: {[r['document_number'] for r in later] or 'none'}")

        # --- B: eCFR 16 CFR 1263.3 ---
        v = http.get_json(f"{EC}/versions/title-16.json", {"part": "1263"})
        dates = sorted(x["date"] for x in v["content_versions"] if x["identifier"] == "1263.3")
        check("B1 eCFR 1263.3 has a version dated 2026-11-18", "2026-11-18" in dates, str(dates))
        prev = max(d for d in dates if d < "2026-11-18")
        old = http.get_text(f"{EC}/full/{prev}/title-16.xml", {"part": "1263", "section": "1263.3"})
        new = http.get_text(f"{EC}/full/2026-11-18/title-16.xml", {"part": "1263", "section": "1263.3"})
        sec = {"title": 16, "part": "1263", "section": "1263.3"}
        fields = {"name": "§ 1263.3", "latest_date": "2026-11-18"}
        bev = ecfr.classify_change(scope, "ecfr:16/1263.3", sec, fields, prev, "2026-11-18", old, new,
                                   ecfr.relevance_for_part(scope, 16, "1263"), list(store.iter_latest("federal_register")), "x")
        check("B2 classified as pending amendment (text unchanged, amendment link added)",
              bev["event_type"] == "ecfr.pending_amendment_noted", "; ".join(bev["notes"])[:120])
        check("B3 linked to FR 2026-23435 via 91 FR 74090", bev["related"] == ["fr:2026-23435"], str(bev["related"]))
        titles = http.get_json(f"{EC}/titles.json")
        asof = next(x["up_to_date_as_of"] for x in titles["titles"] if x["number"] == 16)
        check("B4 eCFR cannot show future versions yet (expected)", asof < "2027-02-13", f"title 16 up_to_date_as_of {asof}")

        # --- C: UFLPA entity list notice 2026-15628 ---
        rows = federal_register._paginate(http, FR, federal_register._search_params(
            dt.date(2026, 7, 1), 50, [("conditions[agencies][]", "homeland-security-department"),
                                      ("conditions[term]", '"Uyghur Forced Labor"')]), 2, federal_register.RunResult("x", "x"), "c")
        doc = next((r for r in rows if r["document_number"] == "2026-15628"), None)
        check("C1 DHS query finds 2026-15628", doc is not None, f"{len(rows)} DHS UFLPA documents since 2026-07-01")
        cf = federal_register.normalize(doc, scope)
        cev = federal_register.build_event(scope, cf, "x", kind="published", today=t, linked=None, diff=None, backfill=False,
                                           record_id="fr:2026-15628")
        check("C2 list update, P1, no CFR reference", cev["event_type"] == "fr.list_update" and cev["severity"] == "P1"
              and cev["cfr_refs"] == [], f"{cev['event_type']} {cev['severity']}")
    return 0 if all(ok for _, ok, _ in results) else 1


if __name__ == "__main__":
    sys.exit(main())
