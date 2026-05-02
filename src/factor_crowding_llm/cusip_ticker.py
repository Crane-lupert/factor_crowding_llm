"""CUSIP → ticker mapping via SEC company_tickers.json + nameOfIssuer fuzzy match.

Day 13 deliverable. Per Day 12 audit §3, the factor-exposure regression
requires ticker-level returns to compute holding-weighted returns (excluding
flows). This module builds a CUSIP → ticker resolver:

1. Load SEC's `company_tickers.json` (~10,358 entries: CIK → ticker → title).
2. For each unique CUSIP in `manifest_13f_holdings.jsonl`, match its
   `nameOfIssuer` against `title` via normalized substring match.
3. Cache the mapping to `data/cache/cusip_ticker_map.json`.
4. Coverage report.

Rate-limit compliant: company_tickers.json is one fetch.

Run:
    python -m factor_crowding_llm.cusip_ticker
"""

from __future__ import annotations

import asyncio
import json
import re
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import httpx

from .manifest import REPO_ROOT, atomic_write_json, manifest_path, read_jsonl
from .sec_submissions_client import USER_AGENT


SEC_TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
CACHE_TICKERS = REPO_ROOT / "data" / "cache" / "sec_company_tickers.json"
MAP_OUT = REPO_ROOT / "data" / "cache" / "cusip_ticker_map.json"


def _normalize_issuer(name: str) -> str:
    """Normalize issuer name for fuzzy match.

    Lower-case, drop common suffixes (CORP/INC/LLC/LP), collapse whitespace.
    """
    s = name.lower()
    for noise in [
        " corporation", " corp", " incorporated", " inc.", " inc", " co.", " co",
        " ltd.", " ltd", " llc.", " llc", " l.l.c.", " l.p.", " lp",
        " holdings", " holding", " plc", " sa", " ag", " nv", " bv",
        ".", ",", "  ",
    ]:
        s = s.replace(noise, " ")
    s = re.sub(r"[^a-z0-9 ]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


async def fetch_sec_tickers() -> dict[str, dict[str, Any]]:
    """Fetch + cache SEC company_tickers.json."""
    if CACHE_TICKERS.exists():
        return json.loads(CACHE_TICKERS.read_text(encoding="utf-8"))
    timeout = httpx.Timeout(30.0, connect=15.0, read=60.0)
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as c:
        r = await c.get(SEC_TICKERS_URL, headers={"User-Agent": USER_AGENT, "Host": "www.sec.gov"})
        r.raise_for_status()
        data = r.json()
    CACHE_TICKERS.parent.mkdir(parents=True, exist_ok=True)
    CACHE_TICKERS.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return data


def build_name_lookup(sec_data: dict[str, dict[str, Any]]) -> dict[str, str]:
    """Build normalized-title → ticker map. Multiple titles can map; we
    keep the first (typically the main listing)."""
    out: dict[str, str] = {}
    for v in sec_data.values():
        title = v.get("title", "")
        ticker = v.get("ticker", "")
        if not title or not ticker:
            continue
        norm = _normalize_issuer(title)
        if norm and norm not in out:
            out[norm] = ticker
    return out


def resolve_cusip_via_name(name_lookup: dict[str, str], holdings_rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """For each unique CUSIP in holdings, look up ticker via nameOfIssuer.

    Returns: cusip → {ticker, name_of_issuer, total_value_thousands, n_holdings}
    """
    by_cusip: dict[str, dict[str, Any]] = defaultdict(lambda: {
        "ticker": None,
        "name_of_issuer": "",
        "total_value_thousands": 0.0,
        "n_holdings": 0,
    })
    for row in holdings_rows:
        cusip = row.get("cusip", "")
        if not cusip:
            continue
        entry = by_cusip[cusip]
        entry["name_of_issuer"] = row.get("name_of_issuer", "") or entry["name_of_issuer"]
        entry["total_value_thousands"] += float(row.get("value_thousands", 0) or 0)
        entry["n_holdings"] += 1

    for cusip, entry in by_cusip.items():
        norm = _normalize_issuer(entry["name_of_issuer"])
        # Direct hit.
        if norm in name_lookup:
            entry["ticker"] = name_lookup[norm]
            continue
        # Substring fallback (issuer name contains a known ticker title).
        # This is expensive for 10K titles; do only for top-value CUSIPs.
        if entry["total_value_thousands"] >= 100_000:  # $100M+
            for known_norm, ticker in name_lookup.items():
                if known_norm and known_norm in norm:
                    entry["ticker"] = ticker
                    break
    return dict(by_cusip)


async def run() -> dict[str, Any]:
    print("Loading SEC company_tickers.json (~10K entries)...")
    sec_data = await fetch_sec_tickers()
    name_lookup = build_name_lookup(sec_data)
    print(f"  Built name lookup: {len(name_lookup)} normalized titles")

    print("Loading manifest_13f_holdings.jsonl...")
    holdings_rows = list(read_jsonl(manifest_path("13f_holdings", jsonl=True)))
    print(f"  {len(holdings_rows)} holding rows")
    if not holdings_rows:
        return {"error": "no holdings"}

    print("Resolving CUSIP → ticker...")
    cusip_map = resolve_cusip_via_name(name_lookup, holdings_rows)

    n_total = len(cusip_map)
    n_resolved = sum(1 for v in cusip_map.values() if v["ticker"])
    total_value = sum(v["total_value_thousands"] for v in cusip_map.values())
    resolved_value = sum(v["total_value_thousands"] for v in cusip_map.values() if v["ticker"])

    summary = {
        "built_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "n_unique_cusips": n_total,
        "n_resolved": n_resolved,
        "resolution_rate": round(100 * n_resolved / max(1, n_total), 1),
        "total_value_thousands": total_value,
        "resolved_value_thousands": resolved_value,
        "value_coverage_rate": round(100 * resolved_value / max(1, total_value), 1),
    }

    # Persist mapping (just the resolved CUSIPs).
    persist = {cusip: v for cusip, v in cusip_map.items() if v["ticker"]}
    atomic_write_json(MAP_OUT, {
        "summary": summary,
        "map": persist,
    })

    print(f"\n=== CUSIP → ticker resolution ===")
    print(f"Unique CUSIPs: {summary['n_unique_cusips']}")
    print(f"Resolved (ticker found): {summary['n_resolved']} ({summary['resolution_rate']}%)")
    print(f"Total holdings value: ${summary['total_value_thousands']/1000:.1f}M (in $ thousands → millions)")
    print(f"Resolved value coverage: ${summary['resolved_value_thousands']/1000:.1f}M ({summary['value_coverage_rate']}%)")
    return summary


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
        except (AttributeError, ValueError):
            pass
    out = asyncio.run(run())
    if "error" in out:
        print(f"ABORT: {out['error']}")
        return 4
    return 0


if __name__ == "__main__":
    sys.exit(main())
