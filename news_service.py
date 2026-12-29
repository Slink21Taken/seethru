"""
news_service.py -- the backend's thin, defensive layer over news_aggregator.

news_aggregator.aggregate_news() is contractually "never raises", but the
backend does not rely on that: every call here is wrapped so a malformed or
crashed aggregator degrades to an empty payload (with the failure recorded in
``stats``) instead of a 500. It also owns:

  * input validation helpers shared by the HTTP layer (category enum, bounds);
  * ``news_context_for_token`` -- the optional ``news_context`` attached to
    scored token candidates (contract section 2), cached and time-boxed by
    its callers so it can never slow down or break a token scan;
  * the markdown "answer" rendering of a briefing for the legacy
    {answer, warnings, candidates} done-payload the existing UI renders.
"""

from __future__ import annotations

import logging
import re
import time
from datetime import datetime, timezone
from typing import Any

from cache import TTLCache
from news_text import is_advert, is_forecast
from safety import clean_text

log = logging.getLogger("sentinel.news")

CATEGORIES = ("markets", "regulation", "defi", "nft", "security", "tech", "uae", "macro", "other")
HOURS_MIN, HOURS_MAX = 1, 720
LIMIT_MIN, LIMIT_MAX = 1, 100

NEWS_CONTEXT_MAX_STORIES = 3
_NEWS_CONTEXT_CACHE = TTLCache(300, max_entries=256)
# Tickers/names too short or too generic to look up without drowning in noise.
_CONTEXT_SKIP = {"AI", "OP", "ONE", "THE", "NEW", "USD", "BIG", "TOP", "GO", "UP", "IT", "ME", "ALL", "ANY", "WAR", "SAD"}


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def empty_payload(query: str | None, hours: int, error: str | None = None) -> dict:
    return {
        "query": query, "generated_at": _now_iso(), "window_hours": hours,
        "stats": {"sources_checked": 0, "sources_ok": 0,
                  "sources_failed": [{"source": "aggregator", "error": error}] if error else [],
                  "articles_fetched": 0, "stories": 0, "duration_ms": 0, "cached": False},
        "market": None, "topics": [], "stories": [],
    }


def fetch_news(query: str | None = None, *, hours: int = 72, max_stories: int = 30,
               category: str | None = None, refresh: bool = False, patient: bool = False) -> dict:
    """aggregate_news() that can never raise and always returns a contract-shaped dict."""
    try:
        from news_aggregator import aggregate_news
        payload = aggregate_news(query or None, hours=hours, max_stories=max_stories,
                                 category=category or None, refresh=refresh, **({"patient": True} if patient else {}))
        if not isinstance(payload, dict) or not isinstance(payload.get("stories", []), list):
            raise ValueError("malformed aggregate_news payload")
        payload.setdefault("stories", [])
        payload.setdefault("stats", {})
        payload.setdefault("window_hours", hours)
        payload.setdefault("topics", [])
        payload.setdefault("market", None)
        payload.setdefault("query", query)
        return payload
    except Exception as exc:  # noqa: BLE001
        log.warning("aggregate_news failed: %s", type(exc).__name__)
        return empty_payload(query, hours, error="news aggregator unavailable")


def list_sources_safe() -> list[dict]:
    try:
        from news_aggregator import list_sources
        out = list_sources()
        return out if isinstance(out, list) else []
    except Exception as exc:  # noqa: BLE001
        log.warning("list_sources failed: %s", type(exc).__name__)
        raise


# --------------------------------------------------------------------------
# news_context for token candidates
# --------------------------------------------------------------------------

def _mentions(story: dict, term: str) -> bool:
    pat = re.compile(r"(?<![\w])\$?" + re.escape(term) + r"(?![\w])", re.IGNORECASE)
    tickers = [str(t).upper() for t in (story.get("tickers") or [])]
    if term.upper() in tickers:
        return True
    haystack = " ".join([str(story.get("headline") or ""), str(story.get("summary") or "")] +
                        [str((a or {}).get("title") or "") for a in (story.get("articles") or [])])
    return bool(pat.search(haystack))


def _outlet_names(story: dict) -> set[str]:
    names = {(a or {}).get("source") for a in (story.get("articles") or []) if (a or {}).get("source") and (a or {}).get("counted", True)}
    names = names or {(a or {}).get("source") for a in (story.get("articles") or [])}
    return {n for n in names if n}


def build_news_context(term: str, *, hours: int = 72) -> dict | None:
    """Look up recent stories about ``term`` (ticker or name). None if nothing relevant."""
    term = clean_text(term, max_len=40).lstrip("$")
    if len(term) < 2 or term.upper() in _CONTEXT_SKIP:
        return None
    payload = fetch_news(term, hours=hours, max_stories=5)
    # The aggregator filters by query, but do not trust it blindly (the stub
    # returns fixtures for any query): a story must actually mention the term.
    # Adverts and price guesses have no place next to the facts of a token report.
    relevant = [s for s in payload.get("stories", []) if isinstance(s, dict) and _mentions(s, term)
                and not is_advert(str(s.get("headline") or "")) and not is_forecast(str(s.get("headline") or ""))]
    if not relevant:
        return None
    outlets: set[str] = set()
    for s in relevant:
        outlets |= _outlet_names(s)
    top = relevant[:NEWS_CONTEXT_MAX_STORIES]
    return {
        "story_count": len(relevant),
        "outlet_count": len(outlets) or max((int(s.get("source_count") or 1) for s in relevant), default=1),
        "stories": [{
            "id": s.get("id"),
            "headline": s.get("headline"),
            "url": s.get("url"),
            "source_count": s.get("source_count"),
            "outlets": sorted(_outlet_names(s))[:3],
            "via_google": all((a or {}).get("via_google") for a in s.get("articles") or [{}]),
            "published_at": s.get("published_at"),
            "sentiment": s.get("sentiment"),
        } for s in top],
    }


def news_context_for_term(term: str | None) -> dict | None:
    """Cached build_news_context (5 min). Exceptions are swallowed -> None."""
    if not term:
        return None
    clean = term.strip().lstrip("$")
    key = clean.lower()
    try:
        return _NEWS_CONTEXT_CACHE.get_or_compute(key, lambda: build_news_context(clean))
    except Exception as exc:  # noqa: BLE001
        log.info("news_context lookup failed: %s", type(exc).__name__)
        return None


# --------------------------------------------------------------------------
# rendering
# --------------------------------------------------------------------------

def _safe_url(url: Any) -> str | None:
    if isinstance(url, str) and re.match(r"^https?://[^\s<>()\"']+$", url):
        return url
    return None


def render_answer_markdown(briefing: dict, payload: dict, *, notes: list[str] | None = None,
                           max_sources: int = 8) -> str:
    """Markdown for the legacy `answer` field: briefing + a cited source list."""
    parts: list[str] = []
    for n in notes or []:
        parts.append(f"> {n}")
    if briefing.get("headline"):
        parts.append(f"**{briefing['headline']}**")
    if briefing.get("summary_md"):
        parts.append(briefing["summary_md"])
    stories = payload.get("stories") or []
    if stories:
        lines = []
        for i, s in enumerate(stories[:max_sources], start=1):
            outlets = sorted(_outlet_names(s))
            who = ", ".join(outlets[:4]) + (f" +{len(outlets) - 4}" if len(outlets) > 4 else "")
            title = clean_text(s.get("headline"), max_len=160)
            url = _safe_url(s.get("url"))
            label = f"[{title}]({url})" if url else title
            level = ((s.get("trust") or {}).get("level")) or ""
            lines.append(f"{i}. {label} -- {who or 'unknown outlet'} ({level.replace('_', ' ') or 'unverified'})")
        parts.append("**Sources**\n\n" + "\n".join(lines))
    return "\n\n".join(p for p in parts if p).strip()


def failed_sources_warning(payload: dict, *, arabic: bool = False) -> str | None:
    """"We checked 74 of 82 sources", counted the same way everywhere on the page. None when every source answered."""
    stats = payload.get("stats") or {}
    failed, pending = len(stats.get("sources_failed") or []), len(stats.get("sources_pending") or [])
    checked = stats.get("sources_checked")
    if not failed and not pending:
        return None
    if not checked:
        return "تعذّر الوصول إلى بعض المصادر، لذلك قد تكون بعض الأخبار ناقصة." if arabic else "Some sources did not answer, so stories may be missing."
    ok = max(0, checked - failed - pending)
    if arabic:
        return f"فحصنا {ok} من أصل {checked} مصدرًا، لذلك قد تكون بعض الأخبار ناقصة."
    return f"We checked {ok} of {checked} sources" + (f"; {pending} still loading" if pending else "") + ", so some stories may be missing."
