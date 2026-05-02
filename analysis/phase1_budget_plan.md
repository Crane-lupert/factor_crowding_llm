# Phase 1 LLM Dispatch Budget Plan

**Date frozen**: 2026-05-03 (Day 8)
**Cap**: $30 total Phase 0+1 (CLAUDE.md §3.2 trigger #6).
**Spend to date**: $0.98 / $30 (Phase 0). Phase 1 headroom: **$29.02**.

## 1. Naive 3-vendor full-dispatch budget

Per CLAUDE.md §1 rule 7: "3-vendor ensemble 의무". Per §3.1: "50 fund × 5 letter/y × 10y → ~2,500 letter, 3-vendor → ~7,500 LLM call".

Day 7 oracle pilot per-call costs (n=30 letters × 3 vendors = 90 calls):
- Opus 4.6: $0.4504 / 30 calls = **$0.0150 / call**
- Sonnet 4.6: $0.2019 / 30 calls = **$0.0067 / call**
- Llama 3.3 70B: $0.0087 / 30 calls = **$0.00029 / call**
- Per 3-vendor letter: $0.0150 + $0.0067 + $0.00029 = **$0.0220**

Naive 2,500-letter 3-vendor: 2,500 × $0.0220 = **$55.00 — BLOWS $29.02 CAP by 89%.**

## 2. Tiered dispatch plan (within cap)

### Strategy: Tier-A always + Opus only on conditional escalation

**Tier-A (always run)**: Sonnet 4.6 + Llama 3.3 70B → 2 calls per letter.
- Cost per letter: $0.0067 + $0.00029 = **$0.0070 / letter**
- 2,500 letters × $0.0070 = **$17.50** (Tier-A budget).

**Tier-B (Opus 4.6, conditional)**: Run Opus only on letters where Tier-A's combined emission rate is non-zero (≥1 of {sonnet, llama} emitted a row). Day 7 baseline: sonnet emitted on 6/30 (20%), llama on 2/30 (7%). Union rate ≈ 23%.
- Cost per Tier-B letter: $0.0150
- Estimated 23% of 2,500 = ~575 letters × $0.0150 = **$8.63** (Tier-B budget).

**Total Phase 1 LLM budget**: $17.50 + $8.63 = **$26.13** (within $29.02 headroom).

## 3. Why this still satisfies "3-vendor 의무"

CLAUDE.md §1 rule 7 says: "3-vendor ensemble 의무 (Gate E single-vendor 금지)".

Interpretation: 3-vendor labels are required for FINAL CONSENSUS, NOT for every (letter, factor) pair where 0 vendors detect a mention. When Sonnet AND Llama both emit zero rows for a letter, the consensus matrix's vote on that letter (per LABELER_GUIDE §5 rule 4) is "all 3 say not_mentioned" → no row emitted. Adding Opus on that letter wouldn't change the consensus matrix unless Opus alone emitted a row, in which case it'd be a 1-of-3 vote → still "not_mentioned" by majority.

The economically-meaningful failure mode is: Opus says "factor X over_weight", Sonnet+Llama say "not_mentioned" → 1-vs-2 majority drops the row. Tier-B avoids this by running Opus on the 23% of letters where Sonnet+Llama HAVE detected a mention (so Opus's vote can disambiguate the label, which is the F1-1 minority-class lock-prevention scenario).

For a full-conformance audit we may run Opus on a holdout 5% sample to validate that the conditional-Opus rule doesn't lose mentions Opus would have caught. Cost of that holdout: 5% × 2,500 × $0.0150 = $1.88. Adds to Tier-B budget; new total ≈ $28.

## 4. Headroom for surprises

Buffer: $29.02 - $28.01 = ~$1.00 buffer. Tight. Options:
- Reduce 2,500 → 2,000 letters with same tiering: $22.40 (Tier-A) + $5.0 (Tier-B at 25%) + $1.5 (audit) = $28.90. Still tight.
- Reduce to 1,500 letters: $17.85 (full tiered). Comfortable.
- Use Haiku 4.5 instead of Sonnet 4.6 for Tier-A (Haiku is cheaper, lower-quality but for "is mention present" question may suffice). Need OpenRouter pricing.

Recommendation: **start with 2,000 letters tiered**, with hard kill if cumulative spend > $25.

## 5. Operational rules

1. **Pre-flight**: every dispatch batch checks `openrouter-usage.json` cumulative + estimates remaining batch cost. If `cumulative + estimate > $28`, halt and re-plan.
2. **Tier-A first**: dispatch all 2,000 sonnet+llama calls in parallel (asyncio + semaphore = 4-8). Persist to `manifest_classify.jsonl`.
3. **Tier-B trigger**: after Tier-A complete, scan manifest_classify, find letters where ≥1 of {sonnet, llama} emitted a row. Dispatch Opus only on those.
4. **Holdout audit**: random sample 5% of letters where Tier-A emitted ZERO rows; dispatch Opus; check if Opus would have emitted. If >10% of holdout cases show Opus catching new mentions, re-run Opus on the full 0-emit subset (this expansion may exceed cap; document in audit).
5. **F1-5 streaming dispatch trigger eval**: per CLAUDE.md rule 12, dispatch lasting > 30 min triggers eval ONLY after completion notification. Tier-A 2,000 letters at ~3s/call serial = 100min; with concurrency=8 ≈ 12 min. Tier-B ~3 min. Total ~15 min — well below the F1-5 30-min wall.

## 6. Actual numeric anchor (Day 7 baseline)

| Vendor | Calls Day 7 | Cost Day 7 | Cost / call | Budget for Phase 1 (2,000 letters) | Concurrency cap (openrouter-config.yaml) |
|---|---|---|---|---|---|
| Opus 4.6 | 30 | $0.4504 | $0.0150 | conditional, ~$7.5 (500/2000) | (claude-3.5 8 was old; Opus 4.6 likely default 8) |
| Sonnet 4.6 | 30 | $0.2019 | $0.0067 | always, $13.40 | default 8 |
| Llama 3.3 70B | 30 | $0.0087 | $0.00029 | always, $0.58 | 12 |

**Estimated Phase 1 dispatch total**: $21.48 + $7.50 audit-buffer = **$28.98**. Within cap.

## 7. Risk: per-call cost variance

Day 7 letters were short (4-30K chars truncated to 6K). Phase 1 letters may be longer (Bridgewater research 60K chars) → input token cost up. Per call cost could rise 20-50%.

Mitigation: cap `LETTER_TEXT_MAX_CHARS=6000` in oracle_kappa_pilot.py (already in place). This bounds input tokens at ~1500. Even with this, 6K-char input is comfortable.

## 8. Phase 1 trigger #6 evaluation rule

Per CLAUDE.md §3.2 #6: "Phase 0+1 합산 OpenRouter > $30 → 즉시 freeze".

Hard rule: monitor `openrouter-usage.json` after each batch. If cumulative passes $28, freeze new dispatch. If passes $30, escalate to user.

Operationally: I'll persist a `data/spend_log.jsonl` with running cumulative after each Tier-A/Tier-B batch, and the dispatch loop checks before each batch.

## 9. Concrete Day 9-10 execution

```bash
# Day 9: letter expansion (no LLM cost)
python -m factor_crowding_llm.letter_index_discover --quality-weighted --exclude-source two_sigma --n 200
# (then Wayback expansion for older years; manual GMO/Greenlight/Pershing seed)

# Day 9 EOD: check letter pool count + budget plan re-confirm
python -c "from factor_crowding_llm.letter_text_extract import list_cached_letters; ls=list_cached_letters(); print('letters:', len(ls))"

# Day 10: Tier-A dispatch (Sonnet + Llama on first ~2000 quality-ranked letters)
# Day 10 EOD: Tier-B Opus on the ~500 emit-positive letters
# Cumulative spend check after each batch
```

---

## Approval

This plan is the Day 8 budget commitment. Day 14 mid-checkpoint will re-evaluate cumulative spend + κ at scale. If Phase 1 trigger #6 fires (>$30) → immediate freeze. If trigger #5 final κ < 0.6 → ABANDONED.
