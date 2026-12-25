"""Unified change-event format (schema 1.0) and stable event IDs."""
from __future__ import annotations

from typing import Any

from . import SCHEMA_VERSION
from .util import iso, short_hash, utcnow

# "recall" stays in the list although the CPSC recall source was removed on 2026-12-25: every event carries every key
# (null when unused), and dropping it would change the shape of FR and eCFR events.
DATE_FIELDS = ("published", "effective", "comment_close", "dfr_withdrawal_deadline", "compliance", "ibr_approval",
               "amended", "recall")


def date_entry(value: Any, source_field: str, excerpt: str | None = None) -> dict | None:
    if not value:
        return None
    out = {"value": str(value)[:10], "from": source_field}
    if excerpt:
        out["excerpt"] = excerpt
    return out


def _token(value: Any) -> str:
    s = "" if value is None else str(value)
    if s.startswith("sha256:"):
        return "h" + s.split(":", 1)[1][:10]
    return s if (len(s) <= 20 and s and all(ch.isalnum() or ch in "-._" for ch in s)) else "h" + short_hash(value)


def change_event_id(record_id: str, field: str, new_value: Any, old_value: Any = None, seq: int | None = None) -> str:
    """fr:2026-23435/changed:effective_on:2027-03-15 ; long values use a short hash.

    With old_value the ID names both ends (old~new); with seq (the snapshot's position in the record history) an
    exact repeat such as A->B->A->B also yields distinct events instead of the second A->B being dropped as a
    duplicate. Both are deterministic, so a retried run rebuilds the same ID and the store still de-duplicates."""
    token = _token(new_value)
    if old_value is not None:
        token = f"{_token(old_value)}~{token}"
    if seq is not None:
        token = f"v{seq}:{token}"
    return f"{record_id}/changed:{field}:{token}"


def make_event(*, event_id: str, record_id: str, event_type: str, severity: str, source: dict, jurisdiction: str,
               agency: list[str], title: str, summary_official: str | None, dates: dict, cfr_refs: list[dict],
               docket_ids: list[str], official_urls: dict, content_fingerprint: str, fingerprint_fields: list[str],
               categories: list[str], relevance: dict, status: str | None = None, related: list[str] | None = None,
               diff: list[dict] | None = None, backfill: bool = False, extra: dict | None = None) -> dict:
    now = iso(utcnow())
    ev = {
        "schema_version": SCHEMA_VERSION,
        "event_id": event_id,
        "record_id": record_id,
        "event_type": event_type,
        "severity": severity,
        "source": source,
        "jurisdiction": jurisdiction,
        "agency": agency,
        "title": title,
        "summary_official": summary_official,
        "dates": {k: dates.get(k) for k in DATE_FIELDS},
        "cfr_refs": cfr_refs,
        "docket_ids": docket_ids,
        "official_urls": official_urls,
        "content_fingerprint": content_fingerprint,
        "fingerprint_fields": fingerprint_fields,
        "categories": categories,
        "relevance": relevance,
        "status": status,
        "related": related or [],
        "diff": diff,
        "backfill": backfill,
        "first_seen_at": now,
    }
    if extra:
        ev.update(extra)
    return ev


def diff_fields(before: dict | None, after: dict) -> list[dict]:
    if not before:
        return []
    keys = sorted(set(before) | set(after))
    return [{"field": k, "before": before.get(k), "after": after.get(k)} for k in keys if before.get(k) != after.get(k)]


def downgrade(sev: str) -> str:
    return {"P1": "P2", "P2": "P3"}.get(sev, sev)
