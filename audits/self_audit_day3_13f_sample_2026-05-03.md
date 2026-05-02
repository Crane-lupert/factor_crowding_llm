# Self-audit: Day 3 13F-HR access sub-sample

**Date**: 2026-05-03 (Phase 0 Day 3, partial)
**Repo**: factor_crowding_llm (X1)
**Trigger task**: 13F SEC EDGAR submissions API first-100 fetch (Day 2-3 split per CLAUDE.md §2.1).

## 1. 현재 문제점 inventory (치명도 순)

### 1.1 [HIGH] CIK-selection bug — 50% of n=10 funds returned 0 13F-HR filings

**n=10 sub-sample yield: 42% (84/200 expected)** — far below Phase 0 trigger #3 ≥80% Day 5 target.

Half of the sampled funds (acadian, anchorage, aqr, bridgewater, capula) returned the expected ~19 quarterly 13F-HR filings over 5y. The other half (aspect_capital, balyasny, brevan_howard, brevan_systematic, capstone) returned **0**.

The 0-yield CIKs are valid SEC filers, but they file *other* form types — 13D/G, prospectus, etc. — NOT 13F-HR. The cause is in `cik_lookup.py` `fetch_with_type_fallback`: when the literal name + `type=13F-HR` returns 0 results, the fallback tries `type=''` (any filing type) which surfaces the wrong entity:

- **balyasny**: resolver picked `0001467423 BALYASNY DEDICATED INVESTOR OFFSHORE FUND` (a fund, not the adviser). Actual Balyasny Asset Management LP files 13F-HR but EDGAR didn't return it via the literal "Balyasny Asset Management" 13F-HR query.
- **aspect_capital**: resolver picked `0001393234 Aspect Capital LTD`, which exists in EDGAR but appears to not have 13F-HR in the recent 1000-filings slice. May only file outside the 5y window or be in older `filings.files` shards.
- **brevan_howard / brevan_systematic / capstone**: similar — UK-domiciled or non-13F-filing entities.

This is the multi-entity sub-CIK selection problem flagged in briefing surprise #2. The Day 2 resolver's "primary_cik" was chosen on name overlap; it should be chosen on **actual 13F-HR filing presence**.

### 1.2 [MED] T+45 publish-lag distribution looks healthy

Of 84 13F-HR filings collected: 43 in `30-45d`, 40 in `45-50d`, 1 in `50-60d`. **Concentration in 30-50d window**, exactly matching the `Form 13F` 45-day mandate (15 USC §78m(f)). This is the M1 publish-lag pattern reuse working correctly. Day 5 13F access audit can rely on this for the publish-lag manifest column.

### 1.3 [LOW] AQR returned exactly 19 filings (not 20)

5y × 4 quarters = 20 expected. AQR returned 19 (period 2021-06-30 → 2025-12-31; missing the 2021-03-31 quarter from exact 5y window). This is a `date.today() - timedelta(days=365*5)` boundary issue — the cutoff misses the exact same calendar quarter 5 years ago by a few days. Cosmetic, doesn't affect Phase 0 trigger #3 yield calc materially.

### 1.4 Skeleton works — flow proven end-to-end

`SecSubmissionsClient` direct httpx + token-bucket 10 req/sec + User-Agent + email is fetching cleanly. 0 errors over 10 funds. Cache layer working (data/cache/sec_submissions/). Manifest write working (data/manifest_13f_fetch.jsonl).

## 2. 자체 해결책 강구

### 2.1 [HIGH] CIK selection refinement (Day 4 task)

Add a *post-resolve validation pass* to `cik_lookup.py`:

1. After choose_primary picks a candidate, call `SecSubmissionsClient.fetch_submissions(cik)` once.
2. Count 13F-HR filings in the recent slice.
3. If 0, walk the `all_cik_candidates` list and try the next; promote first candidate with > 0 13F-HR filings to primary.
4. If no candidate has any 13F-HR filings at all, mark the fund as `no_13f_filer` (drop from active 50; document; reach for letter-only category).

Expected fix yield: **Balyasny / Brevan Howard / etc. → walk to actual adviser-LP CIK**; alternately, use SEC EDGAR full-text-search (`https://efts.sec.gov/LATEST/search-index?q=&forms=13F-HR&...`) which is a different endpoint that can find the filer by adviser-name string.

### 2.2 Drop pure-fund (non-adviser) CIKs from validated.csv (Day 4 task)

Rebuild `top50_validated.csv` after §2.1 validation. Funds that fail the validation pass become `no_13f_filer` and are documented out of the 50-fund set. Replace them with alternate fund candidates from a backup list (Wellington, T. Rowe Price quant arms, Numeric Investors, etc., that we can confirm file 13F-HR).

### 2.3 [LOW] AQR boundary fix

Use period_of_report >= cutoff_date - timedelta(days=90) (one quarter buffer). Day 5 audit task.

## 3. 48h-kill-gate

- **(a) 해결책 없는 문제 있나?** **No.** §2.1 validation pass + §2.2 fund replacement is straightforward Day 4 work. SEC infra works (no rate-limit / federation issues).
- **(b) 해결책 있어도 적용 시 레포 목적 상실?** **No.** The 5 PASS funds (AQR, Bridgewater, Acadian, Anchorage, Capula) include the X1-critical letter funds. Even with conservative replacement, top-50 active set with ≥40 13F-filing-validated funds is achievable. CLAUDE.md trigger #3 ≥80% threshold = ≥40/50, which matches the realistic ceiling.
- **(c) 해결책 + 목적 유지 + 48h 내 검증 재시도 가능?** **Yes.** Day 4 task: implement validation pass + rerun cik_lookup + rerun thirteenf_access_sample.

## 4. Verdict

**PARTIAL PASS** — Day 3 deliverable proves 13F submissions API direct httpx flow + cache + manifest write + T+45 lag distribution measurement. Yield 42% on n=10 is a known issue resolved by Day 4 CIK validation pass. Phase 0 trigger #3 ≥80% target at Day 5 still on track conditional on §2.1+§2.2 execution.

## 5. Day 4 next-action (resume hint)

1. Add `validate_filer_files_13f(cik)` helper to `cik_lookup.py`.
2. Walk all `top50_validated.csv` rows; for any that has `n_13f_5y == 0` after validation, promote next candidate from `all_cik_candidates`; if none, mark `no_13f_filer`.
3. Backfill replacements for any dropped funds: Numeric Investors LLC (alt), Wellington Management, T. Rowe Price Associates, GMO LLC, AlphaSimplex (Vest), Robeco Boston Partners (alt).
4. Re-run `python -m factor_crowding_llm.thirteenf_access_sample` on the cleaned roster. Target: ≥80% on n=10 sub-sample.
5. Day 5 13F access audit (full 50 fund × 5y).
