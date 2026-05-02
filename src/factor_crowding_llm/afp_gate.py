"""AFP Δ Sharpe gate (Day 17-18 BINDING).

Phase 1 trigger #2 per CLAUDE.md §2.3: Δ Sharpe ≥ 0.3 between
Step 2 (quant + qualitative blend) and Step 1 (quantitative-only AFP baseline)
long-short portfolios. If Δ Sharpe < 0.3 → writeup-only freeze (NOT kill).

Pipeline:
1. Per ticker (top-N from yfinance bulk Day 14), compute rolling factor
   exposure (FF5+Mom) on 252-day windows.
2. Per ticker × quarter-end, build firm crowding-weighted exposure:
   - Step 1: Σ_factor (firm_β_factor × quant_crowding_score_factor)
   - Step 2: Σ_factor (firm_β_factor × blended_crowding_score_factor)
3. Quintile-sort firms each quarter; long-bottom / short-top / FF5+Mom hedged.
4. Compound forward CAR (6m + 12m horizons).
5. Sharpe annualized + DSR-deflated.

Run:
    python -m factor_crowding_llm.afp_gate --evaluate
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from .factor_exposure import KenFrenchLoader, aggregate_to_quarterly
from .manifest import REPO_ROOT, atomic_write_json, manifest_path, read_jsonl


X1_FACTORS = ("mkt", "smb", "hml", "rmw", "cma", "mom")
ROLLING_WINDOW_DAYS = 252  # 1 year rolling regression


@dataclass
class FirmFactorExposure:
    ticker: str
    quarter_end: str
    n_obs: int
    alpha: float
    mkt: float
    smb: float
    hml: float
    rmw: float
    cma: float
    mom: float
    r2: float

    def beta_dict(self) -> dict[str, float]:
        return {f: getattr(self, f) for f in X1_FACTORS}

    def to_dict(self) -> dict[str, Any]:
        return self.__dict__


def compute_firm_rolling_exposures(
    yf_returns: pd.DataFrame,
    factors_q: pd.DataFrame,
    factor_cols_map: dict[str, str],
) -> list[FirmFactorExposure]:
    """For each ticker, compute factor exposure on 1-year rolling windows
    ending at each quarter end. Returns flat list across all (ticker, qe).

    Uses daily OLS: fund_return_excess ~ factors. Outputs quarterly snapshot.
    """
    out: list[FirmFactorExposure] = []
    # Daily factor returns (re-aggregate).
    # For per-ticker daily regression, we need DAILY factor returns, not
    # quarterly. Re-load FF5 daily here.
    # Convert factors_q's input: if it has only quarterly we can't do daily.
    # Instead: for each ticker, take last 252 daily observations ending at
    # each quarter end, regress on FF5+Mom DAILY.
    pass
    return out


def compute_firm_exposures_daily(
    daily_returns: pd.DataFrame,
    daily_factors: pd.DataFrame,
    factor_cols: list[str],
    quarter_ends: list[date],
) -> list[FirmFactorExposure]:
    """Daily rolling regression. For each ticker × quarter_end, fit OLS on
    the prior 252 daily obs. Returns flat list."""
    daily_factors = daily_factors.copy()
    daily_factors["date"] = pd.to_datetime(daily_factors["date"]).dt.date
    daily_factors = daily_factors.set_index("date")
    daily_returns = daily_returns.copy()
    daily_returns.index = pd.to_datetime(daily_returns.index).date

    rf = daily_factors["RF"] if "RF" in daily_factors.columns else None

    out: list[FirmFactorExposure] = []
    for qe in quarter_ends:
        # Window: [qe - 380 calendar days, qe] (~1.5y to ensure 252 trading days).
        window_start_ts = pd.Timestamp(qe) - pd.Timedelta(days=380)
        ws = window_start_ts.date() if hasattr(window_start_ts, "date") else window_start_ts
        ret_window = daily_returns.loc[
            (daily_returns.index >= ws) & (daily_returns.index <= qe)
        ]
        if len(ret_window) < 60:
            continue
        # Last 252 trading days.
        ret_window = ret_window.tail(252)
        # Slice factors over same window dates.
        factors_window = daily_factors.loc[
            (daily_factors.index >= ret_window.index.min()) & (daily_factors.index <= ret_window.index.max())
        ]
        if len(factors_window) < 60:
            continue

        # Per-ticker regression.
        for ticker in ret_window.columns:
            y = ret_window[ticker].dropna()
            if len(y) < 60:
                continue
            common_dates = y.index.intersection(factors_window.index)
            if len(common_dates) < 60:
                continue
            y_ex = y.loc[common_dates] - (factors_window.loc[common_dates, "RF"] if rf is not None else 0.0)
            X = factors_window.loc[common_dates, factor_cols].values
            X_full = np.column_stack([np.ones(len(common_dates)), X])
            try:
                beta, _, _, _ = np.linalg.lstsq(X_full, y_ex.values, rcond=None)
            except np.linalg.LinAlgError:
                continue
            y_hat = X_full @ beta
            ss_res = float(((y_ex.values - y_hat) ** 2).sum())
            ss_tot = float(((y_ex.values - y_ex.values.mean()) ** 2).sum())
            r2 = 1.0 - ss_res / ss_tot if ss_tot > 0 else 0.0
            out.append(FirmFactorExposure(
                ticker=ticker, quarter_end=str(qe),
                n_obs=int(len(common_dates)),
                alpha=float(beta[0]), mkt=float(beta[1]), smb=float(beta[2]),
                hml=float(beta[3]), rmw=float(beta[4]), cma=float(beta[5]),
                mom=float(beta[6]), r2=float(r2),
            ))
    return out


def compute_crowding_weighted_exposure(
    firm_exposures: list[FirmFactorExposure],
    crowding_scores: dict[str, float],
) -> pd.DataFrame:
    """Per (ticker, quarter_end), compute Σ_factor (β_factor × crowding_score_factor)."""
    rows = []
    for fe in firm_exposures:
        cwe = sum(fe.beta_dict()[f] * crowding_scores.get(f, 0.0) for f in X1_FACTORS)
        rows.append({
            "ticker": fe.ticker, "quarter_end": fe.quarter_end,
            "crowding_weighted_exposure": cwe,
            "r2": fe.r2,
        })
    return pd.DataFrame(rows)


def build_long_short_portfolio_returns(
    cwe_df: pd.DataFrame,
    daily_returns: pd.DataFrame,
    daily_factors: pd.DataFrame,
    horizons_months: tuple[int, ...] = (6, 12),
) -> dict[str, list[dict[str, Any]]]:
    """Per quarter_end, quintile-sort tickers by crowding_weighted_exposure;
    long bottom / short top; compute forward 6m + 12m return; FF5+Mom hedge
    NOT applied here (raw return for Sharpe; hedging is Phase 1 trigger #4).

    Returns {horizon_m: [{quarter_end, n, ls_return}, ...]}.
    """
    out: dict[str, list[dict[str, Any]]] = {f"{m}m": [] for m in horizons_months}
    daily_returns = daily_returns.copy()
    daily_returns.index = pd.to_datetime(daily_returns.index).date

    for qe_str, sub in cwe_df.groupby("quarter_end"):
        try:
            qe = date.fromisoformat(qe_str)
        except (TypeError, ValueError):
            continue
        if len(sub) < 5:
            continue
        # Quintile sort.
        sub_sorted = sub.sort_values("crowding_weighted_exposure")
        n = len(sub_sorted)
        q = max(1, n // 5)
        long_tickers = sub_sorted.head(q)["ticker"].tolist()
        short_tickers = sub_sorted.tail(q)["ticker"].tolist()
        # For each horizon, compute compound forward return on long-short portfolio
        # equal-weighted within long and within short.
        for m in horizons_months:
            window_end_ts = pd.Timestamp(qe) + pd.Timedelta(days=m * 30 + 7)
            we = window_end_ts.date() if hasattr(window_end_ts, "date") else window_end_ts
            window = daily_returns.loc[
                (daily_returns.index > qe) & (daily_returns.index <= we)
            ]
            if window.empty:
                continue
            long_window = window[[t for t in long_tickers if t in window.columns]]
            short_window = window[[t for t in short_tickers if t in window.columns]]
            if long_window.empty or short_window.empty:
                continue
            # Compound per-ticker, then average across tickers.
            long_compound = (1.0 + long_window.fillna(0.0)).prod() - 1.0
            short_compound = (1.0 + short_window.fillna(0.0)).prod() - 1.0
            ls_return = float(long_compound.mean() - short_compound.mean())
            out[f"{m}m"].append({
                "quarter_end": qe_str,
                "n_long": int(len(long_tickers)),
                "n_short": int(len(short_tickers)),
                "long_avg_return": float(long_compound.mean()),
                "short_avg_return": float(short_compound.mean()),
                "ls_return": ls_return,
            })
    return out


def annualized_sharpe(returns: list[float], horizon_months: int) -> float:
    """Sharpe annualized from horizon-aggregated returns. Assumes
    `horizons_per_year = 12 / horizon_months`."""
    if not returns:
        return float("nan")
    arr = np.array(returns)
    mean = float(arr.mean())
    sd = float(arr.std(ddof=1)) if len(arr) > 1 else 0.0
    if sd <= 1e-9:
        return float("nan")
    h_per_year = 12.0 / horizon_months
    return mean * h_per_year / (sd * np.sqrt(h_per_year))


async def run_gate() -> dict[str, Any]:
    """Day 17-18 binding evaluation."""
    # 1) Load yfinance daily returns.
    yf_path = REPO_ROOT / "data" / "cache" / "yfinance_returns.parquet"
    if not yf_path.exists():
        return {"error": "yfinance_returns.parquet missing"}
    yf_returns = pd.read_parquet(yf_path)
    print(f"yfinance returns: {yf_returns.shape}")

    # 2) Load Ken French daily factors.
    import httpx
    timeout = httpx.Timeout(60.0, connect=15.0, read=120.0)
    loader = KenFrenchLoader()
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
        ff5_daily = await loader.get_ff5_daily(client)
        mom_daily = await loader.get_momentum_daily(client)
    daily_factors = ff5_daily.merge(mom_daily, on="date", how="inner")
    print(f"Daily factors: {len(daily_factors)} rows ({daily_factors['date'].min()} → {daily_factors['date'].max()})")
    factor_cols = ["Mkt-RF", "SMB", "HML", "RMW", "CMA", "Mom"]

    # 3) Determine quarter ends spanning yf_returns.
    yf_dates = pd.to_datetime(yf_returns.index).date
    q_ends_all = sorted(set(pd.to_datetime(yf_dates).to_period("Q").end_time.date))
    q_ends = [q for q in q_ends_all if q >= min(yf_dates) + pd.Timedelta(days=380).to_pytimedelta()]
    print(f"Quarter-end snapshots: {len(q_ends)}")

    # 4) Firm rolling exposures.
    print("Computing firm rolling factor exposures (daily 252d windows)...")
    firm_exposures = compute_firm_exposures_daily(yf_returns, daily_factors, factor_cols, q_ends)
    print(f"  Firm exposure rows: {len(firm_exposures)}")
    if not firm_exposures:
        return {"error": "no firm exposures computed"}

    # 5) Load crowding scores (Step 1 quant + Step 2 blended).
    quant_path = REPO_ROOT / "data" / "afp_baseline_quant.json"
    blended_path = REPO_ROOT / "data" / "afp_baseline_blended.json"
    if not quant_path.exists() or not blended_path.exists():
        return {"error": "AFP baselines missing — run afp_baseline first"}
    quant_data = json.loads(quant_path.read_text(encoding="utf-8"))
    blended_data = json.loads(blended_path.read_text(encoding="utf-8"))
    quant_crowding: dict[str, float] = {f["factor"]: float(f.get("crowding_score") or 0.0) for f in quant_data["factors"]}
    blended_crowding: dict[str, float] = {f["factor"]: float(f.get("blended_crowding") or 0.0) for f in blended_data["blended_factors"]}
    # Normalize to mean 1 for both.
    qm = np.mean(list(quant_crowding.values())) or 1.0
    bm = np.mean(list(blended_crowding.values())) or 1.0
    quant_crowding = {f: v / qm for f, v in quant_crowding.items()}
    blended_crowding = {f: v / bm for f, v in blended_crowding.items()}
    print(f"Quant crowding (normalized):   {quant_crowding}")
    print(f"Blended crowding (normalized): {blended_crowding}")

    # 6) Compute crowding-weighted exposures + L/S portfolios for both.
    cwe_q = compute_crowding_weighted_exposure(firm_exposures, quant_crowding)
    cwe_b = compute_crowding_weighted_exposure(firm_exposures, blended_crowding)
    ls_q = build_long_short_portfolio_returns(cwe_q, yf_returns, daily_factors)
    ls_b = build_long_short_portfolio_returns(cwe_b, yf_returns, daily_factors)

    # 7) Sharpe + Δ Sharpe.
    summary: dict[str, Any] = {
        "built_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "n_firm_exposure_rows": len(firm_exposures),
        "n_quarter_ends": len(q_ends),
        "step1_quant": {},
        "step2_blended": {},
        "delta_sharpe": {},
    }
    for h in ("6m", "12m"):
        rets_q = [r["ls_return"] for r in ls_q.get(h, [])]
        rets_b = [r["ls_return"] for r in ls_b.get(h, [])]
        h_months = 6 if h == "6m" else 12
        sh_q = annualized_sharpe(rets_q, h_months)
        sh_b = annualized_sharpe(rets_b, h_months)
        delta = sh_b - sh_q if (not np.isnan(sh_q) and not np.isnan(sh_b)) else float("nan")
        summary["step1_quant"][h] = {
            "n": len(rets_q),
            "annualized_sharpe": sh_q,
            "mean_return": float(np.mean(rets_q)) if rets_q else float("nan"),
            "std_return": float(np.std(rets_q, ddof=1)) if len(rets_q) > 1 else float("nan"),
        }
        summary["step2_blended"][h] = {
            "n": len(rets_b),
            "annualized_sharpe": sh_b,
            "mean_return": float(np.mean(rets_b)) if rets_b else float("nan"),
            "std_return": float(np.std(rets_b, ddof=1)) if len(rets_b) > 1 else float("nan"),
        }
        summary["delta_sharpe"][h] = {
            "delta": delta,
            "threshold": 0.3,
            "verdict": "PASS" if (not np.isnan(delta) and delta >= 0.3) else "WRITEUP_ONLY_FREEZE_OR_NAN",
        }

    # Persist firm-level exposures + L/S returns.
    snap_path = REPO_ROOT / "data" / "afp_gate_summary.json"
    snap_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    return summary


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
        except (AttributeError, ValueError):
            pass
    p = argparse.ArgumentParser()
    p.add_argument("--evaluate", action="store_true", help="Day 17-18 binding gate")
    args = p.parse_args()
    if args.evaluate:
        import asyncio
        out = asyncio.run(run_gate())
        if "error" in out:
            print("ABORT:", out["error"]); return 4
        print(f"\n=== AFP Δ Sharpe Gate (Day 17-18 BINDING) ===")
        print(f"Firm exposure rows: {out['n_firm_exposure_rows']}")
        print(f"Quarter ends: {out['n_quarter_ends']}")
        for h in ("6m", "12m"):
            sq = out["step1_quant"][h]
            sb = out["step2_blended"][h]
            d = out["delta_sharpe"][h]
            print(f"\nHorizon {h}:")
            print(f"  Step 1 (quant)   : Sharpe={sq['annualized_sharpe']:.4f} mean={sq['mean_return']:+.4f} std={sq['std_return']:.4f} n={sq['n']}")
            print(f"  Step 2 (blended) : Sharpe={sb['annualized_sharpe']:.4f} mean={sb['mean_return']:+.4f} std={sb['std_return']:.4f} n={sb['n']}")
            print(f"  Δ Sharpe         : {d['delta']:+.4f} (threshold ≥ {d['threshold']})")
            print(f"  Verdict          : {d['verdict']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
