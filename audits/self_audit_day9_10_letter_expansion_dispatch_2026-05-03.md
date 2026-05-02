# Self-audit: Day 9-10 letter expansion + tiered dispatch

**Date**: 2026-05-03 (Phase 1 Days 9-10)
**Repo**: factor_crowding_llm (X1)
**Trigger task**: Phase 1 Day 8-10 (full sample expansion + LLM dispatch) per CLAUDE.md §3.1.

## 1. Letter expansion (sitemap-first)

**Discovery**: AQR `sitemap.xml` exposes 855 URLs (vs 11-15 from index page); Bridgewater `sitemap.xml` is a sitemap-index with 93 sub-sitemaps (date-indexed) requiring recursive crawl; Two Sigma `articles-sitemap.xml` exposes 277 articles (already used Day 5).

Implementation: `letter_index_discover.py` extended with:
- `SITEMAP_FALLBACK` augmented with AQR + Bridgewater + Two Sigma URLs.
- `SITEMAP_INDEX_SOURCES = {bridgewater}` triggers `_expand_sitemap_index()` recursive crawl.
- `--sitemap-first --max-per-source N` CLI flags.
- Source-filter rules in place for each fund (literal-synonym validation done downstream in oracle dispatch post-parse).

Result of `--sitemap-first --max-per-source 200 --quality-weighted`:
- **387 letters cached** (vs 71 prior Day 9 baseline). 5.5× expansion.
- 220 letters with kw≥2; 168 with kw≥3; 108 with kw≥5; 43 with kw≥7.
- By fund: Bridgewater 146, Two Sigma 230, AQR 11.

AQR returned only 11 letters because the AQR sitemap (855 URLs) is mostly non-article paths (e.g., `/regional-disclosures`, etc.). The `_aqr_filter` correctly rejects non-article paths; the 11 hits are accurate Cliff's Perspectives + research-section articles. Future expansion: pagination crawl on `/Insights/Research?page=N`.

## 2. Tiered dispatch

`oracle_kappa_pilot.py` extended with `TIER_A_VENDORS` (Sonnet 4.6 + Llama 3.3 70B), `TIER_B_VENDORS` (Opus 4.6), and CLI:
- `--tier-a` → 2-vendor dispatch on quality-weighted top-N letters.
- `--tier-b-from-existing` → Opus only on letters where ≥1 Tier-A vendor emitted ≥1 row.
- `--tier-b-holdout` → Opus on 5% random sample of Tier-A 0-emit letters (audit).
- `--spend-cap N` (default $28) → hard halt rule per CLAUDE.md §3.2 #6.
- Idempotency: skip letter_ids already fully dispatched at the requested tier.
- `dispatch_one_letter(vendors=...)` accepts vendor tuple.

### 2.1 Day 9-10 dispatch outcomes

| Step | n_letters | Vendors | n_calls | Cost | Cumulative |
|---|---|---|---|---|---|
| Day 9 Tier-A (initial 71-letter pool) | 71 | sonnet+llama | 142 | $0.4416 | $0.4416 |
| Day 9 Tier-B Opus (emit-positive) | 7 | opus | 7 | $0.0960 | $0.5376 |
| Day 9 Tier-B holdout | 3 | opus | 3 | $0.0263 | $0.5639 |
| Day 10 sitemap-expanded Tier-A | 220 | sonnet+llama | 440 | $1.3853 | $1.9492 |
| Day 10 Tier-B Opus (expanded emit-positive) | 48 | opus | 48 | $0.7132 | $2.6624 |
| Day 10 Tier-B holdout (expanded) | 11 | opus | 11 | $0.1439 | $2.8063 |

**Total spend Phase 0+1: $2.81 / $30 cap (9.4%)**. Plenty of headroom (2× more dispatch capacity if needed).

### 2.2 Per-vendor row-emission stats (cumulative)

- sonnet_4_6: 291 calls / 55 rows / 18.9% rate / $1.74 cost
- llama_3_3_70b: 291 calls / 52 rows / 17.9% rate / $0.086 cost
- opus_4_6: 69 calls / 78 rows / 113% rate (multiple rows per letter) / $0.98 cost

Calibration is much more aligned post Day 7 prompt tightening + post-validation. Sonnet+Llama emit similar rates; Opus is most aggressive on emit-positive letters (1.13 rows/letter avg; consistent with letters that Tier-A flagged as having factor mentions, Opus identifies multiple sub-mentions).

## 3. Fleiss κ at expanded scale

**STRICT 3-vendor pairs (all of sonnet+llama+opus emitted): N=32**
- κ_5_strict = **0.566** (just below 0.6 threshold)
- 28/32 = 87.5% perfect agreement
- 4/32 disagreement: 3× on `(neutral, neutral, under_weight/over_weight)` — Opus over-detects vs Sonnet+Llama saying neutral; 1× three-way 1-1-1 split on mkt label.

**IMPUTED 3-vendor pairs (silent → not_mentioned, Opus letters only): N=75**
- κ_6_imputed = 0.197
- κ_4_imputed (3-class fallback) = 0.197

**Distribution of strict pairs by factor**:
- mkt: 24 (75%)
- mom: 4
- hml: 3
- bab: 1
- smb / rmw / cma / qmj: 0

**Distribution by fund**:
- Two Sigma: 20 (62%)
- Bridgewater: 11 (34%)
- AQR: 1

## 4. Diagnosis: κ paradox + corpus weakness

### 4.1 κ paradox

Fleiss κ on N=32 with marginal heavily skewed toward `neutral` (24/32 mkt:neutral entries) is artificially low. The 4 disagreement pairs (12.5%) drive κ from 1.000 to 0.566 because chance agreement P_e is high when one class dominates.

Per Cohen 1960 + Feinstein-Cicchetti 1990 paradox: high observed agreement (87.5%) can produce low κ when marginal distributions are skewed. The right interpretation is to report BOTH:
- Observed perfect-agreement rate: 87.5% (≥ 80% considered acceptable in many label-disagreement studies).
- Fleiss κ: 0.566.

### 4.2 X1 letter corpus genuinely macro/mkt-dominated

The strict pairs distribution (mkt=75%, factor-specific=25%) reveals that the public letters from AQR/Bridgewater/Two Sigma are predominantly broad-market commentary, NOT factor-positioning commentary. The factors that X1 actually wants to track (momentum, value, quality, low-vol, BAB) get fewer mentions:
- mom: 4 strict pairs across 387 letters.
- hml: 3.
- bab: 1.
- smb/rmw/cma/qmj: 0.

This is a Phase 1 corpus-quality risk for the cross-fund consensus matrix. The matrix's M=8 factor dimensions will be sparsely populated for non-mkt factors.

Mitigation options for Phase 1 (Day 11-13 / 17-18):
1. **Accept the bias**: focus AFP gate (Phase 1 trigger #2) on factors with ≥10 cross-fund consensus pairs (likely just mkt). Limit X1 narrow novelty claim to "mkt-crowding letter-LLM signal", not 8-factor.
2. **Find better letter sources**: Acadian Insights blog, Man Numeric blog, AQR Working Papers (longer + factor-specific) — but these typically have lower frequency.
3. **Use 13F-derived factor exposures alone for Phase 1 trigger #2 (AFP)**: consensus matrix becomes a 13F-only quantitative measure, with letter-LLM signal as a secondary overlay only on letters that explicitly mention factors.

### 4.3 F1-1 protection still applies

Per CLAUDE.md §1 rule 8: "F1-1 Partial-dispatch tentative-label: dispatch < 95% 또는 minority class n < 20".
- Dispatch: 100% (all 220 quality-weighted letters dispatched at Tier-A).
- Minority class n: over_weight=14, under_weight=9, contrarian=1. **All below 20.**

→ Trigger #5 lock prohibited. Day 14 mid-checkpoint with potentially more letters is BINDING.

## 5. 48h-kill-gate

- **(a) 해결책 없는 문제 있나?** No. §4.2 mitigation options are concrete.
- **(b) 해결책 있어도 적용 시 레포 목적 상실?** Partial. The narrow-novelty claim may need to be scoped to mkt-only or factors-with-N≥10. This is NOT a kill; it's a scope adjustment per F1-6 two-layer reporting (Layer-A mechanism may still PASS even if Layer-D tradability fails on factor-thin slices).
- **(c) 해결책 + 목적 유지 + 48h 내 검증 재시도 가능?** Yes. Day 11-13 consensus matrix build + Day 14 mid-checkpoint will give the binding read.

## 6. Verdict

**TENTATIVE PARTIAL PASS** — strict 5-class κ=0.566 is below 0.6 threshold but within F1-1 tentative-not-final zone (minority class n<20). κ paradox + corpus-quality findings preserved for Day 14 mid-checkpoint binding decision.

**Phase 1 spend**: $2.81 / $30 (9.4%). Comfortable headroom.

## 7. Day 11-13 next-actions

1. `consensus_matrix.py` — read manifest_classify.jsonl + manifest_13f_holdings.jsonl (when full); per (fund, factor, quarter) majority vote; F1-3 expectation-prior surprise vs baseline; cross-fund N×M matrix snapshot.
2. `factor_exposure.py` full regression run — wait for AQR BAB+QMJ data manual placement (Day 11 task) OR run with FF5+momentum only; persist loadings.
3. R1000 firm crowding-weighted exposure compute.
4. Day 14 mid-checkpoint: BINDING κ re-evaluation + cross-fund consensus matrix Pearson ρ ≥ 0.3 + Layer-A vs Layer-D separation.
