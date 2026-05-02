# Self-audit: Day 5 holdings parser + Two Sigma fix + LABELER_GUIDE + factor exposure skeleton

**Date**: 2026-05-03 (Phase 0 Day 5)
**Repo**: factor_crowding_llm (X1)
**Trigger task**: Day 5 deliverables per Day 4 RESUMABLE.md handoff.

## 1. 현재 문제점 inventory

### 1.1 [HIGH RESOLVED] 13F-HR primary-doc parser n=50 sub-sample 100% yield

XML filename varies by filer/agent (`infotable.xml`, `q2form13f.xml`, `13F_<cik>_<date>.xml`, `Form13FInfoTable_*.xml`). Fix: fetch `index.json` first to discover the actual holdings-XML filename, then `_pick_holdings_xml()` heuristic prefers names with "infotable", "info_table", "13f", "form13", "holdings" tokens.

Result: n=50 sub-sample across 7 funds → 100% yield, 45,876 holdings extracted, median 477 holdings/filing. AQR-style 9MB infotable files handled.

### 1.2 [MED RESOLVED] Two Sigma sitemap fallback fixes 0-URL discovery

Two Sigma's index page is JS-rendered SPA (httpx 403 + curl_cffi 200 but no `<a href>` article links in static HTML). Fix: `SITEMAP_FALLBACK` per-source map + `_extract_sitemap_urls` parser. Two Sigma `articles-sitemap.xml` exposes 277 articles at `/articles/<slug>/`. Filter updated.

n=20 re-run: 100% yield across all 3 sources (AQR=8 + Bridgewater=6 + Two Sigma=6). Phase 0 trigger #2 (letter scrape coverage ≥ 70%) GREEN at sub-sample scale.

### 1.3 [MED RESOLVED] LABELER_GUIDE.md 5-class schema frozen

Day 6 oracle κ pilot needs: 5 sentiment classes (over_weight/under_weight/neutral/hedge/contrarian); 8 factors (mkt/smb/hml/rmw/cma/mom/qmj/bab); decision tree (Q1-Q5); synonym map; adjudication rules (4 disagreement types); F1-3 expectation-prior layer; F1-4 stratum tagging (A/B/C); F1-6 two-layer reporting (Layer-A/Layer-D); 3-class fallback (κ ≥ 0.7) if 5-class κ < 0.6; LLM-contamination control (letters ≥ 2025-08-01 flagged); per-letter input/output JSON schema; oracle prompt template; worked example.

### 1.4 [MED RESOLVED] Factor exposure compute skeleton ready

`src/factor_crowding_llm/factor_exposure.py`:
- KenFrenchLoader: FF5 daily (15,770 rows, 1963-07-01 → 2026-02-27) + Momentum daily (26,089 rows). ZIP cache + latin-1 decode + percent→ratio normalization works on first call.
- AQRFactorLoader: stub for BAB + QMJ (require manual download from aqr.com/Insights/Datasets — Day 11-13 task; site uses anti-scraping infra; manual placement under `data/cache/factor_returns/aqr/`).
- HoldingsAggregator: loads `manifest_13f_holdings.jsonl`, filters to SH-type, groups by (fund_short, period_of_report, cusip), computes per-CUSIP weights per fund-quarter. **48 fund-quarter groups available** from current 50-accession sub-sample.
- FactorExposureRegressor: OLS skeleton; full regression run scheduled Day 11-13.
- skeleton-check entrypoint: PASS.

### 1.5 [LOW] Holdings parser hasn't been run on full 179 accessions yet

Day 5 sub-sample is n=50 across 7 funds. Full 179-accession run + extending the `thirteenf_access_sample.py` to top_n=46 (all active filers) is Day 5-6 follow-up. Estimated yield ≥ 95% based on n=50 evidence.

### 1.6 [LOW] Letter publication-date extraction deferred

Currently `letter_seed_urls.csv` uses synthetic `unknown_<i>` periods. Real publication dates from article HTML (`<meta property="article:published_time">` etc.) needed for Day 6 oracle pilot stratum tagging. Day 6 prerequisite (5min task).

## 2. 자체 해결책 강구

- **§1.5**: extend `thirteenf_parser.py --all` Day 6 morning; same code, just bigger N.
- **§1.6**: add `_extract_pub_date()` to `letter_index_discover.py` (parse `<meta>` + `<time>` tags). 5-min task Day 6.
- **AQR BAB+QMJ Day 11-13**: manual placement; not a blocker for Day 6-7.

## 3. 48h-kill-gate

- **(a) 해결책 없는 문제 있나?** **No.** All HIGH/MED items resolved. LOW items are Day 6 prep, not blockers.
- **(b) 해결책 있어도 적용 시 레포 목적 상실?** **No.** Phase 0 triggers #1, #2, #3 all green at sub-sample scale. Day 6 oracle κ + Day 7 6-AND on track. Layer-A mechanism + Layer-D tradability paths intact. AFP gate spec executable.
- **(c) 해결책 + 목적 유지 + 48h 내 검증 재시도 가능?** **Yes.** Day 6 oracle pilot (n=20 × 3 vendors ≈ 480 LLM calls, $1-2 spend) using LABELER_GUIDE.md unmodified.

## 4. Verdict

**PASS** — Day 5 deliverables complete. Auto-enter Day 6 oracle κ pilot.

## 5. Day 6-7 next-actions

1. (5min) Letter publication-date extraction.
2. Full 13F access audit: top_n=46 + thirteenf_parser --all → confirm trigger #3 ≥ 80% over full 50-fund × 5y window.
3. Day 6: n=20 oracle 3-vendor Fleiss κ pilot (Phase 0 trigger #5).
4. Day 7: 6-AND kill gate evaluation → auto-enter Phase 1 if PASS.
