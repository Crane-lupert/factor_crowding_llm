"""Atomic manifest helpers for resumable batch pipelines.

JSON snapshot writes (atomic_write_json) for state files, JSONL append
(append_jsonl) for per-record progress. Both guarded by FileLock so
4 sibling-repo processes can coexist on the same manifest.

Lifted from C2 (uspto_office_action_llm) Day 1 pattern with X1-specific
manifest keys per CLAUDE.md §4.
"""

from __future__ import annotations

import json
import os
import time
import uuid
from pathlib import Path
from typing import Any, Iterator

from filelock import FileLock

REPO_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = REPO_ROOT / "data"
DEFAULT_LOCK_TIMEOUT_SEC = 30


def _atomic_replace(tmp: Path, final: Path) -> None:
    last_exc: BaseException | None = None
    for delay in (0.0, 0.05, 0.1, 0.2, 0.4, 0.8):
        if delay:
            time.sleep(delay)
        try:
            os.replace(tmp, final)
            return
        except PermissionError as e:
            last_exc = e
    raise last_exc  # type: ignore[misc]


def _unique_tmp(p: Path) -> Path:
    return p.with_suffix(p.suffix + f".tmp.{os.getpid()}.{uuid.uuid4().hex[:8]}")


def _lock_path(p: Path) -> Path:
    return p.with_suffix(p.suffix + ".lock")


def atomic_write_json(path: str | Path, obj: Any, *, indent: int = 2) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    lock = FileLock(str(_lock_path(p)), timeout=DEFAULT_LOCK_TIMEOUT_SEC)
    tmp = _unique_tmp(p)
    with lock:
        try:
            tmp.write_text(
                json.dumps(obj, indent=indent, ensure_ascii=False, default=str),
                encoding="utf-8",
            )
            _atomic_replace(tmp, p)
        except BaseException:
            try:
                tmp.unlink(missing_ok=True)
            except Exception:
                pass
            raise


def read_json(path: str | Path, default: Any = None) -> Any:
    p = Path(path)
    if not p.exists():
        return default
    return json.loads(p.read_text(encoding="utf-8"))


def append_jsonl(path: str | Path, record: dict) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(record, ensure_ascii=False, default=str) + "\n"
    lock = FileLock(str(_lock_path(p)), timeout=DEFAULT_LOCK_TIMEOUT_SEC)
    with lock:
        with p.open("a", encoding="utf-8") as f:
            f.write(line)


def read_jsonl(path: str | Path) -> Iterator[dict]:
    p = Path(path)
    if not p.exists():
        return
    with p.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                yield json.loads(line)


# Per CLAUDE.md §4, X1 manifest keys.
MANIFEST_KEYS = (
    "global",
    "first_fetch",          # Day 1 5-endpoint dry-run, X1 trigger #1
    "letter_scrape",        # AQR / Bridgewater / Two Sigma per (fund, period, layer)
    "13f_fetch",            # 13F SEC EDGAR submissions API per (fund, quarter, accession)
    "13f_holdings",         # Day 5 — per-holding row from infotable.xml
    "factor_exposure",      # per (fund, quarter, factor) loading
    "classify",             # 3-vendor LLM ensemble request_id / response / cost
    "consensus_matrix",     # N fund x M factor cross-fund consensus snapshot
    "oracle_kappa",         # n=20 oracle 3-vendor Fleiss kappa
    "afp_baseline",         # Asness-Frazzini-Pedersen quantitative baseline replication
    "2025_unwind_retroactive",  # factor-by-factor R-squared + lag analysis
    "car",                  # forward CAR per (firm, quarter, horizon)
    "dryrun_n10",           # n=10 full-pipeline dry-run, Day 6-7
)


def manifest_path(key: str, *, jsonl: bool = False) -> Path:
    if key not in MANIFEST_KEYS:
        raise ValueError(f"Unknown manifest key: {key}. Allowed: {MANIFEST_KEYS}")
    suffix = "jsonl" if jsonl else "json"
    return DATA_DIR / f"manifest_{key}.{suffix}"


def init_global(*, phase: str = "phase0", day: int = 1, current_task: str = "day1_first_fetch") -> dict:
    """Bootstrap data/manifest_global.json. Called by resume.py if missing."""
    obj = {
        "project": "factor_crowding_llm",
        "phase": phase,
        "day": day,
        "current_task": current_task,
        "last_synced": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "daemon_free": True,
        "gate_f_lifted": True,
        "sec_submissions_api_direct_allowed": True,
        "openrouter_client_id": "factor_crowding_llm",
        "openrouter_cap_usd": 30,
        "phase0_cap_usd": 8,
        "resumable_path": None,
    }
    atomic_write_json(manifest_path("global"), obj)
    return obj


def update_global(**kwargs: Any) -> dict:
    g = read_json(manifest_path("global"), default=None)
    if g is None:
        g = init_global()
    g.update(kwargs)
    g["last_synced"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    atomic_write_json(manifest_path("global"), g)
    return g
