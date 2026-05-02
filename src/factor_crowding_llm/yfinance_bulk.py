"""yfinance bulk return downloader (Day 14 deliverable).

Per Day 12 audit §3 + Day 13 deliverable: now that we have CUSIP→ticker
mapping for 9,082 issuers, fetch 5y daily returns for the top-N by
aggregate holdings value, then compute holding-weighted returns per
fund-quarter.

Design:
- Pareto: top-500 tickers cover ~80% of aggregate holdings value typically.
- yfinance batch download in chunks of 50.
- Cache to data/cache/yfinance_returns.parquet (compact, fast reload).

Run:
    python -m factor_crowding_llm.yfinance_bulk --top-n 500
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from .manifest import REPO_ROOT


CACHE_RETURNS_PARQUET = REPO_ROOT / "data" / "cache" / "yfinance_returns.parquet"
CUSIP_MAP_PATH = REPO_ROOT / "data" / "cache" / "cusip_ticker_map.json"


def load_cusip_map() -> dict[str, dict[str, Any]]:
    if not CUSIP_MAP_PATH.exists():
        raise FileNotFoundError(f"{CUSIP_MAP_PATH} not found — run cusip_ticker first")
    data = json.loads(CUSIP_MAP_PATH.read_text(encoding="utf-8"))
    return data["map"]


def top_n_tickers_by_value(cusip_map: dict[str, dict[str, Any]], n: int = 500) -> list[str]:
    """Return top-N unique tickers ranked by aggregate holdings value."""
    by_ticker: dict[str, float] = {}
    for cusip, v in cusip_map.items():
        ticker = v.get("ticker")
        if not ticker:
            continue
        by_ticker[ticker] = by_ticker.get(ticker, 0.0) + float(v.get("total_value_thousands", 0))
    sorted_tickers = sorted(by_ticker.items(), key=lambda x: -x[1])
    return [t for t, _ in sorted_tickers[:n]]


def download_returns_batch(tickers: list[str], period: str = "5y") -> pd.DataFrame:
    """Download daily Close-only returns for a batch via yfinance.

    Returns DataFrame with columns = tickers, index = date, values = daily
    pct-change return.
    """
    import yfinance as yf
    df = yf.download(
        tickers, period=period, progress=False, auto_adjust=True,
        group_by="ticker", threads=True,
    )
    # When yf.download returns multi-ticker, columns are MultiIndex (ticker, field).
    # Single ticker → flat columns. Normalize.
    closes: dict[str, pd.Series] = {}
    if isinstance(df.columns, pd.MultiIndex):
        for ticker in tickers:
            try:
                col = df[ticker]["Close"]
                closes[ticker] = col
            except (KeyError, TypeError):
                continue
    else:
        # Single ticker.
        if "Close" in df.columns:
            closes[tickers[0]] = df["Close"]
    if not closes:
        return pd.DataFrame()
    closes_df = pd.DataFrame(closes)
    # Compute daily pct-change returns.
    returns = closes_df.pct_change()
    return returns


def fetch_all_returns(tickers: list[str], *, batch_size: int = 50, period: str = "5y") -> pd.DataFrame:
    """Fetch returns for all tickers in batches, concat, cache."""
    all_returns_dfs: list[pd.DataFrame] = []
    for i in range(0, len(tickers), batch_size):
        batch = tickers[i:i + batch_size]
        print(f"  Batch {i//batch_size + 1}/{(len(tickers) + batch_size - 1)//batch_size}: {len(batch)} tickers ...")
        try:
            df = download_returns_batch(batch, period=period)
            if not df.empty:
                all_returns_dfs.append(df)
        except Exception as e:  # noqa: BLE001
            print(f"    ERROR: {e}")
            continue
        # Polite throttle
        time.sleep(0.5)
    if not all_returns_dfs:
        return pd.DataFrame()
    out = pd.concat(all_returns_dfs, axis=1)
    # Drop duplicate columns if any.
    out = out.loc[:, ~out.columns.duplicated()]
    return out


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
        except (AttributeError, ValueError):
            pass
    p = argparse.ArgumentParser()
    p.add_argument("--top-n", type=int, default=500, help="Top N tickers by aggregate holdings value")
    p.add_argument("--period", default="5y", help="yfinance period (default 5y)")
    p.add_argument("--batch-size", type=int, default=50)
    args = p.parse_args()

    cusip_map = load_cusip_map()
    tickers = top_n_tickers_by_value(cusip_map, n=args.top_n)
    print(f"Top {len(tickers)} tickers by aggregate holdings value")
    print(f"Sample: {tickers[:10]}")

    print(f"\n=== yfinance bulk download (period={args.period}, batch_size={args.batch_size}) ===")
    df = fetch_all_returns(tickers, batch_size=args.batch_size, period=args.period)
    if df.empty:
        print("ABORT: no data downloaded")
        return 4

    print(f"\nReturns DataFrame shape: {df.shape}")
    print(f"Tickers covered: {df.shape[1]}")
    print(f"Date range: {df.index.min()} to {df.index.max()}")
    CACHE_RETURNS_PARQUET.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(CACHE_RETURNS_PARQUET)
    print(f"Cached to {CACHE_RETURNS_PARQUET}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
