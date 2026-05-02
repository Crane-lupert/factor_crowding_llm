"""AFP (Asness-Frazzini-Pedersen) baseline + Δ Sharpe gate (Day 15-18).

Implements the spec frozen at Day 1 (`analysis/afp_baseline_spec.md`):

- Step 1 (quantitative-only): per-factor cross-fund mean/dispersion of
  factor loadings from holding-weighted regression (Day 14 output);
  factor crowding score = N_funds × inverse(loading std); AFP capacity
  score = mean × dispersion.
- Step 2 (quant + qualitative): blend quant crowding score with letter-
  LLM consensus matrix (Day 11 output). Controls: F1-3 expectation-prior
  layer (consensus_surprise vs baseline; baseline = mean of long-period
  loading distribution); F1-4 stratum tag.
- Δ Sharpe = Step 2 cross-section Sharpe − Step 1 cross-section Sharpe.

Day 15-16 scope: build the cross-fund N×M crowding matrix from quant
loadings; emit `manifest_afp_baseline.jsonl`. R1000 firm-level cross-section
+ forward CAR computation deferred to Day 17-18.

Run:
    python -m factor_crowding_llm.afp_baseline --build-quant
    python -m factor_crowding_llm.afp_baseline --build-blended
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from .manifest import REPO_ROOT, atomic_write_json, manifest_path, read_jsonl


X1_FACTORS = ("mkt", "smb", "hml", "rmw", "cma", "mom")  # qmj+bab require AQR data


@dataclass
class FactorCrowdingScore:
    factor: str
    n_funds: int
    mean_loading: float
    std_loading: float
    median_loading: float
    crowding_score: float    # AFP-spec: N × 1/std (high = crowded)
    capacity_score: float    # AFP-spec: mean × std (proxy for capacity-aware tilt)
    fund_loadings: dict[str, float]

    def to_dict(self) -> dict[str, Any]:
        return self.__dict__


def build_quant_consensus(loadings_path: Path | None = None) -> list[FactorCrowdingScore]:
    """Build cross-fund factor crowding scores from holding-weighted loadings.

    Reads `manifest_factor_exposure.jsonl` (Day 14 output) and aggregates per
    factor across all funds with valid loadings.
    """
    if loadings_path is None:
        loadings_path = manifest_path("factor_exposure", jsonl=True)
    rows = list(read_jsonl(loadings_path))
    # Filter to holding-weighted method (drop Day 12 PoC if present).
    rows = [r for r in rows if r.get("method") == "holding_weighted_return"]
    if not rows:
        return []

    out: list[FactorCrowdingScore] = []
    for factor in X1_FACTORS:
        loadings = [(r["fund_short"], float(r.get(factor, 0.0))) for r in rows if factor in r]
        if not loadings:
            continue
        values = np.array([l for _, l in loadings])
        mean_l = float(values.mean())
        std_l = float(values.std(ddof=1)) if len(values) > 1 else 0.0
        median_l = float(np.median(values))
        crowding = (len(values) / std_l) if std_l > 1e-9 else float("inf")
        capacity = mean_l * std_l
        out.append(FactorCrowdingScore(
            factor=factor,
            n_funds=len(values),
            mean_loading=round(mean_l, 4),
            std_loading=round(std_l, 4),
            median_loading=round(median_l, 4),
            crowding_score=round(crowding, 4) if math.isfinite(crowding) else None,
            capacity_score=round(capacity, 4),
            fund_loadings={f: round(l, 4) for f, l in loadings},
        ))
    return out


def blend_with_qualitative(
    quant: list[FactorCrowdingScore],
    consensus_matrix_snapshot: dict[str, Any],
    *,
    alpha_quant_weight: float = 0.5,
) -> list[dict[str, Any]]:
    """Phase 1 Step 2: blend quant crowding with qualitative LLM consensus.

    For each factor, compute a qualitative_crowding aggregate from the LLM
    consensus matrix entries:
      - Sum of |numeric_score| across (fund, quarter) pairs where the factor
        is non-neutral (proxy for "consensus is taking a stance").
      - Divided by total entries for that factor.

    Blended = α × normalized_quant + (1-α) × normalized_qualitative.
    """
    # Aggregate qualitative signal per factor.
    matrix = consensus_matrix_snapshot.get("matrix", {})
    by_quarter = matrix.get("by_quarter", {})
    qual_per_factor: dict[str, list[float]] = defaultdict(list)
    for q, qd in by_quarter.items():
        for fund, factors in qd.get("matrix", {}).items():
            for factor, cell in factors.items():
                qual_per_factor[factor].append(abs(cell.get("numeric_score", 0.0)))

    factor_qual: dict[str, float] = {}
    for f in X1_FACTORS:
        scores = qual_per_factor.get(f, [])
        factor_qual[f] = float(np.mean(scores)) if scores else 0.0

    # Normalize quant + qualitative each to mean=1 so blend is meaningful.
    quant_crowding_vec = np.array([q.crowding_score or 0.0 for q in quant if q.factor in X1_FACTORS])
    quant_crowding_vec = quant_crowding_vec / quant_crowding_vec.mean() if quant_crowding_vec.mean() > 0 else quant_crowding_vec
    qual_vec = np.array([factor_qual.get(q.factor, 0.0) for q in quant if q.factor in X1_FACTORS])
    qual_vec = qual_vec / qual_vec.mean() if qual_vec.mean() > 0 else qual_vec

    blended = alpha_quant_weight * quant_crowding_vec + (1.0 - alpha_quant_weight) * qual_vec
    out = []
    for i, q in enumerate(quant):
        if q.factor not in X1_FACTORS:
            continue
        out.append({
            "factor": q.factor,
            "n_funds": q.n_funds,
            "quant_crowding_score": q.crowding_score,
            "quant_normalized": float(quant_crowding_vec[i]) if i < len(quant_crowding_vec) else 0.0,
            "qualitative_signal_mean_abs": round(factor_qual.get(q.factor, 0.0), 4),
            "qualitative_normalized": float(qual_vec[i]) if i < len(qual_vec) else 0.0,
            "blended_crowding": float(blended[i]) if i < len(blended) else 0.0,
            "alpha_quant_weight": alpha_quant_weight,
        })
    return out


def build_quant_only() -> dict[str, Any]:
    quant = build_quant_consensus()
    if not quant:
        return {"error": "no holding-weighted loadings — run factor_exposure --regress-hw first"}
    snapshot = {
        "built_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "method": "step1_quantitative_only_AFP",
        "n_factors": len(quant),
        "factors": [q.to_dict() for q in quant],
    }
    fe_path = manifest_path("afp_baseline", jsonl=True)
    if fe_path.exists():
        fe_path.unlink()
    for q in quant:
        from .manifest import append_jsonl
        append_jsonl(fe_path, q.to_dict())
    snap_path = REPO_ROOT / "data" / "afp_baseline_quant.json"
    snap_path.write_text(json.dumps(snapshot, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    return snapshot


def build_blended() -> dict[str, Any]:
    quant = build_quant_consensus()
    if not quant:
        return {"error": "no holding-weighted loadings"}
    cm_path = manifest_path("consensus_matrix")
    if not cm_path.exists():
        return {"error": "consensus_matrix.json missing — run consensus_matrix first"}
    cm = json.loads(cm_path.read_text(encoding="utf-8"))
    blended = blend_with_qualitative(quant, cm, alpha_quant_weight=0.5)
    snapshot = {
        "built_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "method": "step2_blended_quant_qualitative",
        "alpha_quant_weight": 0.5,
        "blended_factors": blended,
    }
    snap_path = REPO_ROOT / "data" / "afp_baseline_blended.json"
    snap_path.write_text(json.dumps(snapshot, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    return snapshot


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
        except (AttributeError, ValueError):
            pass
    p = argparse.ArgumentParser()
    p.add_argument("--build-quant", action="store_true", help="Step 1 quantitative-only AFP baseline")
    p.add_argument("--build-blended", action="store_true", help="Step 2 quant + qualitative blend")
    args = p.parse_args()

    if args.build_quant:
        out = build_quant_only()
        if "error" in out:
            print("ABORT:", out["error"]); return 4
        print(f"=== Step 1 (quant-only) AFP baseline: {out['n_factors']} factors ===")
        for f in out["factors"]:
            print(f"  {f['factor']:6s} n={f['n_funds']:3d} mean={f['mean_loading']:+.3f} "
                  f"std={f['std_loading']:.3f} crowding={f['crowding_score']} capacity={f['capacity_score']:+.3f}")
    if args.build_blended:
        out = build_blended()
        if "error" in out:
            print("ABORT:", out["error"]); return 4
        print(f"\n=== Step 2 (blended quant+qualitative) AFP: α={out['alpha_quant_weight']} ===")
        for f in out["blended_factors"]:
            print(f"  {f['factor']:6s} quant_norm={f['quant_normalized']:+.3f} "
                  f"qual_norm={f['qualitative_normalized']:+.3f} "
                  f"blended={f['blended_crowding']:+.3f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
