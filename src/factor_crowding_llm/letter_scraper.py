"""Letter scraper skeleton — AQR / Bridgewater / Two Sigma.

Day 1 Day-2 deliverable. Per CLAUDE.md §6: top 50 fund × 2 letter/y × 5y
fetched, ≥ 70% coverage by Day 5 EOD; AQR Daily Observations / Bridgewater
Pure Alpha excerpt / Two Sigma blog "key letter" series get 100% coverage check.

Fallback chain (F1 wayback_fetch.py pattern):
  live URL → wayback-prefixed URL → fallback parent-dir scrape → wayback availability API.

For Cloudflare-protected sources (Bridgewater likely), fall back to curl_cffi
Chrome 131 TLS impersonation (D-q2.2 lesson).

Day 1 scope: this module only contains the *skeleton* + a single-letter
fetch path so the 13F + LLM pipeline can be wired against it on Day 3-4.
Full archive crawl runs Day 3-4.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from .manifest import REPO_ROOT, append_jsonl, manifest_path
from .sec_submissions_client import USER_AGENT


CACHE_LETTER_ROOT = REPO_ROOT / "data" / "cache" / "letter"
LETTERS_PDF_ROOT = REPO_ROOT / "data" / "letters_pdf"


@dataclass
class LetterSource:
    """Per-source crawl entry."""
    fund: str          # e.g., "aqr", "bridgewater", "two_sigma"
    base_url: str
    archive_kind: str  # "html_index" | "rss" | "pdf_list"
    cloudflare_likely: bool = False


SOURCES: dict[str, LetterSource] = {
    "aqr": LetterSource(
        fund="aqr",
        base_url="https://www.aqr.com/Insights",
        archive_kind="html_index",
        cloudflare_likely=True,
    ),
    "bridgewater": LetterSource(
        fund="bridgewater",
        base_url="https://www.bridgewater.com/research-and-insights",
        archive_kind="html_index",
        cloudflare_likely=True,
    ),
    "two_sigma": LetterSource(
        fund="two_sigma",
        base_url="https://www.twosigma.com/insights/",
        archive_kind="html_index",
        cloudflare_likely=True,  # Day 5 update: 403 to plain httpx, needs curl_cffi.
    ),
}


@dataclass
class FetchOutcome:
    fund: str
    letter_url: str
    period: str            # YYYY-Q# or YYYY-MM
    layer: str             # "live" | "wayback" | "wayback_avail" | "curl_cffi" | "alt_archive"
    status_code: int
    content_length: int
    text_hash: str = ""
    pass_: bool = False
    error: str | None = None
    fetched_at: str = field(default_factory=lambda: time.strftime("%Y-%m-%dT%H:%M:%S%z"))

    def to_record(self) -> dict[str, Any]:
        return {
            "fund": self.fund,
            "letter_url": self.letter_url,
            "period": self.period,
            "layer": self.layer,
            "status_code": self.status_code,
            "content_length": self.content_length,
            "text_hash": self.text_hash,
            "pass": self.pass_,
            "error": self.error,
            "fetched_at": self.fetched_at,
        }


def _hash_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()[:16]


async def _try_live(client: httpx.AsyncClient, url: str) -> tuple[int, bytes, str]:
    headers = {"User-Agent": USER_AGENT, "Accept": "text/html,application/pdf,*/*;q=0.8"}
    resp = await client.get(url, headers=headers)
    return resp.status_code, resp.content, resp.headers.get("content-type", "")


async def _try_wayback(client: httpx.AsyncClient, url: str) -> tuple[int, bytes, str]:
    """Wayback Machine prefix retry. Per F1 wayback_fetch.py pattern."""
    wb_url = f"https://web.archive.org/web/2026*/{url}"
    headers = {"User-Agent": USER_AGENT}
    resp = await client.get(wb_url, headers=headers)
    return resp.status_code, resp.content, resp.headers.get("content-type", "")


async def _try_wayback_availability(client: httpx.AsyncClient, url: str) -> tuple[int, bytes, str]:
    """Wayback Availability API: {http,https}://archive.org/wayback/available?url=..."""
    api = f"https://archive.org/wayback/available?url={url}"
    resp = await client.get(api, headers={"User-Agent": USER_AGENT})
    return resp.status_code, resp.content, resp.headers.get("content-type", "")


async def _try_curl_cffi(url: str) -> tuple[int, bytes, str]:
    try:
        from curl_cffi import requests as cf_requests  # type: ignore
    except Exception:
        return 0, b"", ""
    loop = asyncio.get_running_loop()
    def _go() -> Any:
        return cf_requests.get(url, impersonate="chrome131", timeout=60, headers={"User-Agent": USER_AGENT})
    r = await loop.run_in_executor(None, _go)
    return int(r.status_code), bytes(r.content or b""), str(r.headers.get("content-type") or "")


async def fetch_letter(
    client: httpx.AsyncClient,
    fund: str,
    letter_url: str,
    period: str,
    *,
    cloudflare_likely: bool = False,
) -> FetchOutcome:
    """Single-letter fetch with full fallback chain.

    Caches successful responses to data/cache/letter/<fund>_<period>.json
    keyed by URL hash so re-runs are idempotent.
    """
    cache_dir = CACHE_LETTER_ROOT / fund
    cache_dir.mkdir(parents=True, exist_ok=True)
    url_hash = _hash_bytes(letter_url.encode("utf-8"))
    cache_path = cache_dir / f"{period}_{url_hash}.json"
    if cache_path.exists():
        cached = json.loads(cache_path.read_text(encoding="utf-8"))
        return FetchOutcome(
            fund=fund,
            letter_url=letter_url,
            period=period,
            layer=cached.get("layer", "cache"),
            status_code=int(cached.get("status_code", 200)),
            content_length=int(cached.get("content_length", 0)),
            text_hash=cached.get("text_hash", ""),
            pass_=bool(cached.get("pass", True)),
        )

    layers = []
    if cloudflare_likely:
        # CF-likely: try curl_cffi first, then live (live often returns CF challenge).
        layers = [("curl_cffi", _try_curl_cffi), ("live", _try_live), ("wayback", _try_wayback), ("wayback_avail", _try_wayback_availability)]
    else:
        layers = [("live", _try_live), ("wayback", _try_wayback), ("wayback_avail", _try_wayback_availability), ("curl_cffi", _try_curl_cffi)]

    last_err = None
    for layer_name, layer_fn in layers:
        try:
            if layer_name == "curl_cffi":
                status, body, ctype = await layer_fn(letter_url)  # type: ignore[arg-type]
            else:
                status, body, ctype = await layer_fn(client, letter_url)  # type: ignore[arg-type]
            if 200 <= status < 300 and body:
                outcome = FetchOutcome(
                    fund=fund,
                    letter_url=letter_url,
                    period=period,
                    layer=layer_name,
                    status_code=status,
                    content_length=len(body),
                    text_hash=_hash_bytes(body),
                    pass_=True,
                )
                # Cache (text + metadata; raw bytes stored separately for PDFs).
                payload = outcome.to_record()
                # Don't persist raw body in JSON cache (could be huge); keep raw bytes
                # under data/letters_pdf/ keyed by hash for parser stages.
                if "pdf" in (ctype or "").lower() or body[:4] == b"%PDF":
                    LETTERS_PDF_ROOT.mkdir(parents=True, exist_ok=True)
                    (LETTERS_PDF_ROOT / f"{fund}_{period}_{outcome.text_hash}.pdf").write_bytes(body)
                else:
                    raw_dir = REPO_ROOT / "data" / "raw" / "letter" / fund
                    raw_dir.mkdir(parents=True, exist_ok=True)
                    (raw_dir / f"{period}_{outcome.text_hash}.html").write_bytes(body)
                cache_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
                return outcome
        except Exception as e:  # noqa: BLE001
            last_err = f"{layer_name}: {type(e).__name__}: {e}"
            continue
    return FetchOutcome(
        fund=fund,
        letter_url=letter_url,
        period=period,
        layer="failed",
        status_code=0,
        content_length=0,
        pass_=False,
        error=last_err or "all layers failed",
    )


async def n20_subsample_pilot(letter_urls: list[tuple[str, str, str]]) -> list[FetchOutcome]:
    """Run a small sub-sample crawl for Day 3-4 coverage warm-up.

    Args:
        letter_urls: list of (fund, period, url) tuples.
    Returns the per-letter FetchOutcomes; also appends to manifest_letter_scrape.jsonl.
    """
    timeout = httpx.Timeout(30.0, connect=15.0, read=60.0)
    sem = asyncio.Semaphore(4)  # bounded concurrency, polite to upstream
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
        async def _bounded(fund: str, period: str, url: str) -> FetchOutcome:
            cf = SOURCES.get(fund, LetterSource(fund=fund, base_url=url, archive_kind="html_index", cloudflare_likely=False)).cloudflare_likely
            async with sem:
                return await fetch_letter(client, fund, url, period, cloudflare_likely=cf)
        tasks = [_bounded(f, p, u) for f, p, u in letter_urls]
        outcomes = await asyncio.gather(*tasks)
    for o in outcomes:
        append_jsonl(manifest_path("letter_scrape", jsonl=True), o.to_record())
    return outcomes
