from __future__ import annotations

from dataclasses import asdict, dataclass, field

from ..http import HttpClient
from ..util import iso, utcnow


@dataclass
class RunResult:
    source: str
    run_id: str
    ok: bool = True
    problems: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    records_seen: int = 0
    new_records: int = 0
    changed_records: int = 0
    events: list[dict] = field(default_factory=list)
    sanity: dict = field(default_factory=dict)
    canary: dict = field(default_factory=dict)
    freshness: dict = field(default_factory=dict)
    quarantined: str | None = None
    backfill: bool = False
    truncated: list[str] = field(default_factory=list)
    horizon: dict = field(default_factory=dict)  # FR catch-up queries (L1): how many ran, documents they returned

    def fail(self, msg: str) -> None:
        self.ok = False
        self.problems.append(msg)

    def health_row(self, http: HttpClient) -> dict:
        calls = [c for c in http.calls]
        return {
            "run_at": iso(utcnow()),
            "run_id": self.run_id,
            "source": self.source,
            "ok": self.ok,
            "problems": self.problems,
            "warnings": self.warnings,
            "records_seen": self.records_seen,
            "new_records": self.new_records,
            "changed_records": self.changed_records,
            "events_written": len(self.events),
            "sanity": self.sanity,
            "canary": self.canary,
            "freshness": self.freshness,
            "http_calls": len(calls),
            "http_errors": [asdict(c) for c in calls if c.status is None or c.status >= 400][:10],
            "quarantined": self.quarantined,
            "backfill": self.backfill,
            **({"horizon": self.horizon} if self.horizon else {}),
            # batch 3a: structured retry counts for the dashboard. A client without a counter (tests) leaves it out.
            **({"http_retries": http.retries_done} if isinstance(getattr(http, "retries_done", None), int) else {}),
        }


def retries_of(row: dict) -> int | None:
    """HTTP retries in one health row. None = not recorded (rows written before batch 3a have no http_retries; the
    dashboard shows 未记录 for them). The per-query attempts (query_attempts) belonged to the CPSC recall source,
    removed 2026-12-25; its health rows are no longer read."""
    if "http_retries" not in row:
        return None
    return int(row.get("http_retries") or 0)


def missing_fields(obj: dict, required: list[str]) -> list[str]:
    return [k for k in required if k not in obj or obj.get(k) in (None, "")]
