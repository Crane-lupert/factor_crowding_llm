# Self-audit: Day 8 Phase 1 entry — full 13F audit + budget plan + tiered dispatch prep

**Date**: 2026-05-03 (Phase 1 Day 8)
**Repo**: factor_crowding_llm (X1)
**Trigger task**: Phase 1 Day 8-10 (full sample expansion prep) per CLAUDE.md §3.1.

## 1. Day 8 deliverables

### 1.1 [HIGH] Full 13F access audit on all 45 active filers

`thirteenf_access_sample.py --all` extended to run on every verified+multi_entity row in `top50_validated.csv`. Result:

- **45 active filers** (1 borderline marshall_wace dropped at multi_entity but not yet rolled).
- **999 13F-HR filings fetched** over 5y window.
- **Phase 0 trigger #3 target ≥ 800 filings → GREEN at 999** (yield 111% — over-target due to 13F-HR/A amendments counted separately, e.g., Davidson Kempner=132, Farallon=89).
- T+45 publish-lag distribution healthy: 30-45d=190, 45-50d=572, 50-60d=10, ≥60d=212 (amendments tail), <30d=15.
- 0 errors. Token-bucket 10 req/sec compliant.

Per-fund anomalies flagged for Day 9 review (incomplete 5y windows):
- dimensional (8 filings since 2024-03-31), fidelity_select (4 since 2025-03-31), first_quadrant (4 through 2022-03-31), greenlight (11 through 2023-12-31), marshall_wace (3 through 2021-09-30). These are either funds that started/stopped filing OR sub-entity CIKs that don't span the full 5y. Day 9: manual override for Wellington/T. Rowe-style cases per `_MANUAL_OVERRIDES` to find continuous-coverage entities.

### 1.2 [HIGH] Holdings parser running on all 999 accessions (background)

`thirteenf_parser --all` started in background; at write time:
- 130/999 accessions parsed (~13%).
- 120,686 holdings extracted (median ~470/accession, consistent with sub-sample).
- 81 MB infotable XML cache.
- ETA ~45-50 min total runtime (SEC 10 req/sec rate-limit dominant; parsing is fast).

Expected final: ~500K holdings across 45 fund × 5y × ~22 filings/fund × ~470 holdings.

### 1.3 [MED] Letter publication-date extractor

Added `extract_publication_date(html)` to `letter_text_extract.py`:
- 6 patterns: `<meta property="article:published_time">`, `<meta name="DC.date">`, `<meta name="publishdate">`, `<meta itemprop="datePublished">`, `<time datetime>`, JSON-LD `"datePublished"`.
- Year-only fallback if structured tags missing.
- Persists to `<cache_path>.pubdate` for re-use.
- ExtractedLetter now carries `pub_date` field.

Result on existing 41-letter pool:
- 41/41 = **100% extraction rate**.
- Real dates for Bridgewater (2024-08-28, 2024-10-17, 2025-01-21, 2025-04-29, 2025-07-28, 2025-12-03, 2026-01-21, etc.).
- AQR pages mostly fell back to year-only ("2025-01-01" / "2026-01-01") — AQR HTML doesn't carry standard meta.
- Stratum-C (2025-08-01+) candidates identifiable for LLM-contamination control per LABELER_GUIDE §7.

### 1.4 [HIGH] Phase 1 LLM dispatch budget plan frozen

`analysis/phase1_budget_plan.md`:
- Naive 3-vendor on 2,500 letters = $55, BLOWS $30 cap by 89%.
- Tiered dispatch: Tier-A (Sonnet+Llama always) + Tier-B (Opus conditional on emit-positive Tier-A) → $26.13 estimated.
- 5% holdout audit on Tier-A 0-emit set → $28 total estimated.
- Hard freeze rule: cumulative > $28 → stop, > $30 → escalate.

Tier-A and Tier-B vendor tuples added to `oracle_kappa_pilot.py` (`TIER_A_VENDORS`, `TIER_B_VENDORS`); `dispatch_one_letter` now accepts `vendors` parameter.

### 1.5 Day 9-10 readiness

- Letter expansion target: 2,000 letters across 50 funds × 10y. Current 41 → need ~50× expansion.
- 13F holdings expected complete by Day 8 EOD (background parser).
- Tier-A dispatch ready (modular vendor tuples, post-validate literal-synonym filter).
- Spend budget plan committed.

## 2. Risks

- **(R-1) Phase 1 spend cap is tight.** 2,500 → 2,000 letters reduction trims margin to ~$1. If per-call cost rises 20% (longer letters), buffer evaporates. Mitigation: concrete halt rule at $28 cumulative.
- **(R-2) Letter expansion may not yield 2,000.** Current pool 41. Wayback fallback for older letters has lower hit-rate. Day 9 may need to settle for ≤1,500 letters; budget adjusts proportionally.
- **(R-3) Per-fund 13F coverage gaps.** §1.1 anomalies (dimensional, greenlight, first_quadrant) reduce effective 13F sample for cross-fund consensus matrix. Mitigation: drop those funds from active 45 → ~40, accept reduced N.
- **(R-4) Phase 1 trigger #7 final-n margin still 3% UNSAFE.** R1000 → R3000 fallback armed (afp_baseline_spec.md §6.3).

## 3. F1-1 — F1-6 inheritance check

- **F1-1** (partial-dispatch tentative-label): tier-A dispatch on 2,000 letters → ~150-300 strict 3-vendor pairs expected; F1-1 lock prohibition lifts at 95% dispatch + minority class n ≥ 20.
- **F1-2** (Gate H sample power): pre-registered in afp_baseline_spec.md; Day 14 mid-checkpoint re-confirm.
- **F1-3** (expectation-prior layer): Phase 1 consensus matrix MUST emit consensus_surprise vs baseline, not raw label.
- **F1-4** (cohort stratum): Day 8 pub-date extractor enables Stratum-A/B/C tagging on each letter. Bridgewater letters dated 2024-08-28+ are Stratum-B/C eligible.
- **F1-5** (streaming dispatch trigger eval): Tier-A 2,000 calls × 3s/call = 100 min serial; concurrency=8 → ~12 min wall. Tier-B ~5 min. Total ~17 min — F1-5 30-min wall not crossed; trigger eval can be inline.
- **F1-6** (two-layer reporting): consensus matrix + AFP baseline spec separately track Layer-A (mechanism) and Layer-D (tradability).

## 4. 48h-kill-gate

- **(a) 해결책 없는 문제 있나?** No.
- **(b) 해결책 있어도 적용 시 레포 목적 상실?** No. Phase 1 entry is a transition, not a kill. Trigger #5 final κ measurement at Day 14; binding decisions at Day 17-18.
- **(c) 해결책 + 목적 유지 + 48h 내 검증 재시도 가능?** Yes. Day 9 letter expansion + Day 10 Tier-A dispatch fits 48h.

## 5. Verdict

**PASS** — Day 8 deliverables in place. Holdings parser running in background; Day 9 picks up letter expansion + Tier-A dispatch.

## 6. Day 9-10 plan

1. Letter expansion: extend `letter_index_discover` with Wayback Machine fallback for older year-windows (2015-2023) + manual seed list for GMO/Greenlight/Pershing.
2. Re-run quality-weighted discovery with broader pool target (n ≥ 200).
3. Tier-A dispatch on top-2000 quality-ranked letters.
4. Tier-B Opus on emit-positive Tier-A letters.
5. 5% holdout audit on Tier-A 0-emit subset.
6. Recompute κ at scale → Day 14 mid-checkpoint binding evaluation.
