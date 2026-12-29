"""Seethru news engine -- aggregation, clustering and ranking.

Public API (see API_CONTRACT.md section 1):

    aggregate_news(query=None, *, hours=72, max_stories=30, category=None, refresh=False) -> dict
    list_sources() -> list[dict]

Additive helpers: ``prewarm()`` and ``search_articles()`` (used by
news_corroboration).  ``aggregate_news`` never raises: failures are reported in
``stats``.  Sources are fetched concurrently (news_fetch) and cached per source
(5 to 30 min, see news_sources.refresh_factor) and per query (~5 min); stale
copies are kept for up to 6 h and served when a source errors.  A fetch that is
not finished when the wave stops waiting is never thrown away: it ends in the
background, lands in the cache, and is reported as pending, not as failed.
Stories are clustered by title similarity so ``source_count`` counts
DISTINCT outlets, and ranked by outlet count blended with recency.
"""
from __future__ import annotations

import copy
import hashlib
import logging
import math
import threading
import time
from collections import Counter, OrderedDict
from concurrent.futures import Future, ThreadPoolExecutor, wait
from datetime import datetime, timezone

import news_fetch as nf
import news_sources as ns
from news_coins import PRIMARY_NAME, QuerySpec, encode_query_param, expand_query, match_score
from news_text import (CATEGORIES, blend_sentiment, event_key, iso_z, passes_gate, recency_weight, same_text, subject_region, themes_of,
                       title_similarity, title_tokens, truncate)

log = logging.getLogger("sentinel.news")

CACHE_TTL = 300.0            # seconds a source / result is "fresh"
STALE_MAX = 6 * 3600.0       # how long stale data may still be served on error
GLOBAL_DEADLINE = 12.0       # seconds one aggregation wave waits for its sources
MARKET_WAIT = 6.0              # header prices: wait this long for CoinGecko, then use the fallback
THIN_DEADLINE = 18.0         # ... and while fewer than THIN_SHARE of them are in (a cold start on a slow host)
THIN_SHARE = 0.8
PATIENT_DEADLINE = 40.0      # the News page and the start-up warm-up have no 30 s limit of their own: they wait longer, until
PATIENT_SHARE = 0.95         # nearly every source is in, so that a cold start shows full coverage without a reload
PARTIAL_TTL = 10.0           # a result built while sources were still loading is rebuilt after this many seconds
MIN_REFRESH_S = 120.0        # the refresh button never asks an outlet again within this time
SLOW_GRACE = 1.5             # extra seconds granted to slow best-effort sources (GDELT)
WIDEN_HOURS = 336            # queries with < MIN_QUERY_STORIES results retry on a 14-day window
MIN_QUERY_STORIES = 5
MAX_ENGINE_ONLY_PER_OUTLET = 1
MAX_SRC_CACHE = 400
MAX_RESULT_CACHE = 64
CLUSTER_THRESHOLD = 0.5
CLUSTER_WINDOW_H = 36.0
_UTC = timezone.utc

# Few workers on purpose: 24 at once on 0.1 CPU starved each other until healthy outlets "timed out". Google News has its own
# small pool so that its dozen searches (spaced 1.5 s apart, see news_fetch) do not block the outlets; a visitor's own search
# skips that queue. Slow GDELT is kept apart too.
_POOL = ThreadPoolExecutor(max_workers=8, thread_name_prefix="news-fetch")
_GNEWS_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="news-gnews")
_SLOW_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="news-slow")
_LAST_TRIED: dict[str, float] = {}       # source id -> when a wave last submitted it (queue rotation)
_CACHE_LOCK = threading.RLock()
_SRC_CACHE: "OrderedDict[tuple, nf.FetchResult]" = OrderedDict()
_RESULT_CACHE: "OrderedDict[tuple, dict]" = OrderedDict()
_LAST_GOOD: "OrderedDict[tuple, dict]" = OrderedDict()
_FLIGHT_LOCK = threading.Lock()
_FLIGHT: dict[tuple, threading.Lock] = {}

_QUERY_TRUSTED = {s.id for s in ns.SOURCES if s.query and s.trusted_search}


def clear_caches() -> None:
    """Drop every in-process cache (tests / admin)."""
    with _CACHE_LOCK:
        _SRC_CACHE.clear()
        _RESULT_CACHE.clear()
        _LAST_GOOD.clear()
    nf.reset_state()


# --------------------------------------------------------------------------
# list_sources
# --------------------------------------------------------------------------
def list_sources() -> list[dict]:
    health = nf.health_snapshot()
    out = []
    for s in ns.SOURCES:
        h = health.get(s.id) or {}
        status = h.get("last_status", "never") if s.enabled else "never"
        out.append({
            "id": s.id, "name": s.name, "kind": s.kind, "region": s.region, "url": s.url, "enabled": s.enabled,
            "last_status": status, "last_ok_at": h.get("last_ok_at") if s.enabled else None,
            "last_article_count": int(h.get("last_article_count") or 0) if s.enabled else 0,
            "last_error": (h.get("last_error") if s.enabled else (f"disabled: {s.disabled_reason}" if s.disabled_reason else "disabled")),
            # additive fields
            "category": s.category, "role": s.role, "query_driven": s.query, "priority": s.priority,
            "disabled_reason": s.disabled_reason, "note": s.note or None,
            "publisher": ns.source_outlet(s)[1] if ns.is_publisher(s) else None,      # None: a search feed, a community or a data API
            "standby": s.id == "coinpaprika_price",                                   # only asked when another source fails
            "problem": nf.plain_error(h.get("last_error") if s.enabled else (s.disabled_reason or "disabled")),
            "last_duration_ms": h.get("last_duration_ms") if s.enabled else None,
            "consecutive_failures": int(h.get("fails") or 0) if s.enabled else 0,
        })
    return out


# --------------------------------------------------------------------------
# Source cache
# --------------------------------------------------------------------------
def _cache_get(key: tuple):
    with _CACHE_LOCK:
        r = _SRC_CACHE.get(key)
        if r is not None:
            _SRC_CACHE.move_to_end(key)
        return r


def _cache_put(key: tuple, res: nf.FetchResult) -> None:
    with _CACHE_LOCK:
        _SRC_CACHE[key] = res
        _SRC_CACHE.move_to_end(key)
        while len(_SRC_CACHE) > MAX_SRC_CACHE:
            _SRC_CACHE.popitem(last=False)


def _lru_put(d: "OrderedDict", key, value) -> None:
    with _CACHE_LOCK:
        d[key] = value
        d.move_to_end(key)
        while len(d) > MAX_RESULT_CACHE:
            d.popitem(last=False)


_INFLIGHT_SRC: dict[tuple, "Future"] = {}


def _fresh_for(src: ns.Source, refresh: bool) -> float:
    """Seconds during which a cached copy is used instead of asking the outlet again."""
    ttl = CACHE_TTL * ns.refresh_factor(src)
    return min(ttl, MIN_REFRESH_S) if refresh else ttl


def _submit_fetch(key: tuple, src: ns.Source, q_enc: str, days: int, force: bool) -> "Future":
    """Single-flight per source+query: concurrent callers share one network fetch."""
    with _CACHE_LOCK:
        fut = _INFLIGHT_SRC.get(key)
        if fut is not None and not fut.done():
            return fut
        pool = _SLOW_POOL if src.slow else _GNEWS_POOL if src.parser == "gnews" and not src.query else _POOL
        fut = pool.submit(_fetch_and_cache, src, key, q_enc, days, force, None)
        _INFLIGHT_SRC[key] = fut

    def _cleanup(f, key=key):
        with _CACHE_LOCK:
            if _INFLIGHT_SRC.get(key) is f:
                del _INFLIGHT_SRC[key]
    fut.add_done_callback(_cleanup)
    return fut


def _fetch_and_cache(src: ns.Source, key: tuple, q_encoded: str, days: int, force: bool, deadline: float | None) -> nf.FetchResult:
    res = nf.fetch_source(src, q_encoded=q_encoded, days=days, force=force, deadline=deadline)
    if res.error is None:
        _cache_put(key, res)
    return res


# --------------------------------------------------------------------------
# Query -> per-source search term
# --------------------------------------------------------------------------
def _search_term(src: ns.Source, spec: QuerySpec) -> str:
    terms = spec.search_terms or [spec.raw]
    if src.parser == "gnews":
        if src.id == "gn_query_ae" and len(terms) > 1:
            return terms[-1]
        return terms[0]
    if src.parser == "bing":
        return terms[0]
    base = PRIMARY_NAME.get(spec.tickers[0], spec.raw) if spec.kind == "ticker" else (spec.token if spec.kind == "token" else spec.raw)
    if src.parser == "gdelt" and " " in base:
        return f'"{base}"'
    return base


# --------------------------------------------------------------------------
# Collection wave
# --------------------------------------------------------------------------
def _select_sources(spec: QuerySpec, mode: str) -> list[ns.Source]:
    out = []
    for s in ns.SOURCES:
        if not s.enabled:
            continue
        if s.id == "coinpaprika_price":
            continue  # fallback, handled separately
        if s.role == "market" and mode != "full":
            continue
        if s.query:
            if spec.is_empty:
                continue
            if mode == "pool":
                continue
            if mode == "pool+fast" and s.id not in ("gn_query", "bing_query"):
                continue
            if s.id == "gn_query_ae" and not subject_region(spec.raw):
                continue        # the Gulf edition only for Gulf questions: it halves the calls to Google for all others
        out.append(s)
    # Slow sources first so they start early, then the user's own query; then the ones tried least recently. A fixed order left
    # the same sources at the back of every wave on a slow host (Render's free plan). On a cold start, major outlets go first.
    out.sort(key=lambda s: (not s.slow, not s.query, _LAST_TRIED.get(s.id, 0.0), -s.priority, s.id))
    return out


def _collect(spec: QuerySpec, hours: int, refresh: bool, mode: str, t_start: float, patient: bool = False) -> dict:
    """Return {'by_source': {sid: FetchResult|None}, 'fresh': set, 'failed': [...], 'stale': [...], 'market': {...}}."""
    days = max(7, math.ceil(hours / 24))
    sources = _select_sources(spec, mode)
    now = time.time()
    deadline_abs = t_start + GLOBAL_DEADLINE
    futures = {}
    fresh: dict[str, nf.FetchResult] = {}
    keys: dict[str, tuple] = {}
    for s in sources:
        key = (s.id, spec.norm, days) if s.query else (s.id,)
        keys[s.id] = key
        cached = _cache_get(key)
        if cached is not None and now - cached.fetched_at < _fresh_for(s, refresh):
            fresh[s.id] = cached
            continue
        q_enc = encode_query_param(_search_term(s, spec)) if s.query else ""
        _LAST_TRIED[s.id] = time.time()
        fut = _submit_fetch(key, s, q_enc, days, refresh)
        futures[fut] = s
    fast = [f for f, s in futures.items() if not s.slow]
    slow = [f for f, s in futures.items() if s.slow]
    done, not_done = wait(fast, timeout=max(0.2, deadline_abs - time.time())) if fast else (set(), set())
    until, share = (t_start + PATIENT_DEADLINE, PATIENT_SHARE) if patient else (t_start + THIN_DEADLINE, THIN_SHARE)
    while not_done and time.time() < until and len(fresh) + len(done) < share * len(sources):
        done, not_done = wait(fast, timeout=min(0.5, max(0.05, until - time.time())))
    if slow:  # best-effort: short grace, then let them finish into the cache in the background
        d2, nd2 = wait(slow, timeout=SLOW_GRACE)
        done, not_done = set(done) | set(d2), set(not_done)
        pending = [futures[f].id for f in nd2]
    else:
        pending = []
    late = [futures[f].id for f in not_done]       # still running; they end in the background and land in the cache
    failed: list[dict] = []
    stale: list[str] = []
    used: dict[str, nf.FetchResult] = dict(fresh)
    for fut in done:
        s = futures[fut]
        try:
            res = fut.result()
        except Exception as e:  # defensive: fetch_source should not raise
            res = nf.FetchResult(source_id=s.id, error=f"internal error ({type(e).__name__})")
        if res.error is None:
            used[s.id] = res
        elif res.ours:
            late.append(s.id)
        else:
            failed.append({"source": s.id, "error": res.error, "name": s.name, "problem": nf.plain_error(res.error)})
    # serve old data for sources that just failed or are still loading
    failed_by_id = {f["source"]: f for f in failed}
    for sid in [*failed_by_id, *late]:
        old = _cache_get(keys[sid])
        if old is not None and time.time() - old.fetched_at < STALE_MAX:
            used[sid] = old
            stale.append(sid)
            if sid in failed_by_id:
                failed_by_id[sid]["stale_served"] = True
    return {"sources": sources, "used": used, "fresh_ok": [sid for sid in used if sid not in stale],
            "failed": failed, "stale": stale, "pending": late + pending, "partial": bool(late)}


def _market_block(used: dict[str, nf.FetchResult], mode: str, t_start: float) -> dict | None:
    if mode != "full":
        return None
    frag: dict = {}
    for sid in ("fear_greed", "coingecko_price", "coingecko_trending"):
        r = used.get(sid)
        if r is not None and r.market:
            frag.update(r.market)
    if "prices" not in frag:
        # CoinGecko failed: CoinPaprika fallback (single quick call)
        src = ns.BY_ID["coinpaprika_price"]
        key = (src.id,)
        cached = _cache_get(key)
        if cached is not None and time.time() - cached.fetched_at < STALE_MAX:
            res = cached
        else:
            res = _fetch_and_cache(src, key, "", 1, False, t_start + GLOBAL_DEADLINE)
        if res.error is None and res.market:
            frag.update(res.market)
    if not frag.get("prices") and not frag.get("fear_greed"):
        return None
    block = {"fear_greed": frag.get("fear_greed"), "prices": frag.get("prices") or {}}
    if frag.get("trending"):
        block["trending"] = frag["trending"]
    return block


def market_prices() -> dict:
    """{"BTC": {"usd", "change_24h_pct"}, ...} for the page header: one small cached source, not a news wave. {} when unknown."""
    src = ns.BY_ID["coingecko_price"]
    key = (src.id,)
    res = _cache_get(key)
    if src.enabled and (res is None or time.time() - res.fetched_at >= _fresh_for(src, False)):
        try:
            new = _submit_fetch(key, src, "", 1, False).result(timeout=MARKET_WAIT)     # shared with a wave that is running
        except Exception:  # noqa: BLE001 - incl. TimeoutError: it ends in the background and lands in the cache
            new = None
        if new is not None and new.error is None:
            res = new
        elif res is not None and time.time() - res.fetched_at >= STALE_MAX:
            res = None
    block = _market_block({src.id: res} if res is not None else {}, "full", time.time())
    return (block or {}).get("prices") or {}


# --------------------------------------------------------------------------
# Clustering
# --------------------------------------------------------------------------
def _cluster(arts: list[nf.Article]) -> list[list[nf.Article]]:
    arts = sorted(arts, key=lambda a: (a.published.timestamp() if a.published else 1e12, a.key))
    clusters: list[dict] = []
    index: dict[str, list[int]] = {}
    key_index: dict[str, int] = {}
    win = CLUSTER_WINDOW_H * 3600
    for a in arts:
        best, best_sim = None, 0.0
        ts = a.published.timestamp() if a.published else None
        ci = key_index.get(a.key)
        if ci is not None:
            best, best_sim = ci, 9.0
        else:
            cand: Counter = Counter()
            for tok in a.tokens:
                for c in index.get(tok, ()):
                    cand[c] += 1
            need = 2 if len(a.tokens) <= 5 else 3
            for c, cnt in cand.items():
                if cnt < need:
                    continue
                cl = clusters[c]
                if ts is not None and cl["tmin"] is not None and (ts < cl["tmin"] - win or ts > cl["tmax"] + win):
                    continue
                sims = []
                atk = set(a.tickers)
                for m in cl["arts"][-30:]:
                    sims.append(title_similarity(a.tokens, m.tokens, bool(atk & set(m.tickers))))
                mx = max(sims)
                if mx >= CLUSTER_THRESHOLD and (len(sims) < 3 or sum(sims) / len(sims) >= 0.3) and mx > best_sim:
                    best, best_sim = c, mx
        if best is None:
            best = len(clusters)
            clusters.append({"arts": [], "tmin": None, "tmax": None})
        cl = clusters[best]
        cl["arts"].append(a)
        key_index.setdefault(a.key, best)
        if ts is not None:
            cl["tmin"] = ts if cl["tmin"] is None else min(cl["tmin"], ts)
            cl["tmax"] = ts if cl["tmax"] is None else max(cl["tmax"], ts)
        for tok in a.tokens:
            lst = index.setdefault(tok, [])
            if not lst or lst[-1] != best:
                lst.append(best)
    return _merge_same_event([c["arts"] for c in clusters])


EVENT_WINDOW_H = 120.0


def _merge_same_event(groups: list[list[nf.Article]]) -> list[list[nf.Article]]:
    """Join stories about one company and one event whose headlines share too few words ("Bitget Secured Full VARA License",
    "Bitget's Dubai Entity Receives VARA License"). See news_text.event_key."""
    out: list[list[nf.Article]] = []
    by_event: dict[tuple, list[int]] = {}
    for arts in groups:
        keys = [k for k in (event_key(a.title) for a in arts) if k]
        key, votes = Counter(keys).most_common(1)[0] if keys else (None, 0)
        if key is None or votes * 2 < len(arts):
            out.append(arts)
            continue
        times = [a.published.timestamp() for a in arts if a.published]
        joined = False
        for i in by_event.get(key, []):
            other = [a.published.timestamp() for a in out[i] if a.published]
            if not times or not other or (min(times) - max(other) <= EVENT_WINDOW_H * 3600 and min(other) - max(times) <= EVENT_WINDOW_H * 3600):
                out[i] = out[i] + arts
                joined = True
                break
        if not joined:
            by_event.setdefault(key, []).append(len(out))
            out.append(arts)
    return out


# Agencies whose text other outlets print. When one of them is in a group of identical texts, it is the one that reported.
_WIRES = {"reuters", "bloomberg", "associatedpress", "apnews", "afp", "wam", "pti", "ani", "ians", "dowjones", "pressassociation"}


def _reprints(outlets: list[nf.Article]) -> dict[int, nf.Article]:
    """{id(article): the article it repeats}. Outlets that print the same headline or the same text did not each report the story:
    live, four sites with Reuters' own headline were counted as four independent outlets."""
    copies: dict[int, nf.Article] = {}
    groups: list[list[nf.Article]] = []
    texts = {id(a): title_tokens(a.summary) for a in outlets}
    for a in outlets:
        for g in groups:
            if any(same_text(a.tokens, b.tokens) or (len(texts[id(a)]) >= 12 and same_text(texts[id(a)], texts[id(b)])) for b in g):
                g.append(a)
                break
        else:
            groups.append([a])
    for g in groups:
        first = min(g, key=lambda a: (a.source_id not in _WIRES, a.published.timestamp() if a.published else 1e12, -a.priority))
        copies.update({id(a): first for a in g if a is not first})
    return copies


_KIND_ORDER = {"outlet": 0, "database": 1, "syndicated": 2, "community": 3, "farm": 4}


def _story(cluster: list[nf.Article], now_ts: float, match: dict[int, float]) -> dict:
    # one article per outlet: prefer direct URLs, then the newest
    by_outlet: dict[str, nf.Article] = {}
    for a in sorted(cluster, key=lambda a: (not a.direct, -(a.published.timestamp() if a.published else 0))):
        by_outlet.setdefault(a.source_id, a)
    arts = sorted(by_outlet.values(), key=lambda a: (_KIND_ORDER.get(a.kind, 3), -a.priority,
                                                      a.published.timestamp() if a.published else 1e12, a.source_id))
    copies = _reprints([a for a in arts if a.kind == "outlet"])
    independent = [a for a in arts if a.kind == "outlet" and id(a) not in copies]
    others = [a for a in arts if a.kind != "outlet"]
    # Never count re-posts, community posts or content farms as outlets, not even when nothing else covers the story: two of them
    # used to make a story "corroborated". The note says that no direct coverage was found.
    count = len(independent) or 1
    primary_pool = [a for a in independent if a.direct] or independent or arts
    primary = sorted(primary_pool, key=lambda a: (-a.priority, a.published.timestamp() if a.published else 1e12))[0]
    pubs = [a.published for a in cluster if a.published]
    newest = max(pubs) if pubs else None
    earliest = min(cluster, key=lambda a: (a.published.timestamp() if a.published else 1e12, a.key))
    sid = hashlib.sha1(earliest.key.encode("utf-8")).hexdigest()[:10]
    summary = primary.summary or next((a.summary for a in arts if a.summary and a.kind == "outlet"), "") or \
        next((a.summary for a in arts if a.summary), "")
    cats = Counter()
    for a in cluster:
        if a.category != "other":
            cats[a.category] += 1 + a.priority * 0.1
    if not cats:
        cats["other"] = 1
    order = {c: i for i, c in enumerate(("security", "uae", "regulation", "nft", "defi", "macro", "tech", "markets", "other"))}
    category = sorted(cats.items(), key=lambda kv: (-kv[1], order.get(kv[0], 99)))[0][0]
    tc = Counter()
    for a in cluster:
        for i, t in enumerate(a.tickers[:6]):
            tc[t] += 1.0 - i * 0.05
    tickers = [t for t, _ in tc.most_common(6)]
    names = [a.source for a in independent] or [a.source for a in arts]
    shown = ", ".join(names[:4]) + (f" +{len(names) - 4} more" if len(names) > 4 else "")
    also = []
    if copies:
        also.append(f"{len(copies)} {'outlet prints' if len(copies) == 1 else 'outlets print'} the same text")
    entries, posts = [a for a in others if a.kind == "database"], [a for a in others if a.kind != "database"]
    if entries:
        also.append("1 database entry" if len(entries) == 1 else f"{len(entries)} database entries")
    if posts:
        also.append(f"{len(posts)} {'repost or community post' if len(posts) == 1 else 'reposts and community posts'}")
    extra = f" Not counted: {' and '.join(also)}." if also else ""
    if not independent:
        only = "a database lists it" if not posts else "reposts and community posts"
        level, note = "single_source", f"Only {only} ({shown}); no outlet was found reporting it."
    elif count == 1:
        level, note = "single_source", f"One outlet ({shown}); no other outlet we follow has reported it yet.{extra}"
    elif count == 2:
        level, note = "corroborated", f"Reported by 2 independent outlets: {shown}.{extra}"
    else:
        level, note = "widely_reported", f"Reported by {count} independent outlets: {shown}.{extra}"
    age_h = (now_ts - newest.timestamp()) / 3600.0 if newest else None
    outlets_score = min(1.0, math.log2(1 + count) / math.log2(9))
    qm = max((match.get(id(a), 0.0) for a in cluster), default=0.0)
    rank = 0.55 * outlets_score + 0.45 * recency_weight(age_h) + 0.08 * min(qm, 3.0) / 3.0 + (0.03 if primary.priority >= 3 else 0.0)
    return {
        "id": sid,
        "headline": primary.title,
        "summary": truncate(summary, 300),
        "url": primary.url,
        "published_at": iso_z(newest),
        "category": category if category in CATEGORIES else "other",
        "tickers": tickers,
        "sentiment": blend_sentiment([a.sent for a in cluster], titles=[primary.title],
                                     about_crypto=any(passes_gate("crypto", a.title, a.summary) for a in cluster)),
        "region": subject_region(primary.title, summary),          # additive: where it happens, not where it was printed
        "source_count": count,
        "copy_count": len(arts) - len(independent) if independent else 0,      # additive: shown but not counted
        "independent_count": len(independent),      # additive: 0 = only syndicated / community / content-farm posts
        "trust": {"level": level, "note": note},
        "outlets": [a.source for a in arts],
        "articles": [{
            "source": a.source, "source_id": a.source_id, "region": a.region, "title": a.title, "url": a.url,
            "published_at": iso_z(a.published), "snippet": truncate(a.summary or "", 300),
            "counted": a.kind == "outlet" and id(a) not in copies,      # additive: false = repost, community, content farm, reprint
            **({"copy_of": copies[id(a)].source} if id(a) in copies else {}),
            "via_google": not a.direct and "news.google." in a.url,      # additive: Google opens the outlet's page
        } for a in arts],
        "_rank": round(rank, 4),
        "_independent": [a.source_id for a in independent],
        "_themes": themes_of(primary.title, summary),
    }


def _topics(stories: list[dict], trending: list[dict] | None) -> list[dict]:
    tick: Counter = Counter()
    themes: Counter = Counter()
    for s in stories:
        for t in s["tickers"]:
            tick[t] += 1
        for th in s["_themes"]:
            themes[th] += 1
    trend = {t["symbol"] for t in (trending or [])}
    out = [{"name": n, "kind": "ticker", "count": c, **({"trending": True} if n in trend else {})}
           for n, c in tick.most_common(12)]
    out += [{"name": n, "kind": "theme", "count": c} for n, c in themes.most_common(8)]
    out.sort(key=lambda t: (-t["count"], t["kind"] != "ticker", t["name"]))
    return out[:16]


# --------------------------------------------------------------------------
# Core run (cached)
# --------------------------------------------------------------------------
def _flight_lock(key: tuple) -> threading.Lock:
    with _FLIGHT_LOCK:
        if len(_FLIGHT) > 256:
            _FLIGHT.clear()
        return _FLIGHT.setdefault(key, threading.Lock())


def _run(spec: QuerySpec, hours: int, refresh: bool, mode: str, strict: bool, patient: bool = False) -> dict:
    """Compute (or fetch from cache) the full, un-truncated ranked story list."""
    rkey = (mode, strict, spec.norm, hours)

    def usable(hit: dict | None) -> bool:
        if hit is not None and hit.get("partial") and patient and not hit.get("patient"):
            return False        # built by a caller in a hurry: wait for the rest instead
        return hit is not None and time.time() - hit["built_at"] < (min(PARTIAL_TTL, CACHE_TTL) if hit.get("partial") else CACHE_TTL)

    if not refresh:
        with _CACHE_LOCK:
            hit = _RESULT_CACHE.get(rkey)
        if usable(hit):
            return {**hit, "cached": True}
    with _flight_lock((*rkey, patient)):     # a caller in a hurry must not queue behind a patient one
        if not refresh:  # someone else may have just built it
            with _CACHE_LOCK:
                hit = _RESULT_CACHE.get(rkey)
            if usable(hit):
                return {**hit, "cached": True}
        t0 = time.time()
        now = datetime.now(_UTC)
        col = _collect(spec, hours, refresh, mode, t0, patient)
        used = col["used"]
        articles = [a for sid, r in used.items() for a in r.articles]
        fetched_total = len(articles)
        match: dict[int, float] = {}
        matched_all = articles
        if not spec.is_empty:
            kept, engine_only = [], []
            for a in articles:
                sc = match_score(spec, a.title, a.summary, list(a.tickers), list(a.title_tickers))
                if (sc == 0.0 and not strict and a.via in _QUERY_TRUSTED
                        and (spec.kind in ("phrase", "topic") or (spec.kind == "token" and not spec.strict_token))):
                    engine_only.append(a)     # the search engine matched it, but neither title nor summary mentions the query
                    continue
                if sc > 0.0:
                    match[id(a)] = sc
                    kept.append(a)
            # Engine-only matches are a last resort. Engines also index menus and "related" boxes: a search for "airdrop" returned
            # nine unrelated articles of one site. Use them only when little else was found, and never many from one outlet.
            if len(kept) < MIN_QUERY_STORIES:
                per_outlet: Counter = Counter()
                for a in sorted(engine_only, key=lambda a: -(a.published.timestamp() if a.published else 0)):
                    per_outlet[a.source_id] += 1
                    if per_outlet[a.source_id] <= MAX_ENGINE_ONLY_PER_OUTLET:
                        match[id(a)] = 0.5
                        kept.append(a)
            matched_all = kept

        def build(window_h: int):
            cutoff = now.timestamp() - window_h * 3600
            pool_ = [a for a in matched_all if a.published is None or a.published.timestamp() >= cutoff]
            st = [_story(c, now.timestamp(), match) for c in _cluster(pool_)]
            st.sort(key=lambda s: (-s["_rank"], s["id"]))
            return pool_, st

        window_used, widened = hours, False
        pool, stories = build(hours)
        if not spec.is_empty and len(stories) < MIN_QUERY_STORIES and hours < WIDEN_HOURS:
            pool2, stories2 = build(WIDEN_HOURS)
            if len(stories2) > len(stories):
                pool, stories, window_used, widened = pool2, stories2, WIDEN_HOURS, True
        market = _market_block(used, mode, t0)
        n_checked = len(col["sources"])
        failed = col["failed"]
        ok_n = len(col["fresh_ok"])
        stats = {
            "sources_checked": n_checked, "sources_ok": ok_n, "sources_failed": failed,
            "articles_fetched": fetched_total, "stories": len(stories), "duration_ms": int((time.time() - t0) * 1000), "cached": False,
            "sources_stale": col["stale"], "sources_pending": col["pending"], "articles_in_window": len(pool),
            "window_widened": widened,
        }
        result = {
            "built_at": time.time(), "generated_at": iso_z(now), "stories": stories, "window_hours": window_used,
            "topics": _topics(stories, (market or {}).get("trending")), "market": market, "stats": stats,
            "partial": bool(col.get("partial")), "patient": patient,
        }
        all_failed = n_checked > 0 and ok_n == 0
        if all_failed:
            with _CACHE_LOCK:
                lg = _LAST_GOOD.get(rkey)
            if lg is not None:
                out = {**lg, "cached": True}
                out["stats"] = {**lg["stats"], "cached": True, "stale": True, "sources_failed": failed,
                                "sources_checked": n_checked, "sources_ok": 0,
                                "stale_age_s": int(time.time() - lg["built_at"])}
                return out
        if ok_n > 0:
            _lru_put(_RESULT_CACHE, rkey, result)
            if stories and (not result["partial"] or rkey not in _LAST_GOOD):
                _lru_put(_LAST_GOOD, rkey, result)
        return {**result, "cached": False}


def _public(res: dict, query, hours: int, max_stories: int, category: str | None, t_call: float) -> dict:
    stories = res["stories"]
    if category:
        stories = [s for s in stories if s["category"] == category]
    sel = stories[:max_stories]
    stats = copy.deepcopy(res["stats"])
    stats["stories"] = len(sel)
    stats["stories_total"] = len(stories)
    stats["cached"] = bool(res.get("cached") or stats.get("cached"))
    if res.get("cached"):
        stats["duration_ms"] = int((time.time() - t_call) * 1000)
        stats["cache_age_s"] = int(time.time() - res["built_at"])
    out = {
        "query": query if query else None,
        "generated_at": res["generated_at"],
        "window_hours": res.get("window_hours", hours),
        "stats": stats,
        "market": copy.deepcopy(res["market"]),
        "topics": copy.deepcopy(res["topics"]),
        "stories": [{k: copy.deepcopy(v) for k, v in s.items() if not k.startswith("_")} for s in sel],
    }
    return out


def _empty(query, hours: int, error: str) -> dict:
    return {"query": query if query else None, "generated_at": iso_z(datetime.now(_UTC)), "window_hours": hours,
            "stats": {"sources_checked": 0, "sources_ok": 0, "sources_failed": [{"source": "aggregator", "error": error}],
                      "articles_fetched": 0, "stories": 0, "duration_ms": 0, "cached": False},
            "market": None, "topics": [], "stories": []}


def aggregate_news(query: str | None = None, *, hours: int = 72, max_stories: int = 30,
                   category: str | None = None, refresh: bool = False, patient: bool = False) -> dict:
    """See API_CONTRACT.md section 1. Blocking, thread-safe, never raises. ``patient``: see PATIENT_DEADLINE."""
    t_call = time.time()
    try:
        try:
            hours = int(hours)
        except (TypeError, ValueError):
            hours = 72
        hours = max(1, min(hours, 24 * 30))
        try:
            max_stories = int(max_stories)
        except (TypeError, ValueError):
            max_stories = 30
        max_stories = max(1, min(max_stories, 100))
        cat = category.strip().lower() if isinstance(category, str) and category.strip() else None
        if cat not in CATEGORIES:
            cat = None
        spec = expand_query(query)
        res = _run(spec, hours, bool(refresh), "full", False, patient)
        out = _public(res, (spec.original or spec.raw) or None, hours, max_stories, cat, t_call)
        if spec.original:
            out["query_interpreted"] = spec.raw      # additive: what an Arabic query was searched as (e.g. "Dubai")
        return out
    except Exception as e:  # contract: never raises
        log.exception("aggregate_news failed")
        return _empty(query if isinstance(query, str) else None, hours if isinstance(hours, int) else 72,
                      f"internal error ({type(e).__name__})")


def search_articles(query: str, *, hours: int = 48, search: bool = False, refresh: bool = False) -> dict:
    """Strict, article-level lookup used by news_corroboration.

    ``search=False`` uses only the cached fixed-source pool (no network once
    warm); ``search=True`` also queries Google News / Bing for recall.
    Returns {'stories': [...], 'stats': {...}}.  Never raises.
    """
    try:
        spec = expand_query(query)
        if spec.is_empty:
            return {"stories": [], "stats": {"sources_checked": 0, "sources_ok": 0, "sources_failed": []}}
        res = _run(spec, max(1, int(hours)), refresh, "pool+fast" if search else "pool", True)
        stories = []
        for s in res["stories"]:
            d = {k: v for k, v in s.items() if not k.startswith("_")}
            d["independent_ids"] = list(s.get("_independent", []))
            stories.append(d)
        return {"stories": stories, "stats": res["stats"]}
    except Exception as e:
        log.exception("search_articles failed")
        return {"stories": [], "stats": {"sources_checked": 0, "sources_ok": 0,
                                         "sources_failed": [{"source": "aggregator", "error": f"internal error ({type(e).__name__})"}]}}


def prewarm(background: bool = True):
    """Warm the base pool (call at backend start-up so the first user request is fast)."""
    if background:
        t = threading.Thread(target=aggregate_news, kwargs={"patient": True}, daemon=True, name="news-prewarm")
        t.start()
        return t
    return aggregate_news(patient=True)
