"""Factor exposure compute skeleton — Day 5-6 deliverable.

Per AFP baseline spec §1.2 + CLAUDE.md §1:
- Per (fund, quarter), regress fund's holding-weighted return on factor returns
  (FF5+momentum+quality+low-vol+BAB) over a 90-day pre-quarter-end window.
- Holdings: data/manifest_13f_holdings.jsonl (CUSIP × value × sshPrnamt per
  fund × quarter).
- Factor returns: Ken French data library (FF5+momentum) + AQR-published
  BAB / QMJ.
- Yfinance daily price for CUSIP→ticker→return mapping.
- Output: data/manifest_factor_exposure.jsonl (per fund × quarter × factor loading).

Day 5 scope: SKELETON only. Concrete regression run is Day 11-13 (Phase 1)
once full holdings + factor returns are downloaded.

This module provides:
- KenFrenchLoader: caches FF5 + momentum CSV ZIPs from Ken French data lib.
- AQRFactorLoader: caches BAB + QMJ daily returns from AQR-published files.
- HoldingsAggregator: rolls holdings × yfinance daily prices to a fund-quarter
  return time-series (Patton-Ramadorai approximation; see AFP spec §6.1).
- FactorExposureRegressor: OLS per (fund, quarter) on the factor matrix.
- compute_all(): orchestrator (Day 11-13 entrypoint).

Run:
    python -m factor_crowding_llm.factor_exposure --skeleton-check
"""

from __future__ import annotations

import argparse
import io
import json
import sys
import time
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import pandas as pd

from .manifest import REPO_ROOT, append_jsonl, manifest_path, read_jsonl


CACHE_FACTOR_ROOT = REPO_ROOT / "data" / "cache" / "factor_returns"
KEN_FRENCH_BASE = "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp"
AQR_FACTORS_BASE = "https://www.aqr.com/-/media/AQR/Documents/Insights/Data-Sets"

# Per AFP spec §1.2, the 8-factor model:
#   mkt = Mkt-RF (FF)
#   smb, hml = FF5 (or FF3 for older spec)
#   rmw = Robust-Minus-Weak profitability (FF5)
#   cma = Conservative-Minus-Aggressive investment (FF5)
#   mom = Momentum (Carhart, French CSV)
#   qmj = Quality-Minus-Junk (Asness-Frazzini-Pedersen 2013, AQR data lib)
#   bab = Betting-Against-Beta (Frazzini-Pedersen 2014, AQR data lib)
#
# RF (risk-free) is the FF risk-free monthly/daily rate, used to convert
# holding returns to excess returns.

X1_FACTORS = ("mkt", "smb", "hml", "rmw", "cma", "mom", "qmj", "bab")


# ----- Ken French data loader -----

KEN_FRENCH_ZIPS = {
    # Factor file stem -> (zip URL slug, expected CSV column names)
    "ff5_daily": "F-F_Research_Data_5_Factors_2x3_daily_CSV",
    "mom_daily": "F-F_Momentum_Factor_daily_CSV",
}


@dataclass
class KenFrenchLoader:
    """Cache + parse Ken French daily factor CSVs.

    The Ken French data library publishes ZIP files; we cache them under
    data/cache/factor_returns/ken_french/. Parse on demand.
    """
    cache_root: Path = field(default_factory=lambda: CACHE_FACTOR_ROOT / "ken_french")
    user_agent: str = "factor_crowding_llm/1.0 (contact: fawkes4700@gmail.com)"

    def __post_init__(self) -> None:
        self.cache_root.mkdir(parents=True, exist_ok=True)

    def _zip_path(self, key: str) -> Path:
        return self.cache_root / f"{key}.zip"

    async def fetch_zip(self, client: httpx.AsyncClient, key: str) -> bytes:
        cache = self._zip_path(key)
        if cache.exists():
            return cache.read_bytes()
        slug = KEN_FRENCH_ZIPS[key]
        url = f"{KEN_FRENCH_BASE}/{slug}.zip"
        r = await client.get(url, headers={"User-Agent": self.user_agent})
        r.raise_for_status()
        cache.write_bytes(r.content)
        return r.content

    @staticmethod
    def _parse_csv_bytes(blob: bytes) -> pd.DataFrame:
        """Ken French CSVs have a header preamble + data + trailer; we look
        for a row starting with a 6-8-digit YYYYMMDD date."""
        text = blob.decode("latin-1")  # KF files use latin-1 historically
        lines = text.splitlines()
        # Find first data line.
        start = 0
        for i, ln in enumerate(lines):
            stripped = ln.strip().split(",")[0].strip()
            if stripped.isdigit() and len(stripped) in (6, 8):
                start = i
                break
        # Also stop at first blank line after data starts.
        end = len(lines)
        for j in range(start + 1, len(lines)):
            if not lines[j].strip():
                end = j
                break
        # Header is the line just before `start` if not already isolated.
        # Use start-1 as header.
        header_line = lines[start - 1] if start > 0 else lines[0]
        data_lines = [header_line] + lines[start:end]
        df = pd.read_csv(io.StringIO("\n".join(data_lines)))
        # First col is date (YYYYMMDD or YYYYMM).
        date_col = df.columns[0]
        df.rename(columns={date_col: "date"}, inplace=True)
        df["date"] = df["date"].astype(str).str.strip()
        df = df[df["date"].str.match(r"^\d{6,8}$", na=False)]
        # Parse date.
        def _parse(s: str) -> date | None:
            if len(s) == 8:
                return date(int(s[:4]), int(s[4:6]), int(s[6:8]))
            if len(s) == 6:
                return date(int(s[:4]), int(s[4:6]), 1)
            return None
        df["date"] = df["date"].map(_parse)
        df = df.dropna(subset=["date"]).reset_index(drop=True)
        # KF returns are in *percent*; divide by 100.
        for c in df.columns:
            if c == "date":
                continue
            df[c] = pd.to_numeric(df[c], errors="coerce") / 100.0
        return df

    async def get_ff5_daily(self, client: httpx.AsyncClient) -> pd.DataFrame:
        blob = await self.fetch_zip(client, "ff5_daily")
        with zipfile.ZipFile(io.BytesIO(blob)) as z:
            csv_name = next(n for n in z.namelist() if n.lower().endswith(".csv"))
            return self._parse_csv_bytes(z.read(csv_name))

    async def get_momentum_daily(self, client: httpx.AsyncClient) -> pd.DataFrame:
        blob = await self.fetch_zip(client, "mom_daily")
        with zipfile.ZipFile(io.BytesIO(blob)) as z:
            csv_name = next(n for n in z.namelist() if n.lower().endswith(".csv"))
            return self._parse_csv_bytes(z.read(csv_name))


# ----- AQR factor loader (BAB + QMJ) -----

# AQR-published daily/monthly factor files. URL patterns vary; the public
# data-sets index is at https://www.aqr.com/Insights/Datasets and links to
# specific Excel/CSV files. For Day 5 skeleton we just stub the loader and
# point Day 11-13 at the canonical files. Manual download fallback OK.
@dataclass
class AQRFactorLoader:
    cache_root: Path = field(default_factory=lambda: CACHE_FACTOR_ROOT / "aqr")

    def __post_init__(self) -> None:
        self.cache_root.mkdir(parents=True, exist_ok=True)

    def is_available(self) -> bool:
        """Day 11-13 entry: returns True iff BAB + QMJ daily files have been
        manually placed in cache_root. Day 5 stub returns False, signaling
        callers to skip BAB+QMJ in the regression matrix until data is
        downloaded."""
        return (self.cache_root / "bab_daily.csv").exists() and (self.cache_root / "qmj_daily.csv").exists()


# ----- Holdings aggregator (Patton-Ramadorai approximation) -----

@dataclass
class HoldingsAggregator:
    """Aggregate per-fund 13F holdings to a quarter-end portfolio snapshot.

    Day 5 skeleton: load manifest_13f_holdings.jsonl and group by
    (fund_short, period_of_report). For each group, compute total portfolio
    value and per-CUSIP weight. Day 11-13 extends with yfinance return join.
    """

    def load_holdings(self) -> pd.DataFrame:
        rows = list(read_jsonl(manifest_path("13f_holdings", jsonl=True)))
        if not rows:
            return pd.DataFrame()
        df = pd.DataFrame(rows)
        # Filter to share-class holdings (drop principal-amount debt).
        df = df[df["sshPrnamtType"] == "SH"].copy()
        # Numeric coercion.
        df["value_thousands"] = pd.to_numeric(df["value_thousands"], errors="coerce").fillna(0)
        df["sshPrnamt"] = pd.to_numeric(df["sshPrnamt"], errors="coerce").fillna(0)
        return df

    def per_fund_quarter_weights(self) -> pd.DataFrame:
        """Returns DataFrame: (fund_short, period_of_report, cusip, weight, value_thousands)."""
        df = self.load_holdings()
        if df.empty:
            return df
        grp = df.groupby(["fund_short", "period_of_report", "cusip"], as_index=False)[
            ["value_thousands", "sshPrnamt"]
        ].sum()
        # Sum to a fund-quarter total.
        tot = grp.groupby(["fund_short", "period_of_report"])["value_thousands"].transform("sum")
        grp["weight"] = grp["value_thousands"] / tot.where(tot > 0, np.nan)
        return grp


# ----- Factor exposure regressor (skeleton) -----

@dataclass
class FactorExposureRegressor:
    """OLS per (fund, quarter) of holding-weighted return on factor returns.

    Day 5 skeleton: structure only. Day 11-13 fills in the regression run
    once yfinance returns + factor returns are downloaded.
    """

    factors: tuple[str, ...] = X1_FACTORS

    def run_regression(
        self,
        fund_returns: pd.Series,
        factor_returns: pd.DataFrame,
    ) -> dict[str, float]:
        """Single-fund single-quarter regression. Returns {factor: loading}.

        Uses np.linalg.lstsq for OLS; for rigor checks (HAC, cluster
        bootstrap) use rigor_pass.py wrappers Day 19-20."""
        common = fund_returns.index.intersection(factor_returns.index)
        if len(common) < 20:  # need at least 20 daily obs
            return {f: float("nan") for f in self.factors}
        y = fund_returns.loc[common].values
        X = factor_returns.loc[common, list(self.factors)].values
        # Add constant column (alpha intercept).
        X_full = np.column_stack([np.ones(len(common)), X])
        try:
            beta, _, _, _ = np.linalg.lstsq(X_full, y, rcond=None)
        except np.linalg.LinAlgError:
            return {f: float("nan") for f in self.factors}
        return {f: float(beta[i + 1]) for i, f in enumerate(self.factors)}


# ----- Day 12 PoC: per-fund quarterly value pct-change regression -----

def _quarter_end_date(period_iso: str) -> date | None:
    """Convert 'YYYY-MM-DD' (typically quarter-end) to date."""
    try:
        return date.fromisoformat(period_iso)
    except (TypeError, ValueError):
        return None


def aggregate_to_quarterly(daily_df: pd.DataFrame, value_cols: list[str]) -> pd.DataFrame:
    """Aggregate Ken French daily factor returns to quarterly cumulative."""
    df = daily_df.copy()
    df["date"] = pd.to_datetime(df["date"])
    df["quarter_end"] = df["date"].dt.to_period("Q").dt.end_time.dt.date
    # Per quarter, cumulative compound return: product(1+r) - 1.
    out = []
    for qe, sub in df.groupby("quarter_end"):
        row = {"quarter_end": qe}
        for c in value_cols:
            r = sub[c].dropna()
            if len(r) == 0:
                row[c] = float("nan")
            else:
                row[c] = float((1.0 + r).prod() - 1.0)
        out.append(row)
    return pd.DataFrame(out).sort_values("quarter_end").reset_index(drop=True)


@dataclass
class FundQuarterlyReturns:
    fund_short: str
    quarter_end: str        # ISO YYYY-MM-DD
    value_thousands: float
    n_holdings: int
    pct_change_from_prev: float | None  # period return proxy

    def to_dict(self) -> dict[str, Any]:
        return self.__dict__


def compute_fund_quarterly_returns(holdings_df: pd.DataFrame) -> list[FundQuarterlyReturns]:
    """Per (fund_short, period_of_report), sum value_thousands, then pct-change.

    NOTE: capital flows distort this proxy. For Phase 1 PoC + Day 17-18 AFP
    gate, we accept this bias and document it in the audit.
    """
    if holdings_df.empty:
        return []
    grouped = holdings_df.groupby(["fund_short", "period_of_report"], as_index=False).agg(
        value_thousands=("value_thousands", "sum"),
        n_holdings=("cusip", "nunique"),
    )
    out: list[FundQuarterlyReturns] = []
    for fund, sub in grouped.groupby("fund_short"):
        sub = sub.sort_values("period_of_report").reset_index(drop=True)
        for i, row in sub.iterrows():
            if i == 0:
                pct = None
            else:
                prev_v = sub.loc[i - 1, "value_thousands"]
                cur_v = row["value_thousands"]
                pct = (cur_v / prev_v - 1.0) if prev_v and prev_v > 0 else None
            out.append(FundQuarterlyReturns(
                fund_short=fund,
                quarter_end=row["period_of_report"],
                value_thousands=float(row["value_thousands"]),
                n_holdings=int(row["n_holdings"]),
                pct_change_from_prev=float(pct) if pct is not None else None,
            ))
    return out


async def run_factor_regression() -> dict[str, Any]:
    """Day 12 PoC factor-exposure regression. Per fund:
    - Build quarterly value time-series from holdings.
    - Compute pct-change as fund return proxy.
    - Regress on FF5 + Momentum quarterly factor returns.
    - Persist loadings to manifest_factor_exposure.jsonl.

    Returns summary dict.
    """
    agg = HoldingsAggregator()
    holdings_df = agg.load_holdings()
    if holdings_df.empty:
        return {"error": "no holdings — run thirteenf_parser --all first"}

    fund_q_returns = compute_fund_quarterly_returns(holdings_df)
    print(f"Fund-quarter return rows: {len(fund_q_returns)}")
    fq_df = pd.DataFrame([r.to_dict() for r in fund_q_returns])
    fq_df["quarter_end_dt"] = pd.to_datetime(fq_df["quarter_end"]).dt.to_period("Q").dt.end_time.dt.date

    # Load Ken French factors quarterly.
    loader = KenFrenchLoader()
    timeout = httpx.Timeout(60.0, connect=15.0, read=120.0)
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
        ff5 = await loader.get_ff5_daily(client)
        mom = await loader.get_momentum_daily(client)
    # Aggregate to quarterly.
    ff5_q = aggregate_to_quarterly(ff5, ["Mkt-RF", "SMB", "HML", "RMW", "CMA", "RF"])
    mom_q = aggregate_to_quarterly(mom, ["Mom"])
    factors_q = ff5_q.merge(mom_q, on="quarter_end", how="inner")
    factors_q["quarter_end"] = pd.to_datetime(factors_q["quarter_end"]).dt.to_period("Q").dt.end_time.dt.date
    print(f"Quarterly factor rows (FF5+Mom): {len(factors_q)} ({factors_q['quarter_end'].min()} → {factors_q['quarter_end'].max()})")

    # Regression per fund.
    factor_cols = ["Mkt-RF", "SMB", "HML", "RMW", "CMA", "Mom"]
    summary = {
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "n_funds": int(fq_df["fund_short"].nunique()),
        "factor_cols": factor_cols,
        "per_fund": [],
    }
    regressor = FactorExposureRegressor(factors=("mkt", "smb", "hml", "rmw", "cma", "mom"))
    # Map factor codes to FF column names.
    code_to_col = {
        "mkt": "Mkt-RF", "smb": "SMB", "hml": "HML",
        "rmw": "RMW", "cma": "CMA", "mom": "Mom",
    }
    for fund, fund_df in fq_df.groupby("fund_short"):
        fund_df = fund_df.dropna(subset=["pct_change_from_prev"]).copy()
        if len(fund_df) < 6:
            summary["per_fund"].append({
                "fund_short": fund, "n_quarters": len(fund_df), "skipped": True,
                "reason": "<6 quarters",
            })
            continue
        # Compute excess return: fund return − RF.
        merged = fund_df.merge(factors_q, left_on="quarter_end_dt", right_on="quarter_end", how="inner")
        if len(merged) < 6:
            summary["per_fund"].append({
                "fund_short": fund, "n_quarters": len(merged), "skipped": True,
                "reason": "<6 merged quarters",
            })
            continue
        y = (merged["pct_change_from_prev"] - merged["RF"]).values
        X = merged[[code_to_col[c] for c in regressor.factors]].values
        X_full = np.column_stack([np.ones(len(merged)), X])
        try:
            beta, residuals, rank, s = np.linalg.lstsq(X_full, y, rcond=None)
        except np.linalg.LinAlgError:
            summary["per_fund"].append({
                "fund_short": fund, "skipped": True, "reason": "lstsq error",
            })
            continue
        # R² calc.
        y_hat = X_full @ beta
        ss_res = float(((y - y_hat) ** 2).sum())
        ss_tot = float(((y - y.mean()) ** 2).sum())
        r2 = 1.0 - ss_res / ss_tot if ss_tot > 0 else float("nan")
        loadings = {f: float(beta[i + 1]) for i, f in enumerate(regressor.factors)}
        loadings["alpha_quarterly"] = float(beta[0])
        loadings["fund_short"] = fund
        loadings["n_quarters"] = int(len(merged))
        loadings["r2"] = float(r2)
        loadings["q_min"] = str(merged["quarter_end_dt"].min())
        loadings["q_max"] = str(merged["quarter_end_dt"].max())
        # Persist.
        append_jsonl(manifest_path("factor_exposure", jsonl=True), loadings)
        summary["per_fund"].append(loadings)
    summary["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    snapshot = REPO_ROOT / "data" / "factor_exposure_summary.json"
    snapshot.write_text(json.dumps(summary, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    return summary


# ----- Day 14: holding-weighted return regression (Patton-Ramadorai approx) -----

def _quarter_period_end(d: date) -> date:
    """Return the end-of-quarter date for a given date."""
    q_end_month = ((d.month - 1) // 3 + 1) * 3
    if q_end_month == 12:
        return date(d.year, 12, 31)
    next_q = date(d.year, q_end_month + 1, 1)
    return next_q - timedelta(days=1)


def compute_holding_weighted_returns(
    holdings_df: pd.DataFrame,
    cusip_to_ticker: dict[str, str],
    yf_returns: pd.DataFrame,
) -> pd.DataFrame:
    """Per (fund_short, period_of_report), compute holding-weighted return
    over the SUBSEQUENT quarter (period_of_report → next quarter end).

    Patton-Ramadorai approximation: holdings are reported at quarter-end T;
    we assume the fund holds those positions through T+1 quarter, then
    compute weighted return.

    Args:
        holdings_df: rows from manifest_13f_holdings.jsonl
            (fund_short, period_of_report, cusip, value_thousands)
        cusip_to_ticker: cusip → ticker map
        yf_returns: DataFrame of daily returns (rows=date, cols=ticker)

    Returns:
        DataFrame with columns:
            fund_short, period_of_report (T), next_quarter_end (T+1),
            holding_weighted_return, n_held, n_mapped, mapped_value_share
    """
    if holdings_df.empty or yf_returns.empty:
        return pd.DataFrame()

    # Index returns DataFrame for fast access.
    yf_returns = yf_returns.copy()
    yf_returns.index = pd.to_datetime(yf_returns.index).date

    # Drop debt holdings (sshPrnamtType = PRN); we want SH only.
    h = holdings_df[holdings_df["sshPrnamtType"] == "SH"].copy()
    h["value_thousands"] = pd.to_numeric(h["value_thousands"], errors="coerce").fillna(0)
    h["ticker"] = h["cusip"].map(cusip_to_ticker)

    out_rows: list[dict[str, Any]] = []
    for (fund, q_end_str), sub in h.groupby(["fund_short", "period_of_report"]):
        try:
            q_end = date.fromisoformat(q_end_str)
        except (TypeError, ValueError):
            continue
        # Aggregate to per-CUSIP weight (sum value across multiple sub-rows).
        agg = sub.groupby("ticker", as_index=False)["value_thousands"].sum()
        total = agg["value_thousands"].sum()
        if total <= 0:
            continue
        # Mapped value (those with non-null ticker AND in yf_returns columns).
        agg_mapped = agg.dropna(subset=["ticker"]).copy()
        agg_mapped = agg_mapped[agg_mapped["ticker"].isin(yf_returns.columns)]
        if agg_mapped.empty:
            continue
        agg_mapped["weight"] = agg_mapped["value_thousands"] / total
        # Determine next-quarter window: q_end+1 day → next q_end.
        next_q_end = _quarter_period_end(q_end + timedelta(days=1))
        window_start = q_end + timedelta(days=1)
        window_end = next_q_end
        # Slice yf_returns: dates strictly within the window.
        window = yf_returns.loc[
            (yf_returns.index >= window_start) & (yf_returns.index <= window_end),
            agg_mapped["ticker"].tolist(),
        ]
        if window.empty:
            continue
        # Compound daily returns to a single per-ticker quarterly return.
        # Quarterly compound = product(1+r) - 1; treat NaN as 0 (no return).
        ticker_quarterly = (1.0 + window.fillna(0.0)).prod() - 1.0
        # Holding-weighted: Σ weight × ticker_quarterly_return
        weights = agg_mapped.set_index("ticker")["weight"]
        weights = weights.reindex(ticker_quarterly.index).fillna(0.0)
        hw_return = float((weights * ticker_quarterly).sum())
        mapped_value_share = float(agg_mapped["value_thousands"].sum() / total)
        out_rows.append({
            "fund_short": fund,
            "period_of_report": q_end_str,
            "next_quarter_end": str(next_q_end),
            "holding_weighted_return": hw_return,
            "n_held": int(len(agg)),
            "n_mapped": int(len(agg_mapped)),
            "mapped_value_share": round(mapped_value_share, 4),
        })
    return pd.DataFrame(out_rows)


async def run_factor_regression_holdings_weighted() -> dict[str, Any]:
    """Day 14 corrected factor-exposure regression. Per fund:
    - Build holding-weighted quarterly returns from manifest_13f_holdings +
      yfinance returns (cached parquet from yfinance_bulk).
    - Regress on FF5 + Momentum quarterly factor returns.
    - Persist loadings to manifest_factor_exposure.jsonl (overwriting Day 12 PoC).
    """
    agg_h = HoldingsAggregator()
    holdings_df = agg_h.load_holdings()
    if holdings_df.empty:
        return {"error": "no holdings — run thirteenf_parser --all first"}

    # Load CUSIP → ticker map.
    cusip_map_path = REPO_ROOT / "data" / "cache" / "cusip_ticker_map.json"
    if not cusip_map_path.exists():
        return {"error": "cusip_ticker_map.json missing — run cusip_ticker first"}
    cusip_data = json.loads(cusip_map_path.read_text(encoding="utf-8"))
    cusip_to_ticker = {c: v["ticker"] for c, v in cusip_data["map"].items() if v.get("ticker")}
    print(f"CUSIP→ticker map loaded: {len(cusip_to_ticker)} resolved")

    # Load yfinance returns parquet.
    yf_path = REPO_ROOT / "data" / "cache" / "yfinance_returns.parquet"
    if not yf_path.exists():
        return {"error": "yfinance_returns.parquet missing — run yfinance_bulk first"}
    yf_returns = pd.read_parquet(yf_path)
    print(f"yfinance returns loaded: {yf_returns.shape}")

    # Compute holding-weighted returns per fund-quarter.
    print("Computing holding-weighted quarterly returns ...")
    hw = compute_holding_weighted_returns(holdings_df, cusip_to_ticker, yf_returns)
    print(f"  Holding-weighted return rows: {len(hw)}")
    if hw.empty:
        return {"error": "no holding-weighted returns produced"}

    # Aggregate Ken French to quarterly.
    loader = KenFrenchLoader()
    timeout = httpx.Timeout(60.0, connect=15.0, read=120.0)
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
        ff5 = await loader.get_ff5_daily(client)
        mom = await loader.get_momentum_daily(client)
    ff5_q = aggregate_to_quarterly(ff5, ["Mkt-RF", "SMB", "HML", "RMW", "CMA", "RF"])
    mom_q = aggregate_to_quarterly(mom, ["Mom"])
    factors_q = ff5_q.merge(mom_q, on="quarter_end", how="inner")
    factors_q["next_quarter_end"] = pd.to_datetime(factors_q["quarter_end"]).dt.date.astype(str)
    print(f"Quarterly factor rows: {len(factors_q)}")

    # Regression per fund.
    factor_cols = ["Mkt-RF", "SMB", "HML", "RMW", "CMA", "Mom"]
    code_to_col = {"mkt": "Mkt-RF", "smb": "SMB", "hml": "HML", "rmw": "RMW", "cma": "CMA", "mom": "Mom"}
    summary = {
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "method": "holding_weighted_return_quarterly",
        "n_funds_attempted": 0,
        "per_fund": [],
    }
    # Clear prior loadings (Day 12 PoC was flow-biased).
    fe_path = manifest_path("factor_exposure", jsonl=True)
    if fe_path.exists():
        fe_path.unlink()

    for fund, fund_df in hw.groupby("fund_short"):
        summary["n_funds_attempted"] += 1
        fund_df = fund_df.copy()
        merged = fund_df.merge(factors_q, on="next_quarter_end", how="inner")
        if len(merged) < 6:
            summary["per_fund"].append({
                "fund_short": fund, "n_quarters": int(len(merged)),
                "skipped": True, "reason": "<6 merged quarters",
            })
            continue
        # Excess return = HW return − RF.
        y = (merged["holding_weighted_return"] - merged["RF"]).values
        X = merged[[code_to_col[c] for c in ("mkt", "smb", "hml", "rmw", "cma", "mom")]].values
        X_full = np.column_stack([np.ones(len(merged)), X])
        try:
            beta, _, _, _ = np.linalg.lstsq(X_full, y, rcond=None)
        except np.linalg.LinAlgError:
            summary["per_fund"].append({"fund_short": fund, "skipped": True, "reason": "lstsq error"})
            continue
        y_hat = X_full @ beta
        ss_res = float(((y - y_hat) ** 2).sum())
        ss_tot = float(((y - y.mean()) ** 2).sum())
        r2 = 1.0 - ss_res / ss_tot if ss_tot > 0 else float("nan")
        loadings = {
            "fund_short": fund,
            "method": "holding_weighted_return",
            "n_quarters": int(len(merged)),
            "r2": float(r2),
            "alpha_quarterly": float(beta[0]),
            "mkt": float(beta[1]), "smb": float(beta[2]), "hml": float(beta[3]),
            "rmw": float(beta[4]), "cma": float(beta[5]), "mom": float(beta[6]),
            "avg_mapped_value_share": round(float(merged["mapped_value_share"].mean()), 4),
            "q_min": str(merged["next_quarter_end"].min()),
            "q_max": str(merged["next_quarter_end"].max()),
        }
        append_jsonl(manifest_path("factor_exposure", jsonl=True), loadings)
        summary["per_fund"].append(loadings)
    summary["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    snapshot = REPO_ROOT / "data" / "factor_exposure_summary_holdings_weighted.json"
    snapshot.write_text(json.dumps(summary, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    return summary


# ----- Skeleton-check entrypoint -----

async def skeleton_check() -> dict[str, Any]:
    """Day 5 skeleton-readiness check: do we have holdings, can KF download, etc."""
    out = {"started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}

    # 1) Check holdings manifest.
    agg = HoldingsAggregator()
    df = agg.load_holdings()
    out["holdings_rows"] = len(df)
    out["holdings_funds"] = sorted(df["fund_short"].unique().tolist()) if not df.empty else []
    out["holdings_quarters"] = sorted(df["period_of_report"].unique().tolist()) if not df.empty else []

    # 2) Check Ken French download path.
    loader = KenFrenchLoader()
    timeout = httpx.Timeout(60.0, connect=15.0, read=120.0)
    try:
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
            ff5 = await loader.get_ff5_daily(client)
            out["ff5_rows"] = len(ff5)
            out["ff5_columns"] = ff5.columns.tolist()
            out["ff5_date_min"] = str(ff5["date"].min())
            out["ff5_date_max"] = str(ff5["date"].max())
            mom = await loader.get_momentum_daily(client)
            out["mom_rows"] = len(mom)
            out["mom_columns"] = mom.columns.tolist()
            out["ff5_load_status"] = "OK"
    except Exception as e:  # noqa: BLE001
        out["ff5_load_status"] = f"FAIL: {type(e).__name__}: {e}"

    # 3) AQR (BAB + QMJ) availability stub.
    aqr = AQRFactorLoader()
    out["aqr_bab_qmj_available"] = aqr.is_available()
    out["aqr_note"] = (
        "AQR BAB + QMJ daily files require manual download from "
        "https://www.aqr.com/Insights/Datasets ; place under data/cache/factor_returns/aqr/."
        if not aqr.is_available()
        else "AQR cache populated."
    )

    # 4) Per-fund-quarter weight aggregation sanity check.
    try:
        weights = agg.per_fund_quarter_weights()
        out["fund_quarter_groups"] = int(weights[["fund_short", "period_of_report"]].drop_duplicates().shape[0]) if not weights.empty else 0
    except Exception as e:  # noqa: BLE001
        out["fund_quarter_groups_status"] = f"FAIL: {e}"

    out["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    return out


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
        except (AttributeError, ValueError):
            pass
    p = argparse.ArgumentParser()
    p.add_argument("--skeleton-check", action="store_true", help="Day 5 readiness check")
    p.add_argument("--regress", action="store_true", help="Day 12 PoC: per-fund pct-change regression on FF5+Mom")
    p.add_argument("--regress-hw", action="store_true", help="Day 14: holding-weighted return regression (Patton-Ramadorai approx)")
    args = p.parse_args()
    import asyncio
    if args.regress_hw:
        out = asyncio.run(run_factor_regression_holdings_weighted())
        if "error" in out:
            print("ABORT:", out["error"])
            return 4
        print(f"\n=== HOLDING-WEIGHTED Factor exposure regression ({out['n_funds_attempted']} funds attempted) ===")
        passed = [r for r in out["per_fund"] if not r.get("skipped")]
        skipped = [r for r in out["per_fund"] if r.get("skipped")]
        print(f"Passed: {len(passed)}, Skipped: {len(skipped)}")
        for r in passed:
            print(f"  {r['fund_short']:18s} q={r['n_quarters']:3d} R²={r['r2']:+.3f}  "
                  f"share_mapped={r['avg_mapped_value_share']:.2f}  "
                  f"β: mkt={r.get('mkt',0):+.2f} smb={r.get('smb',0):+.2f} "
                  f"hml={r.get('hml',0):+.2f} mom={r.get('mom',0):+.2f}")
        for r in skipped:
            print(f"  [SKIP] {r['fund_short']}: {r.get('reason')}")
        return 0
    if args.regress:
        out = asyncio.run(run_factor_regression())
        if "error" in out:
            print("ABORT:", out["error"])
            return 4
        print(f"\n=== Factor exposure regression ({out['n_funds']} funds) ===")
        for r in out["per_fund"]:
            if r.get("skipped"):
                print(f"  [SKIP] {r['fund_short']}: {r.get('reason')}")
                continue
            print(f"  {r['fund_short']:18s} q={r['n_quarters']:3d} R²={r['r2']:+.3f}  "
                  f"β: mkt={r.get('mkt',0):+.2f} smb={r.get('smb',0):+.2f} "
                  f"hml={r.get('hml',0):+.2f} mom={r.get('mom',0):+.2f}")
        return 0
    out = asyncio.run(skeleton_check())
    print(json.dumps(out, indent=2, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
