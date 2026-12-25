"""Test helpers: a fake HTTP client that serves recorded official API responses from tests/fixtures/."""
from __future__ import annotations

import copy
import json
import os
import tempfile
import urllib.parse
from pathlib import Path

from monitor.adapters.federal_register import API_FIELDS
from monitor.http import CallLog, FetchError
from monitor.issues import DASHBOARD_MARKER, HEALTH_MARKER, _MARKER_RE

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
        self.slept: list[float] = []  # adapters pause through http.sleep when it exists; tests record, never wait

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

    def sleep(self, seconds):
        self.slept.append(seconds)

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

    current: "TempEnv | None" = None

    def __enter__(self):
        TempEnv.current = self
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


# ---------- eCFR ----------
# The 2026-11-17 text is the version in force since 2024-01-01, so it also serves the 2024-01-01 request.
ECFR_FULL = {"2024-01-01": (FIX / "ecfr" / "full-16-1263.3-2026-11-17.xml").read_text(),
             "2026-11-17": (FIX / "ecfr" / "full-16-1263.3-2026-11-17.xml").read_text(),
             "2026-11-18": (FIX / "ecfr" / "full-16-1263.3-2026-11-18.xml").read_text()}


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
    from monitor.config import load_scope
    s = load_scope()
    s.sources["ecfr"]["canary"]["expect_version_date"] = date
    return s




# ---------- GitHub ----------
class FakeGitHub:
    """In-memory stand-in for monitor.issues.GitHub (no network)."""

    def __init__(self):
        self.issues, self.comments, self.labels = {}, [], set()

    def find_issues(self):
        out = {}
        for it in self.issues.values():
            m = _MARKER_RE.search(it["body"])
            if m:
                out[m.group(1)] = it
            if HEALTH_MARKER in it["body"]:
                out["__health__"] = it
            if DASHBOARD_MARKER in it["body"]:
                out["__dashboard__"] = it
        return out

    def ensure_labels(self, names):
        self.labels |= set(names)

    def create_issue(self, title, body, labels):
        n = len(self.issues) + 1
        self.issues[n] = {"number": n, "title": title, "body": body, "labels": labels, "state": "open"}
        return self.issues[n]

    def comment(self, number, body):
        self.comments.append((number, body))

    def list_comments(self, number):
        return [{"body": b} for n, b in self.comments if n == number]

    def set_state(self, number, state):
        self.issues[number]["state"] = state


