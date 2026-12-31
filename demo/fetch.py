"""Fetches public files once: every answer is kept in a cache folder and never asked for twice.

The requests carry a generic client name and nothing else about who runs them.
"""

from __future__ import annotations

import hashlib
import time
import urllib.error
import urllib.request
from pathlib import Path

CLIENT = "demo-data-fetch/1.0"
# Seconds between two requests to the same host. SEC asks for at most 10 a second.
PACE = 0.25


class FetchError(Exception):
    pass


class Fetcher:
    def __init__(self, cache: Path, *, offline: bool = False) -> None:
        self.cache = Path(cache)
        self.cache.mkdir(parents=True, exist_ok=True)
        self.offline = offline
        self.requests = 0
        self._last: dict[str, float] = {}

    def get(self, url: str, *, attempts: int = 3) -> bytes:
        path = self.cache / hashlib.sha256(url.encode()).hexdigest()[:32]
        if path.exists():
            return path.read_bytes()
        if self.offline:
            raise FetchError(f"Not in the cache and offline: {url}")
        host = url.split("/")[2]
        for attempt in range(1, attempts + 1):
            wait = self._last.get(host, 0) + PACE - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            self._last[host] = time.monotonic()
            self.requests += 1
            request = urllib.request.Request(url, headers={"User-Agent": CLIENT})
            try:
                with urllib.request.urlopen(request, timeout=30) as response:
                    body = response.read()
                break
            except urllib.error.HTTPError as error:
                # A refusal is final; only a busy server is worth asking again.
                if error.code not in (429, 500, 502, 503, 504) or attempt == attempts:
                    raise FetchError(f"{error.code} from {url}") from error
            except (urllib.error.URLError, TimeoutError) as error:
                if attempt == attempts:
                    raise FetchError(f"No answer from {url}: {error}") from error
            time.sleep(2 * attempt)
        partial = path.with_suffix(".part")
        partial.write_bytes(body)
        partial.replace(path)
        return body
