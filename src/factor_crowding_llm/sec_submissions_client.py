"""Direct httpx client for the SEC EDGAR submissions API.

Per CLAUDE.md §1 rule 5 + portfolio-research-rules.md Gate F (lifted
2026-04-28): direct httpx calls to `data.sec.gov` are explicitly allowed
for X1. We do NOT route through:

  - shared_utils.sec_client  (cache-or-queue daemon API)
  - mcp__sec_* / mcp__edgar_* tools

instead, this module is a self-contained, token-bucket rate-limited,
User-Agent compliant client for the submissions / filings JSON API.

SEC Fair Access policy mandates:
  - Identifying User-Agent header with contact email
  - <= 10 requests / second
  - Honor 429 / Retry-After

Endpoint reference:
  - submissions: https://data.sec.gov/submissions/CIK<10-padded>.json
  - filing index: https://www.sec.gov/cgi-bin/browse-edgar?...
  - 13F-HR raw doc: https://www.sec.gov/Archives/edgar/data/<cik>/<accession-no-dashes>/<accession>-index.html

This module exposes only the read paths needed by Day 1 first-fetch
verification + Day 2-4 13F filings download.
"""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from .manifest import REPO_ROOT


USER_AGENT = "factor_crowding_llm/1.0 (contact: fawkes4700@gmail.com)"
DEFAULT_BASE_DATA = "https://data.sec.gov"
DEFAULT_BASE_WWW = "https://www.sec.gov"
RATE_LIMIT_PER_SEC = 10  # SEC Fair Access cap
DEFAULT_TIMEOUT = httpx.Timeout(30.0, connect=15.0, read=60.0)
CACHE_ROOT = REPO_ROOT / "data" / "cache" / "sec_submissions"


def _padded_cik(cik: str | int) -> str:
    """SEC submissions API requires a left-zero-padded 10-digit CIK."""
    return str(cik).lstrip("0").zfill(10)


@dataclass
class _TokenBucket:
    """Simple token bucket: 10 tokens/sec capacity 10."""
    rate: float = float(RATE_LIMIT_PER_SEC)
    capacity: float = float(RATE_LIMIT_PER_SEC)
    tokens: float = field(default=float(RATE_LIMIT_PER_SEC))
    last: float = field(default_factory=time.monotonic)
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    async def acquire(self, n: float = 1.0) -> None:
        async with self._lock:
            now = time.monotonic()
            elapsed = now - self.last
            self.tokens = min(self.capacity, self.tokens + elapsed * self.rate)
            self.last = now
            if self.tokens >= n:
                self.tokens -= n
                return
            need = (n - self.tokens) / self.rate
            await asyncio.sleep(need)
            now2 = time.monotonic()
            elapsed2 = now2 - self.last
            self.tokens = min(self.capacity, self.tokens + elapsed2 * self.rate)
            self.last = now2
            self.tokens = max(0.0, self.tokens - n)


@dataclass
class SecSubmissionsClient:
    """Async direct-httpx client for SEC EDGAR submissions JSON.

    Usage:
        async with SecSubmissionsClient() as c:
            data = await c.fetch_submissions("0001167557")  # AQR Capital Management LLC
    """

    user_agent: str = USER_AGENT
    base_data: str = DEFAULT_BASE_DATA
    base_www: str = DEFAULT_BASE_WWW
    bucket: _TokenBucket = field(default_factory=_TokenBucket)
    cache_root: Path = field(default_factory=lambda: CACHE_ROOT)
    use_cache: bool = True
    _client: httpx.AsyncClient | None = None

    async def __aenter__(self) -> "SecSubmissionsClient":
        self._client = httpx.AsyncClient(
            timeout=DEFAULT_TIMEOUT,
            headers={
                "User-Agent": self.user_agent,
                "Accept-Encoding": "gzip, deflate",
                "Host": "data.sec.gov",  # overridden per-request
            },
            follow_redirects=True,
        )
        self.cache_root.mkdir(parents=True, exist_ok=True)
        return self

    async def __aexit__(self, exc_type: object, exc: object, tb: object) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    def _cache_path(self, cik: str) -> Path:
        return self.cache_root / f"submissions_CIK{cik}.json"

    async def _get_with_retry(self, url: str, *, max_attempts: int = 5) -> httpx.Response:
        if self._client is None:
            raise RuntimeError("SecSubmissionsClient must be used as async context manager")
        attempt = 0
        backoff = 1.5
        while True:
            attempt += 1
            await self.bucket.acquire()
            try:
                # Set Host header dynamically per-URL (data.sec.gov vs www.sec.gov).
                host = httpx.URL(url).host
                resp = await self._client.get(url, headers={"Host": host})
            except (httpx.ReadTimeout, httpx.ConnectTimeout, httpx.RemoteProtocolError) as e:
                if attempt >= max_attempts:
                    raise
                await asyncio.sleep(backoff ** attempt)
                continue
            if resp.status_code == 429:
                ra = resp.headers.get("retry-after")
                wait = float(ra) if ra and ra.isdigit() else backoff ** attempt
                await asyncio.sleep(wait)
                if attempt >= max_attempts:
                    return resp
                continue
            if 500 <= resp.status_code < 600:
                if attempt >= max_attempts:
                    return resp
                await asyncio.sleep(backoff ** attempt)
                continue
            return resp

    async def fetch_submissions(self, cik: str | int) -> dict[str, Any]:
        """Fetch the submissions JSON for a CIK.

        Returns the parsed JSON (or raises httpx.HTTPStatusError on non-200).
        Cached to data/cache/sec_submissions/submissions_CIK<padded>.json.
        """
        padded = _padded_cik(cik)
        cache = self._cache_path(padded)
        if self.use_cache and cache.exists():
            return json.loads(cache.read_text(encoding="utf-8"))
        url = f"{self.base_data}/submissions/CIK{padded}.json"
        resp = await self._get_with_retry(url)
        resp.raise_for_status()
        data = resp.json()
        if self.use_cache:
            cache.write_text(json.dumps(data, ensure_ascii=False, default=str), encoding="utf-8")
        return data

    async def head_submissions(self, cik: str | int) -> tuple[int, dict[str, str]]:
        """HEAD on submissions URL for first-fetch dry-run.

        Returns (status_code, headers-dict).
        """
        if self._client is None:
            raise RuntimeError("client not initialized")
        padded = _padded_cik(cik)
        url = f"{self.base_data}/submissions/CIK{padded}.json"
        await self.bucket.acquire()
        # Some EDGAR endpoints prefer GET over HEAD (HEAD sometimes returns 200
        # but no body). Use GET with stream + first-byte check for dry-run.
        async with self._client.stream("GET", url, headers={"Host": "data.sec.gov"}) as r:
            await r.aread()
            return r.status_code, dict(r.headers)


# AQR Capital Management LLC — known CIK from SEC EDGAR full-text search
# (verified pattern; treated as illustrative for Day 1 first-fetch).
AQR_CAPITAL_MGMT_LLC_CIK = "0001167557"
