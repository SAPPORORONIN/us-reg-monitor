"""HTTP client with retries, compression and a per-run call log (used by health checks)."""
from __future__ import annotations

import gzip
import json
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from dataclasses import dataclass, field
from typing import Any

# Generic client name: no personal or project details are sent to the sources.
USER_AGENT = "reg-change-monitor/0.1 (python-urllib)"


class FetchError(RuntimeError):
    def __init__(self, url: str, status: int | None, message: str):
        super().__init__(f"{status} {url}: {message}")
        self.url, self.status, self.message = url, status, message


@dataclass
class CallLog:
    url: str
    status: int | None
    ms: int
    bytes: int = 0
    error: str | None = None


@dataclass
class HttpClient:
    timeout: int = 60
    retries: int = 3
    backoff: float = 2.0
    pause: float = 0.4  # be polite between calls
    calls: list[CallLog] = field(default_factory=list)

    def build_url(self, url: str, params: Any = None) -> str:
        if not params:
            return url
        query = urllib.parse.urlencode(params, doseq=True)
        return url + ("&" if "?" in url else "?") + query

    def get_bytes(self, url: str, params: Any = None, accept: str = "application/json") -> bytes:
        full = self.build_url(url, params)
        last: Exception | None = None
        for attempt in range(self.retries):
            start = time.monotonic()
            req = urllib.request.Request(full, headers={
                "User-Agent": USER_AGENT,
                "Accept": accept,
                "Accept-Encoding": "gzip, deflate",
            })
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    raw = resp.read()
                    enc = (resp.headers.get("Content-Encoding") or "").lower()
                    if enc == "gzip":
                        raw = gzip.decompress(raw)
                    elif enc == "deflate":
                        raw = zlib.decompress(raw)
                    self.calls.append(CallLog(full, resp.status, int((time.monotonic() - start) * 1000), len(raw)))
                    time.sleep(self.pause)
                    return raw
            except urllib.error.HTTPError as exc:
                body = exc.read()[:300].decode("utf-8", "replace")
                self.calls.append(CallLog(full, exc.code, int((time.monotonic() - start) * 1000), error=body))
                last = FetchError(full, exc.code, body)
                if exc.code not in (429, 500, 502, 503, 504):
                    raise last
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                self.calls.append(CallLog(full, None, int((time.monotonic() - start) * 1000), error=str(exc)))
                last = FetchError(full, None, str(exc))
            time.sleep(self.backoff * (attempt + 1))
        assert last is not None
        raise last

    def get_json(self, url: str, params: Any = None) -> Any:
        raw = self.get_bytes(url, params)
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise FetchError(self.build_url(url, params), 200, f"not JSON: {exc}") from exc

    def get_text(self, url: str, params: Any = None, accept: str = "application/xml") -> str:
        return self.get_bytes(url, params, accept=accept).decode("utf-8")
