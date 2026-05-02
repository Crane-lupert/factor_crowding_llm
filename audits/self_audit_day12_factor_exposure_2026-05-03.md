# Self-audit: Day 12 factor exposure regression PoC

**Date**: 2026-05-03 (Phase 1 Day 12)
**Repo**: factor_crowding_llm (X1)
**Trigger task**: Phase 1 Day 11-13 — factor exposure compute (FF5+Mom regression).

## 1. PoC implementation

`factor_exposure.py` extended with:
- `compute_fund_quarterly_returns()`: per (fund, period_of_report) sums `value_thousands` from `manifest_13f_holdings.jsonl`, then computes consecutive-quarter pct-change as fund return proxy.
- `aggregate_to_quarterly()`: Ken French daily (FF5+Mom) → quarterly compound returns.
- `run_factor_regression()`: per-fund OLS of (fund_return − RF) on Mkt-RF + SMB + HML + RMW + CMA + Mom; ≥6 quarters required; persists loadings to `manifest_factor_exposure.jsonl`.

CLI: `python -m factor_crowding_llm.factor_exposure --regress`.

Run on partial holdings (parser at 75% / ~1.15M holdings):
- 42 funds qualify (≥6 quarters of 13F holdings extracted).
- R² distribution: most ~0.45; some artificially 1.000 on n=6 (overfitting); some 0.13 (low explained variance).

## 2. Critical limitation: capital flows distort the proxy

The pct-change-of-total-13F-portfolio-value is NOT a clean fund return:
- AUM growth from net inflows shows up as positive pct-change.
- AUM contraction from outflows shows up as negative pct-change.
- New positions added in-quarter are part of pct-change (not market return).

Result: regression loadings are INFLATED (e.g., `bridgewater β: mkt=+656.17`). The "factor exposure" measured here is more like "portfolio velocity correlated with factor returns", not actual β.

This is precisely the bias Patton-Ramadorai (2013) §3 flow-correction addresses. To fix, X1 needs:

1. **CUSIP → ticker mapping** (OpenFIGI API or SEC company_tickers.json + name fuzzy match).
2. **Per-issuer daily returns** from yfinance for each held ticker.
3. **Holding-weighted return** = Σ_i (weight_i,t × return_i,t) where weights are reset to 13F-reported weights at each quarter-end. This isolates price returns from flows.
4. **OLS on holding-weighted return** vs FF5+Mom.

This is the CORRECT factor exposure methodology. Day 12 PoC is a pre-flight that confirms:
- The regression structure works.
- Ken French data loads cleanly.
- Holdings manifest aggregates correctly.

But the **numerical loadings are not yet meaningful** for downstream Phase 1 trigger #2 AFP gate.

## 3. Day 13-15 work to fix

1. **CUSIP → ticker resolver** module (new):
   - First try SEC's `company_tickers.json` mapping ticker → CIK; reverse-engineer CUSIP via 13F infotable's `nameOfIssuer`.
   - Fallback to OpenFIGI free tier (rate-limited).
   - Hand-map for top-200 issuers (covers ~80% of value across all funds by Pareto).
2. **yfinance bulk download**: ~10K unique tickers × 5y daily = ~13M rows. Cache to local SQLite or parquet.
3. **Holding-weighted return computation**: per fund × quarter, sum weight × ticker daily return.
4. Re-run `run_factor_regression()` with the corrected return series.
5. Per-fund factor loadings now interpretable as actual β.

## 4. Implications for Day 14 mid-checkpoint

Per CLAUDE.md §3.1 Day 14, the mid-checkpoint targets are:
- Cross-fund consensus matrix consistency Pearson ρ ≥ 0.3.
  - **Temporal ρ = 0.6169 PASS** (already from Day 11 commit 2fd2386).
  - Cross-fund within-quarter ρ = NaN (variance-limited; neutral-dominated).
- Cross-LLM 부호 일치.
  - 28/32 strict pairs perfect agreement (87.5% — strong).
- Layer-A vs Layer-D 분리.
  - Implicit in code structure; will be explicit in Day 19-20 dashboard.

Day 14 mid-checkpoint outcome: **PARTIAL PASS** with major caveats:
- Layer-A (LLM mechanism) — temporal consistency PASS.
- Layer-A — within-quarter cross-fund consistency cannot be computed (variance-limited).
- Layer-D (factor exposure regression) — methodology not yet fixed; Day 13-15 prerequisite for Day 17-18 AFP gate.

## 5. Implications for Day 17-18 Phase 1 BINDING triggers

### Trigger #2 (AFP incremental Sharpe Δ ≥ 0.3)

Without holding-weighted return methodology:
- Step 1 (quantitative-only) baseline cannot be properly computed.
- Step 2 (quant + qualitative) blend cannot be evaluated.
- Δ Sharpe undefined.

If Day 13-15 fix is implemented:
- Step 1 baseline: AFP-style capacity score × dispersion across funds.
- Step 2 full: blend with letter-LLM signal (which is variance-limited per Day 11 finding).
- Expected outcome (per Day 11 finding): **Δ Sharpe < 0.3** because qualitative-LLM crowding-score variance is small (mostly-neutral consensus matrix). → trigger #2 fires writeup-only freeze, NOT kill. Per CLAUDE.md §2.3 trigger #2: writeup-only freeze publishable.

### Trigger #3 (2025 Aug unwind retroactive R² ≥ 0.3 + lag ≥ 1d)

Requires:
- Pre-event 60d cross-fund consensus change measurement (Day 11 consensus matrix can compute this).
- Factor-by-factor breakdown (≥5 factors).
- Daily factor returns Aug 2025.

Letter pool currently has limited 2025-pre-Aug coverage. Will be assessed Day 17-18.

## 6. F1-1 / F1-3 / F1-4 / F1-6 inheritance

- **F1-1**: minority class n still <20 (over_weight=14, under_weight=9) → trigger #5 lock prohibited. Day 14 mid-checkpoint κ=0.566 still TENTATIVE.
- **F1-3** (expectation-prior layer): consensus_matrix.py emits `numeric_score` (LABEL_NUMERIC mean). Not yet differentiated as `consensus_surprise vs baseline` because analyst-tilt baseline data not loaded. Day 14-15 prerequisite for Phase 1 trigger #2.
- **F1-4** (cohort stratum): `_stratum()` tags A/B/C automatically per pub_date. Each consensus entry carries a stratum field.
- **F1-6** (two-layer): Layer-A (LLM mechanism) PASS at Day 14 prelim; Layer-D (tradability) deferred to Day 17-18 with proper methodology.

## 7. 48h-kill-gate

- **(a) 해결책 없는 문제 있나?** No. CUSIP→ticker mapping + yfinance bulk download is mechanical, doable Day 13-15.
- **(b) 해결책 있어도 적용 시 레포 목적 상실?** Not by methodology alone. The X1 narrow-novelty claim may need to scope to "AFP incremental ~0 documents corpus weakness" (writeup-only freeze framing). This is publishable negative result, NOT kill.
- **(c) 해결책 + 목적 유지 + 48h 내 검증 재시도 가능?** Day 13-15 fix is concrete. Day 14 binding decision can use Day 11 mid-checkpoint metrics + this audit's projection.

## 8. Verdict

**PoC PASS, Methodology Limitation Documented.** Day 12 deliverable: regression framework functional; numerical loadings flow-biased; Day 13-15 holding-weighted return methodology required for Phase 1 trigger #2 BINDING evaluation at Day 17-18.

## 9. Phase 1 spend snapshot

- Cumulative LLM dispatch: $2.81 / $30 (9.4%). Comfortable headroom.
- No additional spend on Day 11-12 (no LLM calls; only Ken French + 13F SEC + holdings).
- Day 17-18 may need additional LLM dispatch on letters specifically targeted to 2025 Aug stratum-C window. Budget plan still has $26 headroom.
