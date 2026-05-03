# factor_crowding_llm — 한국어 요약

## 한 줄 결론

> **🟡 FROZEN-TWO-LAYER 2026-05-03** — Phase 1 trigger #2 mechanical FIRE.
> AFP Δ Sharpe = +0.077 (6m) / -0.018 (12m), 0.3 threshold 의 4-15× 미달.
> Layer-A (mechanism) PASS + Layer-D (tradability) FAIL.
> Writeup-only freeze (full kill 아님).

## 프로젝트

3-vendor LLM ensemble (Opus 4.6 + Sonnet 4.6 + Llama-3.3-70B) 으로 AQR/Bridgewater/Two Sigma
public letter 의 factor-mention sentiment 를 추출. 13F SEC EDGAR holdings 와 blend 하여
qualitative LLM signal 이 Asness-Frazzini-Pedersen 2018 *Buffett's Alpha* quantitative crowding
baseline 보다 incremental Sharpe Δ ≥ 0.3 더 주는지 검정.

## 결과

Phase 1 trigger #2 FIRE — Δ Sharpe ≈ 0 (6m +0.077 / 12m -0.018, both Sharpes negative
-0.65 / -0.50).

- **Layer-A PASS**: temporal Pearson ρ = 0.6169 (Day 14 mid-checkpoint) — LLM signal 이 *temporally persistent*, random noise 아님
- **Layer-D FAIL**: cross-section absorption Δ Sharpe ≈ 0; long-uncrowded/short-crowded portfolio 가 2021-2025 에 손실

Portfolio 의 **3번째 frozen-two-layer-result instance** (β2 / F1 / X1).

## Root cause

1. **Corpus broad-mkt-dominated**: 75% strict κ pairs 가 `mkt` 에 집중, smb/rmw/cma 는 0%. LLM signal 이 cross-section 을 충분히 움직이지 못함.
2. **2021-2025 hedge fund consensus 손실 regime**: collective tilt anti-value/momentum/small-cap 이 2022 value rotation + 2021-2023 strong momentum 에서 손실. Step 1/Step 2 어떤 weighting 으로도 long-uncrowded/short-crowded portfolio 가 negative Sharpe.
3. Sample power 미달 (n=3,332 vs F1-2 Gate H n_min=78,000 = 4.3%, acknowledged).

## 핵심 수치

| Metric | Value |
|---|---|
| Letter corpus (sitemap discovery) | 387 (71 → 387, 5.5×) |
| 13F filings | 999 (45 active filers) |
| CUSIP→ticker resolved | 76.7% by aggregate value |
| 분석 sample (firm-quarter) | 3,332 |
| AFP Δ Sharpe (6m / 12m) | +0.077 / -0.018 |
| Layer-A temporal ρ | 0.6169 |
| Phase 0+1 spend | $2.81 / $30 (9.4%) |

## F1-1~F1-6 lesson 적용

- **F1-1 partial-dispatch tentative-label**: ✅ Day 6 oracle κ=-0.066 self-catch + Day 7 1× recovery (κ=0.566 N=32). EXEMPLARY 평가.
- **F1-2 Gate H sample power**: ✗ acknowledged (4.3% of n_min)
- **F1-6 Layer A/D 분리**: ✅ EXEMPLARY

## 자세히

- 영문 README + reproducibility: [`README.md`](README.md)
- Close decision summary: [`FROZEN.md`](FROZEN.md)
- Day-by-Day audits: `audits/`
- Twin freeze 자매 repo (X2): https://github.com/Crane-lupert/climate_transition_llm
