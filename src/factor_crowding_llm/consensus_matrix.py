"""Cross-fund consensus matrix N×M (Day 11 deliverable).

Per CLAUDE.md §1 + AFP baseline spec §2.2:
  - For each (fund, factor, time-stamp) extracted from letter-LLM 5-class labels,
    build a per-period N×M matrix where rows=funds (in letter-source set), cols=factors.
  - Apply majority vote across the 3-vendor ensemble.
  - F1-3 expectation-prior layer: emit `consensus_surprise` vs analyst-tilt baseline
    (placeholder until baseline data available — Day 12+ task).
  - Cluster on factor crowding score → high cluster = crowded factor.

Input: data/manifest_classify.jsonl (3-vendor labels per (letter, factor)).
Output: data/manifest_consensus_matrix.json (snapshot per period).

Day 11 scope: LLM-side aggregation. Quant-side (13F factor exposure) consensus
is folded in Day 12-13 once factor_exposure.py is run on full holdings.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Any

from .letter_text_extract import list_cached_letters
from .manifest import (
    REPO_ROOT, atomic_write_json, manifest_path, read_jsonl,
)
from .oracle_kappa_pilot import (
    FACTORS, LABELS_5, LABEL_NUMERIC, LABEL_3CLASS,
    NOT_MENTIONED, _letter_id,
)


# Quarter mapping: pub_date 'YYYY-MM-DD' → 'YYYY-QN'.
def _to_quarter(iso_date: str | None) -> str | None:
    if not iso_date or len(iso_date) < 7:
        return None
    try:
        y = int(iso_date[:4])
        m = int(iso_date[5:7])
    except ValueError:
        return None
    q = (m - 1) // 3 + 1
    return f"{y}-Q{q}"


# Stratum tag per F1-4: A=2020-2022, B=2023-2024, C=2025+.
def _stratum(iso_date: str | None) -> str:
    if not iso_date or len(iso_date) < 4:
        return "unknown"
    try:
        y = int(iso_date[:4])
    except ValueError:
        return "unknown"
    if 2020 <= y <= 2022:
        return "A"
    if 2023 <= y <= 2024:
        return "B"
    if y >= 2025:
        return "C"
    return "pre_A"


# LLM-contamination control: letters dated >= 2025-08-01 are flagged
# (Opus 4.7 cutoff Jan 2026 would have seen the 2025 Aug unwind).
def _is_contamination_control(iso_date: str | None) -> bool:
    if not iso_date or len(iso_date) < 10:
        return False
    return iso_date >= "2025-08-01"


@dataclass
class FactorConsensusEntry:
    fund_short: str
    factor: str
    quarter: str
    stratum: str
    contamination_control: bool
    n_letters: int                    # letters from this fund in this quarter
    n_emit: int                       # letters where ≥1 vendor emitted a row for this factor
    majority_label: str               # most common label across (letter, vendor) votes
    label_distribution: dict[str, int]
    numeric_score: float              # mean of LABEL_NUMERIC over all (letter, vendor) votes
    n_votes: int                      # total (letter × vendor) votes for this (fund, factor, quarter)
    perfect_agreement_letters: int    # letters where all 3 vendors emitted same label
    pub_dates: list[str]              # for audit

    def to_dict(self) -> dict[str, Any]:
        return self.__dict__


def majority_label(labels: list[str]) -> tuple[str, dict[str, int]]:
    """Day 11 majority rule. Per LABELER_GUIDE §5:
    - Vote tie 1-1-1: → "neutral" (conservative downgrade).
    - 2-1: keep the 2-vote majority unless minority has veto-class effect.
    - All "not_mentioned": → "not_mentioned".
    """
    if not labels:
        return NOT_MENTIONED, {}
    ctr = Counter(labels)
    most_common = ctr.most_common()
    if len(most_common) == 1:
        return most_common[0][0], dict(ctr)
    top_label, top_count = most_common[0]
    if len(most_common) >= 2 and top_count == most_common[1][1]:
        # Tie at the top (e.g., 1-1-1 or 2-2). Conservative: "neutral".
        if all(c == 1 for _, c in most_common):
            return "neutral", dict(ctr)
        # 2-2 case (less common): pick the lexicographically-first label.
        return top_label, dict(ctr)
    return top_label, dict(ctr)


def build_consensus_entries() -> list[FactorConsensusEntry]:
    """Build per (fund, factor, quarter) consensus entries from
    manifest_classify.jsonl + cached letter pub_dates."""
    classify_recs = list(read_jsonl(manifest_path("classify", jsonl=True)))

    # Index pub_dates by letter_id via cached letters.
    letters = list_cached_letters()
    pub_by_lid: dict[str, str | None] = {}
    for l in letters:
        pub_by_lid[_letter_id(l)] = l.pub_date

    # Group: (fund_short, factor, quarter, stratum) → list of (vendor_label, letter_id)
    grouped: dict[tuple[str, str, str], dict[str, Any]] = {}
    for r in classify_recs:
        lid = r["letter_id"]
        fund = r["fund_short"]
        pub = pub_by_lid.get(lid)
        quarter = _to_quarter(pub) or "unknown"
        stratum = _stratum(pub)
        contamination = _is_contamination_control(pub)
        for row in r.get("rows", []):
            factor = row.get("factor")
            label = row.get("label")
            if factor not in FACTORS or label not in LABELS_5:
                continue
            key = (fund, factor, quarter)
            entry = grouped.setdefault(key, {
                "stratum": stratum,
                "contamination_control": contamination,
                "labels": [],
                "letters_seen": set(),
                "letter_emit": defaultdict(set),
                "pub_dates": set(),
            })
            entry["labels"].append(label)
            entry["letters_seen"].add(lid)
            entry["letter_emit"][lid].add(r.get("vendor_short", ""))
            if pub:
                entry["pub_dates"].add(pub)

    # Also count letters seen (regardless of emit) per (fund, quarter).
    letter_meta: dict[tuple[str, str], set[str]] = defaultdict(set)
    for r in classify_recs:
        lid = r["letter_id"]
        fund = r["fund_short"]
        pub = pub_by_lid.get(lid)
        quarter = _to_quarter(pub) or "unknown"
        letter_meta[(fund, quarter)].add(lid)

    entries: list[FactorConsensusEntry] = []
    for (fund, factor, quarter), data in grouped.items():
        labels = data["labels"]
        ml, dist = majority_label(labels)
        # Numeric score: mean of LABEL_NUMERIC across all (letter, vendor) votes.
        num_votes = [LABEL_NUMERIC.get(l, 0.0) for l in labels]
        numeric = sum(num_votes) / max(1, len(num_votes))
        # Perfect-agreement letters: letters where all 3 vendors emitted the same label.
        # We need to count letters where all of the vendor votes for that letter agreed.
        per_letter_labels: dict[str, list[str]] = defaultdict(list)
        for r in classify_recs:
            if r["fund_short"] != fund:
                continue
            pub = pub_by_lid.get(r["letter_id"])
            q = _to_quarter(pub) or "unknown"
            if q != quarter:
                continue
            for row in r.get("rows", []):
                if row.get("factor") == factor and row.get("label") in LABELS_5:
                    per_letter_labels[r["letter_id"]].append(row["label"])
        n_perfect = sum(
            1 for ll in per_letter_labels.values()
            if len(ll) >= 3 and len(set(ll)) == 1
        )
        entries.append(FactorConsensusEntry(
            fund_short=fund, factor=factor, quarter=quarter,
            stratum=data["stratum"],
            contamination_control=data["contamination_control"],
            n_letters=len(letter_meta.get((fund, quarter), set())),
            n_emit=len(data["letters_seen"]),
            majority_label=ml,
            label_distribution=dist,
            numeric_score=round(numeric, 4),
            n_votes=len(labels),
            perfect_agreement_letters=n_perfect,
            pub_dates=sorted(data["pub_dates"]),
        ))
    return entries


def build_nm_matrix(entries: list[FactorConsensusEntry]) -> dict[str, Any]:
    """Aggregate entries into N×M matrix per quarter.

    Returns:
        {
            "by_quarter": {
                "2025-Q3": {
                    "matrix": {fund: {factor: {majority_label, numeric_score, n_votes}}},
                    "fund_count": N,
                    "factor_coverage": {factor: n_funds},
                },
                ...
            },
            "all_funds": [...],
            "all_factors": [...],
        }
    """
    by_quarter: dict[str, dict[str, Any]] = {}
    all_funds: set[str] = set()
    for e in entries:
        all_funds.add(e.fund_short)
        q = by_quarter.setdefault(e.quarter, {"matrix": {}, "factor_coverage": Counter(), "stratum": e.stratum})
        fund_row = q["matrix"].setdefault(e.fund_short, {})
        fund_row[e.factor] = {
            "majority_label": e.majority_label,
            "numeric_score": e.numeric_score,
            "n_votes": e.n_votes,
            "perfect_agreement_letters": e.perfect_agreement_letters,
        }
        if e.majority_label != NOT_MENTIONED:
            q["factor_coverage"][e.factor] += 1

    for q in by_quarter.values():
        q["fund_count"] = len(q["matrix"])
        q["factor_coverage"] = dict(q["factor_coverage"])

    return {
        "by_quarter": by_quarter,
        "all_funds": sorted(all_funds),
        "all_factors": list(FACTORS),
        "n_quarters": len(by_quarter),
    }


def temporal_consistency_pearson(entries: list[FactorConsensusEntry]) -> dict[str, Any]:
    """Day 14 mid-checkpoint metric: temporal Pearson ρ on consecutive-quarter
    consensus per (fund, factor) pair.

    For each (fund, factor), build a time-series of numeric_score by quarter.
    Compute Pearson ρ between (numeric_score[t-1], numeric_score[t]) lag-1.
    Aggregate across all (fund, factor) pairs with ≥ 3 consecutive quarters.

    Per CLAUDE.md §3.1 Day 14: target ρ ≥ 0.3 (the LLM signal is at least
    weakly persistent quarter-to-quarter, NOT pure noise).
    """
    import statistics
    by_pair: dict[tuple[str, str], list[tuple[str, float]]] = defaultdict(list)
    for e in entries:
        by_pair[(e.fund_short, e.factor)].append((e.quarter, e.numeric_score))

    # Build (x, y) pairs: x = score[t-1], y = score[t]
    xs: list[float] = []
    ys: list[float] = []
    pair_count = 0
    for (fund, factor), series in by_pair.items():
        # Sort chronologically (quarter strings are ISO-ordered like "2024-Q3").
        series_sorted = sorted([(q, s) for q, s in series if q != "unknown"])
        if len(series_sorted) < 2:
            continue
        for i in range(1, len(series_sorted)):
            xs.append(series_sorted[i - 1][1])
            ys.append(series_sorted[i][1])
        pair_count += 1

    if len(xs) < 3:
        return {"pearson_rho": float("nan"), "n_observations": len(xs), "n_pairs": pair_count}

    try:
        rho = statistics.correlation(xs, ys)
    except (statistics.StatisticsError, ZeroDivisionError):
        rho = float("nan")
    return {
        "pearson_rho": round(rho, 4) if not (rho != rho) else None,
        "n_observations": len(xs),
        "n_pairs": pair_count,
        "x_var": round(statistics.pvariance(xs), 6) if len(xs) > 1 else 0.0,
        "y_var": round(statistics.pvariance(ys), 6) if len(ys) > 1 else 0.0,
    }


def cross_fund_consensus_pearson(entries: list[FactorConsensusEntry]) -> dict[str, Any]:
    """Day 14 mid-checkpoint metric: cross-fund Pearson ρ for the same (factor, quarter).

    For each quarter × factor, look at numeric_score across funds. Pairs of funds
    in the same quarter should correlate if there's a genuine common factor signal.

    This is a within-quarter, across-funds correlation — measures "do funds agree
    on this factor's stance at this point in time?"
    """
    import statistics
    # Group by (factor, quarter) → fund → score
    by_fq: dict[tuple[str, str], dict[str, float]] = defaultdict(dict)
    for e in entries:
        if e.quarter == "unknown":
            continue
        by_fq[(e.factor, e.quarter)][e.fund_short] = e.numeric_score

    # Find fund pairs and collect per-pair (score_a, score_b) when both report
    # in the same (factor, quarter).
    pair_scores: dict[tuple[str, str], list[tuple[float, float]]] = defaultdict(list)
    for (factor, quarter), fund_scores in by_fq.items():
        funds = sorted(fund_scores.keys())
        for i in range(len(funds)):
            for j in range(i + 1, len(funds)):
                pair_scores[(funds[i], funds[j])].append(
                    (fund_scores[funds[i]], fund_scores[funds[j]])
                )

    fund_pair_correlations: dict[str, dict[str, Any]] = {}
    all_xs: list[float] = []
    all_ys: list[float] = []
    for pair, vals in pair_scores.items():
        if len(vals) < 3:
            continue
        xs, ys = zip(*vals)
        all_xs.extend(xs)
        all_ys.extend(ys)
        try:
            rho = statistics.correlation(xs, ys)
        except (statistics.StatisticsError, ZeroDivisionError):
            rho = float("nan")
        fund_pair_correlations[f"{pair[0]}__{pair[1]}"] = {
            "n": len(vals),
            "pearson_rho": round(rho, 4) if not (rho != rho) else None,
        }

    if len(all_xs) >= 3:
        try:
            agg_rho = statistics.correlation(all_xs, all_ys)
        except (statistics.StatisticsError, ZeroDivisionError):
            agg_rho = float("nan")
    else:
        agg_rho = float("nan")
    return {
        "fund_pair_correlations": fund_pair_correlations,
        "aggregate_pearson_rho": round(agg_rho, 4) if not (agg_rho != agg_rho) else None,
        "n_observations": len(all_xs),
    }


def build() -> dict[str, Any]:
    entries = build_consensus_entries()
    matrix = build_nm_matrix(entries)
    temporal = temporal_consistency_pearson(entries)
    cross_fund = cross_fund_consensus_pearson(entries)
    snapshot = {
        "built_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "n_entries": len(entries),
        "matrix": matrix,
        "entries": [e.to_dict() for e in entries],
        "temporal_consistency_pearson": temporal,
        "cross_fund_consensus_pearson": cross_fund,
        "day14_mid_checkpoint_targets": {
            "temporal_pearson_threshold": 0.3,
            "temporal_pearson_pass": (
                temporal.get("pearson_rho") is not None
                and isinstance(temporal["pearson_rho"], (int, float))
                and temporal["pearson_rho"] >= 0.3
            ),
            "cross_fund_pearson_threshold": 0.3,
            "cross_fund_pearson_pass": (
                cross_fund.get("aggregate_pearson_rho") is not None
                and isinstance(cross_fund["aggregate_pearson_rho"], (int, float))
                and cross_fund["aggregate_pearson_rho"] >= 0.3
            ),
        },
    }
    atomic_write_json(manifest_path("consensus_matrix"), snapshot)
    return snapshot


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
        except (AttributeError, ValueError):
            pass
    p = argparse.ArgumentParser()
    p.add_argument("--show", action="store_true", help="Print summary after building")
    args = p.parse_args()
    snap = build()
    print(f"Built consensus matrix snapshot: {snap['n_entries']} entries")
    matrix = snap["matrix"]
    print(f"Quarters covered: {matrix['n_quarters']}")
    print(f"Funds: {matrix['all_funds']}")
    print(f"\n=== Day 14 mid-checkpoint metrics ===")
    t = snap["temporal_consistency_pearson"]
    print(f"Temporal consistency Pearson ρ (consecutive-quarter, per fund×factor):")
    print(f"  ρ = {t.get('pearson_rho')} | n_obs = {t['n_observations']} | n_pairs = {t['n_pairs']}")
    cf = snap["cross_fund_consensus_pearson"]
    print(f"Cross-fund consensus Pearson ρ (within-quarter, fund-pair):")
    print(f"  agg ρ = {cf.get('aggregate_pearson_rho')} | n_obs = {cf['n_observations']}")
    for pair, d in cf["fund_pair_correlations"].items():
        print(f"    {pair}: ρ={d['pearson_rho']} n={d['n']}")
    targets = snap["day14_mid_checkpoint_targets"]
    print(f"\nTargets (≥0.3): temporal {'PASS' if targets['temporal_pearson_pass'] else 'FAIL/NaN'}, "
          f"cross-fund {'PASS' if targets['cross_fund_pearson_pass'] else 'FAIL/NaN'}")
    if args.show:
        for q, qd in sorted(matrix["by_quarter"].items()):
            print(f"\n--- {q} (stratum={qd.get('stratum','?')}) ---")
            print(f"  Funds present: {qd['fund_count']}")
            print(f"  Factor coverage: {qd['factor_coverage']}")
            for fund, factors in sorted(qd["matrix"].items()):
                print(f"  {fund}:")
                for factor, cell in sorted(factors.items()):
                    print(f"    {factor}: {cell['majority_label']:14s} "
                          f"score={cell['numeric_score']:+.2f} "
                          f"votes={cell['n_votes']} "
                          f"perfect={cell['perfect_agreement_letters']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
