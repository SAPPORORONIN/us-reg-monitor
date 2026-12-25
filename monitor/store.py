"""Record snapshots (append-only history), events, run state and quarantine on disk."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from .util import append_jsonl, iso, read_json, read_jsonl, safe_name, sha256, utcnow, write_json


@dataclass
class UpsertResult:
    status: str            # "new" | "changed" | "same"
    previous: dict | None  # previous snapshot line, if any
    current: dict          # current snapshot line
    seq: int = 0           # 1-based position the current line has (or would get) in the record's history


class Store:
    """data/
         records/<source>/<record>.jsonl   one line per substantive change (fingerprint)
         events/<YYYY-MM>.jsonl            change events, unique event_id
         state/<source>.json               cursor: last successful run, newest date seen
         health/runs-<YYYY-MM>.jsonl       one line per adapter per run
         health/latest.json                last result per adapter
         health/last_run.json              when the last run finished and which sources it covered
         quarantine/<source>/<run>.json    responses that failed checks (never merged into records)
    """

    def __init__(self, root: Path):
        self.root = Path(root)
        self._event_ids: set[str] | None = None

    # ---- records ----
    def record_path(self, source: str, record_id: str) -> Path:
        return self.root / "records" / source / f"{safe_name(record_id)}.jsonl"

    def history(self, source: str, record_id: str) -> list[dict]:
        return list(read_jsonl(self.record_path(source, record_id)))

    def latest(self, source: str, record_id: str) -> dict | None:
        hist = self.history(source, record_id)
        return hist[-1] if hist else None

    def compare(self, source: str, record_id: str, fields: dict, meta: dict | None = None) -> UpsertResult:
        """What upsert would do, without writing. Adapters build and store events first, then `commit` the snapshot,
        so a crash or a failed fetch in between leaves the old snapshot and the change is seen again next run."""
        fp = sha256(fields)
        hist = self.history(source, record_id)
        prev = hist[-1] if hist else None
        line = {"record_id": record_id, "fetched_at": iso(utcnow()), "fingerprint": fp, "fields": fields, "meta": meta or {}}
        if prev and prev.get("fingerprint") == fp:
            return UpsertResult("same", prev, prev, len(hist))
        return UpsertResult("changed" if prev else "new", prev, line, len(hist) + 1)

    def commit(self, source: str, result: UpsertResult) -> None:
        if result.status != "same":
            append_jsonl(self.record_path(source, result.current["record_id"]), [result.current])

    def upsert(self, source: str, record_id: str, fields: dict, meta: dict | None = None) -> UpsertResult:
        res = self.compare(source, record_id, fields, meta)
        self.commit(source, res)
        return res

    def iter_latest(self, source: str) -> Iterable[dict]:
        folder = self.root / "records" / source
        if not folder.exists():
            return
        for path in sorted(folder.glob("*.jsonl")):
            rows = list(read_jsonl(path))
            if rows:
                yield rows[-1]

    # ---- events ----
    def _load_event_ids(self) -> set[str]:
        if self._event_ids is None:
            self._event_ids = {e["event_id"] for e in self.iter_events()}
        return self._event_ids

    def iter_events(self) -> Iterable[dict]:
        folder = self.root / "events"
        if not folder.exists():
            return
        for path in sorted(folder.glob("*.jsonl")):
            yield from read_jsonl(path)

    def has_event(self, event_id: str) -> bool:
        return event_id in self._load_event_ids()

    def add_events(self, events: list[dict]) -> list[dict]:
        """Append events whose event_id is new. Returns the ones actually written."""
        ids = self._load_event_ids()
        fresh = []
        for ev in events:
            if ev["event_id"] in ids:
                continue
            ids.add(ev["event_id"])
            fresh.append(ev)
        by_month: dict[str, list[dict]] = {}
        for ev in fresh:
            by_month.setdefault(ev["first_seen_at"][:7], []).append(ev)
        for month, rows in by_month.items():
            append_jsonl(self.root / "events" / f"{month}.jsonl", rows)
        return fresh

    # ---- state ----
    def state(self, source: str) -> dict:
        return read_json(self.root / "state" / f"{source}.json", {}) or {}

    def save_state(self, source: str, state: dict) -> None:
        write_json(self.root / "state" / f"{source}.json", state)

    # ---- health ----
    def write_health(self, rows: list[dict]) -> None:
        if not rows:
            return
        now = utcnow()
        append_jsonl(self.root / "health" / f"runs-{now:%Y-%m}.jsonl", rows)
        latest = read_json(self.root / "health" / "latest.json", {}) or {}
        for row in rows:
            entry = latest.get(row["source"], {})
            entry.update({"last_run_at": row["run_at"], "ok": row["ok"], "problems": row["problems"],
                          "records_seen": row["records_seen"]})
            if row["ok"]:
                entry["last_success_at"] = row["run_at"]
            latest[row["source"]] = entry
        write_json(self.root / "health" / "latest.json", latest)
        write_json(self.root / "health" / "last_run.json", {"run_at": iso(now), "run_id": rows[0]["run_id"].rsplit("-", 1)[0],
                                                           "sources": [r["source"] for r in rows],
                                                           "ok": all(r["ok"] for r in rows)})

    def health_latest(self) -> dict:
        return read_json(self.root / "health" / "latest.json", {}) or {}

    # ---- quarantine ----
    def quarantine(self, source: str, run_id: str, payload: dict) -> Path:
        path = self.root / "quarantine" / source / f"{safe_name(run_id)}.json"
        write_json(path, payload)
        return path
