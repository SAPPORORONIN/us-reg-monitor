"""Test helpers: a fake HTTP client that serves recorded official API responses from tests/fixtures/."""
from __future__ import annotations

import json
import os
import tempfile
import urllib.parse
from pathlib import Path

from monitor.adapters.federal_register import API_FIELDS
from monitor.http import CallLog, FetchError

FIX = Path(__file__).parent / "fixtures"


def fr_doc(number: str) -> dict:
    return json.loads((FIX / "fr" / f"{number}.json").read_text(encoding="utf-8"))


def fr_search_row(number: str) -> dict:
    d = fr_doc(number)
    return {k: d.get(k) for k in API_FIELDS}


def recalls() -> list[dict]:
    return json.loads((FIX / "recall" / "recalls-2026-11-01_2026-12-24.json").read_text(encoding="utf-8"))


class FakeHttp:
    """Route = function(path, params) -> object | str | Exception | None (None = not handled)."""

    def __init__(self, *routes):
        self.routes = list(routes)
        self.calls: list[CallLog] = []
        self.requested: list[tuple[str, dict]] = []

    def _dispatch(self, url: str, params):
        parsed = urllib.parse.urlparse(url)
        q = urllib.parse.parse_qs(parsed.query)
        if params:
            for k, v in (params.items() if isinstance(params, dict) else params):
                q.setdefault(k, []).append(v)
        flat = {k: (v if len(v) > 1 else v[0]) for k, v in q.items()}
        self.requested.append((parsed.netloc + parsed.path, flat))
        for route in self.routes:
            out = route(parsed.netloc + parsed.path, flat)
            if out is not None:
                if isinstance(out, Exception):
                    self.calls.append(CallLog(url, getattr(out, "status", None), 1, error=str(out)))
                    raise out
                self.calls.append(CallLog(url, 200, 1))
                return out
        self.calls.append(CallLog(url, 404, 1))
        raise FetchError(url, 404, "no fake route")

    def get_json(self, url, params=None):
        return self._dispatch(url, params)

    def get_text(self, url, params=None, accept="application/xml"):
        return self._dispatch(url, params)


# ---------- standard routes ----------
def fr_routes(search_results=None, *, sanity_count=948, sanity_date="2026-12-24", canary=None, single=None):
    """search_results: callable(params) -> list of rows, or a dict query-key -> rows."""
    search_results = search_results or (lambda p: [])
    single = single or {}

    def route(path, p):
        if not path.startswith("www.federalregister.gov/api/v1/documents"):
            return None
        if path.endswith("/documents.json"):
            if p.get("per_page") == "1":  # sanity query
                return {"count": sanity_count, "results": [{"publication_date": sanity_date, "document_number": "x"}] if sanity_count else []}
            rows = search_results(p)
            return {"count": len(rows), "results": rows}
        num = path.rsplit("/", 1)[-1].removesuffix(".json")
        if "," in num:
            return {"count": 0, "results": [single[n] for n in num.split(",") if n in single]}
        if canary is not None and num == "2026-23435":
            return canary
        if num in single:
            return single[num]
        if (FIX / "fr" / f"{num}.json").exists():
            return fr_doc(num)
        return None
    return route


def recall_routes(rows=None, *, sanity=None, canary=None):
    data = recalls()

    def route(path, p):
        if not path.startswith("www.saferproducts.gov/RestWebServices/Recall"):
            return None
        if "RecallNumber" in p:
            return canary if canary is not None else [r for r in data if r["RecallNumber"] == p["RecallNumber"]]
        if "RecallDateStart" in p:
            return sanity if sanity is not None else data
        return rows if rows is not None else data
    return route


class TempEnv:
    """Pins the clock (MONITOR_NOW) and gives a temp data dir."""

    def __init__(self, now: str):
        self.now = now

    def __enter__(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = os.environ.get("MONITOR_NOW")
        os.environ["MONITOR_NOW"] = self.now
        return Path(self.tmp.name)

    def set_now(self, now: str):
        os.environ["MONITOR_NOW"] = now

    def __exit__(self, *exc):
        if self.old is None:
            os.environ.pop("MONITOR_NOW", None)
        else:
            os.environ["MONITOR_NOW"] = self.old
        self.tmp.cleanup()
