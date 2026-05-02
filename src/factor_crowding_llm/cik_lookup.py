"""SEC EDGAR CIK resolver for fund names.

Direct httpx calls (Gate F lifted) to:
  https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&company=<name>&type=13F-HR&dateb=&owner=include&count=10

Parses the resulting HTML for matching CIK rows. Outputs a per-fund
resolution record to data/funds/top50_resolution.jsonl, then summarizes
verified mappings to data/funds/top50_validated.csv.

Heuristic: take the first row whose 'Company Name' shares a reasonable
substring overlap with the input. Records are flagged "ambiguous" if
multiple plausible matches; flagged "unverified" if no rows; flagged
"verified" if exactly-one-match or first-strong-match.

Day 2 deliverable per CLAUDE.md §2.1. Multi-entity sub-CIK rollup is
addressed by storing all matching CIKs in `all_cik_candidates`, with
`primary_cik` chosen by the heuristic. Day 3 manual review can adjust.
"""

from __future__ import annotations

import asyncio
import csv
import json
import re
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from .manifest import REPO_ROOT
from .sec_submissions_client import USER_AGENT


FUNDS_DIR = REPO_ROOT / "data" / "funds"
CANDIDATES_CSV = FUNDS_DIR / "top50_candidates.csv"
VALIDATED_CSV = FUNDS_DIR / "top50_validated.csv"
RESOLUTION_JSONL = FUNDS_DIR / "top50_resolution.jsonl"

EDGAR_BROWSE_URL = "https://www.sec.gov/cgi-bin/browse-edgar"


@dataclass
class CikCandidate:
    cik: str  # 10-digit padded
    company_name: str
    state: str = ""
    sic: str = ""

    def to_dict(self) -> dict[str, str]:
        return {"cik": self.cik, "company_name": self.company_name, "state": self.state, "sic": self.sic}


@dataclass
class FundResolution:
    fund_short: str
    expected_filer_full_name: str
    role: str
    letter_tier: str
    priority: int
    primary_cik: str = ""
    primary_company_name: str = ""
    all_cik_candidates: list[dict[str, str]] = field(default_factory=list)
    status: str = "unverified"  # verified | ambiguous | unverified | error
    error: str | None = None
    fetched_at: str = field(default_factory=lambda: time.strftime("%Y-%m-%dT%H:%M:%S%z"))

    def to_dict(self) -> dict[str, Any]:
        return {
            "fund_short": self.fund_short,
            "expected_filer_full_name": self.expected_filer_full_name,
            "role": self.role,
            "letter_tier": self.letter_tier,
            "priority": self.priority,
            "primary_cik": self.primary_cik,
            "primary_company_name": self.primary_company_name,
            "all_cik_candidates": self.all_cik_candidates,
            "status": self.status,
            "error": self.error,
            "fetched_at": self.fetched_at,
        }


# EDGAR returns one of three page shapes for `getcompany&company=<name>&type=13F-HR`:
#   (S) Single filer redirect: page shows `<span class="companyName">FOO LLC</span>`
#       and a filings table; the CIK appears as `CIK=NNNNNNNNNN` in many places.
#   (M) Multi-filer results: page shows a results table whose rows look like
#       <tr><td><a href="...CIK=NNNNN...">NNNNN</a></td><td>FOO LLC</td>
#           <td>STATE</td><td>SIC</td></tr>
#   (Z) No results: empty results region.
_SINGLE_FILER_NAME_RE = re.compile(r'<span class="companyName">([^<]+?)\s*(?:<|$)', re.IGNORECASE)
_SINGLE_FILER_CIK_RE = re.compile(r'CIK=(\d{10})')
# Multi-filer results-table row regex. The row format is:
#   <tr><td><a href="...CIK=NNNNNNNNNN...">NNNNNNNNNN</a></td>
#       <td>FOO LLC</td><td>STATE</td><td>SIC</td></tr>
_MULTI_FILER_ROW_RE = re.compile(
    r'<a href="[^"]*?CIK=(\d{10})[^"]*?"[^>]*>\s*\d+\s*</a>'
    r'\s*</td>\s*<td[^>]*>\s*([^<]+?)\s*</td>'
    r'(?:\s*<td[^>]*>\s*([^<]*?)\s*</td>)?'
    r'(?:\s*<td[^>]*>\s*([^<]*?)\s*</td>)?',
    re.DOTALL,
)


def _is_filings_form_token(s: str) -> bool:
    """Cells like '13F-HR', '13F-HR/A' are *form types* (filings table),
    not company names. Reject those when picking single-filer name."""
    s_up = s.strip().upper()
    return bool(re.match(r"^13F(-HR|-NT)?(/A)?$", s_up))


def parse_edgar_html(html: str) -> list[CikCandidate]:
    """Extract (CIK, company name, state, SIC) candidates from EDGAR getcompany HTML.

    Returns the single-filer match first if EDGAR auto-redirected to a single
    filer page; otherwise extracts the multi-result table rows.
    """
    out: list[CikCandidate] = []
    # (S) Single-filer page detection.
    m_name = _SINGLE_FILER_NAME_RE.search(html)
    if m_name:
        name = m_name.group(1).strip()
        if name and not _is_filings_form_token(name):
            # Pick the FIRST CIK in the HTML — it's invariably the filer's own CIK.
            m_cik = _SINGLE_FILER_CIK_RE.search(html)
            if m_cik:
                out.append(CikCandidate(cik=m_cik.group(1), company_name=name))
                return out
    # (M) Multi-filer results table.
    seen_ciks: set[str] = set()
    for m in _MULTI_FILER_ROW_RE.finditer(html):
        cik = m.group(1)
        if cik in seen_ciks:
            continue
        seen_ciks.add(cik)
        name = (m.group(2) or "").strip()
        state = (m.group(3) or "").strip()
        sic = (m.group(4) or "").strip()
        if name and not _is_filings_form_token(name):
            out.append(CikCandidate(cik=cik, company_name=name, state=state, sic=sic))
    return out


def _normalize_for_match(s: str) -> str:
    """Strip noise tokens, lower-case, collapse whitespace."""
    s = s.lower()
    for noise in [
        " llc", " l.l.c.", " lp", " l.p.", " ltd", " limited",
        " inc", " inc.", " corp", " corporation", " co.", " &", " and",
        " capital", " management", " advisors", " adviser", " investments",
        " investment", " group", " partners", " holdings", " associates",
    ]:
        s = s.replace(noise, " ")
    return re.sub(r"[^a-z0-9 ]", " ", s).strip()


def choose_primary(name_query: str, candidates: list[CikCandidate]) -> tuple[CikCandidate | None, str]:
    """Pick the primary CIK from candidates. Returns (chosen, status).

    Status semantics:
        verified     — single unique match (or top-scored with no tie)
        multi_entity — top score is shared by N candidates that share the
                       fund's distinctive prefix (parent + sub-entity rollup
                       case, e.g., "Davidson Kempner LLC + Davidson Kempner LP")
        ambiguous    — multiple candidates with NO clear winner and no shared prefix
        unverified   — zero candidates
    """
    if not candidates:
        return None, "unverified"
    nq = _normalize_for_match(name_query)
    nq_tokens = set(nq.split()) - {""}
    if not nq_tokens:
        return candidates[0], "ambiguous"
    scored: list[tuple[int, CikCandidate]] = []
    for c in candidates:
        nc = _normalize_for_match(c.company_name)
        nc_tokens = set(nc.split()) - {""}
        overlap = len(nq_tokens & nc_tokens)
        # Substring bonus.
        if nq in nc or nc.startswith(nq[: max(4, len(nq) // 2)]):
            overlap += 2
        scored.append((overlap, c))
    scored.sort(key=lambda x: x[0], reverse=True)
    if scored[0][0] == 0:
        return scored[0][1], "ambiguous"
    if len(candidates) == 1:
        return scored[0][1], "verified"
    # Tie at the top: detect multi-entity rollup. If the top-scored candidates
    # all share the fund's primary distinctive token (the longest non-stopword
    # query token), treat as multi_entity rollup, NOT ambiguous.
    top_score = scored[0][0]
    top_candidates = [c for s, c in scored if s == top_score]
    if len(top_candidates) >= 2:
        primary_token = max(nq_tokens, key=len) if nq_tokens else ""
        if primary_token and all(primary_token in _normalize_for_match(c.company_name) for c in top_candidates):
            # Same-fund sub-entities. Pick the first (usually the LLC parent).
            return scored[0][1], "multi_entity"
        return scored[0][1], "ambiguous"
    return scored[0][1], "verified"


async def fetch_one(
    client: httpx.AsyncClient, name: str, *, filing_type: str = "13F-HR"
) -> tuple[str, list[CikCandidate]]:
    params = {
        "action": "getcompany",
        "company": name,
        "type": filing_type,
        "dateb": "",
        "owner": "include",
        "count": "20",
    }
    headers = {"User-Agent": USER_AGENT, "Host": "www.sec.gov"}
    resp = await client.get(EDGAR_BROWSE_URL, params=params, headers=headers)
    resp.raise_for_status()
    return resp.text, parse_edgar_html(resp.text)


async def fetch_with_type_fallback(
    client: httpx.AsyncClient, name: str
) -> tuple[str, list[CikCandidate], str]:
    """Try 13F-HR first; if 0 results, fall back to any-type. Returns
    (html, candidates, filing_type_that_worked)."""
    html, cands = await fetch_one(client, name, filing_type="13F-HR")
    if cands:
        return html, cands, "13F-HR"
    html, cands = await fetch_one(client, name, filing_type="")
    if cands:
        return html, cands, "any"
    return html, [], "none"


# Manual overrides for funds whose SEC filer name diverges from the brand
# we use in the CSV. Keys are the `expected_filer_full_name` from the CSV;
# values are the EDGAR-search query strings that successfully return a 13F-HR
# (or, fallback, any) filing for the underlying investment-adviser entity.
_MANUAL_OVERRIDES: dict[str, list[str]] = {
    "Balyasny Asset Management": ["Balyasny Asset Management"],   # falls back to no-type
    "Capula Investment Management": ["Capula Management", "Capula"],
    "Squarepoint Capital": ["Squarepoint Ops", "Squarepoint"],
    "Quoniam Asset Management": ["Quoniam"],
    "Graham Global Investment Fund": ["Graham Global Capital", "Graham Global"],
}


def _name_variants(name: str) -> list[str]:
    """Generate fallback name variants for searching when the literal full name returns 0 results.

    Pattern: manual override → slash-split → suffix-strip → first-N-words.
    """
    if name in _MANUAL_OVERRIDES:
        # Manual overrides REPLACE the candidate list (these names are known
        # to fail the literal query).
        variants: list[str] = list(_MANUAL_OVERRIDES[name])
    else:
        variants = [name]
    # Slash-separated (e.g., "Man Group / Man AHL") → take both sides.
    if "/" in name:
        for piece in name.split("/"):
            piece = piece.strip()
            if piece and piece not in variants:
                variants.append(piece)
    # Strip noise suffix words.
    suffix_strip = (
        " Quantitative", " Investments", " Investment", " Group",
        " Investment Fund", " Asset Management", " Management", " Capital",
    )
    for suffix in suffix_strip:
        if name.endswith(suffix):
            short = name[: -len(suffix)].strip()
            if short and short not in variants:
                variants.append(short)
    # Take first two then first one word.
    parts = re.split(r"[\s,/]+", name)
    if len(parts) >= 2:
        first_two = " ".join(parts[:2]).strip()
        if first_two and first_two not in variants:
            variants.append(first_two)
    if parts:
        first_one = parts[0].strip()
        if first_one and first_one not in variants and len(first_one) >= 4:
            variants.append(first_one)
    return variants


async def resolve_all(rows: list[dict[str, str]], *, concurrency: int = 4) -> list[FundResolution]:
    """Run the full top-50 resolution. Polite concurrency=4 (SEC ~10 req/sec cap)."""
    sem = asyncio.Semaphore(concurrency)
    results: list[FundResolution] = []
    timeout = httpx.Timeout(30.0, connect=15.0, read=60.0)
    # Truncate the resolution log once at the start of each run.
    RESOLUTION_JSONL.parent.mkdir(parents=True, exist_ok=True)
    if RESOLUTION_JSONL.exists():
        RESOLUTION_JSONL.unlink()
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
        async def _go(row: dict[str, str]) -> FundResolution:
            r = FundResolution(
                fund_short=row["fund_short"],
                expected_filer_full_name=row["expected_filer_full_name"],
                role=row.get("role", ""),
                letter_tier=row.get("letter_tier", ""),
                priority=int(row.get("priority") or 9),
            )
            async with sem:
                try:
                    cands: list[CikCandidate] = []
                    matched_filing_type = "none"
                    matched_variant = ""
                    for variant in _name_variants(row["expected_filer_full_name"]):
                        _html, cands, matched_filing_type = await fetch_with_type_fallback(
                            client, variant
                        )
                        if cands:
                            matched_variant = variant
                            break
                    r.all_cik_candidates = [c.to_dict() for c in cands[:10]]
                    chosen, status = choose_primary(row["expected_filer_full_name"], cands)
                    r.status = status
                    if chosen is not None:
                        r.primary_cik = chosen.cik
                        r.primary_company_name = chosen.company_name
                    # Capture which variant + filing-type was the resolver hit, for audit.
                    r.error = (
                        None
                        if status in {"verified", "multi_entity"}
                        else f"matched_via=variant={matched_variant!r} filing_type={matched_filing_type}"
                    )
                except httpx.HTTPError as e:
                    r.status = "error"
                    r.error = f"{type(e).__name__}: {e}"
                except Exception as e:  # noqa: BLE001
                    r.status = "error"
                    r.error = f"{type(e).__name__}: {e}"
            return r
        tasks = [_go(row) for row in rows]
        for t in asyncio.as_completed(tasks):
            r = await t
            results.append(r)
            # Append-as-we-go so partial progress survives interruption.
            with RESOLUTION_JSONL.open("a", encoding="utf-8") as f:
                f.write(json.dumps(r.to_dict(), ensure_ascii=False, default=str) + "\n")
    # Preserve the input ordering for output.
    by_short = {r.fund_short: r for r in results}
    ordered = [by_short[row["fund_short"]] for row in rows if row["fund_short"] in by_short]
    return ordered


def load_candidates() -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    with CANDIDATES_CSV.open(encoding="utf-8") as f:
        for r in csv.DictReader(f):
            rows.append(r)
    return rows


def write_validated(results: list[FundResolution]) -> None:
    """Persist validated mapping to data/funds/top50_validated.csv."""
    VALIDATED_CSV.parent.mkdir(parents=True, exist_ok=True)
    with VALIDATED_CSV.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow([
            "fund_short", "expected_filer_full_name", "role", "letter_tier", "priority",
            "primary_cik", "primary_company_name", "status", "n_alt_candidates",
        ])
        for r in results:
            w.writerow([
                r.fund_short,
                r.expected_filer_full_name,
                r.role,
                r.letter_tier,
                r.priority,
                r.primary_cik,
                r.primary_company_name,
                r.status,
                max(0, len(r.all_cik_candidates) - 1),
            ])


async def count_13f_hr_recent(
    submissions_client: Any, cik: str, *, lookback_years: int = 5
) -> int:
    """Count 13F-HR filings in the recent submissions slice, filtered to the
    last `lookback_years` of period_of_report.

    For X1 Phase 0 trigger #3 (13F access ≥ 80% over 5y), a CIK that filed
    13F-HR in 2018 but not in 2021-2025 is effectively useless — even though
    the recent submissions JSON still mentions those old filings.

    Uses SecSubmissionsClient's caching layer so repeated calls are free.
    """
    from datetime import date, timedelta
    try:
        sub_json = await submissions_client.fetch_submissions(cik)
    except Exception:  # noqa: BLE001
        return 0
    recent = sub_json.get("filings", {}).get("recent", {})
    forms = recent.get("form", [])
    report_dates = recent.get("reportDate", [])
    cutoff = date.today() - timedelta(days=365 * lookback_years)
    n = 0
    for i, f in enumerate(forms):
        if not f.startswith("13F-HR"):
            continue
        if i >= len(report_dates):
            continue
        try:
            d = date.fromisoformat(report_dates[i])
        except ValueError:
            continue
        if d >= cutoff:
            n += 1
    return n


async def revalidate_top50(*, ratio_threshold: int = 1) -> dict[str, Any]:
    """For every fund in top50_validated.csv, check that primary_cik actually
    files 13F-HR (>= ratio_threshold filings). If 0:
        a) walk all_cik_candidates from the resolution log; promote first
           with > 0 13F-HR filings;
        b) if none, do a fresh EDGAR search without the 13F-HR type filter
           and walk those candidates;
        c) if still none, mark fund status = "no_13f_filer".

    Writes refined data/funds/top50_validated.csv (in place) and a side
    log data/funds/top50_revalidation.jsonl.
    """
    from .sec_submissions_client import SecSubmissionsClient

    # Read existing resolution records (carry all_cik_candidates).
    by_short_resolution: dict[str, dict[str, Any]] = {}
    if RESOLUTION_JSONL.exists():
        for line in RESOLUTION_JSONL.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            r = json.loads(line)
            by_short_resolution[r["fund_short"]] = r

    # Read validated.csv.
    rows: list[dict[str, str]] = []
    with VALIDATED_CSV.open(encoding="utf-8") as f:
        for r in csv.DictReader(f):
            rows.append(r)

    revalidation_log = FUNDS_DIR / "top50_revalidation.jsonl"
    if revalidation_log.exists():
        revalidation_log.unlink()

    summary = {"verified_filer": 0, "promoted": 0, "fresh_search_promoted": 0, "no_13f_filer": 0}

    timeout = httpx.Timeout(30.0, connect=15.0, read=60.0)
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as edgar_client:
        async with SecSubmissionsClient() as sub_client:
            for row in rows:
                fs = row["fund_short"]
                primary_cik = row.get("primary_cik", "")
                action = "kept"
                trace: list[dict[str, Any]] = []
                if primary_cik:
                    n_recent = await count_13f_hr_recent(sub_client, primary_cik)
                    trace.append({"step": "primary", "cik": primary_cik, "n_13f_hr": n_recent})
                    if n_recent >= ratio_threshold:
                        summary["verified_filer"] += 1
                    else:
                        # Walk candidates from resolution log.
                        res = by_short_resolution.get(fs, {})
                        for cand in res.get("all_cik_candidates", []):
                            cik2 = cand.get("cik", "")
                            if cik2 == primary_cik:
                                continue
                            n2 = await count_13f_hr_recent(sub_client, cik2)
                            trace.append({"step": "candidate", "cik": cik2, "n_13f_hr": n2, "name": cand.get("company_name")})
                            if n2 >= ratio_threshold:
                                row["primary_cik"] = cik2
                                row["primary_company_name"] = cand.get("company_name", "")
                                row["status"] = "verified"
                                summary["promoted"] += 1
                                action = "promoted_from_log"
                                break
                        else:
                            # Fresh EDGAR search WITHOUT 13F-HR filter; iterate.
                            # Promoted candidate MUST share the fund's distinctive token
                            # (longest non-stopword token from the expected_filer_full_name)
                            # to avoid mis-promotion (e.g., "Graham Global" -> "GRAHAM & DODD FUND").
                            full_name = row["expected_filer_full_name"]
                            full_name_norm = _normalize_for_match(full_name)
                            distinctive_tokens = [t for t in full_name_norm.split() if len(t) >= 4]
                            if not distinctive_tokens:
                                first = full_name.split()[0] if full_name.split() else ""
                                if first:
                                    distinctive_tokens = [first.lower()]
                            fresh_promoted = False
                            for variant in _name_variants(full_name):
                                _html, fresh = await fetch_one(edgar_client, variant, filing_type="")
                                for cand in fresh[:8]:
                                    cand_norm = _normalize_for_match(cand.company_name)
                                    # ALL distinctive tokens (>=4 chars) must appear in cand_norm.
                                    # Single-token funds (AQR) just need that token.
                                    if distinctive_tokens:
                                        if not all(t in cand_norm for t in distinctive_tokens):
                                            trace.append({"step": "fresh_skip", "variant": variant, "cik": cand.cik, "name": cand.company_name, "reason": "missing_distinctive_token"})
                                            continue
                                    n3 = await count_13f_hr_recent(sub_client, cand.cik)
                                    trace.append({"step": "fresh", "variant": variant, "cik": cand.cik, "n_13f_hr": n3, "name": cand.company_name})
                                    if n3 >= ratio_threshold:
                                        row["primary_cik"] = cand.cik
                                        row["primary_company_name"] = cand.company_name
                                        row["status"] = "verified"
                                        summary["fresh_search_promoted"] += 1
                                        action = "promoted_from_fresh_search"
                                        fresh_promoted = True
                                        break
                                if fresh_promoted:
                                    break
                            if not fresh_promoted:
                                row["status"] = "no_13f_filer"
                                summary["no_13f_filer"] += 1
                                action = "no_13f_filer"
                else:
                    row["status"] = "no_13f_filer"
                    summary["no_13f_filer"] += 1
                    action = "no_primary_cik"
                # Persist trace.
                with revalidation_log.open("a", encoding="utf-8") as f:
                    f.write(json.dumps({"fund_short": fs, "action": action, "trace": trace, "final_cik": row["primary_cik"]}, ensure_ascii=False, default=str) + "\n")

    # Write back validated.csv.
    with VALIDATED_CSV.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["fund_short", "expected_filer_full_name", "role", "letter_tier", "priority",
                    "primary_cik", "primary_company_name", "status", "n_alt_candidates"])
        for r in rows:
            w.writerow([r["fund_short"], r["expected_filer_full_name"], r["role"], r["letter_tier"],
                        r["priority"], r["primary_cik"], r["primary_company_name"], r["status"],
                        r.get("n_alt_candidates", "0")])
    summary["total"] = len(rows)
    return summary


def summarize(results: list[FundResolution]) -> dict[str, Any]:
    by_status: dict[str, int] = {}
    for r in results:
        by_status[r.status] = by_status.get(r.status, 0) + 1
    verified = by_status.get("verified", 0)
    multi_entity = by_status.get("multi_entity", 0)
    return {
        "total": len(results),
        "by_status": by_status,
        "verified": verified,
        "multi_entity": multi_entity,
        # Effective yield = verified + multi_entity (both have a primary_cik).
        "effective_verified": verified + multi_entity,
        "ambiguous": by_status.get("ambiguous", 0),
        "unverified": by_status.get("unverified", 0),
        "error": by_status.get("error", 0),
    }


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
        except (AttributeError, ValueError):
            pass
    rows = load_candidates()
    print(f"=== CIK lookup over {len(rows)} candidate funds ===")
    results = asyncio.run(resolve_all(rows))
    write_validated(results)
    summary = summarize(results)
    print(f"Total: {summary['total']}")
    print(f"  verified     : {summary['verified']}")
    print(f"  multi_entity : {summary['multi_entity']}  (verified-equivalent, parent+sub-entity rollup)")
    print(f"  ambiguous    : {summary['ambiguous']}")
    print(f"  unverified   : {summary['unverified']}")
    print(f"  error        : {summary['error']}")
    yield_pct = 100 * summary["effective_verified"] / summary["total"]
    print(
        f"Effective verified yield: {yield_pct:.1f}% "
        f"({summary['effective_verified']}/{summary['total']}; "
        f"target >= 95% per CLAUDE.md §2.1 Day 2)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
