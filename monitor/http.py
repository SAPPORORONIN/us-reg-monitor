"""HTTP client with retries, compression, a whole-run time budget and a per-run call log (used by health checks)."""
from __future__ import annotations

import email.utils
import gzip
import http.client
import json
import random
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from dataclasses import dataclass, field
from typing import Any, Callable

# Generic client name: no personal or project details are sent to the sources.
USER_AGENT = "reg-change-monitor/0.1 (python-urllib)"
RETRY_STATUS = (429, 500, 502, 503, 504)
MAX_RETRY_AFTER = 120  # seconds; a longer Retry-After is treated as this (and still bounded by the run budget)


class FetchError(RuntimeError):
    def __init__(self, url: str, status: int | None = None, message: str = ""):
        super().__init__(f"{status} {url}: {message}")
        self.url, self.status, self.message = url, status, message


class BudgetExceeded(FetchError):
    """The whole run's time budget is used up. Adapters let this propagate, so the run ends early, still writes its
    health record and publishes, instead of being killed by the workflow timeout with nothing recorded."""

    def __init__(self, url: str, status: int | None = None, message: str = "整轮时限已到，本次运行不再发请求"):
        super().__init__(url, status, message)


@dataclass
class CallLog:
    url: str
    status: int | None
    ms: int
    bytes: int = 0
    error: str | None = None


def _retry_after(value: str | None) -> float | None:
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        when = email.utils.parsedate_to_datetime(value)
        return max(0.0, when.timestamp() - time.time())
    except (TypeError, ValueError):
        return None


def _looks_like_html(raw: bytes) -> bool:
    head = raw[:512].lstrip().lower()
    return head.startswith(b"<!doctype html") or head.startswith(b"<html")


@dataclass
class HttpClient:
    timeout: int = 60
    retries: int = 3
    backoff: float = 2.0
    pause: float = 0.4  # be polite between calls
    deadline: float | None = None  # time.monotonic() value after which no request is started
    calls: list[CallLog] = field(default_factory=list)
    retries_done: int = 0  # retries this run (429/5xx, cut-off body, HTML page); written to the health row
    opener: Callable = urllib.request.urlopen
    sleep: Callable[[float], None] = time.sleep

    def build_url(self, url: str, params: Any = None) -> str:
        if not params:
            return url
        query = urllib.parse.urlencode(params, doseq=True)
        return url + ("&" if "?" in url else "?") + query

    def _remaining(self) -> float | None:
        return None if self.deadline is None else self.deadline - time.monotonic()

    def _wait(self, seconds: float, url: str) -> None:
        rem = self._remaining()
        if rem is not None and seconds >= rem:
            raise BudgetExceeded(url)
        self.sleep(seconds)

    def get_bytes(self, url: str, params: Any = None, accept: str = "application/json") -> bytes:
        full = self.build_url(url, params)
        last: Exception | None = None
        for attempt in range(self.retries):
            rem = self._remaining()
            if rem is not None and rem <= 0:
                raise BudgetExceeded(full)
            timeout = self.timeout if rem is None else max(1, min(self.timeout, int(rem)))
            start = time.monotonic()
            req = urllib.request.Request(full, headers={
                "User-Agent": USER_AGENT,
                "Accept": accept,
                "Accept-Encoding": "gzip, deflate",
            })
            wait = self.backoff * (attempt + 1) + random.uniform(0, 1)
            try:
                with self.opener(req, timeout=timeout) as resp:
                    raw = resp.read()
                    enc = (resp.headers.get("Content-Encoding") or "").lower()
                    if enc == "gzip":
                        raw = gzip.decompress(raw)
                    elif enc == "deflate":
                        try:
                            raw = zlib.decompress(raw)
                        except zlib.error:
                            raw = zlib.decompress(raw, -zlib.MAX_WBITS)  # raw deflate without zlib header
                    self.calls.append(CallLog(full, resp.status, int((time.monotonic() - start) * 1000), len(raw)))
                    if self.pause:
                        self.sleep(self.pause)
                    return raw
            except urllib.error.HTTPError as exc:
                body = exc.read()[:300].decode("utf-8", "replace")
                self.calls.append(CallLog(full, exc.code, int((time.monotonic() - start) * 1000), error=body))
                last = FetchError(full, exc.code, body)
                if exc.code not in RETRY_STATUS:
                    raise last
                if exc.code == 429:
                    ra = _retry_after(exc.headers.get("Retry-After") if exc.headers else None)
                    if ra is not None:
                        wait = min(ra, MAX_RETRY_AFTER) + random.uniform(0, 1)
            except (urllib.error.URLError, TimeoutError, OSError, EOFError, http.client.HTTPException, zlib.error) as exc:
                # OSError covers connection resets and gzip.BadGzipFile; HTTPException covers IncompleteRead and
                # RemoteDisconnected; EOFError and zlib.error come from a body cut off in the middle.
                self.calls.append(CallLog(full, None, int((time.monotonic() - start) * 1000), error=f"{type(exc).__name__}: {exc}"[:300]))
                last = FetchError(full, None, f"{type(exc).__name__}: {exc}")
            if attempt < self.retries - 1:
                self.retries_done += 1
                self._wait(wait, full)
        assert last is not None
        raise last

    def get_json(self, url: str, params: Any = None) -> Any:
        raw = self.get_bytes(url, params)
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            kind = "HTML page (verification or error page?)" if _looks_like_html(raw) else "not JSON"
            raise FetchError(self.build_url(url, params), 200, f"{kind}: {exc}") from exc

    def get_text(self, url: str, params: Any = None, accept: str = "application/xml") -> str:
        """XML text. An HTML page (a captcha / verification or error page served with 200) is a failure, never text
        to compare, otherwise it would show up as a P1 'text changed'."""
        full = self.build_url(url, params)
        last: FetchError | None = None
        for attempt in range(self.retries):
            raw = self.get_bytes(url, params, accept=accept)
            if not _looks_like_html(raw):
                return raw.decode("utf-8")
            last = FetchError(full, 200, "got an HTML page instead of XML (verification or error page?)")
            self.calls.append(CallLog(full, 200, 0, len(raw), error="HTML page instead of XML"))
            if attempt < self.retries - 1:
                self.retries_done += 1
                self._wait(self.backoff * (attempt + 1), full)
        assert last is not None
        raise last
