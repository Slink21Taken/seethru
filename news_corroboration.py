"""call_news_corroboration() -- "how many independent outlets are reporting this?"

Rewritten on top of the shared news pool (news_aggregator): ~60 outlets and
regulators are fetched concurrently and cached for ~5 minutes, so after the
first (warm-up) call a check is a pure in-memory lookup.  The old
cryptocurrency.cv path is gone (the API returns 404) and so is the sequential
4-feed loop.

Return shape (legacy keys unchanged -- orchestrate.py / score.py depend on them):

    {
      "found": bool,
      "corroborating_post_count": int,   # DISTINCT independent outlets (48 h)
      "sample_titles": [str, ...],       # up to 3
      # additive:
      "sources":  [outlet name, ...],
      "articles": [{"source", "title", "url", "published_at"}, ...],
      "community_mentions": int,         # HN / Lemmy posts (not counted as outlets)
      "feeds_checked": int, "feeds_failed": [str, ...],
    }

Matching is deliberately STRICT (known tickers need a cashtag / coin name /
unambiguous symbol; unknown short tickers need an uppercase or $cashtag
hit) so a fuzzy search hit can never inflate corroboration for an obscure or
scam token.  If every news source is unreachable and nothing is cached the
function raises, so the orchestrator marks the tool "unavailable" (neutral)
instead of reading "0 outlets" as evidence against the claim.
"""
from __future__ import annotations

import re
import time
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import datetime, timezone
from typing import Any

import news_aggregator as _agg
import news_fetch as _nf
import news_sources as _ns
from news_coins import expand_query, match_score

# How far back an item counts as "corroborating" -- a 3-day-old article
# shouldn't corroborate a claim posted in a Telegram channel an hour ago.
LOOKBACK_HOURS = 48
LOOKBACK_SECONDS = LOOKBACK_HOURS * 3600
# If the cached pool already shows this many independent outlets, skip the
# (network) query-driven recall step.
RECALL_SKIP_OUTLETS = 3
MAX_ARTICLES = 12


def _empty() -> dict[str, Any]:
    return {"found": False, "corroborating_post_count": 0, "sample_titles": [], "sources": [], "articles": [],
            "community_mentions": 0, "feeds_checked": 0, "feeds_failed": []}


def _shape(stories: list[dict], stats: dict) -> dict[str, Any]:
    """Collapse stories -> distinct independent outlets + newest articles."""
    outlets: dict[str, str] = {}      # outlet id -> name
    community: set[str] = set()
    arts: list[dict] = []
    seen_urls: set[str] = set()
    for s in stories:
        indep = set(s.get("independent_ids") or [])
        for a in s.get("articles", []):
            if a["region"] == "community":
                community.add(a["url"])
                continue
            if a["source_id"] in indep:
                outlets.setdefault(a["source_id"], a["source"])
                if a["url"] not in seen_urls:
                    seen_urls.add(a["url"])
                    arts.append({"source": a["source"], "title": a["title"], "url": a["url"],
                                 "published_at": a["published_at"]})
    arts.sort(key=lambda a: a["published_at"] or "", reverse=True)
    titles = []
    for s in stories:  # stories are already ranked (outlets x recency)
        if s["headline"] and s["headline"] not in titles and (set(s.get("independent_ids") or [])):
            titles.append(s["headline"])
        if len(titles) >= 3:
            break
    failed = [f["source"] for f in stats.get("sources_failed", [])]
    return {
        "found": len(outlets) > 0,
        "corroborating_post_count": len(outlets),
        "sample_titles": titles,
        "sources": sorted(outlets.values(), key=str.lower),
        "articles": arts[:MAX_ARTICLES],
        "community_mentions": len(community),
        "feeds_checked": int(stats.get("sources_checked", 0)),
        "feeds_failed": failed,
    }


def _custom_feeds(query: str, feeds: dict[str, str]) -> dict[str, Any]:
    """Legacy ``feeds={name: url}`` override: fetch just those RSS feeds."""
    spec = expand_query(query)
    if spec.is_empty:
        return _empty()
    cutoff = time.time() - LOOKBACK_SECONDS
    srcs = []
    for name, url in feeds.items():
        sid = re.sub(r"[^a-z0-9]+", "_", str(name).lower()).strip("_") or "feed"
        srcs.append(_ns.Source(id=f"custom_{sid}", name=str(name), kind="rss", region="global", url=str(url), parser="rss"))
    outlets: dict[str, str] = {}
    arts: list[dict] = []
    failed: list[str] = []
    with ThreadPoolExecutor(max_workers=min(8, max(1, len(srcs)))) as ex:
        futs = {ex.submit(_nf.fetch_source, s, force=True): s for s in srcs}
        done, pending = wait(futs, timeout=10.0)
        for f in done:
            s = futs[f]
            r = f.result()
            if r.error:
                failed.append(s.name)
                continue
            for a in r.articles:
                if a.published is not None and a.published.timestamp() < cutoff:
                    continue
                if match_score(spec, a.title, a.summary, list(a.tickers), list(a.title_tickers)) > 0:
                    outlets.setdefault(s.id, s.name)
                    arts.append({"source": s.name, "title": a.title, "url": a.url,
                                 "published_at": a.published.strftime("%Y-%m-%dT%H:%M:%SZ") if a.published else None})
        failed += [futs[f].name for f in pending]
    arts.sort(key=lambda a: a["published_at"] or "", reverse=True)
    titles: list[str] = []
    for a in arts:
        if a["title"] not in titles:
            titles.append(a["title"])
        if len(titles) >= 3:
            break
    return {"found": bool(outlets), "corroborating_post_count": len(outlets), "sample_titles": titles,
            "sources": sorted(outlets.values(), key=str.lower), "articles": arts[:MAX_ARTICLES], "community_mentions": 0,
            "feeds_checked": len(srcs), "feeds_failed": failed}


def call_news_corroboration(query: str, feeds: dict[str, str] | None = None) -> dict[str, Any]:
    """
    query: ticker, project name or short phrase to look for in the last 48 h.
    feeds: optional legacy override {name: rss_url}; when given only those
           feeds are consulted (no shared pool).

    Raises RuntimeError only when no news source could be reached at all and
    nothing is cached (so callers report "unavailable", not "0 corroboration").
    """
    q = (query or "").strip() if isinstance(query, str) else ""
    if not q:
        return _empty()
    if feeds:
        return _custom_feeds(q, feeds)

    res = _agg.search_articles(q, hours=LOOKBACK_HOURS, search=False)
    out = _shape(res["stories"], res["stats"])
    if out["corroborating_post_count"] < RECALL_SKIP_OUTLETS:
        # recall step: Google News / Bing for the query (one cheap request each)
        res2 = _agg.search_articles(q, hours=LOOKBACK_HOURS, search=True)
        out2 = _shape(res2["stories"], res2["stats"])
        if out2["corroborating_post_count"] >= out["corroborating_post_count"]:
            out, res = out2, res2
    stats = res["stats"]
    if (stats.get("sources_checked", 0) > 0 and stats.get("sources_ok", 0) == 0
            and not out["found"] and not stats.get("sources_stale")):
        raise RuntimeError("news sources unavailable")
    return out
