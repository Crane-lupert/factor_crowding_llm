"""Day 1 first-fetch dry-run — Phase 0 trigger #1 (CLAUDE.md §2.2).

Per C2 lesson §5.1 + D-q2.2 sync correction (Cloudflare ≠ federated wall):
  - 5 endpoints fetched, magic-byte sniffed, block-class classified.
  - Strict-AND on 3 CORE: AQR + 13F SEC + Ken French/yfinance.
  - At-least-1-of-2 on FALLBACK pair: Bridgewater + Two Sigma.
  - federated_identity_wall on any single endpoint => 즉시 ABANDONED.
  - Cloudflare/PerimeterX => curl_cffi (Chrome 131) try, then re-evaluate.
  - All results logged to data/manifest_first_fetch.jsonl.

Run as:
    python -m factor_crowding_llm.first_fetch
"""

from __future__ import annotations

import asyncio
import json
import re
import sys
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

from .manifest import REPO_ROOT, append_jsonl, manifest_path, update_global
from .sec_submissions_client import (
    AQR_CAPITAL_MGMT_LLC_CIK,
    SecSubmissionsClient,
    USER_AGENT,
)


# ----- Endpoint registry -----

@dataclass
class Endpoint:
    name: str          # short label
    url: str
    role: str          # "core" | "fallback"
    expected_content: str  # rough content sniff: "html" | "json" | "rss" | "pdf-or-html"
    notes: str = ""


ENDPOINTS: list[Endpoint] = [
    # CORE (strict-AND): AQR, 13F SEC, Ken French/yfinance.
    Endpoint(
        name="aqr_insights",
        url="https://www.aqr.com/Insights",
        role="core",
        expected_content="html",
        notes="AQR Insights paper landing page. Cloudflare possible.",
    ),
    Endpoint(
        name="sec_submissions_aqr",
        url=f"https://data.sec.gov/submissions/CIK{AQR_CAPITAL_MGMT_LLC_CIK}.json",
        role="core",
        expected_content="json",
        notes="AQR Capital Management LLC submissions JSON. SEC Fair Access UA + email.",
    ),
    Endpoint(
        name="ken_french_data_library",
        url="https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/data_library.html",
        role="core",
        expected_content="html",
        notes="Ken French data library; FF5 + momentum + BAB + quality CSV ZIP source.",
    ),
    # FALLBACK (>=1-of-2): Bridgewater, Two Sigma.
    Endpoint(
        name="bridgewater_research",
        url="https://www.bridgewater.com/research-and-insights",
        role="fallback",
        expected_content="html",
        notes="Bridgewater public research. Cloudflare anti-bot likely.",
    ),
    Endpoint(
        name="two_sigma_insights",
        url="https://www.twosigma.com/insights/",
        role="fallback",
        expected_content="html",
        notes="Two Sigma blog index. Anonymous OK expected.",
    ),
]


# ----- Block-class detection (C2 §3.1 + D-q2.2 sync) -----

_FEDERATED_HINTS = (
    "id.me",
    "login.gov",
    "sso/saml",
    "passport",
    "okta.com/login",
    "verify your identity",
)
_CLOUDFLARE_HINTS = (
    "cf-ray",
    "cloudflare",
    "checking your browser",
    "perimeterx",
    "px-captcha",
    "_pxcaptcha",
)


def detect_block_class(status: int, headers: dict[str, str], body_head: bytes) -> str:
    """Classify a non-success response into one of:
    federated_identity_wall | cloudflare_anti_bot | rate_limit | hard_404 | server_error | unknown
    Or empty string if response is success-class.
    """
    if 200 <= status < 300:
        return ""
    text_head = body_head[:4096].decode("utf-8", errors="ignore").lower()
    server_hdrs = " ".join(f"{k}={v}" for k, v in headers.items()).lower()
    if any(h in text_head or h in server_hdrs for h in _FEDERATED_HINTS):
        return "federated_identity_wall"
    if any(h in text_head or h in server_hdrs for h in _CLOUDFLARE_HINTS):
        return "cloudflare_anti_bot"
    if status == 429:
        return "rate_limit"
    if status == 404:
        return "hard_404"
    if 500 <= status < 600:
        return "server_error"
    if status == 403:
        # 403 without CF marker: ambiguous; tag as cloudflare-suspect for retry.
        if "challenge" in text_head or "block" in text_head:
            return "cloudflare_anti_bot"
        return "forbidden"
    return f"http_{status}"


# ----- Magic-byte sniff -----

def magic_bytes_summary(body_head: bytes) -> dict[str, Any]:
    head = body_head[:32]
    head_hex = head.hex()
    head_text = body_head[:128].decode("utf-8", errors="replace")
    is_pdf = head[:4] == b"%PDF"
    is_json = head[:1] in (b"{", b"[")
    is_html = (
        head[:5].lower() == b"<!doc"
        or head[:5].lower() == b"<html"
        or b"<html" in body_head[:512].lower()
    )
    is_xml_or_rss = head[:5].lower() == b"<?xml" or b"<rss" in body_head[:512].lower() or b"<feed" in body_head[:512].lower()
    return {
        "first16_hex": head_hex[:32],
        "first128_text": head_text,
        "is_pdf": is_pdf,
        "is_json": is_json,
        "is_html": is_html,
        "is_xml_or_rss": is_xml_or_rss,
    }


# ----- Single-endpoint fetch -----

@dataclass
class FetchResult:
    name: str
    role: str
    url: str
    attempt_ts: str
    http_status: int
    content_type: str
    content_length: int
    magic: dict[str, Any] = field(default_factory=dict)
    block_class: str = ""
    fallback_used: str = ""        # "" | "curl_cffi"
    pass_: bool = False
    error: str | None = None

    def to_record(self) -> dict[str, Any]:
        d = {
            "name": self.name,
            "role": self.role,
            "url": self.url,
            "attempt_ts": self.attempt_ts,
            "http_status": self.http_status,
            "content_type": self.content_type,
            "content_length": self.content_length,
            "magic": self.magic,
            "block_class": self.block_class,
            "fallback_used": self.fallback_used,
            "pass": self.pass_,
            "error": self.error,
        }
        return d


async def _fetch_httpx(client: httpx.AsyncClient, ep: Endpoint) -> FetchResult:
    ts = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    try:
        # SEC requires Host: data.sec.gov + UA + email; for non-SEC just UA.
        headers = {"User-Agent": USER_AGENT}
        if "data.sec.gov" in ep.url:
            headers["Host"] = "data.sec.gov"
            headers["Accept"] = "application/json"
        # Some sites Reject too-aggressive default Accept; use generic.
        headers.setdefault("Accept", "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8")

        resp = await client.get(ep.url, headers=headers)
        body = resp.content[:8192]  # only head needed for block-class + magic
        magic = magic_bytes_summary(body)
        block = detect_block_class(resp.status_code, dict(resp.headers), body)
        ok = (200 <= resp.status_code < 300) and (
            (ep.expected_content == "json" and magic["is_json"])
            or (ep.expected_content == "html" and (magic["is_html"] or magic["is_xml_or_rss"]))
            or (ep.expected_content == "rss" and magic["is_xml_or_rss"])
            or (ep.expected_content == "pdf-or-html" and (magic["is_pdf"] or magic["is_html"]))
        )
        return FetchResult(
            name=ep.name,
            role=ep.role,
            url=ep.url,
            attempt_ts=ts,
            http_status=resp.status_code,
            content_type=resp.headers.get("content-type", ""),
            content_length=int(resp.headers.get("content-length") or len(resp.content)),
            magic=magic,
            block_class=block,
            pass_=ok,
        )
    except Exception as e:  # noqa: BLE001
        return FetchResult(
            name=ep.name,
            role=ep.role,
            url=ep.url,
            attempt_ts=ts,
            http_status=0,
            content_type="",
            content_length=0,
            block_class="exception",
            error=f"{type(e).__name__}: {e}",
        )


async def _fetch_curl_cffi(ep: Endpoint) -> FetchResult:
    """Fallback: try curl_cffi Chrome 131 TLS impersonation for Cloudflare/PerimeterX.

    D-q2.2 OCC + Reuters lesson: this is NOT optional. Cloudflare ≠ federated
    wall, the user explicitly pushed back on D-q2.2 ABANDONED that skipped this.
    """
    ts = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    try:
        from curl_cffi import requests as cf_requests  # type: ignore
    except Exception as e:  # noqa: BLE001
        return FetchResult(
            name=ep.name,
            role=ep.role,
            url=ep.url,
            attempt_ts=ts,
            http_status=0,
            content_type="",
            content_length=0,
            block_class="curl_cffi_unavailable",
            fallback_used="curl_cffi",
            error=f"curl_cffi import failed: {type(e).__name__}: {e}",
        )
    try:
        # curl_cffi requests is sync; run in default executor.
        loop = asyncio.get_running_loop()
        def _go() -> Any:
            return cf_requests.get(
                ep.url,
                impersonate="chrome131",
                headers={"User-Agent": USER_AGENT},
                timeout=60,
            )
        r = await loop.run_in_executor(None, _go)
        body = r.content[:8192] if r.content else b""
        magic = magic_bytes_summary(body)
        block = detect_block_class(r.status_code, dict(r.headers), body)
        ok = (200 <= r.status_code < 300) and (
            (ep.expected_content == "json" and magic["is_json"])
            or (ep.expected_content == "html" and (magic["is_html"] or magic["is_xml_or_rss"]))
            or (ep.expected_content == "rss" and magic["is_xml_or_rss"])
            or (ep.expected_content == "pdf-or-html" and (magic["is_pdf"] or magic["is_html"]))
        )
        return FetchResult(
            name=ep.name,
            role=ep.role,
            url=ep.url,
            attempt_ts=ts,
            http_status=r.status_code,
            content_type=(r.headers.get("content-type") or ""),
            content_length=int(r.headers.get("content-length") or len(r.content or b"")),
            magic=magic,
            block_class=block,
            fallback_used="curl_cffi",
            pass_=ok,
        )
    except Exception as e:  # noqa: BLE001
        return FetchResult(
            name=ep.name,
            role=ep.role,
            url=ep.url,
            attempt_ts=ts,
            http_status=0,
            content_type="",
            content_length=0,
            block_class="curl_cffi_exception",
            fallback_used="curl_cffi",
            error=f"{type(e).__name__}: {e}",
        )


# ----- Orchestration -----

async def run_first_fetch_dry_run() -> dict[str, Any]:
    """Run the 5-endpoint dry-run in parallel; retry Cloudflare-class with curl_cffi.

    Returns summary dict suitable for human-readable logging + audit attachment.
    """
    summary: dict[str, Any] = {
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "endpoints": [],
        "core_pass_count": 0,
        "core_total": 0,
        "fallback_pass_count": 0,
        "fallback_total": 0,
        "abandoned_block_classes": [],
        "verdict": "TBD",
    }
    timeout = httpx.Timeout(30.0, connect=15.0, read=60.0)
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
        # Phase 1: parallel httpx fetches.
        results = await asyncio.gather(*[_fetch_httpx(client, ep) for ep in ENDPOINTS])

    # Phase 2: curl_cffi retry for any cloudflare-class failures.
    retry_pairs: list[tuple[int, Endpoint]] = []
    for idx, r in enumerate(results):
        if not r.pass_ and r.block_class in {"cloudflare_anti_bot", "forbidden"}:
            retry_pairs.append((idx, ENDPOINTS[idx]))
    if retry_pairs:
        retry_results = await asyncio.gather(*[_fetch_curl_cffi(ep) for _, ep in retry_pairs])
        for (idx, _ep), rr in zip(retry_pairs, retry_results):
            # Replace original result with retry result (regardless of outcome).
            results[idx] = rr

    # Tally.
    for r in results:
        if r.role == "core":
            summary["core_total"] += 1
            if r.pass_:
                summary["core_pass_count"] += 1
        else:
            summary["fallback_total"] += 1
            if r.pass_:
                summary["fallback_pass_count"] += 1
        if r.block_class == "federated_identity_wall":
            summary["abandoned_block_classes"].append(r.name)
        summary["endpoints"].append(r.to_record())
        # Persist per-endpoint record to JSONL manifest.
        append_jsonl(manifest_path("first_fetch", jsonl=True), r.to_record())

    # Verdict logic per phase0-plan §5.3:
    #   - federated_identity_wall on ANY endpoint => ABANDONED.
    #   - Strict-AND on core (3/3) AND fallback >= 1/2 => PASS.
    #   - Otherwise => FAIL (kill condition for Phase 0 trigger #1 unless retry possible).
    if summary["abandoned_block_classes"]:
        summary["verdict"] = "ABANDONED"
    elif summary["core_pass_count"] == summary["core_total"] and summary["fallback_pass_count"] >= 1:
        summary["verdict"] = "PASS"
    else:
        summary["verdict"] = "FAIL"
    summary["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    return summary


def _pretty_print(summary: dict[str, Any]) -> None:
    print(f"=== first-fetch dry-run @ {summary['started_at']} ===")
    print(f"Verdict: {summary['verdict']}")
    print(f"Core pass: {summary['core_pass_count']}/{summary['core_total']}")
    print(f"Fallback pass: {summary['fallback_pass_count']}/{summary['fallback_total']}")
    if summary["abandoned_block_classes"]:
        print(f"!! federated_identity_wall hit: {summary['abandoned_block_classes']}")
    for r in summary["endpoints"]:
        mark = "OK" if r["pass"] else "FAIL"
        block = f" block={r['block_class']}" if r["block_class"] else ""
        fb = f" fallback={r['fallback_used']}" if r["fallback_used"] else ""
        print(
            f"  [{mark}] {r['name']:30s} role={r['role']:8s} "
            f"http={r['http_status']:3d}{block}{fb}"
        )


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
        except (AttributeError, ValueError):
            pass
    summary = asyncio.run(run_first_fetch_dry_run())
    _pretty_print(summary)
    # Persist summary.
    snapshot_path = REPO_ROOT / "data" / "first_fetch_summary.json"
    snapshot_path.parent.mkdir(parents=True, exist_ok=True)
    snapshot_path.write_text(
        json.dumps(summary, indent=2, ensure_ascii=False, default=str), encoding="utf-8"
    )
    update_global(
        current_task="day1_first_fetch_done" if summary["verdict"] == "PASS" else f"day1_first_fetch_{summary['verdict'].lower()}",
        first_fetch_verdict=summary["verdict"],
    )
    if summary["verdict"] == "ABANDONED":
        return 3
    if summary["verdict"] == "FAIL":
        return 4
    return 0


if __name__ == "__main__":
    sys.exit(main())
