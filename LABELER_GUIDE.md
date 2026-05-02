# LABELER_GUIDE.md — 5-class factor mention sentiment schema

**Project**: factor_crowding_llm (X1)
**Use**: 3-vendor LLM ensemble (Opus 4.7 + Sonnet 4.7 + Llama-3.3-70B / Gemma-2-27B) majority-vote labeling of factor-mention sentiment per `(fund, factor, time-stamp)` extracted from Tier-A fund letters / Daily Observations / blog posts.
**Granularity**: one label per (letter, factor) pair. A single letter mentioning multiple factors emits multiple rows.
**Day 6 oracle pilot**: n=20 letters × 8 factors × 3 vendors = 480 LLM calls → Fleiss κ floor ≥ 0.6 (5-class) or ≥ 0.7 (3-class fallback).

## 1. The 8 X1 factors

These are the factors X1 tracks across cross-fund consensus + 13F crowding score:

| Factor | Definition (one-liner) |
|---|---|
| **mkt** | Broad equity market beta (Mkt-RF). |
| **smb** | Size — small-minus-big. |
| **hml** | Value — high-book-to-market minus low. |
| **rmw** | Profitability — robust-minus-weak operating profitability. |
| **cma** | Investment — conservative-minus-aggressive (asset growth). |
| **mom** | Momentum — winners-minus-losers (Carhart). |
| **qmj** | Quality — quality-minus-junk (Asness-Frazzini-Pedersen 2013). |
| **bab** | Betting-against-beta / low-vol — low-beta minus high-beta. |

If a letter mentions a sub-factor (e.g., "value spread", "deep value", "yield"), map to the closest umbrella factor (here, hml). Defer multi-factor decomposition to Day 11-13.

## 2. The 5 sentiment classes

Per-fund stance toward each named factor in the letter:

| Class | Code | Meaning | Example phrases |
|---|---|---|---|
| **over_weight** | `+1` | Fund is currently long / over-weight / increasing exposure to this factor. | "we are constructive on value", "added to momentum", "tilted toward quality", "taking advantage of the value spread", "loaded up on cheap stocks" |
| **under_weight** | `-0.5` | Fund is currently short / under-weight / reducing exposure. | "we trimmed momentum", "cut our value exposure", "rotated out of low-vol", "reduced positioning" |
| **neutral** | `0` | Factor mentioned but no directional stance taken. | "we monitor momentum dynamics", "value has been mixed", "hard to predict factor returns" |
| **hedge** | `0` | Fund hedges/neutralizes the factor (e.g., factor-hedged long-short, market-neutral). | "we hedge our market beta", "size-neutral construction", "after hedging out style factors" |
| **contrarian** | `-1` | Fund actively bets against current consensus / takes the opposite side of the prevailing crowded view. | "the consensus crowded into momentum is wrong", "we are positioned against the value rally", "we are skeptical of the BAB trade", "leaning against the herd" |

**Numeric mapping** (used downstream in AFP baseline §2.1): `over_weight=+1, contrarian=-1, under_weight=-0.5, hedge=0, neutral=0`.

## 3. Decision tree

```
Q1. Is the factor named in the letter? (synonym map below)
    No  → label = "not_mentioned" (don't emit a row).
    Yes → continue.

Q2. Does the letter take an explicit directional stance on this factor?
    No  → "neutral".
    Yes → continue.

Q3. Is the stance hedging (neutralizing the factor) rather than betting on it?
    Yes → "hedge".
    No  → continue.

Q4. Is the stance opposite to the prevailing market consensus
    (i.e., the letter explicitly frames the trade as a contrarian bet)?
    Yes → "contrarian".
    No  → continue.

Q5. Is the fund increasing/positive on the factor or decreasing/negative?
    Increasing/positive  → "over_weight".
    Decreasing/negative  → "under_weight".
```

## 4. Synonym map (factor name → letter phrasing)

Use case-insensitive substring match in the letter; first-hit wins.

| Factor | Synonyms |
|---|---|
| `mkt` | "market", "broad equity", "S&P", "stocks broadly", "equity beta" |
| `smb` | "size", "small cap", "smid", "small-minus-big", "small-cap premium" |
| `hml` | "value", "deep value", "value spread", "book-to-market", "earnings yield", "P/B", "buying cheap" |
| `rmw` | "profitability", "operating profitability", "ROE", "ROA", "RMW" |
| `cma` | "investment factor", "asset growth", "conservative-minus-aggressive", "CMA", "low-investment" |
| `mom` | "momentum", "trend", "winners", "MOM", "12-1 momentum", "trend-following" |
| `qmj` | "quality", "quality-minus-junk", "QMJ", "junk", "high quality", "Asness quality" |
| `bab` | "low-vol", "low volatility", "betting-against-beta", "BAB", "low-beta", "min-vol" |

## 5. Adjudication rules (4 disagreement types)

Per F1 frozen postmortem §9-3 lesson reuse:

1. **Vote tie 1-1-1 across 3 vendors** → escalate to 4th vendor (Gemma-2-27B if Llama-3.3-70B was used originally, or vice versa). If still 1-1-1-1, → "neutral" (most conservative).
2. **2-1 vote with minority class = "contrarian" or "hedge"** → keep the 2-vote majority (majority rules; minority single classes don't get veto power).
3. **2-1 vote with split = (over_weight, under_weight, neutral)** → label = "neutral" (the majority direction is ambiguous; conservative downgrade).
4. **All 3 say "not_mentioned"** → don't emit any row for this (fund × factor × letter) tuple.

## 6. Expectation-prior layer (F1-3 lesson)

**Absolute label-level test FORBIDDEN.** Per F1 sell-the-news cohort lesson, the headline metric in Phase 1 §6 is `consensus_surprise_vs_baseline`, NOT raw consensus level.

Baselines registered alongside each letter:
- **analyst factor-tilt consensus** (Bloomberg/FactSet quarterly factor-tilt aggregation snapshot) — what analysts collectively expect each fund's factor stance to be at this period.
- **options-implied factor risk premium** (firm-level near-the-money straddle IV → factor-aggregated) — what options markets are pricing.
- **prior factor return runup** (factor 6m/12m cumulative return Δ pre-event) — what the factor itself has done recently.

The downstream cross-fund consensus matrix uses `surprise = (this_letter_label) − (priors-implied baseline)`, not the raw label.

## 7. Stratum tag (F1-4 lesson)

Each letter row carries a stratum tag set by `period_of_report` field of the letter:

- **Stratum-A**: 2020-01-01 to 2022-12-31 (COVID/QE peak, unique macro liquidity).
- **Stratum-B**: 2023-01-01 to 2024-12-31 (rate-hike cycle).
- **Stratum-C**: 2025-01-01 onward (incl. 2025 Aug unwind window — Phase 1 trigger #3 retroactive validation).

LLM-contamination control: letters dated `>= 2025-08-01` are flagged `contamination_control=true` (Opus 4.7 cutoff Jan 2026 saw the unwind narrative). These letters are excluded from the 2025 Aug retroactive regression baseline; only used as a sensitivity check.

## 8. Two-layer reporting (F1-6 lesson)

Each label row carries a layer tag:

- **Layer-A** (mechanism): "does cross-fund factor-sentiment consensus predict forward CAR?" — the labels feed this.
- **Layer-D** (tradability): "is the long-short capacity-feasible at AFP capacity score ≤ threshold?" — separate downstream check, doesn't depend on label quality directly.

## 9. n=20 oracle pilot data structure

Per CLAUDE.md §2.1 Day 6: n=20 letters × 3-vendor ensemble → Fleiss κ.

Per-letter input (as fed to LLM):
```json
{
  "letter_id": "<fund_short>_<period>_<text_hash>",
  "fund_short": "aqr",
  "period_of_report": "2025-09-30",
  "stratum": "C",
  "contamination_control": false,
  "letter_text": "<full extracted plain-text from data/raw/letter/...>",
  "factors_to_label": ["mkt","smb","hml","rmw","cma","mom","qmj","bab"]
}
```

Per-letter output (one record per labeled factor; rows where factor not mentioned omitted):
```json
{
  "letter_id": "...",
  "fund_short": "aqr",
  "factor": "mom",
  "label": "over_weight",          // 1 of {over_weight, under_weight, neutral, hedge, contrarian}
  "evidence_quote": "we added to our momentum sleeve in Q3...",
  "confidence": 0.88,                // self-reported by LLM
  "vendor": "anthropic/claude-opus-4-7",
  "stratum": "C",
  "labeled_at": "2026-05-04T10:00:00+09:00"
}
```

Three vendors emit independently → majority vote → final label per (letter_id, factor).

## 10. Prompt template (oracle pilot)

```
You are a precise factor-sentiment labeler. Given a hedge fund letter excerpt, identify which of the 8 X1 factors are explicitly named (by synonym; see list), and for each named factor emit one of 5 sentiment labels per the decision tree.

Factors: mkt, smb, hml, rmw, cma, mom, qmj, bab.
Sentiment labels: over_weight, under_weight, neutral, hedge, contrarian.

Rules:
- Only emit a row if the factor is explicitly named (synonym match). Do not infer factor stance from generic market commentary.
- Take the most recent / dominant directional stance the letter expresses on that factor.
- Hedge = neutralizing exposure to the factor (factor-hedged book), NOT betting against the factor.
- Contrarian = explicitly framed as taking the opposite side of consensus or the crowd.
- If the letter is neutral / non-committal but mentions the factor, label "neutral".

Output JSON array with one object per (factor_named_in_letter):
{"factor": "<code>", "label": "<class>", "evidence_quote": "<≤20 words>", "confidence": <0..1>}

Letter (period {period_of_report}, stratum {stratum}):
---
{letter_text}
---
```

## 11. Disagreement audit (Phase 1)

Beyond Fleiss κ, track per-factor disagreement matrix (3-vendor confusion):
- Diagonal-heavy → high agreement, vendor-robust labels.
- Off-diagonal mass at (over_weight, under_weight) cell → directional disagreement, escalate to 4th vendor.
- Off-diagonal mass at (neutral, hedge) cell → benign granularity disagreement, accept majority.

If Fleiss κ < 0.6 on 5-class, fall back to 3-class collapse:
- 3-class = `{positive, neutral_or_hedge, negative}` where positive = {over_weight}, negative = {under_weight, contrarian}, neutral_or_hedge = {neutral, hedge}.
- Required: Fleiss κ ≥ 0.7 on 3-class for Phase 0 trigger #5 PASS.

## 12. Worked example

Letter excerpt (AQR Q3 2025): _"After a long period of underperformance, the value spread has tightened and we are now more constructive on cheap stocks. Momentum, on the other hand, has become crowded — we are leaning against the herd here. We continue to hedge out our broad market beta as is standard for our long-short book."_

Labels:
- `(hml, over_weight, "more constructive on cheap stocks", 0.92)`
- `(mom, contrarian, "momentum has become crowded — leaning against the herd", 0.95)`
- `(mkt, hedge, "hedge out our broad market beta", 0.97)`

Other 5 factors not mentioned → no rows emitted.

---

**Status**: frozen Day 5 (2026-05-03). Day 6 oracle κ pilot will use this guide unmodified. Refinements to label definitions are recorded as `LABELER_GUIDE_revision_<n>.md` rather than mutating this file (audit trail).
