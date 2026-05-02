# Asness-Frazzini-Pedersen Quantitative Baseline Spec

**Date**: 2026-05-02 (Phase 0 Day 1)
**Repo**: factor_crowding_llm (X1)
**Purpose**: Pre-register the Step-1 (quantitative-only) baseline against which the Step-2 (quantitative + qualitative LLM letter) full-stack model is incrementally evaluated. Phase 1 trigger #2 fire condition is **Δ Sharpe < 0.3**, in which case the project goes to writeup-only freeze (NOT full kill).

References (Day 1 read targets, full-paper read deferred to Day 2-3 execution; this spec is the contract):

- Asness, Frazzini, Pedersen (2018). "Buffett's Alpha." *Financial Analysts Journal* 74(4). [Capacity-aware QMJ + low-vol composite].
- Asness, Frazzini, Pedersen (2013). "Quality Minus Junk." SSRN 2312432 → JFE (revision). [QMJ factor construction].
- Patton, Ramadorai (2013). "On the High-Frequency Dynamics of Hedge Fund Risk Exposures." *J. Finance* 68(2). [Time-varying factor exposure from holdings; 13F → factor loading].
- Lou, Polk (2022). "Comomentum: Inferring Arbitrage Activity from Return Correlations." *RFS* 35(7). [Cross-fund crowding inference from return co-movement].
- Pedersen (2015). *Efficiently Inefficient* (book ch. 6, 9, 12). [Factor crowding + quant unwind 2007 chronology, methodology baseline].
- 2025 Aug unwind industry reports: Resonanz Capital "Crowding & Deleveraging" (2025); MSCI "Unraveling Summer 2025's Quant Fund Wobble" (2025); Bloomberg / Reuters / FT 2025-08 coverage [Stratum-C event chronology].

---

## 1. Step-1 baseline (quantitative-only)

### 1.1 Inputs

- 13F holdings: top-50 fund × quarterly × 10y → ≈ 2,000 13F filings × ≈ 500 holdings/filing ≈ **1M holding-quarter-fund rows**. Source: SEC EDGAR submissions API (`https://data.sec.gov/submissions/CIK<padded>.json` → 13F-HR primary doc → cusip × shares × value).
- Factor returns daily 2015-2025: FF5 (Mkt-RF, SMB, HML, RMW, CMA) + Mom + Quality (QMJ) + low-vol (BAB low-leg) + BAB. Source: Ken French data library + AQR-published BAB / QMJ factor returns.
- Universe: R1000 firm-quarter cross-section 2015-2025 ≈ 160,000 firm-quarter rows.

### 1.2 Per-fund factor loading

For fund `f`, quarter `q`:

1. Compute 90-day pre-quarter-end realized return for fund `f`'s 13F-reported holdings, weighted by reported value. (Fund alpha proxy: holding-weighted return as if held statically over the quarter prior to filing, Patton-Ramadorai approximation since most quarterly turnover is partial.)
2. Regress fund holding-weighted return on factor returns (90-day daily window):

   ```
   r_f,d  =  α_f,q  +  β_mkt × MktRF_d  +  β_smb × SMB_d  +  β_hml × HML_d  +  β_rmw × RMW_d
            +  β_cma × CMA_d  +  β_mom × MOM_d  +  β_qmj × QMJ_d  +  β_bab × BAB_d  +  ε_d
   ```

3. Store loadings `(β_mkt, β_smb, ..., β_bab)` per fund × quarter to `data/manifest_factor_exposure.jsonl`.

### 1.3 Factor capacity score (Asness-FP capacity proxy)

For factor `k`, quarter `q`:

- `capacity_kq = mean_f(β_kq) × dispersion_f(β_kq)` (first-moment × cross-sectional spread; AFP intuition: high mean + tight dispersion = many funds piling in same direction, but mean alone isn't enough — disperse loadings reduce pile-up).

### 1.4 Factor crowding score

For factor `k`, quarter `q`:

- `crowding_kq = N_funds_kq / std_f(β_kq | β_kq > 0)` (fund count divided by stdev of positive loadings; high N + low std = crowded).
- Alternative (robustness): `crowding_kq = HHI(|β_kq|)` (Herfindahl on absolute loadings).

Persist both to `data/manifest_consensus_matrix.json` snapshot quarterly.

### 1.5 R1000 firm crowding-weighted exposure

For firm `i`, quarter `q`:

- Compute firm `i`'s factor exposure `e_ik,q` from FF5+momentum+quality+low-vol+BAB regression of firm return on factor returns (firm-level 12m rolling).
- `crowding_weighted_exposure_iq = Σ_k (e_ik,q × crowding_kq)`.
- High score = firm sits in crowded factors. Low score = firm sits in uncrowded factors.

### 1.6 Cross-section anti-crowding portfolio

- Quintile sort firms quarter-end on `crowding_weighted_exposure_iq`.
- **Long bottom quintile (uncrowded), short top quintile (crowded)**, FF5+momentum-hedged.
- Forward CAR horizons: 6m, 12m.
- DSR-deflated Sharpe, cluster-bootstrap CI, Newey-West HAC for t-stats.

### 1.7 Output

- `Sharpe_baseline` = annualized Sharpe of long-short cross-section.
- `Sharpe_baseline_DSR` = deflated Sharpe (Bailey-Lopez de Prado).
- `t_baseline` = Newey-West HAC t-stat.

---

## 2. Step-2 full (quantitative + qualitative LLM letter)

### 2.1 Inputs (Step-1 + Step-2 additions)

- All Step-1 inputs.
- 5-class factor mention sentiment (over-weight / under-weight / neutral / hedge / contrarian) per (fund, factor, time-stamp) extracted from 50 fund × 5 letter/y × 10y ≈ 2,500 letters via 3-vendor LLM ensemble (Opus 4.7 + Sonnet 4.7 + Llama-3.3-70B / Gemma-2-27B), majority vote.
- Per (fund, factor, quarter), aggregate the 5-class labels to a continuous *qualitative loading* `q_kf,q` ∈ [-1, +1]:
  - over-weight = +1, contrarian = -1 (signed bullish/bearish);
  - hedge = 0 (neutralized);
  - neutral = 0;
  - under-weight = -0.5 (asymmetric — avoidance).

### 2.2 Blended factor crowding score

For factor `k`, quarter `q`:

- `qualitative_crowding_kq = N_funds_with_qkfq_positive × |mean_f(q_kf,q | q_kf,q ≠ 0)| × dispersion_proxy`
- `blended_crowding_kq = α × crowding_kq + (1 - α) × qualitative_crowding_kq`,
  where `α ∈ {0.5, optimal CV-tuned}`.

### 2.3 R1000 firm full-stack exposure

- `crowding_weighted_exposure_full_iq = Σ_k (e_ik,q × blended_crowding_kq)`.

### 2.4 Cross-section anti-crowding portfolio

- Same long-short structure as §1.6, recomputed on `crowding_weighted_exposure_full_iq`.
- `Sharpe_full`, `Sharpe_full_DSR`, `t_full`.

---

## 3. Δ Sharpe gate (Phase 1 trigger #2)

```
Δ Sharpe = Sharpe_full_DSR  -  Sharpe_baseline_DSR
```

- **Δ ≥ 0.3** → Phase 1 PASS (qualitative LLM letter side adds incremental signal beyond AFP quantitative baseline; narrow novelty preserved; SSRN 8-12 page paper publishable).
- **Δ < 0.3** → **writeup-only freeze (NOT full kill)**. Produces a "Why qualitative LLM letter sentiment contributes nothing beyond Asness-Frazzini-Pedersen quantitative crowding baseline" negative-result paper, structurally analogous to F1's frozen-two-layer-result and C2's Cotropia incremental-test FAIL.

### 3.1 Pre-registration of falsification controls

- **Robustness 1**: random permutation of letter-quarter pairing → Δ Sharpe should collapse to ~0.
- **Robustness 2**: shuffle 5-class labels within fund → Δ Sharpe should collapse to ~0.
- **Robustness 3**: Step-1 baseline replication on 2007-2010 sub-sample (Pedersen 2015 ch. 9 quant unwind) → if baseline fails to recover known crowding pattern, baseline construction is broken and gate is invalid.

---

## 4. Stratum split (F1-4 lesson)

Per F1 frozen postmortem §9 Lesson F1-4 + portfolio-research-rules §5.5: each Sharpe metric MUST be reported separately for:

- Stratum-A: 2020-2022 COVID/QE peak (unique macro liquidity).
- Stratum-B: 2023-2024 rate-hike cycle.
- Stratum-C: 2025 Aug unwind (single event).

Anticipation runup metric (factor 60d pre-event return) reported alongside.

---

## 5. Two-layer reporting (F1-6 lesson)

- **Layer-A** (mechanism): does Δ Sharpe ≥ 0.3 hold under DSR + BH-FDR + cluster bootstrap + Newey-West HAC?
- **Layer-D** (tradability): is the long-short portfolio capacity-feasible (top-quintile short side absorbable in 5 days, AFP capacity score ≤ threshold)? Does the 6-12m horizon match institutional rebalancing?

Layer-A PASS + Layer-D FAIL is acceptable as `frozen-two-layer-result` writeup (F1 precedent). NOT a kill.

---

## 6. Open questions deferred to Day 2-3 execution

1. **Patton-Ramadorai approximation error**: 13F is quarterly snapshot, fund holdings turn intra-quarter. The 90-day pre-filing-window holding-weighted return is a 1st-order proxy; Patton-Ramadorai (2013) §3 gives a flow-based correction. Day 3-4: implement the correction or document the bias direction.
2. **Factor zoo expansion**: Phase 0 sticks with FF5+momentum+quality+low-vol+BAB (8 factors). Hou-Xue-Zhang q5, profitability split (Op vs Inv), expected investment all considered for Phase 1 robustness if Δ Sharpe is borderline.
3. **R1000 → R3000 universe expansion** (CLAUDE.md §3.2 #7 fallback): pre-registered. If Day 14 mid-checkpoint shows final-n margin still tight, expand and re-run Step-1+Step-2 from cached holdings (no LLM re-call needed).
4. **Cliff Asness 2024+ commentary**: Cliff has been publicly commenting (Cliff's Perspectives, podcasts) about AI in factor weighting at AQR; his commentary is *industry context*, not a published academic paper. Watch weekly arxiv-q-fin + SSRN feed. (Day 1 scoop check confirms NO published paper combining: factor-decomposed cross-fund consensus matrix + 13F holdings + LLM letter qualitative + 2025 Aug unwind retroactive replay.)

---

## 7. Status

- [x] Spec frozen (Day 1 EOD, 2026-05-02). Re-read full papers on Day 2-3 to refine §1.2 & §1.3 numerical parameters.
- [ ] Implementation: Day 11-13 (Phase 1 baseline replication on cached 13F + factor returns).
- [ ] Falsification (§3.1): Day 13.
- [ ] Δ Sharpe gate evaluation: Day 17-18 (Phase 1 trigger #2).
