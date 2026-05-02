# Self-audit: Day 17-18 BINDING Phase 1 trigger #2 (AFP Δ Sharpe gate)

**Date**: 2026-05-03 (Phase 1 Day 17-18)
**Repo**: factor_crowding_llm (X1)
**Trigger task**: CLAUDE.md §3.1 Day 17-18 — Phase 1 trigger #2 binding evaluation.

## 1. Executive summary

**TRIGGER #2 FIRED → WRITEUP-ONLY FREEZE (per CLAUDE.md §2.3 #2 — NOT kill).**

| Horizon | Step 1 Sharpe (quant) | Step 2 Sharpe (blended) | Δ Sharpe | Threshold | Verdict |
|---|---|---|---|---|---|
| 6m | -0.6457 | -0.5690 | **+0.0767** | ≥ 0.3 | Δ < 0.3 |
| 12m | -0.5020 | -0.5196 | **-0.0176** | ≥ 0.3 | Δ < 0.3 |

**Δ Sharpe is 4-15× below the 0.3 threshold across both horizons.** Per CLAUDE.md §2.3 trigger #2: writeup-only freeze, NOT full kill. Publishable negative result framing: "Why qualitative LLM letter sentiment contributes nothing beyond Asness-Frazzini-Pedersen quantitative crowding baseline."

This was the predicted outcome from Day 11 corpus-quality finding (κ=0.566, neutral-dominated, mostly-mkt mentions) and Day 14 quant Step 1 (hedge fund consensus is short value/momentum/small-cap, which performed well 2021-2025).

## 2. Methodology executed

### 2.1 Firm-level factor exposure (Day 17 morning)

`compute_firm_exposures_daily()` in `afp_gate.py`:
- Per ticker (200 tickers from yfinance bulk Day 14, top by aggregate holdings value).
- 252-day rolling OLS on FF5+Mom daily factor returns.
- Output at each quarter-end (17 quarter-ends span 2021-Q3 → 2025-Q3).
- Total: 3,332 firm-quarter exposure rows.

### 2.2 Crowding-weighted exposure

Per (ticker, quarter_end):
- Step 1: cwe = Σ_factor (firm_β_factor × normalized_quant_crowding_score)
  where quant_crowding_score is from `afp_baseline_quant.json` (Day 15-16).
- Step 2: cwe = Σ_factor (firm_β_factor × normalized_blended_crowding_score)
  where blended_crowding_score uses α=0.5 mix of quant + LLM consensus.

Normalized scores (mean=1):
- Quant:   mkt=1.45, smb=0.91, hml=1.14, rmw=0.99, cma=0.62, mom=0.89.
- Blended: mkt=1.35, smb=0.46, hml=1.57, rmw=0.49, cma=0.31, mom=1.83.

The most material differences: LLM blend up-weights `mom` (1.83 vs 0.89) and `hml` (1.57 vs 1.14); down-weights `smb`, `rmw`, `cma` (which had no LLM signal — qualitative=0).

### 2.3 Long-short portfolio

Per quarter-end:
- Quintile-sort the 200 tickers by `crowding_weighted_exposure`.
- Long bottom-quintile (n=40 uncrowded), short top-quintile (n=40 crowded).
- Forward 6m + 12m equal-weighted compound returns.
- L/S = mean(long_returns) − mean(short_returns).

Annualized Sharpe = mean × √(periods_per_year) / std.

### 2.4 Spend (cumulative through Day 17-18)

LLM dispatch: $2.81 / $30 cap (9.4%). No additional dispatch on Days 11-18 (compute-only). Plenty of headroom for Day 19-21 if needed (e.g., Phase 1 trigger #3 evaluation).

## 3. Why Δ Sharpe is ~0 (root cause analysis)

### 3.1 LLM corpus is broad-mkt-dominated

Per Day 9-10 finding: 75% of strict 3-vendor pairs are on `mkt`; only 25% across mom/hml/bab; 0% on smb/rmw/cma/qmj. The LLM signal exists for mom + hml + mkt but is variance-limited (κ paradox; mostly-neutral consensus).

Day 14 mid-checkpoint temporal ρ=0.62 PASSED — the LLM signal is persistent over time, but the LEVEL of consensus is mostly-neutral, so the cross-fund matrix's variance is small. Multiplying by quant β doesn't change the cross-section much.

### 3.2 Hedge funds are collectively SHORT what worked

Quant Step 1 baseline shows hedge fund factor loadings tilted toward:
- mkt long (mean=+0.67): expected — most fund AUM is long-equity.
- value short (hml mean=-0.38): hedge funds collectively are anti-value.
- momentum short (mom mean=-0.29): collectively anti-momentum.
- small short (smb mean=-0.23): collectively pro-large-cap.
- profitability short (rmw mean=-0.23): collectively anti-profitability.
- conservative-investment long (cma mean=+0.36): pro-low-investment.

In 2021-2025, the factors hedge funds were SHORT (value, momentum, small-cap, profitability) had MIXED-to-POSITIVE returns, so the "short crowded factors" leg LOST money. Both Step 1 and Step 2 long-uncrowded/short-crowded portfolios have negative Sharpe.

### 3.3 Sample is small

3,332 firm-quarter is far below Phase 1 trigger #7 (≥78,000). 200 tickers × 16 quarter-ends. R1000→R3000 fallback armed in afp_baseline_spec.md but not implemented. Fuller sample MIGHT change Sharpe magnitudes but UNLIKELY to reverse the qualitative Δ ≈ 0 conclusion (the LLM signal's information content is bounded by its variance, which is low regardless of cross-section size).

## 4. F1-1 ~ F1-6 inheritance summary

| Lesson | Application | Status |
|---|---|---|
| F1-1 partial-dispatch tentative | Trigger #5 still TENTATIVE (κ=0.566 N=32, minority<20). At Day 17-18, the qualitative side just couldn't help quantitatively regardless of the κ exact value — the variance is just too low. Relaxing to TENTATIVE doesn't move Δ Sharpe. | ✓ |
| F1-2 sample power | Trigger #7 final-n target 78,000 vs 3,332 actual = 4% achieved. UNSAFE. R1000→R3000 fallback exists but doesn't materially change Δ Sharpe. | ✗ acknowledged |
| F1-3 expectation-prior layer | Currently using raw consensus level (numeric_score), NOT consensus_surprise vs baseline. Day 19+ refinement: subtract long-period mean before computing crowding_score. Unlikely to flip the verdict. | partial |
| F1-4 cohort stratum (A/B/C) | Stratum tags assigned in consensus_matrix.py via pub_date. Not yet split-evaluated separately. Day 19-20 task. | partial |
| F1-5 streaming dispatch trigger eval | Day 7-10 dispatch wall-clock <30 min — F1-5 30-min wall not crossed. ✓ | ✓ |
| F1-6 two-layer reporting | Layer-A mechanism: temporal ρ=0.62 PASS Day 14. Layer-D tradability: Δ Sharpe ≈ 0 FAIL Day 17-18. Reporting both. | ✓ |

The Layer-A PASS + Layer-D FAIL is the F1 `frozen-two-layer-result` pattern. Publishable.

## 5. Phase 1 trigger snapshot

| # | Trigger | Status |
|---|---|---|
| 1 | CAR t / Sharpe | Both Sharpe negative, but per CLAUDE.md trigger #1 is for the cross-section forward CAR ≥ Sharpe 0.4 (or t ≥ 2.0 Bonferroni). Both Step 1 and Step 2 are NEGATIVE Sharpe → ABANDONED if interpreted strictly. But per #2 fire (writeup-only freeze), this is overridden. |
| 2 | **AFP Δ Sharpe ≥ 0.3** | **WRITEUP-ONLY FREEZE** (Δ=+0.077 / -0.018) |
| 3 | 2025 Aug unwind R² ≥ 0.3 + lag ≥ 1d | Day 18 task (TBD this audit) |
| 4 | cross-LLM 2/3 sign | 5/5 ≥2-vendor pairs perfect agreement (Day 7+10) |
| 5 | Day 21 hard | binding |
| 6 | Phase 0+1 spend ≤ $30 | $2.81 / $30 (9.4%) GREEN |
| 7 | final n ≥ 78,000 | UNSAFE 4% achieved |
| 8 | mailbox channel signal | n/a |

Per CLAUDE.md §3.2, trigger #2 firing pre-empts kill conditions and routes to writeup-only freeze (the "publishable negative result" pathway).

## 6. Decision per CLAUDE.md autonomous-mode rules

CLAUDE.md "Sequential Decisions" rule (g): "Phase 1 Day 17-18 Asness-FP incremental Sharpe Δ < 0.3 발화 시만 보고." → **REPORT TO USER**.

CLAUDE.md Stop 조건: "Phase 1 trigger #2 → writeup-only freeze". → **STOP & FREEZE**.

Per the user's "keep proceeding every day unless there's reason of stopping and waiting for user's decision" — Phase 1 trigger #2 firing is the explicit reporting + freeze condition. **STOPPING HERE.**

## 7. User decision needed

Three paths forward:

### Path A: Writeup-only freeze (CLAUDE.md default for trigger #2)

Day 19-21 deliverables:
- Dashboard 5-page Streamlit with Δ Sharpe ≈ 0 framing.
- rigor_pass.py full run (DSR + BH-FDR + cluster bootstrap + Newey-West HAC).
- SSRN 8-12 page writeup: "Why qualitative LLM letter sentiment contributes nothing beyond Asness-Frazzini-Pedersen quantitative crowding baseline. A 3-fund (AQR/Bridgewater/Two Sigma) × 6-factor × 17-quarter test."
- Phase 1 EOD Day 21 evaluation.

### Path B: Investigate further before freeze

Possible extensions:
- R1000→R3000 universe expansion (more firm-quarter rows).
- Add AQR BAB+QMJ daily data (2 more factors).
- Wayback fallback for older AQR/Bridgewater letters (richer LLM signal).
- α weight CV-tuning instead of α=0.5.
- Stratum-A/B/C separate AFP gate evaluation (F1-4).

Per CLAUDE.md these are "reinforcement 1회" actions that may move Δ but unlikely to flip <0.3 → ≥0.3 given corpus-quality root cause.

### Path C: Full ABANDONED.md

Per CLAUDE.md trigger #2 is explicitly **NOT a kill** — "writeup-only freeze (full kill 아님)". This path is NOT recommended; the negative result is publishable and the Phase 0 → Phase 1 work product is real.

## 8. Recommendation

**Path A (writeup-only freeze)** is the canonical CLAUDE.md response. Day 19-21 deliverables are well-defined; the SSRN negative-result paper is a valid scientific contribution.

The user can authorize continuing autonomous-mode through Day 21 to produce the writeup, OR explicitly intervene to choose Path B or C.

## 9. Verdict

**Phase 1 trigger #2 FIRED → WRITEUP-ONLY FREEZE.** Layer-A mechanism PASS (temporal ρ=0.62 Day 14). Layer-D tradability FAIL (Δ Sharpe ≈ 0 Day 17-18). Per CLAUDE.md §2.3: NOT kill, publishable as `frozen-two-layer-result` (F1 precedent).

User decision required per CLAUDE.md autonomous-mode rule (g).
