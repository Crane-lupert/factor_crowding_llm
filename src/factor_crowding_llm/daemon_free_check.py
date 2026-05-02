"""Gate F (lifted 2026-04-28) verification — X1-specific.

Per portfolio-research-rules.md, Gate F has been LIFTED for X1:
- DIRECT httpx calls to data.sec.gov submissions API are ALLOWED.
- The MCP-style SEC daemon (mcp__sec_*, mcp__edgar_*) is still avoided.
- shared_utils.sec_client (cache-or-queue daemon API) is still avoided.

This module asserts at runtime that:
- .claude/settings.json carries a `_note_gate_f_lifted` marker (M1
  pattern reuse — see usaspending_contract_llm/.claude/settings.json).
- No `shared_utils.sec_client` import leaked into our package
  (we use direct httpx in src/factor_crowding_llm/sec_submissions_client.py instead).
- No `mcp__sec_*` / `mcp__edgar_*` reference appears in package source.

Failure raises GateFViolation. Used in resume.py + Day 1 onboarding.
"""

from __future__ import annotations

import json
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


class GateFViolation(RuntimeError):
    pass


def assert_gate_f_lifted_note() -> None:
    """settings.json must carry a `_note_gate_f_lifted` marker so future
    sessions know the deny rule was intentionally relaxed for X1."""
    p = REPO_ROOT / ".claude" / "settings.json"
    if not p.exists():
        raise GateFViolation(f"missing {p}")
    cfg = json.loads(p.read_text(encoding="utf-8"))
    perms = cfg.get("permissions", {})
    allow = perms.get("allow", [])
    note = next((x for x in allow if isinstance(x, dict) and "_note_gate_f_lifted" in x), None)
    top_note = cfg.get("_note_gate_f_lifted")
    if note is None and top_note is None:
        raise GateFViolation(
            "settings.json missing `_note_gate_f_lifted` marker. "
            "Per CLAUDE.md §1 rule 5, X1 must mirror M1 pattern."
        )


def assert_no_daemon_imports() -> None:
    """No SEC daemon client / mcp__sec_* references inside our package source.

    X1 uses direct httpx submissions API (sec_submissions_client.py),
    NOT the cache-or-queue daemon (shared_utils.sec_client).

    AST-based: only flags actual imports and attribute references, not
    docstring or comment mentions (which legitimately describe what we
    explicitly avoid).
    """
    import ast
    import re

    pkg_dir = REPO_ROOT / "src" / "factor_crowding_llm"
    # Forbidden import paths (module dot-paths).
    forbidden_imports = {
        "shared_utils.sec_client",
    }
    # Forbidden identifier prefixes that should NEVER appear in code-position
    # tokens (function calls, attribute names, identifiers). Detected via
    # regex on a comment-stripped line, not via raw substring scan.
    forbidden_id_prefixes = (
        "mcp__sec_",
        "mcp__edgar_",
    )
    # Forbidden filesystem path tokens (string literals). The daemon cache
    # root is OK to mention in prose but should not appear as a path() arg.
    # We only flag if it shows up inside a Path(...) / open(...) call.
    hits: list[tuple[Path, str]] = []

    for py in pkg_dir.rglob("*.py"):
        if py.name == "daemon_free_check.py":
            continue
        text = py.read_text(encoding="utf-8")
        try:
            tree = ast.parse(text)
        except SyntaxError as e:
            raise GateFViolation(f"unparseable: {py}: {e}") from e
        # 1) Check imports.
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name in forbidden_imports or any(alias.name.startswith(p) for p in forbidden_imports):
                        hits.append((py, f"import {alias.name}"))
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                if mod in forbidden_imports or any(mod.startswith(p + ".") for p in forbidden_imports):
                    hits.append((py, f"from {mod} import ..."))
        # 2) Strip comments + docstrings before regex check for forbidden_id_prefixes.
        lines = []
        for line in text.splitlines():
            # Drop comments (after #).
            no_comment = re.sub(r"#.*$", "", line)
            lines.append(no_comment)
        # Strip docstrings: walk top-level Module / FunctionDef / ClassDef
        # and remove their string-constant first-statement spans.
        # Simpler: re-render with ast but exclude Constant strings entirely
        # by collecting line ranges. Then check id-prefixes outside those.
        doc_ranges: list[tuple[int, int]] = []
        for node in ast.walk(tree):
            if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                body = getattr(node, "body", [])
                if body and isinstance(body[0], ast.Expr) and isinstance(getattr(body[0], "value", None), ast.Constant) and isinstance(body[0].value.value, str):
                    s = body[0]
                    doc_ranges.append((s.lineno - 1, getattr(s, "end_lineno", s.lineno) - 1))
        masked = list(lines)
        for s, e in doc_ranges:
            for i in range(s, min(e + 1, len(masked))):
                masked[i] = ""
        joined = "\n".join(masked)
        # Strip any remaining string literals (regex approach for triple/single/double quoted).
        for pat in (r"\"\"\".*?\"\"\"", r"'''.*?'''", r"\"[^\"\n]*\"", r"'[^'\n]*'"):
            joined = re.sub(pat, "", joined, flags=re.DOTALL)
        for prefix in forbidden_id_prefixes:
            if re.search(rf"\b{re.escape(prefix)}\w*", joined):
                hits.append((py, f"identifier ref: {prefix}*"))
    if hits:
        raise GateFViolation(f"SEC daemon coupling detected: {hits}")


def verify_all() -> None:
    assert_gate_f_lifted_note()
    assert_no_daemon_imports()


if __name__ == "__main__":
    import sys
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
        except (AttributeError, ValueError):
            pass
    verify_all()
    print("Gate F (lifted) check OK — direct httpx to data.sec.gov allowed; daemon/mcp not referenced.")
