"""Day 6 oracle κ pilot — 3-vendor 5-class factor-mention sentiment labeling.

Per LABELER_GUIDE.md §9-§10 + CLAUDE.md §2.1 Day 6 (trigger #5: Fleiss κ ≥ 0.6
on 5-class, fallback κ ≥ 0.7 on 3-class).

Pipeline:
  1. Pick n letters from data/raw/letter/<fund>/*.html (text-extracted via
     letter_text_extract).
  2. For each letter × 3 vendors → dispatch the LABELER_GUIDE.md §10 prompt
     via shared_utils.openrouter_client.OpenRouterClient(project="factor_crowding_llm").
  3. Parse vendor JSON responses → per (letter_id, factor) row × vendor.
  4. Majority vote → final label per (letter_id, factor).
  5. Fleiss κ on the per-vendor stack (5-class). 3-class fallback if κ < 0.6.

Run:
    python -m factor_crowding_llm.oracle_kappa_pilot --n 2  --dry      # dry-run, no dispatch
    python -m factor_crowding_llm.oracle_kappa_pilot --n 2  --execute  # tiny live test
    python -m factor_crowding_llm.oracle_kappa_pilot --n 20 --execute  # full pilot
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import re
import sys
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

# Bring shared_utils onto sys.path so we can use the canonical OpenRouter client.
_SHARED_UTILS = Path("D:/vscode/portfolio-coordination/shared-utils").resolve()
if str(_SHARED_UTILS) not in sys.path:
    sys.path.insert(0, str(_SHARED_UTILS))

from shared_utils.openrouter_client import OpenRouterClient  # type: ignore  # noqa: E402

from .letter_text_extract import ExtractedLetter, list_cached_letters
from .manifest import REPO_ROOT, append_jsonl, atomic_write_json, manifest_path, read_jsonl


# Vendor models — per CLAUDE.md §1 rule 7 (3-vendor mandatory).
# As of 2026-05-03, OpenRouter's latest published Anthropic models are 4.6
# (4.7 not yet exposed); CLAUDE.md's "4.7" naming is taken to mean "latest
# Anthropic stable" and substituted with 4.6. Documented in the Day 6 audit.
VENDORS = (
    ("opus_4_6", "anthropic/claude-opus-4.6"),
    ("sonnet_4_6", "anthropic/claude-sonnet-4.6"),
    ("llama_3_3_70b", "meta-llama/llama-3.3-70b-instruct"),
)

# Day 8 budget-tiering: Phase 1 cost cap $30 means we can't run Opus on every
# letter. Per analysis/phase1_budget_plan.md:
#   Tier-A (cheap, always run): Sonnet 4.6 + Llama 3.3 70B → ~$0.0070/letter
#   Tier-B (Opus, conditional): only on letters where ≥1 of Tier-A emitted a row
TIER_A_VENDORS = (
    ("sonnet_4_6", "anthropic/claude-sonnet-4.6"),
    ("llama_3_3_70b", "meta-llama/llama-3.3-70b-instruct"),
)
TIER_B_VENDORS = (
    ("opus_4_6", "anthropic/claude-opus-4.6"),
)

# Fallback chain when a model 404s. Preference order.
VENDOR_FALLBACKS: dict[str, list[str]] = {
    "opus_4_6": ["anthropic/claude-opus-4.5", "anthropic/claude-opus-4"],
    "sonnet_4_6": ["anthropic/claude-sonnet-4.5", "anthropic/claude-sonnet-4"],
    "llama_3_3_70b": ["google/gemma-3-27b-it", "google/gemma-2-27b-it"],
}

# Letter text token budget — cap input length to control LLM call cost.
LETTER_TEXT_MAX_CHARS = 6000

# 5-class label set + numeric mapping per LABELER_GUIDE §2.
LABELS_5 = ("over_weight", "under_weight", "neutral", "hedge", "contrarian")
LABEL_NUMERIC = {
    "over_weight": 1.0, "contrarian": -1.0,
    "under_weight": -0.5, "hedge": 0.0, "neutral": 0.0,
}
# Per LABELER_GUIDE §5 rule 4: "All 3 say not_mentioned → don't emit a row."
# But when ≥1 vendor emits a row for (letter, factor), the SILENT vendors are
# implicitly saying "not_mentioned". For Fleiss κ we add not_mentioned as
# a 6th class to capture that mention/non-mention disagreement axis.
NOT_MENTIONED = "not_mentioned"
LABELS_6_WITH_NM = LABELS_5 + (NOT_MENTIONED,)

# 3-class fallback collapse.
LABEL_3CLASS = {
    "over_weight": "positive",
    "contrarian": "negative",
    "under_weight": "negative",
    "hedge": "neutral_or_hedge",
    "neutral": "neutral_or_hedge",
    NOT_MENTIONED: "not_mentioned",
}
LABELS_3 = ("positive", "negative", "neutral_or_hedge")
LABELS_4_WITH_NM = ("positive", "negative", "neutral_or_hedge", "not_mentioned")
FACTORS = ("mkt", "smb", "hml", "rmw", "cma", "mom", "qmj", "bab")


# ----- Prompt construction (LABELER_GUIDE §10 Day 7 revision) -----
#
# Day 7 amendment: Q0 HARD GATE — literal synonym in letter AND evidence_quote.
# The set of accepted synonyms per factor is also enforced post-parse in
# `_validate_literal_synonym()` to drop any rows whose evidence_quote doesn't
# contain a literal synonym (Llama interpretive false-positives).

FACTOR_SYNONYMS: dict[str, tuple[str, ...]] = {
    "mkt": ("market", "broad equity", "s&p", "equity beta", "stock market", "mkt-rf", "market beta", "mkt"),
    "smb": ("size factor", "small cap", "smid", "small-cap premium", "small minus big", "small-minus-big", "smb"),
    "hml": ("value", "deep value", "value spread", "book-to-market", "earnings yield", "p/b", "buying cheap", "hml", "value factor"),
    "rmw": ("profitability factor", "operating profitability", "roe", "roa", "rmw", "robust minus weak", "robust-minus-weak"),
    "cma": ("investment factor", "asset growth", "conservative-minus-aggressive", "cma", "low-investment", "conservative minus aggressive"),
    "mom": ("momentum", "trend", "winners", "mom", "12-1 momentum", "trend-following", "trend following", "momentum factor"),
    "qmj": ("quality", "quality-minus-junk", "qmj", "junk", "high quality", "high-quality", "asness quality", "quality factor"),
    "bab": ("low-vol", "low volatility", "low vol", "betting-against-beta", "bab", "low-beta", "low beta", "min-vol", "min vol", "minimum volatility"),
}


PROMPT_TEMPLATE = """You are a precise factor-sentiment labeler. Given a hedge fund letter excerpt, identify which of the 8 X1 factors are EXPLICITLY named (by literal synonym substring; see list), and for each named factor emit one of 5 sentiment labels per the decision tree.

HARD GATE (Q0): the letter MUST contain a literal synonym word from the list below for that factor. The evidence_quote MUST contain that literal synonym verbatim (case-insensitive). DO NOT INFER factor mentions from general macro / market commentary. If the literal synonym is absent, do NOT emit a row.

Factors and their literal synonyms (only these strings count):
- mkt: "market", "broad equity", "S&P", "equity beta", "stock market", "Mkt-RF", "market beta", "MKT"
- smb: "size factor", "small cap", "smid", "small-cap premium", "small minus big", "small-minus-big", "SMB"
- hml: "value", "deep value", "value spread", "book-to-market", "earnings yield", "P/B", "buying cheap", "HML", "value factor"
- rmw: "profitability factor", "operating profitability", "ROE", "ROA", "RMW", "robust minus weak", "robust-minus-weak"
- cma: "investment factor", "asset growth", "conservative-minus-aggressive", "CMA", "low-investment", "conservative minus aggressive"
- mom: "momentum", "trend", "winners", "MOM", "12-1 momentum", "trend-following", "trend following", "momentum factor"
- qmj: "quality", "quality-minus-junk", "QMJ", "junk", "high quality", "high-quality", "Asness quality", "quality factor"
- bab: "low-vol", "low volatility", "low vol", "betting-against-beta", "BAB", "low-beta", "low beta", "min-vol", "min vol", "minimum volatility"

Sentiment labels:
- over_weight: fund is currently long/over-weight/increasing exposure to this factor.
- under_weight: fund is currently short/under-weight/reducing exposure.
- neutral: factor named but no directional stance taken.
- hedge: fund hedges/neutralizes the factor (factor-hedged book), NOT betting against.
- contrarian: fund actively bets AGAINST current consensus / "the herd".

Rules:
- HARD GATE Q0: only emit a row if the literal synonym appears in the letter AND in evidence_quote.
- Take the most recent / dominant directional stance.
- Hedge ≠ contrarian. Hedge = neutralizing exposure. Contrarian = betting against consensus.
- If the letter is non-committal but the literal synonym appears, label "neutral".

Output ONLY a single JSON array (no markdown fence, no commentary):
  [{{"factor": "<code>", "label": "<class>", "evidence_quote": "<<=30 words containing the literal synonym>>", "confidence": <0..1>}}]

If no factors are explicitly named, output: []

Letter (period {period}, fund {fund_short}):
---
{letter_text}
---
"""


def _validate_literal_synonym(factor: str, evidence_quote: str, letter_text: str) -> bool:
    """Q0 HARD GATE post-parse check: evidence_quote AND letter_text must
    contain at least one literal synonym for this factor (case-insensitive).

    Drops rows where the LLM interpretively-matched without the synonym
    actually appearing in either the quote or the letter. This is the
    Day 7 fix for the Day 6 -0.066 κ result.
    """
    syns = FACTOR_SYNONYMS.get(factor, ())
    if not syns:
        return False
    eq = (evidence_quote or "").lower()
    lt = (letter_text or "").lower()
    quote_has = any(s in eq for s in syns)
    letter_has = any(s in lt for s in syns)
    return quote_has and letter_has


def build_prompt(letter: ExtractedLetter) -> str:
    text = letter.text
    if len(text) > LETTER_TEXT_MAX_CHARS:
        text = text[:LETTER_TEXT_MAX_CHARS] + "\n\n[...truncated for token budget...]"
    return PROMPT_TEMPLATE.format(
        period=letter.period,
        fund_short=letter.fund_short,
        letter_text=text,
    )


# ----- JSON response parser (lenient) -----

_JSON_ARRAY_RE = re.compile(r"\[\s*\{.*?\}\s*\]", re.DOTALL)


def parse_vendor_response(content: str) -> list[dict[str, Any]]:
    """Tolerantly extract the JSON array from vendor output. Handles markdown
    code fence, leading commentary, etc."""
    if not content:
        return []
    s = content.strip()
    # Strip ```json ... ``` fence if present.
    if s.startswith("```"):
        s = re.sub(r"^```(?:json)?\s*", "", s)
        s = re.sub(r"\s*```\s*$", "", s)
    # Direct parse first.
    try:
        result = json.loads(s)
        if isinstance(result, list):
            return [r for r in result if isinstance(r, dict)]
        if isinstance(result, dict) and "factors" in result and isinstance(result["factors"], list):
            return [r for r in result["factors"] if isinstance(r, dict)]
    except json.JSONDecodeError:
        pass
    # Fallback: regex find first JSON-array pattern.
    m = _JSON_ARRAY_RE.search(s)
    if m:
        try:
            arr = json.loads(m.group(0))
            if isinstance(arr, list):
                return [r for r in arr if isinstance(r, dict)]
        except json.JSONDecodeError:
            pass
    return []


def normalize_row(row: dict[str, Any]) -> dict[str, Any] | None:
    """Validate a single row from a vendor response. Returns None if malformed."""
    factor = (row.get("factor") or "").strip().lower()
    label = (row.get("label") or "").strip().lower()
    if factor not in FACTORS or label not in LABELS_5:
        return None
    return {
        "factor": factor,
        "label": label,
        "evidence_quote": str(row.get("evidence_quote", ""))[:300],
        "confidence": float(row.get("confidence", 0.0)) if row.get("confidence") is not None else 0.0,
    }


# ----- Dispatch -----

@dataclass
class VendorCallResult:
    letter_id: str
    fund_short: str
    period: str
    vendor_short: str
    vendor_model: str
    rows: list[dict[str, Any]] = field(default_factory=list)
    raw_content: str = ""
    cost_usd: float = 0.0
    error: str | None = None
    elapsed_sec: float = 0.0


def _letter_id(letter: ExtractedLetter) -> str:
    h = hashlib.sha256(letter.cache_path.encode("utf-8")).hexdigest()[:12]
    return f"{letter.fund_short}_{letter.period}_{h}"


_OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"


def _try_dispatch_one(api_key: str, model: str, prompt: str) -> dict[str, Any]:
    """Direct sync httpx call to OpenRouter. Bypasses
    shared_utils.openrouter_client.OpenRouterClient.complete which fails with
    h11 LocalProtocolError when called from a ThreadPoolExecutor (Day 6
    diagnosed; root cause not isolated; direct httpx is the workaround).

    The wrapper's nice-to-haves (semaphore, budget enforcement) are not
    critical for the Day 6 oracle pilot — we cap concurrency in our own
    asyncio.Semaphore upstream and append per-call cost to manifest_classify.
    """
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": 2000,
        "temperature": 0.0,
    }
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "HTTP-Referer": "https://qr-portfolio.local",
        "X-Title": "portfolio/factor_crowding_llm",
    }
    with httpx.Client(timeout=120.0) as client:
        resp = client.post(_OPENROUTER_URL, headers=headers, json=payload)
        resp.raise_for_status()
        return resp.json()


async def dispatch_one_letter(
    api_key: str,
    executor: ThreadPoolExecutor,
    letter: ExtractedLetter,
    *,
    vendors: tuple[tuple[str, str], ...] | None = None,
) -> list[VendorCallResult]:
    """Fan out to vendors in parallel for one letter.

    `vendors` defaults to the full 3-vendor ensemble (VENDORS). Day 9-10
    Tier-A dispatch passes `TIER_A_VENDORS`; Tier-B passes `TIER_B_VENDORS`.
    """
    if vendors is None:
        vendors = VENDORS
    prompt = build_prompt(letter)
    lid = _letter_id(letter)
    loop = asyncio.get_running_loop()

    async def _go(vshort: str, vmodel: str) -> VendorCallResult:
        result = VendorCallResult(
            letter_id=lid, fund_short=letter.fund_short, period=letter.period,
            vendor_short=vshort, vendor_model=vmodel,
        )
        models_to_try = [vmodel] + VENDOR_FALLBACKS.get(vshort, [])
        t0 = time.monotonic()
        last_err = None
        for m in models_to_try:
            try:
                resp = await loop.run_in_executor(executor, _try_dispatch_one, api_key, m, prompt)
                content = resp.get("choices", [{}])[0].get("message", {}).get("content", "")
                rows = parse_vendor_response(content)
                normalized: list[dict[str, Any]] = []
                for r in rows:
                    n = normalize_row(r)
                    if not n:
                        continue
                    # Day 7 HARD GATE Q0: post-validate literal synonym presence.
                    if not _validate_literal_synonym(n["factor"], n.get("evidence_quote", ""), letter.text):
                        continue
                    normalized.append(n)
                result.rows = normalized
                result.raw_content = content[:4000]  # truncate for storage
                result.vendor_model = m
                usage = resp.get("usage", {})
                result.cost_usd = float(usage.get("cost", usage.get("cost_usd", 0.0)) or 0.0)
                result.error = None
                break
            except Exception as e:  # noqa: BLE001
                last_err = f"{m}: {type(e).__name__}: {e}"
                continue
        if not result.rows and last_err:
            result.error = last_err
        result.elapsed_sec = time.monotonic() - t0
        return result

    tasks = [_go(vs, vm) for vs, vm in vendors]
    return await asyncio.gather(*tasks)


# ----- Aggregation + Fleiss κ -----

def fleiss_kappa(label_matrix: list[list[int]]) -> float:
    """Compute Fleiss kappa on a (N items x K categories) matrix where each
    row sums to n (number of raters per item). Returns kappa in [-1, 1]."""
    if not label_matrix:
        return float("nan")
    arr = label_matrix
    n_items = len(arr)
    K = len(arr[0])
    n = sum(arr[0])  # raters per item (assumed constant)
    if n < 2:
        return float("nan")
    # P_i: agreement per item.
    P_is = []
    for row in arr:
        s = sum(c * (c - 1) for c in row)
        P_is.append(s / (n * (n - 1)))
    P_bar = sum(P_is) / n_items
    # P_e: chance agreement.
    p_j = [sum(arr[i][j] for i in range(n_items)) / (n_items * n) for j in range(K)]
    Pe = sum(p ** 2 for p in p_j)
    if Pe >= 1.0:
        return float("nan")
    return (P_bar - Pe) / (1 - Pe)


def aggregate_labels(
    results: list[VendorCallResult],
    *,
    impute_not_mentioned: bool = True,
) -> tuple[dict[tuple[str, str], dict[str, str]], dict[str, Any]]:
    """Aggregate vendor results into per-letter-factor label dicts.

    If impute_not_mentioned=True, silent vendors on a (letter, factor) pair
    where another vendor labeled get filled with "not_mentioned". This gives
    Fleiss κ a richer signal — vendor agreement on mention vs non-mention is
    itself informative.
    """
    by_lf: dict[tuple[str, str], dict[str, str]] = defaultdict(dict)
    # Track per-letter the vendors that submitted ANY label (i.e., were live).
    vendors_per_letter: dict[str, set[str]] = defaultdict(set)
    for r in results:
        if not r.error:
            vendors_per_letter[r.letter_id].add(r.vendor_short)
        for row in r.rows:
            key = (r.letter_id, row["factor"])
            by_lf[key][r.vendor_short] = row["label"]

    if impute_not_mentioned:
        for (letter_id, factor), votes in by_lf.items():
            for v in vendors_per_letter[letter_id]:
                if v not in votes:
                    votes[v] = NOT_MENTIONED

    return by_lf, {"vendors_per_letter": {k: sorted(v) for k, v in vendors_per_letter.items()}}


def build_kappa_matrix(
    by_lf: dict[tuple[str, str], dict[str, str]],
    *,
    label_set: tuple[str, ...] = LABELS_5,
    require_all_vendors: bool = True,
    n_vendors: int = 3,
    label_collapse: dict[str, str] | None = None,
) -> tuple[list[list[int]], list[tuple[str, str]]]:
    """Build the (N items x K categories) matrix for Fleiss kappa.

    Items where fewer than `n_vendors` vendors emitted a row are excluded
    if require_all_vendors=True.
    """
    items: list[tuple[str, str]] = []
    matrix: list[list[int]] = []
    for key, votes in by_lf.items():
        if require_all_vendors and len(votes) < n_vendors:
            continue
        # Collapse to 3-class if requested.
        labels = []
        for v_label in votes.values():
            if label_collapse:
                labels.append(label_collapse.get(v_label, v_label))
            else:
                labels.append(v_label)
        # Build category counts.
        ctr = Counter(labels)
        row = [ctr.get(c, 0) for c in label_set]
        matrix.append(row)
        items.append(key)
    return matrix, items


# ----- Pilot orchestrator -----

async def run_pilot(
    *, n: int, execute: bool,
    tier: str = "all",  # "all" | "tier_a" | "tier_b_from_existing" | "tier_b_holdout"
    holdout_frac: float = 0.05,
    spend_cap_usd: float = 28.0,  # halt rule
) -> dict[str, Any]:
    letters_all = list_cached_letters()
    # Prefer letters with non-zero factor keyword density first (signal).
    letters_all.sort(key=lambda l: (-(l.factor_kw_hits), -l.char_count))

    # Determine which letters to dispatch based on tier mode.
    letters: list[ExtractedLetter] = []
    if tier in ("all", "tier_a"):
        # Idempotency: skip letters already dispatched at this tier.
        existing = list(read_jsonl(manifest_path("classify", jsonl=True)))
        if tier == "tier_a":
            tier_a_short_names = {vs for vs, _ in TIER_A_VENDORS}
            already: dict[str, set[str]] = {}
            for r in existing:
                if r.get("vendor_short") in tier_a_short_names and not r.get("error"):
                    already.setdefault(r["letter_id"], set()).add(r["vendor_short"])
            # A letter is "fully Tier-A done" iff all Tier-A vendors ran without error.
            fully_done = {lid for lid, vs in already.items() if vs == tier_a_short_names}
        else:
            already_lids = {r["letter_id"] for r in existing if not r.get("error")}
            fully_done = already_lids
        letters = [l for l in letters_all if _letter_id(l) not in fully_done][:n]
        skipped = len(letters_all) - len(letters)
        if skipped > 0:
            print(f"Idempotency: skipped {skipped} letters already dispatched at tier={tier}.")
    elif tier == "tier_b_from_existing":
        # Read manifest_classify.jsonl, find letter_ids where ≥1 Tier-A vendor emitted ≥1 row.
        existing = list(read_jsonl(manifest_path("classify", jsonl=True)))
        emit_positive_lids: set[str] = set()
        tier_a_short_names = {vs for vs, _ in TIER_A_VENDORS}
        for r in existing:
            if r.get("vendor_short") in tier_a_short_names and r.get("n_rows", 0) > 0:
                emit_positive_lids.add(r["letter_id"])
        # Also: skip letters where Opus already ran.
        opus_already_ran: set[str] = set()
        for r in existing:
            if r.get("vendor_short") in {"opus_4_6", "opus_4"} and r.get("vendor_model") and not r.get("error"):
                opus_already_ran.add(r["letter_id"])
        candidate_lids = emit_positive_lids - opus_already_ran
        # Match letters by their _letter_id() hash.
        letters = [l for l in letters_all if _letter_id(l) in candidate_lids]
        print(f"Tier-B from existing: {len(emit_positive_lids)} emit-positive Tier-A letters; "
              f"{len(opus_already_ran)} already had Opus → {len(letters)} new dispatch.")
    elif tier == "tier_b_holdout":
        existing = list(read_jsonl(manifest_path("classify", jsonl=True)))
        # 0-emit Tier-A letters (where Sonnet AND Llama both emitted 0 rows).
        per_letter_emit: dict[str, dict[str, int]] = {}
        for r in existing:
            per_letter_emit.setdefault(r["letter_id"], {})[r.get("vendor_short", "")] = r.get("n_rows", 0)
        zero_emit_lids = [lid for lid, votes in per_letter_emit.items()
                          if all(votes.get(v, 0) == 0 for v, _ in TIER_A_VENDORS)
                          and all(v in votes for v, _ in TIER_A_VENDORS)]
        opus_already_ran = {r["letter_id"] for r in existing
                            if r.get("vendor_short") in {"opus_4_6", "opus_4"}}
        zero_emit_lids = [lid for lid in zero_emit_lids if lid not in opus_already_ran]
        # Random 5% sample.
        import random as _random
        _random.seed(42)  # reproducible
        n_holdout = max(1, int(len(zero_emit_lids) * holdout_frac))
        sampled = _random.sample(zero_emit_lids, min(n_holdout, len(zero_emit_lids)))
        letters = [l for l in letters_all if _letter_id(l) in sampled]
        print(f"Tier-B holdout: {len(zero_emit_lids)} zero-emit candidates → {len(sampled)} sampled (5%) → "
              f"{len(letters)} matched.")
    else:
        return {"error": f"unknown tier: {tier}"}

    if not letters:
        return {"error": f"no letters to dispatch in tier={tier}; run letter_index_discover or upstream Tier-A first"}

    # Vendor selection by tier.
    vendor_tuple = {
        "all": VENDORS,
        "tier_a": TIER_A_VENDORS,
        "tier_b_from_existing": TIER_B_VENDORS,
        "tier_b_holdout": TIER_B_VENDORS,
    }[tier]

    print(f"=== Oracle κ pilot tier={tier}: n={len(letters)} letters × {len(vendor_tuple)} vendors ===")
    for l in letters[:30]:
        print(f"  {l.fund_short:12s} {l.period:15s} chars={l.char_count:5d} kw={l.factor_kw_hits}")
    if len(letters) > 30:
        print(f"  ... and {len(letters)-30} more")

    if not execute:
        print("\n[--dry-run] skipping LLM dispatch.")
        return {"n_letters": len(letters), "executed": False, "tier": tier}

    # Live dispatch.
    import os as _os
    from dotenv import load_dotenv as _load_dotenv
    _load_dotenv("D:/vscode/portfolio-coordination/.env")
    api_key = _os.environ.get("OPENROUTER_API_KEY", "")
    if not api_key:
        return {"error": "OPENROUTER_API_KEY missing from environment"}

    # Pre-flight spend check: read existing classify cost + warn if close to cap.
    existing = list(read_jsonl(manifest_path("classify", jsonl=True)))
    cumulative_so_far = sum(float(r.get("cost_usd", 0.0) or 0.0) for r in existing)
    print(f"Cumulative classify cost so far: ${cumulative_so_far:.4f}")
    if cumulative_so_far >= spend_cap_usd:
        return {"error": f"spend cap ${spend_cap_usd} already exceeded ({cumulative_so_far:.4f})", "halt": True}

    executor = ThreadPoolExecutor(max_workers=8)
    sem = asyncio.Semaphore(4)

    all_results: list[VendorCallResult] = []
    halt_signal = {"halted": False, "reason": ""}

    async def _bounded(letter: ExtractedLetter) -> list[VendorCallResult]:
        async with sem:
            if halt_signal["halted"]:
                return []
            return await dispatch_one_letter(api_key, executor, letter, vendors=vendor_tuple)

    tasks = [_bounded(l) for l in letters]
    batch_running_cost = cumulative_so_far
    for fut in asyncio.as_completed(tasks):
        res = await fut
        all_results.extend(res)
        for r in res:
            err = f" ERR={r.error}" if r.error else ""
            print(f"  [{'OK' if not r.error else 'FAIL'}] {r.letter_id:50s} {r.vendor_short:14s} rows={len(r.rows):2d} {r.elapsed_sec:.1f}s{err}")
            # Persist per-call.
            append_jsonl(manifest_path("classify", jsonl=True), {
                "letter_id": r.letter_id, "fund_short": r.fund_short, "period": r.period,
                "vendor_short": r.vendor_short, "vendor_model": r.vendor_model,
                "n_rows": len(r.rows), "rows": r.rows, "error": r.error,
                "elapsed_sec": r.elapsed_sec, "cost_usd": r.cost_usd,
                "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                "tier": tier,
            })
            batch_running_cost += float(r.cost_usd or 0.0)
        # Hard freeze rule (CLAUDE.md §3.2 #6 — Phase 0+1 cumulative ≤ $30; halt at $28).
        if batch_running_cost >= spend_cap_usd and not halt_signal["halted"]:
            halt_signal["halted"] = True
            halt_signal["reason"] = f"cumulative ${batch_running_cost:.4f} ≥ cap ${spend_cap_usd}"
            print(f"\n[HALT] {halt_signal['reason']}")

    # Aggregate + κ. Two perspectives:
    #   (A) Strict: only (letter, factor) pairs where ALL 3 vendors emitted a row.
    #   (B) With-imputation: silent vendors → "not_mentioned"; broader pair set,
    #       but κ now also captures mention/non-mention agreement.
    by_lf_strict, _ = aggregate_labels(all_results, impute_not_mentioned=False)
    by_lf_imputed, agg_meta = aggregate_labels(all_results, impute_not_mentioned=True)

    # (A) Strict 5-class κ.
    matrix5_strict, items5_strict = build_kappa_matrix(
        by_lf_strict, label_set=LABELS_5, require_all_vendors=True, n_vendors=3,
    )
    kappa5_strict = fleiss_kappa(matrix5_strict) if matrix5_strict else float("nan")

    # (B) Imputed 6-class κ (adds NOT_MENTIONED).
    matrix6_imputed, items6_imputed = build_kappa_matrix(
        by_lf_imputed, label_set=LABELS_6_WITH_NM, require_all_vendors=True, n_vendors=3,
    )
    kappa6_imputed = fleiss_kappa(matrix6_imputed) if matrix6_imputed else float("nan")

    # 3-class fallback (strict).
    matrix3_strict, items3_strict = build_kappa_matrix(
        by_lf_strict, label_set=LABELS_3, require_all_vendors=True, n_vendors=3,
        label_collapse=LABEL_3CLASS,
    )
    kappa3_strict = fleiss_kappa(matrix3_strict) if matrix3_strict else float("nan")

    # 3-class fallback (imputed).
    matrix4_imputed, items4_imputed = build_kappa_matrix(
        by_lf_imputed, label_set=LABELS_4_WITH_NM, require_all_vendors=True, n_vendors=3,
        label_collapse=LABEL_3CLASS,
    )
    kappa4_imputed = fleiss_kappa(matrix4_imputed) if matrix4_imputed else float("nan")

    summary = {
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "n_letters": len(letters),
        "n_vendor_calls": len(all_results),
        "n_strict_pairs": len(items5_strict),
        "n_imputed_pairs": len(items6_imputed),
        "kappa_5class_strict": kappa5_strict,
        "kappa_6class_imputed": kappa6_imputed,
        "kappa_3class_strict_fallback": kappa3_strict,
        "kappa_4class_imputed_fallback": kappa4_imputed,
        "phase0_trigger_5_threshold_5class": 0.6,
        "phase0_trigger_5_threshold_3class": 0.7,
        "verdict_5class_strict": "PASS" if kappa5_strict >= 0.6 else "FAIL_OR_NAN",
        "verdict_6class_imputed": "PASS" if kappa6_imputed >= 0.6 else "FAIL_OR_NAN",
        "verdict_3class_strict": "PASS" if kappa3_strict >= 0.7 else "FAIL_OR_NAN",
        "total_cost_usd": sum(r.cost_usd for r in all_results),
        "errors": [r.error for r in all_results if r.error],
    }
    atomic_write_json(manifest_path("oracle_kappa", jsonl=False), summary)

    print(f"\n=== Fleiss κ ===")
    print(f"  STRICT (only pairs where all 3 vendors emitted a row):")
    print(f"    5-class : {kappa5_strict:.3f}  N pairs={len(items5_strict)}  (threshold ≥ 0.6 → trigger #5 PASS)")
    print(f"    3-class : {kappa3_strict:.3f}  N pairs={len(items3_strict)}  (fallback threshold ≥ 0.7)")
    print(f"  IMPUTED (silent vendors → not_mentioned, captures mention agreement):")
    print(f"    6-class : {kappa6_imputed:.3f}  N pairs={len(items6_imputed)}")
    print(f"    4-class : {kappa4_imputed:.3f}  N pairs={len(items4_imputed)}")
    print(f"  Total cost: ${summary['total_cost_usd']:.4f}")
    print(f"  Verdict 5-class strict   : {summary['verdict_5class_strict']}")
    print(f"  Verdict 6-class imputed  : {summary['verdict_6class_imputed']}")
    return summary


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
        except (AttributeError, ValueError):
            pass
    p = argparse.ArgumentParser()
    p.add_argument("--n", type=int, default=20, help="Number of letters")
    p.add_argument("--execute", action="store_true", help="Live LLM dispatch (else dry-run)")
    p.add_argument("--dry", action="store_true", help="Dry-run (no LLM calls)")
    p.add_argument("--tier-a", action="store_true", help="Day 9: dispatch only Tier-A (Sonnet+Llama)")
    p.add_argument("--tier-b-from-existing", action="store_true",
                   help="Day 9: dispatch Opus only on letters where ≥1 Tier-A vendor emitted")
    p.add_argument("--tier-b-holdout", action="store_true",
                   help="Day 9: dispatch Opus on 5%% random sample of Tier-A 0-emit letters")
    p.add_argument("--spend-cap", type=float, default=28.0, help="Hard halt at this cumulative spend (USD)")
    args = p.parse_args()
    execute = args.execute and not args.dry
    if args.tier_a:
        tier = "tier_a"
    elif args.tier_b_from_existing:
        tier = "tier_b_from_existing"
    elif args.tier_b_holdout:
        tier = "tier_b_holdout"
    else:
        tier = "all"
    summary = asyncio.run(run_pilot(n=args.n, execute=execute, tier=tier, spend_cap_usd=args.spend_cap))
    if "error" in summary:
        print(f"\nABORT: {summary['error']}")
        return 4
    return 0


if __name__ == "__main__":
    sys.exit(main())
