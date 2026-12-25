"""A small data/ + calendar/ for the dashboard tests (batch 3a), made by running the real adapters on the recorded
official responses in tests/fixtures/ (no network), then adding a few synthetic lines that the dashboard must handle.

Synthetic (marked 合成):
- recall 27094 gets RecallDate 1999-04-07 (an old recall re-published, as seen on main 2026-12-25)
- record fr:2026-23435 gets a second snapshot line with a changed effective date and abstract (history view)
- one event with an unknown event type (must land in 「其他」, never filtered away)
- an outbox row: issue #1 for fr:2026-23435
- optionally a title with <script> (escaping test) and a non-official link (whitelist test)
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

from monitor.cli import run_sources
from monitor.util import append_jsonl, canonical_json, read_jsonl

from .helpers import ECFR_FULL, FakeHttp, ecfr_routes, fr_routes, fr_search_row, recalls


def _fr_rows(p):
    if p.get("conditions[agencies][]") == "consumer-product-safety-commission" or p.get("conditions[cfr][part]") == "1263" \
            or p.get("conditions[docket_id]") == "CPSC-2023-0004":
        return [fr_search_row("2026-23435")]
    if p.get("conditions[agencies][]") == "homeland-security-department":
        return [fr_search_row("2026-15628")]
    return []


def _recall_rows():
    rows = copy.deepcopy(recalls())
    for r in rows:
        if str(r["RecallNumber"]) == "27094":
            r["RecallDate"] = "1999-04-07T00:00:00"  # 合成：旧召回重新发布
    return rows


def build(tmp: Path, *, hostile: bool = False) -> tuple[Path, Path]:
    """Returns (data_dir, calendar_dir). Call inside TempEnv (pinned clock)."""
    data, cal = tmp / "data", tmp / "calendar"
    http = FakeHttp(fr_routes(_fr_rows), ecfr_routes("2026-11-18", ECFR_FULL), _recall_routes_obj())
    rows, _ = run_sources(["fr", "ecfr", "recall"], data_dir=data, calendar_dir=cal, http_factory=lambda: http)
    assert all(r["ok"] for r in rows), [r["problems"] for r in rows]

    # 合成：a second snapshot of the DFR record, so the history view has something to compare
    rec = data / "records" / "federal_register" / "fr_2026-23435.jsonl"
    first = next(read_jsonl(rec))
    second = copy.deepcopy(first)
    second["fetched_at"] = "2026-12-25T12:17:00Z"
    second["fields"]["effective_on"] = "2027-03-01"
    second["fields"]["abstract"] = first["fields"]["abstract"].replace("revised standard", "newly revised standard")
    second["fingerprint"] = "sha256:synthetic-second"
    append_jsonl(rec, [second])

    # 合成：an event type the dashboard has never heard of
    events = data / "events" / "2026-12.jsonl"
    base = next(e for e in read_jsonl(events) if e["record_id"] == "cpsc-recall:27137")
    odd = dict(base, event_id="cpsc-recall:27137/odd", event_type="state.something_new", severity="P2",
               type_label_zh="新类型（合成）")
    extra = [odd]
    if hostile:
        bad = dict(base, event_id="cpsc-recall:27137/hostile", record_id="cpsc-recall:99999", severity="P1",
                   title='<script>alert("x")</script> & "quoted"', event_type="recall.published",
                   official_urls={"html": "https://evil.example.com/phish", "api": "http://www.cpsc.gov/insecure"},
                   summary_official="<img src=x onerror=alert(1)>")
        extra.append(bad)
    append_jsonl(events, extra)

    append_jsonl(data / "outbox" / "published.jsonl",
                 [{"action": "create", "at": "2026-12-25T01:00:05Z", "event_id": "fr:2026-23435/published", "issue": 1}])
    if hostile:
        # 合成：an auto-close row as issues.auto_close writes it (outbox/closed.jsonl)
        append_jsonl(data / "outbox" / "closed.jsonl",
                     [{"action": "auto_close", "at": "2026-12-25T01:00:06Z", "issue": 7, "reason": "withdrawn",
                       "record_id": "fr:2026-15628"}])
    return data, cal


def _recall_routes_obj():
    from .helpers import recall_routes
    return recall_routes(rows=_recall_rows())


def dump(obj) -> str:
    return canonical_json(obj)


def events_on_disk(data: Path) -> list[dict]:
    out = []
    for p in sorted((data / "events").glob("*.jsonl")):
        out.extend(read_jsonl(p))
    return out


def load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))
