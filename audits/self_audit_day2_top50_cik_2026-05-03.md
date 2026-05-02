# Self-audit: Day 2 top 50 fund roster + CIK mapping

**Date**: 2026-05-03 (Phase 0 Day 2 EOD)
**Repo**: factor_crowding_llm (X1)
**Trigger task**: CLAUDE.md §2.1 Day 2 — top 50 fund list + fund_name → CIK mapping (≥95% yield).

## 1. 현재 문제점 inventory

### 1.1 Effective verified yield 98.0% — exceeds 95% target (RESOLVED)

51 candidate funds × EDGAR getcompany 13F-HR resolution → 39 verified + 11 multi_entity (parent+sub-entity rollup) + 1 ambiguous + 0 unverified + 0 errors. **50/51 = 98.0% effective verified**.

The single "ambiguous" (Robeco Quantitative) returned 5 candidates: 4 "Robeco *" entities + 1 "Boston Partners" (Robeco's US affiliate); top score correctly picked `0001418773 Robeco Institutional Asset Management B.V.` which is the right primary entity. Manual sign-off OK.

Top-tier verified anchors include the X1-critical letter funds:
- AQR `0001167557` (matches Day 1 first-fetch test)
- Bridgewater `0001350694`
- Two Sigma `0001179392`
- Renaissance `0001037389`
- DE Shaw `0001009268`
- Citadel `0001423053`
- Millennium `0001273087`
- Point72 `0001603466`, Cubist `0001603465`
- Man Group, Greenlight, Pershing Square, Third Point, Tiger Global, Coatue, Viking, Lone Pine all verified.

### 1.2 Multi-entity rollup detection added (RESOLVED)

11 funds returned multiple sub-entities sharing the parent fund name (e.g., "DAVIDSON KEMPNER CAPITAL MANAGEMENT LLC" + "DAVIDSON KEMPNER CAPITAL MANAGEMENT LP"; "MAVERICK CAPITAL LTD" + "MAVERICK CAPITAL LTD /ADV"; "MARSHALL WACE ASIA Ltd" + "MARSHALL WACE, LLP" + "Marshall Wace North America L.P."). Detection logic in `choose_primary` flags these as `multi_entity` (verified-equivalent for primary CIK; alt CIKs stored in `all_cik_candidates` for Day 4 rollup at the 13F-fetch stage).

This resolves the briefing surprise #2: "the compounded-yield gap is -6%p; expected drop point per the audit is fund_name → 13F-CIK mapping (multi-entity AQR Capital Management LLC vs AQR Capital Management Holdings vs AQR sub-funds). Pre-register multi-entity sub-CIK + parent rollup as Day 4 stage. Do NOT use single-CIK lookup."

### 1.3 Letter-tier annotation per fund (RESOLVED)

Letter availability tier (A/B/C) is in candidates CSV — used to weight Day 5 letter scrape coverage audit:
- Tier-A (15 funds): Daily Observations / quarterly letter / blog regularly published. AQR, Bridgewater, Two Sigma, Lone Pine, Tiger Global, Coatue, Viking, Greenlight, Pershing Square, Third Point, Man Group, Acadian, Numeric, Glenview, Ackman + Loeb investor letters.
- Tier-B (24 funds): Occasional papers / commentary.
- Tier-C (12 funds): Minimal public output. Renaissance/DE Shaw/PDT/Capula/Squarepoint/Voloridge etc.

If 80% of letters come from Tier-A funds (which is the realistic distribution), then "50 fund × 5 letter/y × 10y → 2,500 letters" headline scales to ~15 Tier-A × 5 letter/y × 10y = 750 + ~24 Tier-B × 1 letter/y × 10y = 240 + ~12 Tier-C × 0.5 letter/y × 10y = 60 ≈ 1,050 letters realistic ceiling. The 70% Phase 0 trigger #2 threshold ≥ 350 letters is comfortably achievable from this realistic ceiling.

### 1.4 Pending issues (LOW priority)

**(L-1) AQR multi-entity check**: AQR returned only `0001167557` (single match), but briefing flagged "AQR Capital Management LLC vs AQR Capital Management Holdings vs AQR sub-funds". Day 3 manual: query EDGAR for "AQR" alone (not 13F-HR-typed) to surface AQR Capital Management Holdings + sub-fund CIKs and add to alt list. Same for Bridgewater (single 0001350694 — check for Bridgewater International / Bridgewater Pure Alpha sub-fund CIKs).

**(L-2) Robeco sole "ambiguous"**: keeps Robeco Institutional Asset Management B.V. as primary; `0001386060 Boston Partners` is Robeco-affiliated US adviser and could be added as alt-CIK if Day 5 13F access audit shows yield gap. Marked for Day 5 review.

**(L-3) Letter availability ceiling**: per §1.3, realistic letter count ~1,050 vs 2,500 headline (Phase 0 trigger #2 threshold ≥ 350 is met, but Phase 1 expansion to 5 letter/y × 10y × 50 fund = 2,500 needs Tier-A re-publication count check. Day 3-4 sub-sample crawl will validate.

## 2. 자체 해결책 강구

- **(L-1) AQR/Bridgewater alt-CIK**: Day 3 add a `data/funds/sub_entity_alt_ciks.csv` populated by no-type EDGAR search; manual sign-off.
- **(L-2) Robeco**: Day 5 audit will verify if 13F-HR access yield is satisfactory under the chosen primary; alt-CIK fallback armed.
- **(L-3) Letter availability**: Day 3-4 sub-sample crawl on 5 letters per Tier-A fund (n=75) tests realistic ceiling. If <70%: trigger #2 1× boost.

## 3. 48h-kill-gate

- **(a) 해결책 없는 문제 있나?** **No.** All resolved or pending Day 3-5 with concrete actions.
- **(b) 해결책 있어도 적용 시 레포 목적 상실?** **No.** Effective verified yield 98% > 95% target. Multi-entity rollup detected, primary CIK chosen, alt CIKs preserved. AQR/Bridgewater/Two Sigma + 47 more verified.
- **(c) 해결책 + 목적 유지 + 48h 내 검증 재시도 가능?** **Yes.** Day 3-4 letter sub-sample + 13F sub-sample + factor exposure compute skeleton all in scope.

## 4. Verdict

**PASS** — Day 2 deliverables complete. Auto-enter Day 3-4.
