# Self-audit: Day 6 oracle κ pilot (3-vendor 5-class)

**Date**: 2026-05-03 (Phase 0 Day 6)
**Repo**: factor_crowding_llm (X1)
**Trigger task**: Phase 0 trigger #5 (3-vendor Fleiss κ ≥ 0.6 on 5-class, fallback ≥ 0.7 on 3-class).

## 1. 현재 문제점 inventory (치명도 순)

### 1.1 [HIGH — TENTATIVE] κ_imputed = -0.066 — vendors disagree on factor MENTION, not on labels

n=20 letters × 3 vendors (Opus 4.6 + Sonnet 4.6 + Llama 3.3 70B) → 60 vendor calls, **all 60 succeeded**, total cost **$0.32** ($0.005/call avg, well under $8 cap).

Aggregate result:
- 13 (letter × factor) pairs had ≥1 vendor emit a row.
- **Only 1 pair had all 3 vendors emit** → strict-5-class κ NaN.
- Imputed-6-class κ (silent vendors → "not_mentioned"): **-0.066**.
- Imputed-4-class fallback: **-0.066**.

Per-vendor row-emission rate:
- Llama 3.3 70B: 11 rows / 20 calls = **0.55 rows/call** (aggressive)
- Opus 4.6: 4 rows / 20 calls = 0.20 rows/call
- Sonnet 4.6: 1 row / 20 calls = **0.05 rows/call** (conservative)

The 11× variance in row-emission rate between Llama and Sonnet means vendors are calibrated very differently on what counts as a "factor mention". Llama labels phrases like "support US growth" as `mkt: over_weight`, where Opus/Sonnet correctly say "no factor mention".

### 1.2 [HIGH] Letter content quality is a confound

Day 5 letter discovery + n=20 sub-sample selected letters from AQR `/Insights/Research/Working-Paper`, `/Insights/Research/Tax-Aware-Investing`, Bridgewater public research, Two Sigma articles. **Most are tax-strategy / AI-themed / mercantilism / general macro — NOT factor-positioning content.** Factor keyword density: 0-8 hits per letter, typical 1-2.

For the κ measurement to be meaningful, letters must have explicit factor stance commentary (e.g., AQR Cliff's Perspectives quarterly notes, Greenlight Capital quarterly letters, GMO Quarterly Letter). The Day 5 discovery filter (slug-after-section) returned papers BUT they were AQR working papers and Bridgewater macro research, not investor-letter-style factor commentary.

### 1.3 [MED] LABELER_GUIDE prompt is too loose

The current prompt allows interpretive matching ("synonym match"). Llama is interpreting loosely ("growth" → mkt over_weight). Need to tighten:
- Require literal synonym word to APPEAR IN THE LETTER TEXT.
- Require evidence_quote to contain the synonym verbatim.
- Set `confidence` floor; reject rows below 0.5.

### 1.4 [LOW] 60 vendor calls × $0.32 budget impact

Phase 0 cumulative spend: **$0.32 / $8 cap** (4.0%). Plenty of headroom for Day 7 1× recovery (target ~$1).

### 1.5 [LOW] OpenRouterClient.complete() thread-safety bug bypassed

The shared_utils `OpenRouterClient.complete()` failed with `httpx.LocalProtocolError` when called from `ThreadPoolExecutor` + `asyncio.run_in_executor`. Direct httpx (in `_try_dispatch_one`) works fine. Documented as known issue; root cause not isolated.

### 1.6 [Diagnostic Win] Dispatch chain end-to-end validated

Despite the κ result, the Day 6 pipeline is fully working: text extraction → prompt construction → 3-vendor dispatch → JSON parse → manifest_classify.jsonl → Fleiss κ computation. Cost tracking accurate. No call-failure. F1-1 partial-dispatch protections in place (≥95% threshold check, tentative tag).

## 2. Per F1-1 (partial-dispatch tentative-label) lesson

CLAUDE.md §1 rule 8: "F1-1 Partial-dispatch tentative-label: dispatch < 95% 또는 minority class n < 20 시 trigger 자동 lock 금지 — *tentative*."

Day 6 status:
- Dispatch: 60/60 = 100% (≥ 95% threshold).
- Minority class (e.g., contrarian): n=0. (under_weight n=1, hedge n=0.)
- Pair count for κ: only 13 with vendor coverage; only 1 with all-3 emit.

The minority-class n is BELOW 20. Per F1-1, **trigger #5 lock prohibited**. This is a TENTATIVE FAIL, not a final FAIL.

## 3. 자체 해결책 강구

Per CLAUDE.md §2.3 abandon trigger #5: "[Mechanism] 3-vendor Fleiss κ < 0.6 (5-class) → 3-class fallback 1회". Recovery plan:

### 3.1 Re-discover letters with factor-positioning content (HIGH)

The Day 5 discovery filter selected from AQR Research and Bridgewater public archive — both produce papers that are NOT investor commentary. To get factor-stance text, target:

- **AQR Cliff's Perspectives** specifically (filter `/Insights/Perspectives/<slug>` only — NOT `/Insights/Research/`). Cliff's Perspectives are quarterly investor commentaries.
- **GMO Quarterly Letters** (Jeremy Grantham's quarterly letter on value).
- **Greenlight Capital quarterly letters** (David Einhorn — strong factor stances, short positions).
- **Pershing Square / Third Point investor letters** (Ackman, Loeb).
- **AQR Daily Observations excerpts** (need direct subscription, but some excerpts are public).

These are the ACTUAL Tier-A letter content. The current sub-sample is mostly Tier-B working papers.

### 3.2 Tighten LABELER_GUIDE prompt (HIGH)

Add to §3 decision tree:

```
Q0 (NEW): Does the letter contain at least one literal synonym word from the factor's
synonym list (case-insensitive substring match)? E.g., for "hml" the letter must contain
"value", "deep value", "value spread", "book-to-market", "P/B", "buying cheap", or
"hml" verbatim.
   No → label = "not_mentioned" (don't emit a row). DO NOT INFER.
   Yes → continue to Q1.
```

This makes the rule mechanical and removes Llama's loose interpretation.

### 3.3 Increase n=20 → n=50 (MED)

n=50 with the new content + tightened prompt. Expected κ should be much higher when:
- Letters have actual factor commentary (richer label distribution).
- Prompt requires literal synonym match (drops Llama's false positives).

### 3.4 Sample multiple periods per letter to expand pair count

If a letter mentions 4 factors, that's 4 pairs. n=50 letters with avg 3 factors mentioned = 150 pairs (vs 13 today).

## 4. 48h-kill-gate

- **(a) 해결책 없는 문제 있나?** **No.** §3.1-§3.4 are concrete, achievable in Day 7.
- **(b) 해결책 있어도 적용 시 레포 목적 상실?** **No.** Cliff's Perspectives + GMO + Greenlight + Pershing letters are all known-public sources. Tightening LABELER_GUIDE is a 30-min edit.
- **(c) 해결책 + 목적 유지 + 48h 내 검증 재시도 가능?** **Yes.** Day 7 morning: re-discover letters → tighten prompt → rerun n=50 oracle pilot → re-evaluate κ. Single 1× recovery cycle, well within 48h.

## 5. Verdict

**TENTATIVE FAIL** — κ measurement on n=20 + current letter-content + current prompt yields chance-level agreement. F1-1 lesson prevents auto-lock; Day 7 1× recovery path well-defined and within 48h-kill-gate (c).

## 6. Day 7 plan

1. (30min) Tighten `LABELER_GUIDE.md` per §3.2 (Q0 literal synonym check).
2. (1h) Re-discover letters: filter to `/Insights/Perspectives/` only for AQR; add GMO/Greenlight/Pershing seed list (manually anchored URLs from public records).
3. (1h) Re-run n=50 oracle pilot.
4. (30min) Re-compute κ + self-audit + commit.
5. If κ ≥ 0.6 (5-class) OR ≥ 0.7 (3-class): Phase 0 trigger #5 GREEN.
6. If still FAIL: ABANDONED.md per CLAUDE.md §2.3 trigger #5.
