"""13F-HR access sub-sample (Day 3 deliverable).

Per CLAUDE.md §6 + Phase 0 trigger #3:
  - For top-10 verified-CIK funds, fetch submissions JSON (already cached
    via Day 1 first-fetch flow for AQR; rest fetched on first call).
  - Filter to 13F-HR filings within the last 5 years (quarterly cadence).
  - Count fetched / expected (5y × 4 quarters = 20 filings/fund target).
  - T+45 publish-lag distribution: period_of_report → accepted_ts → public_index_ts.

The full Day 5 13F access audit (≥80%, all 50 funds, 5y) extends this same
pattern. Day 3 sub-sample is a proof-of-flow + early yield indicator.

Run:
    python -m factor_crowding_llm.thirteenf_access_sample
"""

from __future__ import annotations

import asyncio
import csv
import json
import sys
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .manifest import REPO_ROOT, append_jsonl, manifest_path, update_global
from .sec_submissions_client import SecSubmissionsClient


VALIDATED_CSV = REPO_ROOT / "data" / "funds" / "top50_validated.csv"
THIRTEENF_SUMMARY_JSON = REPO_ROOT / "data" / "thirteenf_access_sample_summary.json"


@dataclass
class FundFilingsSummary:
    fund_short: str
    primary_cik: str
    filer_name: str = ""
    n_13f_total: int = 0
    n_13f_5y: int = 0
    expected_5y_quarters: int = 20
    period_of_report_min: str = ""
    period_of_report_max: str = ""
    publish_lag_days: list[int] = field(default_factory=list)
    publish_lag_distribution: dict[str, int] = field(default_factory=dict)
    error: str | None = None
    fetched_at: str = field(default_factory=lambda: time.strftime("%Y-%m-%dT%H:%M:%S%z"))

    def to_dict(self) -> dict[str, Any]:
        d = self.__dict__.copy()
        return d


def _parse_iso_date(s: str) -> date | None:
    try:
        return date.fromisoformat(s)
    except (TypeError, ValueError):
        return None


def _bin_lag(days: int) -> str:
    """5-bin publish-lag distribution (M1 publish_lag pattern reuse)."""
    if days < 30:
        return "<30d"
    if days < 45:
        return "30-45d"
    if days < 50:
        return "45-50d"
    if days < 60:
        return "50-60d"
    return ">=60d"


def filter_13f_filings(
    sub_json: dict[str, Any], lookback_years: int = 5
) -> tuple[list[dict[str, str]], dict[str, str]]:
    """Extract 13F-HR rows from submissions JSON.

    Returns (filings_list, fund_metadata). filings_list rows have keys:
        accession, period_of_report, filing_date, primary_doc, form
    Lag: filing_date - period_of_report (calendar days).

    The submissions JSON has a 'filings.recent' object with parallel arrays
    keyed by index: accessionNumber, filingDate, reportDate, form, primaryDocument, etc.
    Older filings beyond the recent slice live in 'filings.files' (per-CIK
    JSON sharded by year). Day 3 sub-sample only inspects 'recent'.
    """
    recent = sub_json.get("filings", {}).get("recent", {})
    forms = recent.get("form", [])
    accessions = recent.get("accessionNumber", [])
    filing_dates = recent.get("filingDate", [])
    report_dates = recent.get("reportDate", [])
    primary_docs = recent.get("primaryDocument", [])

    fund_metadata = {
        "name": sub_json.get("name", ""),
        "cik": sub_json.get("cik", ""),
        "category": sub_json.get("category", ""),
    }

    cutoff_date = date.today() - timedelta(days=365 * lookback_years)
    out: list[dict[str, str]] = []
    for i, form in enumerate(forms):
        if not form.startswith("13F-HR"):
            continue
        try:
            row = {
                "accession": accessions[i],
                "form": form,
                "filing_date": filing_dates[i],
                "period_of_report": report_dates[i],
                "primary_doc": primary_docs[i] if i < len(primary_docs) else "",
            }
        except IndexError:
            continue
        per_dt = _parse_iso_date(row["period_of_report"])
        if per_dt is None or per_dt < cutoff_date:
            continue
        out.append(row)
    return out, fund_metadata


async def sample_one(
    client: SecSubmissionsClient, fund_short: str, cik: str
) -> FundFilingsSummary:
    s = FundFilingsSummary(fund_short=fund_short, primary_cik=cik)
    try:
        sub_json = await client.fetch_submissions(cik)
    except Exception as e:  # noqa: BLE001
        s.error = f"{type(e).__name__}: {e}"
        return s
    filings, meta = filter_13f_filings(sub_json, lookback_years=5)
    s.filer_name = meta.get("name", "")
    s.n_13f_5y = len(filings)
    if filings:
        periods = sorted(filings, key=lambda r: r["period_of_report"])
        s.period_of_report_min = periods[0]["period_of_report"]
        s.period_of_report_max = periods[-1]["period_of_report"]
        for f in filings:
            per = _parse_iso_date(f["period_of_report"])
            fil = _parse_iso_date(f["filing_date"])
            if per and fil:
                lag_days = (fil - per).days
                s.publish_lag_days.append(lag_days)
                s.publish_lag_distribution[_bin_lag(lag_days)] = (
                    s.publish_lag_distribution.get(_bin_lag(lag_days), 0) + 1
                )
            append_jsonl(
                manifest_path("13f_fetch", jsonl=True),
                {
                    "fund_short": fund_short,
                    "cik": cik,
                    "filer_name": meta.get("name", ""),
                    **f,
                    "filed_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                    "stage": "list_only",
                },
            )
    # All 13F-HR (not just 5y) for context.
    s.n_13f_total = sum(
        1 for f in sub_json.get("filings", {}).get("recent", {}).get("form", [])
        if f.startswith("13F-HR")
    )
    return s


async def run(top_n: int = 10) -> dict[str, Any]:
    rows: list[tuple[str, str, str]] = []
    with VALIDATED_CSV.open(encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r["primary_cik"] and r["status"] in {"verified", "multi_entity"}:
                rows.append((r["fund_short"], r["primary_cik"], r["primary_company_name"]))
    rows = sorted(rows, key=lambda x: x[0])[:top_n]  # deterministic top-N
    print(f"=== 13F access sub-sample over {len(rows)} verified funds ===")
    summaries: list[FundFilingsSummary] = []
    sem = asyncio.Semaphore(4)
    async with SecSubmissionsClient() as client:
        async def _go(fs: str, cik: str, fname: str) -> FundFilingsSummary:
            async with sem:
                s = await sample_one(client, fs, cik)
                return s
        tasks = [_go(fs, cik, fn) for fs, cik, fn in rows]
        for t in asyncio.as_completed(tasks):
            s = await t
            summaries.append(s)
    # Aggregate.
    aggregate = {
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "n_funds": len(summaries),
        "fund_summaries": [s.to_dict() for s in summaries],
        "expected_per_fund_5y_quarters": 20,
        "total_filings_fetched": sum(s.n_13f_5y for s in summaries),
        "total_filings_expected": 20 * len(summaries),
        "yield_pct": 0.0,
        "publish_lag_distribution_aggregate": {},
        "errors": sum(1 for s in summaries if s.error),
    }
    aggregate["yield_pct"] = round(
        100.0 * aggregate["total_filings_fetched"] / max(1, aggregate["total_filings_expected"]),
        1,
    )
    agg_lag: dict[str, int] = {}
    for s in summaries:
        for k, v in s.publish_lag_distribution.items():
            agg_lag[k] = agg_lag.get(k, 0) + v
    aggregate["publish_lag_distribution_aggregate"] = dict(sorted(agg_lag.items()))
    THIRTEENF_SUMMARY_JSON.write_text(
        json.dumps(aggregate, indent=2, ensure_ascii=False, default=str), encoding="utf-8"
    )
    return aggregate


def _pretty_print(agg: dict[str, Any]) -> None:
    print(f"Funds: {agg['n_funds']}")
    print(f"Expected (5y × 4 q × {agg['n_funds']} funds): {agg['total_filings_expected']}")
    print(f"Fetched: {agg['total_filings_fetched']}")
    print(f"Yield: {agg['yield_pct']}%  (Phase 0 trigger #3 target ≥ 80% on full 50 funds at Day 5)")
    print(f"Errors: {agg['errors']}")
    print("Publish-lag distribution (filing_date − period_of_report):")
    for k, v in agg["publish_lag_distribution_aggregate"].items():
        print(f"  {k:8s} : {v}")
    print("Per-fund:")
    for s in sorted(agg["fund_summaries"], key=lambda x: x["fund_short"]):
        err = f" ERROR={s['error']}" if s.get("error") else ""
        print(
            f"  {s['fund_short']:15s} cik={s['primary_cik']} 13F-HR_5y={s['n_13f_5y']:3d} "
            f"({s['period_of_report_min']} → {s['period_of_report_max']}){err}"
        )


def main() -> int:
    import argparse
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
        except (AttributeError, ValueError):
            pass
    p = argparse.ArgumentParser()
    p.add_argument("--top-n", type=int, default=10, help="Sub-sample N (Day 4 default 10; Day 8 full 46)")
    p.add_argument("--all", action="store_true", help="Run on all verified+multi_entity funds (~46)")
    args = p.parse_args()
    n = None if args.all else args.top_n
    # If --all, sample_one runs on every row; else top_n alphabetical.
    agg = asyncio.run(run(top_n=999 if args.all else args.top_n))
    _pretty_print(agg)
    update_global(current_task=f"day8_13f_audit_top{agg['n_funds']}_yield_{agg['yield_pct']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
