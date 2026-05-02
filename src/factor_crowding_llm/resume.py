"""Resume entry. CLAUDE.md §4 mandate.

Reads data/manifest_global.json, prints Gate F (lifted) status, manifest
summary, per-step progress, and the next undone task. Run as:

    python -m factor_crowding_llm.resume

Read-only — operators decide which task to advance.
"""

from __future__ import annotations

import sys
from pathlib import Path

from .daemon_free_check import GateFViolation, verify_all
from .manifest import (
    DATA_DIR,
    MANIFEST_KEYS,
    init_global,
    manifest_path,
    read_json,
    read_jsonl,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def _fmt_status(label: str, ok: bool, detail: str = "") -> str:
    mark = "OK" if ok else "..."
    return f"  [{mark}] {label}{(' - ' + detail) if detail else ''}"


def _gate_f_lifted() -> tuple[bool, str]:
    try:
        verify_all()
        return True, "settings.json marker + no daemon imports"
    except GateFViolation as e:
        return False, f"VIOLATION: {e}"


def _manifest_summary() -> list[str]:
    out: list[str] = []
    g = read_json(manifest_path("global"), default=None)
    if g is None:
        out.append("  global: NOT INITIALIZED (run Day 1 task #2 init)")
        return out
    out.append(f"  global.project = {g.get('project')}")
    out.append(f"  global.phase = {g.get('phase')}")
    out.append(f"  global.day = {g.get('day')}")
    out.append(f"  global.current_task = {g.get('current_task')}")
    out.append(f"  global.last_synced = {g.get('last_synced')}")
    out.append(f"  global.daemon_free = {g.get('daemon_free')}")
    out.append(f"  global.gate_f_lifted = {g.get('gate_f_lifted')}")
    out.append(f"  global.openrouter_cap_usd = {g.get('openrouter_cap_usd')}")
    return out


def _per_step_progress() -> list[str]:
    out: list[str] = []
    for key in MANIFEST_KEYS:
        if key == "global":
            continue
        # All progress manifests are JSONL except oracle_kappa / consensus_matrix /
        # 2025_unwind_retroactive / dryrun_n10 which are snapshot JSONs.
        is_jsonl_key = key in {
            "first_fetch", "letter_scrape", "13f_fetch", "13f_holdings",
            "factor_exposure", "classify", "afp_baseline", "car",
        }
        p = manifest_path(key, jsonl=is_jsonl_key)
        if not p.exists():
            out.append(f"  {key}: empty")
            continue
        if is_jsonl_key:
            n = sum(1 for _ in read_jsonl(p))
            out.append(f"  {key}: {n} records (jsonl)")
        else:
            obj = read_json(p, default={})
            out.append(f"  {key}: snapshot ({len(obj) if isinstance(obj, dict) else 'list'} keys)")
    return out


def _next_action_hint(g: dict | None) -> str:
    if g is None:
        return "  -> run Day 1 task #2: bootstrap manifest_global.json (init_global())"
    hint = f"  -> Day {g.get('day')} : {g.get('current_task')}"
    if g.get("resumable_path"):
        hint += f"\n  -> see {g['resumable_path']} for handoff notes"
    return hint


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
        except (AttributeError, ValueError):
            pass

    print(f"=== factor_crowding_llm resume @ {REPO_ROOT} ===\n")

    print("[Gate F lifted check]")
    ok, detail = _gate_f_lifted()
    print(_fmt_status("gate-f-lifted", ok, detail))
    if not ok:
        print("\nABORT: Gate F lifted check failed. Verify .claude/settings.json `_note_gate_f_lifted`.")
        return 2
    print()

    print("[Manifest global]")
    g = read_json(manifest_path("global"), default=None)
    if g is None:
        print("  bootstrapping manifest_global.json ...")
        g = init_global()
    for line in _manifest_summary():
        print(line)
    print()

    print("[Per-step progress]")
    for line in _per_step_progress():
        print(line)
    print()

    print("[Next action]")
    print(_next_action_hint(g))

    return 0


if __name__ == "__main__":
    sys.exit(main())
