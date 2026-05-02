"""Discover letter URLs from AQR / Bridgewater / Two Sigma index pages.

Day 4-5 deliverable. Crawls each Tier-A source's public-research index
page, extracts article/letter URLs, then hands them to
`letter_scraper.fetch_letter` for the actual sub-sample crawl.

Per Day 1 first-fetch dry-run, AQR + Two Sigma return HTTP 200 via direct
httpx; Bridgewater + Two Sigma may need curl_cffi Chrome 131 (D-q2.2 lesson).

Run:
    python -m factor_crowding_llm.letter_index_discover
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
from urllib.parse import urljoin, urlparse

import httpx

from .letter_scraper import SOURCES, n20_subsample_pilot
from .manifest import REPO_ROOT
from .sec_submissions_client import USER_AGENT


SEED_URLS_CSV = REPO_ROOT / "data" / "funds" / "letter_seed_urls.csv"
LETTER_INDEX_SUMMARY = REPO_ROOT / "data" / "letter_subsample_summary.json"


# Per-source URL filter: only links that look like ARTICLE-DETAIL pages
# (slug-after-section), not index/category/section pages.
#
# Day 5 fix: previous filters accepted AQR /Insights/Research (an index, no
# article slug) and Two Sigma HR articles ("if-walls-could-talk", "robotics"),
# producing 0-keyword letters that aren't usable for factor sentiment LLM
# labeling. Tightened filters require a non-empty slug after the section
# component AND, for Two Sigma, exclude obvious non-investment slugs.

# Day 7 revision — AQR oracle pilot focuses ONLY on Cliff's Perspectives
# (the actual investor-commentary section). The /Insights/Research/* papers
# turned out to be tax-strategy + working-paper content with very little
# factor-positioning text — Day 6 oracle κ pilot returned -0.066 with that
# corpus. Cliff's Perspectives are quarterly investor letters with factor
# stances; that's what the labeler is built for.
_AQR_SECTIONS = ("Perspectives", "Alternative-Thinking", "Articles", "Journal-Article", "Working-Paper", "Research")


def _aqr_filter(href: str) -> bool:
    if "/Insights/" not in href:
        return False
    for sec in _AQR_SECTIONS:
        prefix = f"/Insights/{sec}/"
        if prefix in href:
            tail = href.split(prefix, 1)[1].rstrip("/")
            if not tail:
                continue
            depth = tail.count("/")
            if depth <= 1:
                return True
    return False


def _aqr_perspectives_only_filter(href: str) -> bool:
    """Stricter Day 7 filter — only Cliff's Perspectives (factor-stance text)."""
    if "/Insights/Perspectives/" not in href:
        return False
    tail = href.split("/Insights/Perspectives/", 1)[1].rstrip("/")
    return bool(tail) and tail.count("/") <= 1


def _bridgewater_filter(href: str) -> bool:
    if "/research-and-insights/" not in href:
        return False
    tail = href.split("/research-and-insights/", 1)[1].rstrip("/")
    return bool(tail) and "/" not in tail  # slug-after-section only


# Two Sigma article slugs that are clearly NOT investment-research content.
# Heuristic: HR/recruiting/community/tech-blog patterns. These articles
# don't mention any X1 factor and would degrade Day 6 oracle pilot signal.
_TS_NONINVESTMENT_SLUG_HINTS = (
    "robotics", "first-robotics", "career", "internship", "diversity", "scholarship",
    "philanthropy", "hiring", "join-our-team", "summit", "campus", "students",
    "open-source", "engineering-blog", "code-to-competition", "walls-could-talk",
    "commitment-to", "in-the-news", "announcement", "we-re-",
    "office-hours", "over-coffee", "treating-data-as-code", "engineering-",
    "data-engineering", "interview-with", "qa-with", "tech-talk", "podcast",
    "spotlight", "people-of", "meet-our", "celebrating", "alumni",
)


def _two_sigma_filter(href: str) -> bool:
    if "/articles/" not in href:
        return ("/insights/article/" in href or "/insights/perspectives/" in href)
    # /articles/<slug>/ pattern.
    tail = href.split("/articles/", 1)[1].rstrip("/")
    if not tail or "/" in tail:
        return False
    slug_lower = tail.lower()
    if any(h in slug_lower for h in _TS_NONINVESTMENT_SLUG_HINTS):
        return False
    return True


SOURCE_FILTERS: dict[str, Any] = {
    "aqr": _aqr_filter,
    "bridgewater": _bridgewater_filter,
    "two_sigma": _two_sigma_filter,
}


# Sitemap fallback URL per source. Used when the index-page crawl yields
# 0 candidate URLs (e.g., SPA where articles aren't in the static HTML).
# Two Sigma's main index is JS-rendered; the WP sitemap exposes articles.
#
# Day 9 expansion: AQR + Bridgewater also have sitemaps. AQR's flat sitemap
# yields 855 URLs (vs ~15 from index page); Bridgewater's master sitemap
# nests sub-sitemaps by date — `is_sitemap_index=True` triggers recursive
# crawl.
SITEMAP_FALLBACK: dict[str, str] = {
    "two_sigma": "https://www.twosigma.com/articles-sitemap.xml",
    "aqr": "https://www.aqr.com/sitemap.xml",
    "bridgewater": "https://www.bridgewater.com/sitemap.xml",
}

# Sources whose sitemap is a sitemapindex (nested). Crawl recursively.
SITEMAP_INDEX_SOURCES = frozenset({"bridgewater"})


_LOC_RE = re.compile(r"<loc>([^<]+)</loc>", re.IGNORECASE)


def _extract_sitemap_urls(xml_text: str, source_filter: Any, max_urls: int = 30) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for m in _LOC_RE.finditer(xml_text):
        u = m.group(1).strip()
        if u in seen or not source_filter(u):
            continue
        seen.add(u)
        out.append(u)
        if len(out) >= max_urls:
            break
    return out


def _extract_all_sitemap_locs(xml_text: str) -> list[str]:
    """Extract all <loc> entries (used to walk a sitemap-index)."""
    return [m.group(1).strip() for m in _LOC_RE.finditer(xml_text)]


async def _expand_sitemap_index(
    client: httpx.AsyncClient, master_url: str, source_filter: Any,
    *, cf_first: bool, max_urls: int = 300,
) -> list[str]:
    """Walk a sitemap-index (Bridgewater pattern): master → sub-sitemaps →
    article URLs. Returns up to `max_urls` filtered article URLs."""
    status, master_text = await _fetch_index_html(client, master_url, cf_first=cf_first)
    if not master_text:
        return []
    sub_sitemap_urls = _extract_all_sitemap_locs(master_text)
    out: list[str] = []
    seen: set[str] = set()
    for sub_url in sub_sitemap_urls:
        if not sub_url.endswith(".xml"):
            continue
        sub_status, sub_text = await _fetch_index_html(client, sub_url, cf_first=cf_first)
        if not sub_text:
            continue
        for u in _extract_sitemap_urls(sub_text, source_filter, max_urls=max_urls * 2):
            if u in seen:
                continue
            seen.add(u)
            out.append(u)
            if len(out) >= max_urls:
                return out
    return out


_HREF_RE = re.compile(r'href=["\']([^"\']+)["\']', re.IGNORECASE)


async def _fetch_index_html(client: httpx.AsyncClient, url: str, *, cf_first: bool) -> tuple[int, str]:
    headers = {"User-Agent": USER_AGENT, "Accept": "text/html,*/*;q=0.8"}
    if cf_first:
        # Cloudflare-protected: skip httpx, go straight to curl_cffi.
        try:
            from curl_cffi import requests as cf_requests  # type: ignore
        except Exception:
            return 0, ""
        loop = asyncio.get_running_loop()
        def _go() -> Any:
            return cf_requests.get(url, impersonate="chrome131", headers={"User-Agent": USER_AGENT}, timeout=60)
        r = await loop.run_in_executor(None, _go)
        return int(r.status_code), (r.text or "")
    # httpx primary; if 403/non-HTML, fall back to curl_cffi.
    try:
        resp = await client.get(url, headers=headers)
        if resp.status_code in {403, 503} or "cloudflare" in (resp.text[:512].lower() if resp.text else ""):
            try:
                from curl_cffi import requests as cf_requests  # type: ignore
            except Exception:
                return resp.status_code, ""
            loop = asyncio.get_running_loop()
            def _go() -> Any:
                return cf_requests.get(url, impersonate="chrome131", headers={"User-Agent": USER_AGENT}, timeout=60)
            r = await loop.run_in_executor(None, _go)
            return int(r.status_code), (r.text or "")
        return resp.status_code, resp.text
    except Exception:
        return 0, ""


def _extract_article_urls(base_url: str, html: str, source_filter: Any, max_urls: int = 30) -> list[str]:
    """Extract distinct article-detail URLs from the index page HTML."""
    urls: list[str] = []
    seen: set[str] = set()
    for m in _HREF_RE.finditer(html):
        raw = m.group(1)
        if raw.startswith("javascript:") or raw.startswith("mailto:") or raw == "#":
            continue
        absolute = urljoin(base_url, raw)
        # Strip URL fragment + query for dedup.
        u = urlparse(absolute)
        clean = u._replace(fragment="", query="").geturl()
        if clean in seen:
            continue
        if not source_filter(clean):
            continue
        seen.add(clean)
        urls.append(clean)
        if len(urls) >= max_urls:
            break
    return urls


@dataclass
class IndexCrawl:
    fund: str
    base_url: str
    status: int
    n_urls: int
    urls: list[str] = field(default_factory=list)
    fetched_at: str = field(default_factory=lambda: time.strftime("%Y-%m-%dT%H:%M:%S%z"))


async def discover_all(*, sitemap_first: bool = False, max_urls_per_source: int = 300) -> list[IndexCrawl]:
    """Discover article URLs per source.

    Args:
        sitemap_first: when True (Day 9+ expansion), prefer sitemap over
            index-page crawl. AQR sitemap yields ~855 URLs vs ~15 from index;
            Bridgewater sitemap-index yields ~150-300 vs ~30 from index.
        max_urls_per_source: cap to keep dispatch budget manageable.
    """
    timeout = httpx.Timeout(60.0, connect=15.0, read=120.0)
    crawls: list[IndexCrawl] = []
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
        for fund, src in SOURCES.items():
            urls: list[str] = []
            status: int = 0
            if sitemap_first and fund in SITEMAP_FALLBACK:
                sm_url = SITEMAP_FALLBACK[fund]
                if fund in SITEMAP_INDEX_SOURCES:
                    urls = await _expand_sitemap_index(
                        client, sm_url, SOURCE_FILTERS[fund],
                        cf_first=src.cloudflare_likely, max_urls=max_urls_per_source,
                    )
                    status = 200 if urls else 0
                else:
                    sm_status, sm_text = await _fetch_index_html(client, sm_url, cf_first=src.cloudflare_likely)
                    if sm_text:
                        urls = _extract_sitemap_urls(sm_text, SOURCE_FILTERS[fund], max_urls=max_urls_per_source)
                        status = sm_status
            if not urls:
                # Fall back to index-page crawl.
                status, html = await _fetch_index_html(client, src.base_url, cf_first=src.cloudflare_likely)
                urls = _extract_article_urls(src.base_url, html, SOURCE_FILTERS[fund]) if html else []
                # Last-resort: sitemap fallback for SPA index pages.
                if not urls and fund in SITEMAP_FALLBACK:
                    sm_url = SITEMAP_FALLBACK[fund]
                    if fund in SITEMAP_INDEX_SOURCES:
                        urls = await _expand_sitemap_index(
                            client, sm_url, SOURCE_FILTERS[fund],
                            cf_first=src.cloudflare_likely, max_urls=max_urls_per_source,
                        )
                    else:
                        sm_status, sm_text = await _fetch_index_html(client, sm_url, cf_first=src.cloudflare_likely)
                        if sm_text:
                            urls = _extract_sitemap_urls(sm_text, SOURCE_FILTERS[fund], max_urls=max_urls_per_source)
                            status = sm_status
            crawls.append(IndexCrawl(fund=fund, base_url=src.base_url, status=status, n_urls=len(urls), urls=urls))
    return crawls


def _allocate_n20(crawls: list[IndexCrawl], n: int = 20) -> list[tuple[str, str, str]]:
    """Equal-share allocation across sources (Day 4 default)."""
    out: list[tuple[str, str, str]] = []
    per_source = max(1, n // max(1, len(crawls)))
    for c in crawls:
        for i, url in enumerate(c.urls[:per_source]):
            period = f"unknown_{i+1}"
            out.append((c.fund, period, url))
    if len(out) < n:
        for c in crawls:
            for i, url in enumerate(c.urls[per_source:per_source*2]):
                if len(out) >= n:
                    break
                out.append((c.fund, f"unknown_x{i+1}", url))
    return out[:n]


def _allocate_quality_weighted(crawls: list[IndexCrawl], n: int = 50) -> list[tuple[str, str, str]]:
    """Day 7 quality-weighted allocation. Take MORE per source first (so we
    have a candidate pool ≥ 2-3x the target), then the caller fetches all,
    scores by factor_kw density, and picks top-n.

    Returns broad pool of (fund, period_proxy, url) — caller is expected to
    fetch and rank.
    """
    out: list[tuple[str, str, str]] = []
    for c in crawls:
        for i, url in enumerate(c.urls[: max(n, 30)]):
            out.append((c.fund, f"unknown_{c.fund[:3]}_{i+1}", url))
    return out


def _persist_seed_csv(seeds: list[tuple[str, str, str]]) -> None:
    SEED_URLS_CSV.parent.mkdir(parents=True, exist_ok=True)
    with SEED_URLS_CSV.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["fund_short", "period_proxy", "url"])
        for fs, p, u in seeds:
            w.writerow([fs, p, u])


def main() -> int:
    import argparse
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
        except (AttributeError, ValueError):
            pass

    p = argparse.ArgumentParser()
    p.add_argument("--n", type=int, default=20)
    p.add_argument("--quality-weighted", action="store_true",
                   help="Day 7 mode: fetch a broad pool, score by factor_kw density, persist top-n")
    p.add_argument("--exclude-source", action="append", default=[],
                   help="Drop a source from discovery (e.g., --exclude-source two_sigma)")
    p.add_argument("--sitemap-first", action="store_true",
                   help="Day 9: prefer sitemap.xml over index-page crawl (massive expansion)")
    p.add_argument("--max-per-source", type=int, default=300,
                   help="Cap URLs per source (sitemap can return 800+ for AQR)")
    args = p.parse_args()

    print("=== Letter index discovery (AQR + Bridgewater + Two Sigma) ===")
    crawls = asyncio.run(discover_all(
        sitemap_first=args.sitemap_first, max_urls_per_source=args.max_per_source
    ))
    if args.exclude_source:
        crawls = [c for c in crawls if c.fund not in args.exclude_source]
        print(f"  (excluded sources: {args.exclude_source})")
    for c in crawls:
        print(f"  {c.fund:12s} status={c.status} found {c.n_urls:3d} candidate URLs")
        for u in c.urls[:3]:
            print(f"      - {u}")

    if args.quality_weighted:
        seeds = _allocate_quality_weighted(crawls, n=args.n)
        print(f"\nQuality-weighted broad pool: {len(seeds)} URLs (will fetch all + rank by factor_kw density)")
    else:
        seeds = _allocate_n20(crawls, n=args.n)
        print(f"\nAllocated n={len(seeds)} for sub-sample crawl:")
    by_fund: dict[str, int] = {}
    for fs, _, _ in seeds:
        by_fund[fs] = by_fund.get(fs, 0) + 1
    for fs, n in sorted(by_fund.items()):
        print(f"  {fs}: {n}")
    _persist_seed_csv(seeds)

    if not seeds:
        print("\nNo seeds discovered — abort.")
        return 4

    print(f"\n=== Letter scrape (n={len(seeds)}) ===")
    outcomes = asyncio.run(n20_subsample_pilot(seeds))
    pass_n = sum(1 for o in outcomes if o.pass_)
    print(f"Fetch pass: {pass_n}/{len(outcomes)} = {100*pass_n/max(1,len(outcomes)):.1f}%")
    by_layer: dict[str, int] = {}
    for o in outcomes:
        by_layer[o.layer] = by_layer.get(o.layer, 0) + 1
    print("Layer distribution:")
    for k, v in sorted(by_layer.items()):
        print(f"  {k:18s} : {v}")

    if args.quality_weighted:
        from .letter_text_extract import list_cached_letters
        letters = list_cached_letters()
        letters.sort(key=lambda l: (-l.factor_kw_hits, -l.char_count))
        top = letters[: args.n]
        print(f"\nTop-{args.n} by factor_kw density (quality-weighted picks for oracle pilot):")
        for l in top:
            print(f"  {l.fund_short:12s} chars={l.char_count:6d} kw={l.factor_kw_hits}")

    summary = {
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "n_seeds": len(seeds),
        "pass_count": pass_n,
        "yield_pct": round(100*pass_n/max(1,len(outcomes)), 1),
        "by_layer": by_layer,
        "by_fund_seed_count": by_fund,
        "discovery": [c.__dict__ for c in crawls],
        "quality_weighted": args.quality_weighted,
    }
    LETTER_INDEX_SUMMARY.write_text(
        json.dumps(summary, indent=2, ensure_ascii=False, default=str),
        encoding="utf-8",
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
