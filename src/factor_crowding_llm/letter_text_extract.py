"""Letter text extractor — strip HTML to plain text for LLM input.

Caches under data/cache/letter_text/<fund>/<period_hash>.txt so the LLM
input is reused across vendor calls + re-runs.

Day 6 helper for oracle κ pilot.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

from .manifest import REPO_ROOT


CACHE_TEXT_ROOT = REPO_ROOT / "data" / "cache" / "letter_text"


# Tags whose text content should be DROPPED entirely (script/style/svg/nav/footer).
_DROP_TAGS = (
    "script", "style", "noscript", "svg", "nav", "header", "footer", "form", "iframe",
    "aside", "menu", "object",
)
_DROP_RE = re.compile(
    r"<(" + "|".join(_DROP_TAGS) + r")\b[^>]*>.*?</\1>",
    re.IGNORECASE | re.DOTALL,
)
_TAG_RE = re.compile(r"<[^>]+>")
_ENT_RE = re.compile(r"&(?:#\d+|#x[0-9a-f]+|[a-zA-Z]+);")
_ENT_MAP = {
    "&nbsp;": " ", "&amp;": "&", "&quot;": '"', "&apos;": "'", "&lt;": "<", "&gt;": ">",
    "&#8217;": "'", "&#8220;": '"', "&#8221;": '"', "&#8211;": "-", "&#8212;": "—",
    "&#39;": "'", "&rsquo;": "'", "&lsquo;": "'", "&ldquo;": '"', "&rdquo;": '"',
    "&ndash;": "-", "&mdash;": "—", "&hellip;": "...",
}
_WS_RE = re.compile(r"[ \t ]+")
_NL_RE = re.compile(r"\n\s*\n+")


def _decode_entities(s: str) -> str:
    def _sub(m: re.Match[str]) -> str:
        e = m.group(0)
        if e in _ENT_MAP:
            return _ENT_MAP[e]
        if e.startswith("&#x") or e.startswith("&#X"):
            try:
                return chr(int(e[3:-1], 16))
            except (ValueError, OverflowError):
                return ""
        if e.startswith("&#"):
            try:
                return chr(int(e[2:-1]))
            except (ValueError, OverflowError):
                return ""
        return ""  # unknown named entity → drop
    return _ENT_RE.sub(_sub, s)


def html_to_plain_text(html: str) -> str:
    """Cheap HTML-to-text for letter content (no BS4 dependency)."""
    s = _DROP_RE.sub(" ", html)
    s = _TAG_RE.sub(" ", s)
    s = _decode_entities(s)
    # Normalize whitespace.
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    s = _WS_RE.sub(" ", s)
    s = _NL_RE.sub("\n\n", s)
    return s.strip()


# Day 8: publication-date extractor.
# Order of preference:
#   1) <meta property="article:published_time" content="...">
#   2) <meta name="DC.date" content="...">
#   3) <meta name="publishdate" content="...">
#   4) <time datetime="...">
#   5) JSON-LD: "datePublished":"..."
_DATE_PATTERNS = [
    re.compile(r'<meta\s+property=["\']article:published_time["\']\s+content=["\']([^"\']+)["\']', re.IGNORECASE),
    re.compile(r'<meta\s+name=["\']DC\.date["\']\s+content=["\']([^"\']+)["\']', re.IGNORECASE),
    re.compile(r'<meta\s+name=["\']publishdate["\']\s+content=["\']([^"\']+)["\']', re.IGNORECASE),
    re.compile(r'<meta\s+itemprop=["\']datePublished["\']\s+content=["\']([^"\']+)["\']', re.IGNORECASE),
    re.compile(r'<time[^>]+datetime=["\']([^"\']+)["\']', re.IGNORECASE),
    re.compile(r'"datePublished"\s*:\s*"([^"]+)"', re.IGNORECASE),
]
_YEAR_RE = re.compile(r"\b(20[12]\d)\b")


def extract_publication_date(html: str) -> str | None:
    """Extract publication date as ISO YYYY-MM-DD when possible. Returns
    None if no date found.

    Falls back to year-only ('YYYY-01-01') if only a year can be located.
    """
    for pat in _DATE_PATTERNS:
        m = pat.search(html)
        if m:
            raw = m.group(1).strip()
            # Try ISO parse: YYYY-MM-DD or YYYY-MM-DDTHH:MM:SSZ
            iso = raw[:10]
            if re.match(r"^\d{4}-\d{2}-\d{2}$", iso):
                return iso
    # Year-only fallback (best effort) — pick latest year mentioned.
    years = _YEAR_RE.findall(html[:50000])
    if years:
        return f"{max(years)}-01-01"
    return None


@dataclass
class ExtractedLetter:
    fund_short: str
    url: str
    period: str
    text: str
    char_count: int
    factor_kw_hits: int      # rough quality indicator
    cache_path: str
    pub_date: str | None = None  # Day 8 — extracted publication date (ISO)


def _factor_kw_count(text: str) -> int:
    """Count distinct factor-related keyword hits — quality signal."""
    kws = (
        "value", "momentum", "quality", "low-vol", "low volatility",
        "low vol", "factor", "spread", "alpha", "beta", "risk premia",
        "size factor", "smb", "hml", "qmj", "bab", "rmw", "cma",
        "defensive", "growth", "carry",
    )
    text_lower = text.lower()
    return sum(1 for k in kws if k in text_lower)


def extract_for_letter(fund: str, period: str, raw_html_path: Path) -> ExtractedLetter:
    """Extract plain text + metadata. Caches result for re-use."""
    text_hash = hashlib.sha256(raw_html_path.read_bytes()).hexdigest()[:16]
    cache_dir = CACHE_TEXT_ROOT / fund
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_path = cache_dir / f"{period}_{text_hash}.txt"
    pub_date_path = cache_path.with_suffix(".pubdate")
    raw_html = raw_html_path.read_text(encoding="utf-8", errors="replace")
    if cache_path.exists():
        text = cache_path.read_text(encoding="utf-8", errors="replace")
    else:
        text = html_to_plain_text(raw_html)
        cache_path.write_text(text, encoding="utf-8")
    if pub_date_path.exists():
        pub_date = pub_date_path.read_text(encoding="utf-8", errors="replace").strip() or None
    else:
        pub_date = extract_publication_date(raw_html)
        pub_date_path.write_text(pub_date or "", encoding="utf-8")
    return ExtractedLetter(
        fund_short=fund,
        url="",
        period=period,
        text=text,
        char_count=len(text),
        factor_kw_hits=_factor_kw_count(text),
        cache_path=str(cache_path),
        pub_date=pub_date,
    )


def list_cached_letters() -> list[ExtractedLetter]:
    """Walk data/raw/letter/<fund>/*.html → extract all cached letters."""
    raw_root = REPO_ROOT / "data" / "raw" / "letter"
    if not raw_root.exists():
        return []
    out: list[ExtractedLetter] = []
    for fund_dir in sorted(raw_root.iterdir()):
        if not fund_dir.is_dir():
            continue
        for html_path in sorted(fund_dir.glob("*.html")):
            # filename pattern: <period>_<hash>.html
            stem = html_path.stem
            period = stem.split("_")[0] if "_" in stem else "unknown"
            ext = extract_for_letter(fund_dir.name, period, html_path)
            out.append(ext)
    return out


if __name__ == "__main__":
    import sys
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
        except (AttributeError, ValueError):
            pass
    letters = list_cached_letters()
    print(f"Extracted {len(letters)} letters:")
    for l in letters:
        pd = l.pub_date or "no_date"
        print(f"  {l.fund_short:12s} pub={pd:12s} chars={l.char_count:6d} factor_kw={l.factor_kw_hits}")
    have_date = sum(1 for l in letters if l.pub_date)
    print(f"\nPublication date extracted: {have_date}/{len(letters)} = {100*have_date/max(1,len(letters)):.1f}%")
