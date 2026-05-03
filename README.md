# factor_crowding_llm

> **Status**: 🟡 FROZEN-TWO-LAYER 2026-05-03 — Phase 1 trigger #2 mechanical FIRE
> AFP Δ Sharpe = +0.077 (6m) / -0.018 (12m), far below 0.3 threshold

## Project

3-vendor LLM ensemble (Opus 4.6 + Sonnet 4.6 + Llama-3.3-70B) extraction of factor-mention
sentiment from public hedge fund letters (AQR + Bridgewater + Two Sigma) blended with 13F
SEC EDGAR holdings to test whether qualitative LLM signal contributes incremental Sharpe
beyond an Asness-Frazzini-Pedersen 2018 *Buffett's Alpha* quantitative crowding baseline.

**Hypothesis**: AQR+Bridgewater+Two Sigma letter LLM extraction × 13F holdings × FF5+Mom
regression → cross-fund consensus matrix → R1000 firm crowding-weighted exposure → long
uncrowded / short crowded portfolio's forward Sharpe ≥ quantitative-only AFP baseline + 0.3.

## Result

Phase 1 trigger #2 mechanical FIRE — incremental Sharpe Δ ≈ 0 (4-15× below 0.3 threshold)
→ **writeup-only freeze (NOT full kill)** per CLAUDE.md §2.3 #2.

- **Layer-A (mechanism) PASS**: temporal Pearson ρ=0.6169 (Day 14) — LLM signal *temporally persistent*, not random noise
- **Layer-D (tradability) FAIL**: both Sharpes negative (-0.65 / -0.50); long-uncrowded/short-crowded portfolio LOST money 2021-2025

This is the **3rd portfolio instance** of the F1 frozen-two-layer-result pattern (β2 / F1 / X1).

### Root cause (writeup-grade)

1. **Corpus broad-mkt-dominated**: 75% of 32 strict 3-vendor κ pairs on `mkt`; 0% on smb/rmw/cma. Phase 1 Step 2 blended crowding for smb/rmw/cma was HALF-strength → cross-section unable to differentiate.
2. **2021-2025 hedge fund consensus loss regime**: Step 1 mean factor loadings reveal anti-value/momentum/small-cap collective tilt. 2022 value rotation + 2021-2023 strong momentum → "long uncrowded / short crowded" portfolio loses regardless of weighting.
3. Sample power: n=3,332 firm-quarter vs F1-2 Gate H n_min=78,000 (4.3%, acknowledged).

## Key numbers

| Metric | Value |
|---|---|
| Letters (sitemap-first discovery) | 387 (71 → 387, 5.5×) |
| 13F filings | 999 (45 active filers) |
| Unique CUSIPs resolved | 9,082/17,440 (76.7% by aggregate value) |
| Funds × factors regression R² | 37 funds × FF5+Mom, R²=0.6-0.97 |
| AFP Δ Sharpe (6m / 12m) | **+0.077 / -0.018** |
| Layer-A temporal ρ (Day 14) | 0.6169 (PASS ≥ 0.3) |
| Phase 0+1 spend | $2.81 / $30 cap (9.4%) |
| Commits | 19 (last `04f8679`) |

## Reproducibility

```bash
git clone https://github.com/Crane-lupert/factor_crowding_llm.git
cd factor_crowding_llm
python -m venv .venv && source .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env  # add OPENROUTER_API_KEY

# Resume from cache (most data is gitignored — see audits/ for trajectory)
python -m factor_crowding_llm.resume

# Reproduce key analysis
python -m factor_crowding_llm.afp_baseline      # Step 1 quant + Step 2 blended
python -m factor_crowding_llm.afp_gate           # Δ Sharpe gate (BINDING)
```

## Audit chain (Day-by-Day evidence)

12 timestamped Day-EOD self-audits in `audits/self_audit_day*_2026-05-0*.md`:
- Day 1 first-fetch 5/5 PASS
- Day 6 oracle κ TENTATIVE FAIL → Day 7 1× recovery (F1-1 EXEMPLARY)
- Day 8 Phase 1 entry + budget plan
- Day 9-10 letter expansion (sitemap discovery)
- Day 12 PoC factor exposure regression
- Day 14 mid-checkpoint Layer-A PASS (temporal ρ=0.6169)
- Day 15-16 AFP baseline (Step 1 + Step 2)
- **Day 17-18 BINDING — AFP Δ Sharpe gate FIRE** (`audits/self_audit_day17_18_afp_gate_binding_2026-05-03.md`)

Final close decision: [`FROZEN.md`](FROZEN.md).

## F1-1~F1-6 lessons inheritance

| Lesson | Status |
|---|---|
| F1-1 partial-dispatch tentative-label | ✅ EXEMPLARY (Day 6 self-catch + 1× recovery to κ=0.566) |
| F1-2 Gate H sample power | ✗ acknowledged (4.3% of n_min) |
| F1-3 expectation-prior | ⚠️ partial (numeric_score raw, consensus_surprise X) |
| F1-4 cohort stratum | ⚠️ partial (tag only, split-eval X) |
| F1-5 streaming dispatch | ✅ |
| F1-6 two-layer reporting | ✅ EXEMPLARY (Layer A/D 분리) |

## Reusable infrastructure (5 modules + Day 1 first-fetch pattern)

- **Sitemap-first letter discovery** (`letter_index_discover.py`)
- **Tiered LLM dispatch** (`oracle_kappa_pilot.py` — Tier-A/Tier-B/holdout/spend-cap)
- **CUSIP→ticker resolver** (`cusip_ticker.py`, 76.7% by-value coverage)
- **Holding-weighted return + Patton-Ramadorai approximation** (`factor_exposure.py`)
- **AFP baseline + Δ Sharpe gate** (`afp_baseline.py` + `afp_gate.py`)

Extraction plan to portfolio-coordination/shared-utils/: pending governance approval.

## See also

- Twin freeze sister repo (X2): https://github.com/Crane-lupert/climate_transition_llm
- Adjacent pattern β2: https://github.com/Crane-lupert/eight-k-non-reliance-llm
- Korean summary: [`README_KR.md`](README_KR.md)

## License

Research code, no license attached. Data subject to upstream provider TOS (SEC EDGAR public;
fund letters from public asset manager websites discovered via sitemap.xml).
