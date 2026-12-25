"""A small data/ + calendar/ for the dashboard tests (batch 3a), made by running the real adapters on the recorded
official responses in tests/fixtures/ (no network), then adding a few synthetic lines that the dashboard must handle.

Synthetic (marked 合成):
- the history a removed source left behind (CPSC recalls, removed 2026-12-25): one recall event, its record snapshot,
  state, a failed health row and a failed entry in health/latest.json. The dashboard must not show any of it.
- one P3 event with no category (the 「范围外」 bucket and the 只看相关 default need one)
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

from .helpers import ECFR_FULL, FakeHttp, ecfr_routes, fr_routes, fr_search_row


def _fr_rows(p):
    if p.get("conditions[agencies][]") == "consumer-product-safety-commission" or p.get("conditions[cfr][part]") == "1263" \
            or p.get("conditions[docket_id]") == "CPSC-2023-0004":
        return [fr_search_row("2026-23435")]
    if p.get("conditions[agencies][]") == "homeland-security-department":
        return [fr_search_row("2026-15628")]
    return []


def build(tmp: Path, *, hostile: bool = False) -> tuple[Path, Path]:
    """Returns (data_dir, calendar_dir). Call inside TempEnv (pinned clock)."""
    data, cal = tmp / "data", tmp / "calendar"
    http = FakeHttp(fr_routes(_fr_rows), ecfr_routes("2026-11-18", ECFR_FULL))
    rows, _ = run_sources(["fr", "ecfr"], data_dir=data, calendar_dir=cal, http_factory=lambda: http)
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
    base = next(e for e in read_jsonl(events) if e["record_id"] == "fr:2026-15628")
    odd = dict(base, event_id="fr:2026-15628/odd", event_type="state.something_new", severity="P2",
               type_label_zh="新类型（合成）")
    # 合成：a P3 event that hit no rule (no category)
    p3 = dict(base, event_id="fr:2099-00001/published", record_id="fr:2099-00001", severity="P3", categories=[],
              event_type="fr.notice", type_label_zh="通知（合成）", title="Synthetic notice outside the scope",
              relevance={"tier": None, "rules_fired": [], "excluded_by": None, "explanation": "没有命中任何相关度规则，只入库。"})
    extra = [odd, p3]
    if hostile:
        bad = dict(base, event_id="fr:2099-99999/published", record_id="fr:2099-99999", severity="P1",
                   title='<script>alert("x")</script> & "quoted"', event_type="fr.final_rule",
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
    add_legacy_recall(data)
    return data, cal


LEGACY_RECALL_ID = "cpsc-recall:27147"


def add_legacy_recall(data: Path) -> None:
    """合成：what the CPSC recall source (removed 2026-12-25) left in data/ — the shape of the real lines on main
    3a50f32, values made up. A failed, long-ago entry in health/latest.json must neither open nor hold open a
    health issue, and none of it may reach the dashboard, the calendar or an issue."""
    ev = {"schema_version": "1.0", "event_id": f"{LEGACY_RECALL_ID}/published", "record_id": LEGACY_RECALL_ID,
          "event_type": "recall.published", "severity": "P1",
          "source": {"adapter": "cpsc_recall", "native_id": "27147", "fetched_at": "2026-12-20T00:17:00Z"},
          "jurisdiction": "US-federal", "agency": ["CPSC"], "title": "Synthetic Children's Pajama Recall",
          "summary_official": "Synthetic.", "dates": {"published": {"value": "2026-12-18", "from": "LastPublishDate"},
                                                       "recall": {"value": "2026-12-18", "from": "RecallDate"}},
          "cfr_refs": [], "docket_ids": [], "official_urls": {"html": "https://www.cpsc.gov/Recalls/2027/synthetic"},
          "content_fingerprint": "sha256:synthetic-recall", "categories": ["apparel"],
          "relevance": {"tier": "A", "rules_fired": [], "explanation": "合成"}, "related": [], "backfill": False,
          "first_seen_at": "2026-12-20T00:17:00Z",
          "recall": {"number": "27147", "products": ["Synthetic pajamas"], "product_types": ["Nightwear"],
                     "hazards": ["Synthetic hazard"], "remedies": ["Refund"], "units": ["About 1"],
                     "consumer_contact": "synthetic contact"}}
    append_jsonl(data / "events" / "2026-12.jsonl", [ev])
    append_jsonl(data / "records" / "cpsc_recall" / "cpsc-recall_27147.jsonl",
                 [{"record_id": LEGACY_RECALL_ID, "fetched_at": "2026-12-20T00:17:00Z", "fingerprint": "sha256:synthetic-recall",
                   "fields": {"recall_number": "27147", "consumer_contact": "synthetic contact"}}])
    (data / "state").mkdir(parents=True, exist_ok=True)
    (data / "state" / "cpsc_recall.json").write_text('{"cursor_date": "2026-12-18"}\n', encoding="utf-8")
    append_jsonl(data / "health" / "runs-2026-12.jsonl",
                 [{"run_at": "2026-12-20T00:18:00Z", "run_id": "2026-12-20T00:17:00Z-recall", "source": "cpsc_recall",
                   "ok": False, "problems": ["合成：旧来源最后一次失败"], "warnings": [], "records_seen": 0,
                   "query_attempts": {"business": 4}}])
    latest_path = data / "health" / "latest.json"
    latest = load(latest_path)
    latest["cpsc_recall"] = {"last_run_at": "2026-12-20T00:18:00Z", "last_success_at": "2026-12-01T00:17:00Z", "ok": False,
                             "problems": ["合成：旧来源最后一次失败"], "records_seen": 0}
    latest_path.write_text(json.dumps(latest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def dump(obj) -> str:
    return canonical_json(obj)


def events_on_disk(data: Path) -> list[dict]:
    out = []
    for p in sorted((data / "events").glob("*.jsonl")):
        out.extend(read_jsonl(p))
    return out


def load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))
