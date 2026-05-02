"""Day 4 deliverable: post-resolve filer-validation pass.

Walks data/funds/top50_validated.csv and confirms each primary_cik actually
has 13F-HR filings in the SEC EDGAR submissions API. For funds where the
primary_cik returns 0:
  1. Try the alt CIKs in data/funds/top50_resolution.jsonl (multi-entity rollup case)
  2. Try a fresh EDGAR search without the 13F-HR type filter
  3. Mark `no_13f_filer` if all paths fail

Run:
    python -m factor_crowding_llm.revalidate_filers
"""

from __future__ import annotations

import asyncio
import sys

from .cik_lookup import revalidate_top50


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
        except (AttributeError, ValueError):
            pass
    print("=== Day 4 filer-validation pass ===")
    summary = asyncio.run(revalidate_top50(ratio_threshold=1))
    print(f"Total funds: {summary['total']}")
    print(f"  verified_filer (primary_cik already had 13F-HR): {summary['verified_filer']}")
    print(f"  promoted from candidate log:                     {summary['promoted']}")
    print(f"  promoted from fresh EDGAR search:                {summary['fresh_search_promoted']}")
    print(f"  no_13f_filer (dropped from active 50):           {summary['no_13f_filer']}")
    eff = summary["verified_filer"] + summary["promoted"] + summary["fresh_search_promoted"]
    print(f"Effective 13F-filer yield: {100*eff/summary['total']:.1f}% ({eff}/{summary['total']})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
