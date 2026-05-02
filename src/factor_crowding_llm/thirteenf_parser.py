"""13F-HR primary doc parser — Day 5 deliverable.

Each 13F-HR accession in `data/manifest_13f_fetch.jsonl` resolves to a
filing directory at:

    https://www.sec.gov/Archives/edgar/data/<cik-int>/<accession-no-dashes>/

The directory contains:
- primary_doc.xml  (filer metadata + signer; we don't need this for holdings)
- infotable.xml    (per-holding rows: CUSIP, nameOfIssuer, value [in $1000s], sshPrnamt)

This parser fetches infotable.xml (cached), parses each <infoTable>, and
emits one row per holding to `data/manifest_13f_holdings.jsonl`.

Run:
    python -m factor_crowding_llm.thirteenf_parser              # n=10 sub-sample
    python -m factor_crowding_llm.thirteenf_parser --all        # all 179+ accessions

Per SEC spec (Form 13F instructions):
- value is reported in $1000s. Multiply by 1000 for $.
- sshPrnamtType = SH (shares) or PRN (principal amount, for debt).
- For X1 factor exposure, only SH-type holdings matter.
"""

from __future__ import annotations

import asyncio
import argparse
import json
import sys
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

import httpx

from .manifest import REPO_ROOT, append_jsonl, manifest_path, read_jsonl
from .sec_submissions_client import USER_AGENT, _TokenBucket


CACHE_INFOTABLE_ROOT = REPO_ROOT / "data" / "cache" / "13f_infotable"
INFOTABLE_NS = "http://www.sec.gov/edgar/document/thirteenf/informationtable"
NS = {"ns1": INFOTABLE_NS}

# The holdings table XML filename varies by filer/agent — `infotable.xml`,
# `q2form13f.xml`, `13F_<cik>_<date>.xml`, `Form13FInfoTable_*.xml`, etc.
# We discover the actual filename via the directory's `index.json`.
def _archives_dir_url(cik: str, accession: str) -> str:
    cik_int = str(int(cik))
    acc_no_dashes = accession.replace("-", "")
    return f"https://www.sec.gov/Archives/edgar/data/{cik_int}/{acc_no_dashes}/"


def _index_json_url(cik: str, accession: str) -> str:
    return _archives_dir_url(cik, accession) + "index.json"


def _cache_path(cik: str, accession: str) -> Path:
    return CACHE_INFOTABLE_ROOT / f"CIK{int(cik):010d}_{accession}.xml"


# Filenames that do NOT contain holdings (skip these when picking the
# holdings XML candidate from a filing directory).
_NON_HOLDINGS_XML = frozenset({"primary_doc.xml"})


def _pick_holdings_xml(filenames: list[str]) -> str | None:
    """Pick the holdings-table XML from a filing directory listing.

    Heuristic: any *.xml file that isn't primary_doc.xml. Prefer names
    containing 'infotable', 'info_table', '13f', 'q1', 'q2', 'q3', 'q4',
    or 'form13' over generic ones.
    """
    xml_files = [f for f in filenames if f.lower().endswith(".xml") and f.lower() not in _NON_HOLDINGS_XML]
    if not xml_files:
        return None
    if len(xml_files) == 1:
        return xml_files[0]
    # Prefer informative names.
    priority_substrings = ("infotable", "info_table", "13f", "form13", "holdings")
    for sub in priority_substrings:
        for f in xml_files:
            if sub in f.lower():
                return f
    # Fall back to the first remaining XML.
    return xml_files[0]


@dataclass
class HoldingRow:
    fund_short: str
    cik: str
    accession: str
    period_of_report: str
    name_of_issuer: str
    title_of_class: str
    cusip: str
    figi: str
    value_thousands: int  # SEC reports in $1000s
    sshPrnamt: int
    sshPrnamtType: str
    investment_discretion: str
    other_manager: str
    voting_sole: int
    voting_shared: int
    voting_none: int

    def to_dict(self) -> dict[str, Any]:
        return self.__dict__


def _txt(elem: ET.Element | None) -> str:
    return (elem.text or "").strip() if elem is not None else ""


def _int(elem: ET.Element | None) -> int:
    s = _txt(elem)
    if not s:
        return 0
    try:
        return int(s)
    except ValueError:
        try:
            return int(float(s))
        except ValueError:
            return 0


def parse_infotable_xml(
    xml_bytes: bytes,
    *,
    fund_short: str,
    cik: str,
    accession: str,
    period_of_report: str,
) -> list[HoldingRow]:
    """Parse infotable.xml content; return list of HoldingRow."""
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError as e:
        raise ValueError(f"infotable XML parse error for {accession}: {e}") from e
    rows: list[HoldingRow] = []
    for it in root.findall("ns1:infoTable", NS):
        sh = it.find("ns1:shrsOrPrnAmt", NS)
        va = it.find("ns1:votingAuthority", NS)
        rows.append(
            HoldingRow(
                fund_short=fund_short,
                cik=cik,
                accession=accession,
                period_of_report=period_of_report,
                name_of_issuer=_txt(it.find("ns1:nameOfIssuer", NS)),
                title_of_class=_txt(it.find("ns1:titleOfClass", NS)),
                cusip=_txt(it.find("ns1:cusip", NS)),
                figi=_txt(it.find("ns1:figi", NS)),
                value_thousands=_int(it.find("ns1:value", NS)),
                sshPrnamt=_int(sh.find("ns1:sshPrnamt", NS)) if sh is not None else 0,
                sshPrnamtType=_txt(sh.find("ns1:sshPrnamtType", NS)) if sh is not None else "",
                investment_discretion=_txt(it.find("ns1:investmentDiscretion", NS)),
                other_manager=_txt(it.find("ns1:otherManager", NS)),
                voting_sole=_int(va.find("ns1:Sole", NS)) if va is not None else 0,
                voting_shared=_int(va.find("ns1:Shared", NS)) if va is not None else 0,
                voting_none=_int(va.find("ns1:None", NS)) if va is not None else 0,
            )
        )
    return rows


@dataclass
class FetchInfotableOutcome:
    fund_short: str
    cik: str
    accession: str
    period_of_report: str
    status_code: int
    n_holdings: int
    error: str | None = None
    cache_hit: bool = False
    fetched_at: str = field(default_factory=lambda: time.strftime("%Y-%m-%dT%H:%M:%S%z"))


async def fetch_and_parse(
    client: httpx.AsyncClient,
    bucket: _TokenBucket,
    *,
    fund_short: str,
    cik: str,
    accession: str,
    period_of_report: str,
    write_holdings: bool = True,
) -> FetchInfotableOutcome:
    """Fetch infotable.xml (cached), parse, persist holdings JSONL."""
    cache = _cache_path(cik, accession)
    cache.parent.mkdir(parents=True, exist_ok=True)
    out = FetchInfotableOutcome(
        fund_short=fund_short, cik=cik, accession=accession,
        period_of_report=period_of_report, status_code=0, n_holdings=0,
    )
    if cache.exists():
        xml_bytes = cache.read_bytes()
        out.status_code = 200
        out.cache_hit = True
    else:
        # Step 1: fetch index.json to discover the actual holdings-XML filename.
        idx_url = _index_json_url(cik, accession)
        await bucket.acquire()
        headers = {"User-Agent": USER_AGENT, "Host": "www.sec.gov"}
        try:
            r_idx = await client.get(idx_url, headers={**headers, "Accept": "application/json"})
            if r_idx.status_code != 200:
                out.error = f"index.json HTTP {r_idx.status_code}"
                out.status_code = r_idx.status_code
                return out
            idx_data = r_idx.json()
            file_items = idx_data.get("directory", {}).get("item", [])
            filenames = [f.get("name", "") for f in file_items]
            holdings_filename = _pick_holdings_xml(filenames)
            if not holdings_filename:
                out.error = f"no holdings XML in {filenames}"
                return out
            # Step 2: fetch the holdings XML.
            holdings_url = _archives_dir_url(cik, accession) + holdings_filename
            await bucket.acquire()
            r = await client.get(holdings_url, headers={**headers, "Accept": "application/xml,text/xml"})
            out.status_code = r.status_code
            if 200 <= r.status_code < 300:
                xml_bytes = r.content
                cache.write_bytes(xml_bytes)
            else:
                out.error = f"holdings XML HTTP {r.status_code} for {holdings_filename}"
                return out
        except httpx.HTTPError as e:
            out.error = f"{type(e).__name__}: {e}"
            return out
        except (ValueError, KeyError) as e:
            out.error = f"index.json parse: {type(e).__name__}: {e}"
            return out

    try:
        rows = parse_infotable_xml(
            xml_bytes,
            fund_short=fund_short,
            cik=cik,
            accession=accession,
            period_of_report=period_of_report,
        )
    except ValueError as e:
        out.error = str(e)
        return out
    out.n_holdings = len(rows)
    if write_holdings:
        for row in rows:
            append_jsonl(manifest_path("13f_holdings", jsonl=True), row.to_dict())
    return out


async def run(*, top_n: int | None = None) -> dict[str, Any]:
    """Run holdings extraction over accessions in manifest_13f_fetch.jsonl.

    If top_n is None: process ALL fetched accessions. Otherwise pick first
    `top_n` (deterministic by JSONL order)."""
    fetch_recs = list(read_jsonl(manifest_path("13f_fetch", jsonl=True)))
    # Dedup by (cik, accession) — manifest may have replays from re-runs.
    seen: set[tuple[str, str]] = set()
    accessions: list[dict[str, str]] = []
    for r in fetch_recs:
        key = (r.get("cik", ""), r.get("accession", ""))
        if not key[0] or not key[1] or key in seen:
            continue
        seen.add(key)
        accessions.append(r)
    if top_n is not None:
        accessions = accessions[:top_n]

    print(f"=== 13F holdings parse: {len(accessions)} accessions ===")
    bucket = _TokenBucket()
    sem = asyncio.Semaphore(4)
    timeout = httpx.Timeout(60.0, connect=15.0, read=120.0)
    outcomes: list[FetchInfotableOutcome] = []
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
        async def _go(rec: dict[str, str]) -> FetchInfotableOutcome:
            async with sem:
                return await fetch_and_parse(
                    client, bucket,
                    fund_short=rec.get("fund_short", ""),
                    cik=rec.get("cik", ""),
                    accession=rec.get("accession", ""),
                    period_of_report=rec.get("period_of_report", ""),
                )
        tasks = [_go(rec) for rec in accessions]
        for t in asyncio.as_completed(tasks):
            o = await t
            outcomes.append(o)
            mark = "OK" if o.error is None and o.n_holdings > 0 else "FAIL"
            print(
                f"  [{mark}] {o.fund_short:18s} {o.accession} {o.period_of_report} "
                f"holdings={o.n_holdings} cache={'Y' if o.cache_hit else 'N'} "
                f"{('err='+o.error) if o.error else ''}"
            )

    # Aggregate.
    n_ok = sum(1 for o in outcomes if o.error is None and o.n_holdings > 0)
    total_holdings = sum(o.n_holdings for o in outcomes)
    summary = {
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "n_accessions": len(outcomes),
        "n_ok": n_ok,
        "n_failed": len(outcomes) - n_ok,
        "yield_pct": round(100 * n_ok / max(1, len(outcomes)), 1),
        "total_holdings_extracted": total_holdings,
        "median_holdings_per_filing": _median(o.n_holdings for o in outcomes if o.n_holdings),
    }
    snapshot = REPO_ROOT / "data" / "thirteenf_holdings_summary.json"
    snapshot.write_text(json.dumps(summary, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    return summary


def _median(values: Iterable[int]) -> int:
    vs = sorted(values)
    if not vs:
        return 0
    n = len(vs)
    return vs[n // 2] if n % 2 else (vs[n // 2 - 1] + vs[n // 2]) // 2


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
        except (AttributeError, ValueError):
            pass
    p = argparse.ArgumentParser()
    p.add_argument("--all", action="store_true", help="Process all accessions (default: top 10 sub-sample)")
    p.add_argument("--top-n", type=int, default=10, help="Sub-sample size if --all not set")
    args = p.parse_args()
    summary = asyncio.run(run(top_n=None if args.all else args.top_n))
    print(f"\nYield: {summary['n_ok']}/{summary['n_accessions']} = {summary['yield_pct']}%")
    print(f"Total holdings extracted: {summary['total_holdings_extracted']}")
    print(f"Median holdings/filing: {summary['median_holdings_per_filing']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
