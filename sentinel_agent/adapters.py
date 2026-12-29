"""
sentinel_agent/adapters.py -- the ONLY module that touches app.py internals.

Everything is resolved lazily (``import app`` inside functions) and attributes are looked up on the app
module AT CALL TIME, so the existing test-suite's monkeypatches of ``app.orchestrate_candidate``,
``app.search_dexscreener_by_ticker``, ``app.groq_llm_call_fn`` ... keep working for the agent too.

It reuses the production verification path untouched (ticker search -> orchestrate -> score -> cluster bump ->
news context) and turns its outputs into compact, citable evidence rows. Risk score / verification label /
completeness are COPIED from the candidate card by code; no model ever writes them.
"""
from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, AsyncIterator

from safety import clean_text, safe_error_message
from score import market_result, market_since
from news_text import is_advert, is_forecast, passes_gate
from synthesize import count, verification_phrase

from . import guard
from .types import MAX_EVIDENCE_TEXT_CHARS, Evidence

# What a reader knows the checks as; a row that says "goplus_solana" explains nothing.
SOURCE_NAMES = {"dexscreener": "DexScreener", "helius": "Helius", "goplus": "GoPlus", "goplus_solana": "GoPlus", "birdeye": "Birdeye",
                "birdeye_market": "Birdeye", "geckoterminal": "GeckoTerminal", "sell_test": "the sell test",
                "solscan_creator_history": "the creator's history", "news_corroboration": "news"}

log = logging.getLogger("sentinel.agent.adapters")


def _app():
    import app as app_module   # lazy: app.py includes this package's router, so no import cycle at load time
    return app_module


# ------------------------------------------------------------- SSE plumbing (app)
def keepalive_event() -> str:
    return _app()._KEEPALIVE


def keepalive_seconds() -> float:
    return float(_app().KEEPALIVE_SECONDS)


def client_gone_exception() -> type[BaseException]:
    return _app().ClientGone


async def check_disconnected(request) -> None:
    await _app()._check_disconnected(request)


def sse_from_events(events, **kwargs):
    return _app()._sse_from_events(events, **kwargs)


def sse_headers() -> dict:
    return dict(_app().SSE_HEADERS)


def sse_frame(event: str, data: dict) -> str:
    return _app()._sse(event, data)


def legacy_events(query: str, request) -> AsyncIterator[tuple[str, dict]]:
    """The deterministic pipeline (the same one behind /query/stream)."""
    return _app()._events(query, "general", request)


def synthesize_guarded(query: str, scored: list[dict]) -> dict:
    """The existing guarded synthesizer (own safety net + deterministic fallback)."""
    a = _app()
    return a.synthesize(query, scored, llm_call_fn=a.groq_llm_call_fn)


def failed_sources_warning(payload: dict, *, arabic: bool = False) -> str | None:
    return _app().news_service.failed_sources_warning(payload, arabic=arabic)


def greeting_answer() -> str:
    return _app().GREETING_ANSWER


def token_help_answer() -> str:
    return _app().TOKEN_HELP_ANSWER


# ------------------------------------------------------------------ formatting
def fmt_usd(value: Any) -> str | None:
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    if f != f:   # NaN
        return None
    if f >= 1_000_000_000:
        return f"${f / 1_000_000_000:,.2f}B"
    if f >= 1_000_000:
        return f"${f / 1_000_000:,.2f}M"
    if f >= 1_000:
        return f"${f:,.0f}"
    if f >= 1:
        return f"${f:,.2f}"
    if f == 0:
        return "$0"
    return "$" + f"{f:.8f}".rstrip("0").rstrip(".")      # positional, never scientific notation


def fmt_pct(value: Any) -> str | None:
    try:
        return f"{float(value):+.1f}%"
    except (TypeError, ValueError):
        return None


def short_addr(address: str | None) -> str:
    a = address or ""
    return f"{a[:6]}...{a[-4:]}" if len(a) > 14 else a


def token_label(c: dict) -> str:
    ticker = guard.safe_name(c.get("ticker"))
    if ticker:
        return "$" + ticker.lstrip("$")
    dex = market_result(c.get("tool_results") or {}).get("data") or {}
    sym = guard.safe_name(dex.get("base_token_symbol"))
    if sym:
        return "$" + sym.lstrip("$")
    return short_addr(c.get("contract_address")) or "token"


def _http_url(url: Any) -> str | None:
    if isinstance(url, str) and re.match(r"^https?://[^\s<>()\"']{1,400}$", url):
        return url
    return None


class RowSink:
    """Collects evidence rows with provisional ids; observations reference them as ``<<@n>>``."""

    def __init__(self) -> None:
        self.rows: list[Evidence] = []

    def add(self, kind: str, source: str, text: str, *, url: str | None = None, data: dict | None = None) -> str:
        rid = f"@{len(self.rows) + 1}"
        self.rows.append(Evidence(id=rid, kind=kind, source=source, text=text[:MAX_EVIDENCE_TEXT_CHARS],
                                  url=_http_url(url), data=data or {}))
        return rid


def ref(*ids: str) -> str:
    return "".join(f"<<{i}>>" for i in ids)


# --------------------------------------------------------------- token checking
@dataclass
class TokenCheck:
    query: str
    status: str                    # "ok" | "not_found" | "provider_down" | "error"
    candidate: dict | None = None
    siblings: int = 0              # other exact-match contracts sharing the ticker (NOT verified here)
    suggestions: list[dict] = field(default_factory=list)
    detail: str = ""
    ms: int = 0


def verify_candidate(candidate: dict, cluster_sizes: dict) -> dict:
    """Blocking orchestrate -> score -> cluster bump -> news context for ONE candidate (same code as the SSE path)."""
    a = _app()
    pool_future = None
    ticker = candidate.get("ticker")
    if candidate.get("claim_type") == "contract_address" and ticker:
        pool_future = a._NEWS_POOL.submit(a.news_context_for_term, str(ticker))     # overlaps with verification
    try:
        scored = a._orchestrate_and_score(candidate, cluster_sizes)
    except Exception as exc:  # noqa: BLE001
        log.warning("agent candidate failed: %s", type(exc).__name__)
        scored = a._failed_candidate(candidate, safe_error_message(exc))
    if pool_future is None:
        term = a._news_term_for(scored)
        if term:
            pool_future = a._NEWS_POOL.submit(a.news_context_for_term, term)
    if pool_future is not None:
        try:
            a._attach_news_context(scored, pool_future.result(timeout=a.NEWS_CONTEXT_WAIT_SECONDS), primary=True)
        except Exception:  # noqa: BLE001 - time-boxed and optional, exactly like the SSE path
            pass
    return scored


def check_token_blocking(query: str) -> TokenCheck:
    """Resolve ONE ticker / address and verify the best match. Never raises."""
    started = time.monotonic()
    a = _app()
    q = clean_text(query, max_len=160)

    def done(**kw) -> TokenCheck:
        return TokenCheck(query=q, ms=int((time.monotonic() - started) * 1000), **kw)

    try:
        detected = a.detect_contract_address(q)
        suggestions: list[dict] = []
        down = False
        if detected:
            candidates = [a._resolve_chain_for_pasted_evm(a._address_to_candidate(detected))]
        else:
            candidates, suggestions, down = a._ticker_search_ex(q.lstrip("$").strip())
            if candidates:
                candidates = a._resolve_address_less(candidates)
    except Exception as exc:  # noqa: BLE001
        return done(status="error", detail=safe_error_message(exc))
    if not candidates:
        return done(status="provider_down" if down else "not_found", suggestions=suggestions)
    try:
        cluster = a._cluster_sizes_by_ticker(candidates)
        scored = verify_candidate(candidates[0], cluster)
    except Exception as exc:  # noqa: BLE001
        return done(status="error", detail=safe_error_message(exc))
    return done(status="ok", candidate=scored, siblings=max(0, len(candidates) - 1), suggestions=suggestions)


def search_provider_label(query: str) -> str:
    """Who answered the ticker search for ``query`` (see app.search_provider_label)."""
    import app as a
    return a.search_provider_label(clean_text(query or "", max_len=80).lstrip("$").strip())


def lookup_ticker_blocking(query: str) -> dict:
    """DexScreener ticker search only (no verification): {"candidates": [...], "suggestions": [...], "down": bool}."""
    a = _app()
    try:
        cands, suggestions, down = a._ticker_search_ex(clean_text(query, max_len=80).lstrip("$").strip())
    except Exception as exc:  # noqa: BLE001
        return {"candidates": [], "suggestions": [], "down": True, "detail": safe_error_message(exc)}
    return {"candidates": cands, "suggestions": suggestions, "down": down}


def subcalls_from_candidate(c: dict) -> list[dict]:
    """[{"tool","status","ms"}] derived from the candidate's own orchestration events."""
    starts: dict[str, float] = {}
    ends: dict[str, float] = {}
    for ev in c.get("events") or []:
        tool, ts, typ = ev.get("tool"), ev.get("ts"), ev.get("type")
        if not tool or not isinstance(ts, (int, float)):
            continue
        if typ == "tool_call_start":
            starts.setdefault(tool, ts)
        elif typ in ("tool_call_ok", "tool_call_unavailable"):
            ends[tool] = ts
    out = []
    for name, res in (c.get("tool_results") or {}).items():
        if name == "market":            # the merged fallback record, not a call of its own
            continue
        ms = int((ends[name] - starts[name]) * 1000) if name in starts and name in ends else 0
        out.append({"tool": name, "status": "ok" if res.get("status") == "ok" else "error", "ms": max(0, ms)})
    for ev in c.get("events") or []:
        if ev.get("type") == "tool_skipped" and ev.get("tool") and not any(s["tool"] == ev["tool"] for s in out):
            out.append({"tool": ev["tool"], "status": "skipped", "ms": 0})
    return out


def candidate_entity(c: dict) -> dict | None:
    """EntityRef-shaped dict for the next request (validated by the caller against schemas.EntityRef)."""
    ticker = c.get("ticker")
    address = c.get("contract_address")
    if not (ticker or address):
        return None
    ent: dict[str, Any] = {"kind": "token"}
    if ticker:
        ent["ticker"] = str(ticker).lstrip("$")
    if address:
        ent["address"] = address
    if c.get("chain"):
        ent["chain"] = str(c["chain"]).lower()
    dex_data = market_result(c.get("tool_results") or {}).get("data") or {}
    name = guard.safe_name(c.get("token_name") or dex_data.get("base_token_name"))
    if name and not name.startswith("["):
        ent["name"] = name
    return ent


def holder_row(c: dict) -> tuple[str, dict] | None:
    """Holder concentration, LP lock and taxes as one citable fact (None when GoPlus returned none of them)."""
    tools = c.get("tool_results") or {}
    res = tools.get("goplus_solana") or tools.get("goplus") or {}
    d = res.get("data") or {}
    if res.get("status") != "ok" or not d.get("found"):
        return None
    parts: list[str] = []
    data: dict[str, Any] = {}

    def add(key: str, text: str, value: Any) -> None:
        if value is not None:
            parts.append(text)
            data[key] = value

    if d.get("holder_count"):
        add("holder_count", count(d["holder_count"], "holder"), d["holder_count"])
    v = d.get("top10_holder_percent")
    add("top10_holder_percent", f"top wallets hold {v}% of supply (pools, locks and burns excluded)", v)
    v = d.get("exchange_holder_percent")
    if v:
        add("exchange_holder_percent", f"{v}% of supply is in labelled exchange wallets", v)
    top = [f"{short_addr(h.get('address'))} {h.get('percent')}% ({h.get('label') or 'owner not identified'})" for h in (d.get("top_holders") or [])[:3] if h.get("address")]
    if top:
        parts.append("largest: " + ", ".join(top))
        data["top_holder_percents"] = [h.get("percent") for h in d["top_holders"][:3]]
    v = d.get("lp_locked_percent")
    add("lp_locked_percent", f"{v}% of the pool's LP tokens burned or locked", v)
    for key, name in (("sell_tax", "sell tax"), ("buy_tax", "buy tax")):
        try:
            pct = round(float(d.get(key)) * 100, 1)
        except (TypeError, ValueError):
            continue
        add(key, f"{name} {pct:g}%", pct)
    sale = tools.get("sell_test") or {}
    s = (sale.get("data") or {}) if sale.get("status") == "ok" else {}
    if s.get("found"):
        done = s["tested"] - s["rejected"]
        parts.insert(0, f"sell test: simulated sales succeed for {done} of {s['tested']} sampled holders")
        data.update({"sell_test_ok": done, "sell_test_tested": s["tested"]})
    v = d.get("transfer_fee_percent")
    add("transfer_fee_percent", f"transfer fee {v}%", v)
    return ("holders and liquidity: " + "; ".join(parts), data) if parts else None


# ------------------------------------------------------- evidence from a token card
def _market_parts(dex: dict) -> tuple[list[str], dict]:
    """Readable facts + numeric data for one market record (DexScreener's or a fallback provider's)."""
    parts, mdata = [], {}
    for key, name, fmt in (("liquidity_usd", "liquidity", fmt_usd), ("price_usd", "price", fmt_usd),
                           ("volume_h24", "24h volume", fmt_usd), ("market_cap", "market cap", fmt_usd)):
        v = fmt(dex.get(key))
        if v:
            parts.append(f"{name} {v}")
            try:
                mdata[key] = float(dex[key])
            except (TypeError, ValueError):
                pass
    pc = fmt_pct(dex.get("price_change_h24"))
    if pc:
        parts.append(f"24h price change {pc}")
        mdata["price_change_h24"] = float(dex["price_change_h24"])
    created = market_since(dex)
    if isinstance(created, (int, float)) and created > 0:
        days = max(0.0, (time.time() - created / 1000) / 86400)
        parts.append(f"trading for {days:,.0f} days" if days >= 1 else f"trading for {days * 24:.0f} hours")
        mdata["pair_age_days"] = round(days, 1)
    if dex.get("pair_count"):
        mdata["pair_count"] = dex["pair_count"]
        if dex["pair_count"] > 1:
            noun = "markets" if dex.get("source") == "birdeye" else "pairs"
            parts.append(f"liquidity and volume summed over {dex['pair_count']} {noun}" + (" (more exist)" if dex.get("pairs_truncated") else ""))
    if dex.get("holder_count"):
        parts.append(count(dex["holder_count"], "holder"))
        mdata["holder_count"] = dex["holder_count"]
    if dex.get("buys_h24") is not None and dex.get("sells_h24") is not None:
        parts.append(f"24h trades {dex['buys_h24']:,} buys / {dex['sells_h24']:,} sells")
        mdata.update(buys_h24=dex["buys_h24"], sells_h24=dex["sells_h24"])
    return parts, mdata


def evidence_from_candidate(sink: RowSink, c: dict) -> tuple[list[str], str]:
    """Add the citable rows for one scored candidate card. -> (provisional ids, compact one-line digest)."""
    label = token_label(c)
    chain = c.get("chain")
    score = c.get("score") or {}
    tools = c.get("tool_results") or {}
    dex_res = market_result(tools)
    dex = dex_res.get("data") or {}
    rs = score.get("risk_score")
    completeness = score.get("data_completeness") or "none"
    verification = score.get("verification") or "unverified"
    unscored = rs is None or (completeness == "none" and c.get("claim_type") == "contract_address")
    where = f" ({chain})" if chain else ""
    pair_url = dex.get("pair_url") if dex_res.get("status") == "ok" else None

    failed = [n for n, r in tools.items() if r.get("status") != "ok" and n != "market"]
    flagged = []
    for r in (score.get("reasons") or []):
        if "(+" in str(r):
            text, bad = guard.withhold_if_hostile(str(r), limit=130)
            if not bad:
                flagged.append(text)
        if len(flagged) >= 2:
            break

    if unscored and score.get("no_market"):
        text = (f"{label}{where}: not scored; no live market was found on any exchange Seethru tracks, so there may be nowhere to sell it. "
                f"That is not the same as low risk.")
        digest = f"{label}{where}: not scored, no live market found"
    elif unscored:
        text = (f"{label}{where}: not scored; no source returned data. It may not exist, may not trade on a DEX yet, "
                f"or may be on a chain Seethru cannot check.")
        digest = f"{label}{where}: not scored, unverified (no data)"
    else:
        text = f"{label}{where}: risk score {rs}/100 (higher = riskier); {verification_phrase(score)}."
        if flagged:
            text += " Risk factors: " + "; ".join(flagged) + "."
        digest = f"{label}{where}: risk {rs}/100, {verification.replace('_', ' ')}"
    if failed:
        text += " Did not answer: " + ", ".join(sorted({SOURCE_NAMES.get(n, n) for n in failed})) + "."
    data = {"ticker": (c.get("ticker") or "").lstrip("$") or None, "chain": chain, "address": c.get("contract_address"),
            "risk_score": rs, "bucket": score.get("bucket"), "data_completeness": completeness,
            "verification": verification}
    if score.get("impersonation_cluster_size"):
        data["cluster_size"] = score["impersonation_cluster_size"]
    ids = [sink.add("token_fact", "sentinel_score", text, url=pair_url, data={k: v for k, v in data.items() if v is not None})]

    if dex_res.get("status") == "ok" and dex.get("found"):
        # With the fallback, each provider's own figures are a separate citable row, so the model sees both and their
        # disagreement; the digest uses the merged record the score used.
        if dex.get("fallback"):
            records = [(src, ((tools.get(tool) or {}).get("data") or {})) for src, tool in (("geckoterminal", "geckoterminal"), ("birdeye", "birdeye_market"))
                       if (tools.get(tool) or {}).get("status") == "ok" and ((tools.get(tool) or {}).get("data") or {}).get("found")]
        else:
            records = [("dexscreener", dex)]
        first_parts: list[str] = []
        for src, rec in records:
            parts, mdata = _market_parts(rec)
            if parts:
                who = {"dexscreener": "", "geckoterminal": " (from GeckoTerminal; DexScreener unavailable)",
                       "birdeye": " (from Birdeye; DexScreener unavailable)"}[src]
                ids.append(sink.add("market", src, f"{label} market data{who}: " + "; ".join(parts) + ".",
                                    url=rec.get("pair_url"), data=mdata))
                first_parts = first_parts or parts
        if first_parts:
            digest += "; " + "; ".join(first_parts[:3])
        for key, values in (dex.get("disagreements") or {}).items():
            shown = " vs ".join(f"{fmt_usd(v) or v} ({'GeckoTerminal' if n == 'geckoterminal' else 'Birdeye'})" for n, v in values.items() if v)
            ids.append(sink.add("market", "geckoterminal+birdeye",
                                f"{label}: the market providers disagree on {key.replace('_usd', '').replace('_', ' ')}: {shown}. "
                                f"The score uses GeckoTerminal's figure where it has one.", data={"field": key}))
    elif dex_res.get("status") == "ok":
        digest += "; no DEX listing found"

    auth = tools.get("helius") or tools.get("goplus") or {}
    ad = auth.get("data") or {}
    if auth.get("status") == "ok" and ad.get("found"):
        facts = []
        for key, name in (("mint_authority_renounced", "mint authority"), ("freeze_authority_renounced", "freeze authority")):
            v = ad.get(key)
            if v is True:
                facts.append(f"{name} renounced")
            elif v is False:
                facts.append(f"{name} NOT renounced")
        if ad.get("is_honeypot") is True:
            facts.append("flagged as a possible honeypot")
        if facts:
            ids.append(sink.add("token_fact", "helius" if tools.get("helius") else "goplus",
                                f"{label} authority checks: " + "; ".join(facts) + ".",
                                data={k: v for k, v in ad.items() if isinstance(v, bool)}))
            digest += "; " + "; ".join(facts)

    row = holder_row(c)
    if row:
        text, hdata = row
        ids.append(sink.add("token_fact", "goplus", f"{label} {text}.", data=hdata))
        digest += "; " + text[:120]

    news = c.get("news_context") or {}
    if news.get("stories"):
        top, bad = guard.withhold_if_hostile((news["stories"][0] or {}).get("headline"), limit=140)
        txt = (f"{label} in the news: {count(news.get('story_count', len(news['stories'])), 'recent story', 'recent stories')} from "
               f"{count(news.get('outlet_count') or 1, 'outlet')}"
               + (f"; top headline: \"{top}\"" if not bad else "") + ".")
        ids.append(sink.add("news_context", "news", txt, url=(news["stories"][0] or {}).get("url"),
                            data={"story_count": news.get("story_count"), "outlet_count": news.get("outlet_count")}))
        digest += f"; {news.get('story_count', 0)} news stories"
    return ids, digest


# ------------------------------------------------------------------------- news
def fetch_news(query: str | None, *, hours: int = 72, max_stories: int = 8, category: str | None = None) -> dict:
    """aggregate_news that never raises (news_service.fetch_news), resolved at call time."""
    return _app().news_service.fetch_news(query or None, hours=hours, max_stories=max_stories, category=category)


def is_news(story: dict) -> bool:
    """An advert or a price guess is not evidence for an answer, whoever printed it."""
    headline = str(story.get("headline") or "")
    return not is_advert(headline) and not is_forecast(headline)


def merge_payloads(payloads: list[dict], *, label: str | None = None, max_stories: int = 30) -> dict:
    """Merge several aggregate_news payloads into one contract-shaped payload (stories de-duplicated by id)."""
    payloads = [p for p in payloads if isinstance(p, dict)]
    if not payloads:
        return _app().news_service.empty_payload(label, 72)
    if len(payloads) == 1:
        return payloads[0]
    seen: set[str] = set()
    stories: list[dict] = []
    for p in payloads:
        for s in p.get("stories") or []:
            sid = s.get("id")
            if sid and sid not in seen:
                seen.add(sid)
                stories.append(s)
    stories.sort(key=lambda s: -int(s.get("source_count") or 1))      # stable: ties keep per-query order
    stories = stories[:max_stories]
    stats_list = [p.get("stats") or {} for p in payloads]
    failed, seen_f = [], set()
    for st in stats_list:
        for f in st.get("sources_failed") or []:
            key = (f.get("source"), f.get("error"))
            if key not in seen_f:
                seen_f.add(key)
                failed.append(f)
    first = payloads[0]
    return {
        "query": label if label is not None else first.get("query"),
        "generated_at": first.get("generated_at"),
        "window_hours": max((p.get("window_hours") or 0 for p in payloads), default=72) or 72,
        "stats": {
            "sources_checked": max((s.get("sources_checked") or 0 for s in stats_list), default=0),
            "sources_ok": max((s.get("sources_ok") or 0 for s in stats_list), default=0),
            "sources_failed": failed,
            "articles_fetched": sum(s.get("articles_fetched") or 0 for s in stats_list),
            "stories": len(stories),
            "duration_ms": max((s.get("duration_ms") or 0 for s in stats_list), default=0),
            "cached": all(bool(s.get("cached")) for s in stats_list),
        },
        "market": next((p.get("market") for p in payloads if p.get("market")), None),
        "topics": [t for p in payloads for t in (p.get("topics") or [])][:20],
        "stories": stories,
    }


def story_outlets(story: dict) -> list[str]:
    seen: list[str] = []
    for art in story.get("articles") or []:
        name = (art or {}).get("source")
        if name and name not in seen:
            seen.append(guard.safe_name(name, limit=32) or "outlet")
    return seen


def evidence_from_story(sink: RowSink, story: dict, *, window_hours: int | None = None) -> tuple[str, str]:
    """One evidence row per story. Headline text that looks like an instruction (or itself says 'safe') is withheld."""
    headline, flagged = guard.withhold_if_hostile(story.get("headline"), limit=160)
    outlets = story_outlets(story)
    n = int(story.get("source_count") or len(outlets) or 1)
    trust = ((story.get("trust") or {}).get("level")) or ("single_source" if n <= 1 else "corroborated" if n == 2 else "widely_reported")
    who = ", ".join(outlets[:3]) + ("..." if len(outlets) > 3 else "")
    reported = "reported by one outlet" if n <= 1 else f"reported by {n} outlets"
    summary = ""
    if not flagged:
        summ, bad = guard.withhold_if_hostile(story.get("summary"), limit=130)
        summary = "" if bad else summ
    text = f"{headline}" + (f" -- {summary}" if summary and summary.lower() not in headline.lower() else "")
    age = age_days(story.get("published_at"))
    when = f"; published {story_date(story.get('published_at'))}" if age is not None else ""
    text = f"{text} ({reported}{': ' + who if who else ''}; {trust.replace('_', ' ')}{when})"
    data = {"story_id": story.get("id"), "source_count": n, "trust": trust, "published_at": story.get("published_at"),
            "category": story.get("category"), "flagged": flagged, "age_days": age}
    if window_hours:
        data["window_hours"] = window_hours
    rid = sink.add("news_story", outlets[0] if outlets else "news", text, url=story.get("url"),
                   data={k: v for k, v in data.items() if v not in (None, "")})
    digest = f"{headline[:110]} ({n} outlet{'s' if n != 1 else ''}, {trust.replace('_', ' ')})"
    return rid, digest


def _published(value: Any) -> datetime | None:
    try:
        when = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=timezone.utc)


def age_days(value: Any) -> float | None:
    """How old a story is, in days (None when it carries no date)."""
    when = _published(value)
    return round(max(0.0, (datetime.now(timezone.utc) - when).total_seconds() / 86400), 1) if when else None


def story_date(value: Any) -> str:
    when = _published(value)
    return f"{when.day} {when:%b %Y}" if when else ""


def stories_span(stories: list[dict]) -> str:
    """"published between 2 Dec 2026 and 14 Dec 2026", from the stories themselves and not from the window that was asked for."""
    dates = sorted(d for d in (_published(s.get("published_at")) for s in stories) if d)
    if not dates:
        return ""
    first, last = (story_date(d.isoformat()) for d in (dates[0], dates[-1]))
    return f"published on {first}" if first == last else f"published between {first} and {last}"


# UAE crypto regulation: a regulator's name is enough; a place needs a crypto term next to it. The desk's own tags are not
# enough: live, "UAE" stories were Nigerian refineries, Egyptian startups, European shares and a sports index.
_UAE_REGULATOR = re.compile(r"\b(?:VARA|ADGM|DFSA|FSRA|CBUAE)\b|\bvirtual assets regulatory authority\b|\bdigital dirham\b|\be-dirham\b", re.I)
_UAE_PLACE = re.compile(r"\b(?:uae|u\.a\.e|dubai|abu dhabi|sharjah|ras al khaimah|emirates|emirati|difc|dmcc)\b|دبي|الإمارات|الامارات|أبوظبي|أبو ظبي|ابوظبي", re.I)
_CRYPTO_TERM = re.compile(
    r"\b(?:crypto\w*|bitcoin|btc|ethereum|ether|solana|ripple|xrp|stable ?coins?|tokeni[sz]\w+|tokens?|blockchain|virtual[- ]assets?|digital[- ]assets?|"
    r"digital currenc\w+|cbdc|web3|defi|nfts?|vasps?|binance|okx|bybit|kraken|coinbase|deribit|tether|usdt|usdc|circle|bitget|kucoin|memecoins?)\b|"
    r"مشفر|كريبتو|بلوك ?تشين|بيتكوين|الأصول الافتراضية|الأصول الرقمية|العملات الرقمية|العملات المستقرة", re.I)


def uae_story(story: dict) -> bool:
    """Is this story about crypto or its rules in the UAE? Decided by its own words."""
    headline, summary = str(story.get("headline") or ""), str(story.get("summary") or "")
    text = f"{headline} {summary}"
    # ADGM and the DFSA also regulate banks and flats, so a regulator's name alone is not enough (passes_gate knows VARA is).
    return bool((_UAE_REGULATOR.search(text) or _UAE_PLACE.search(text))
                and (_CRYPTO_TERM.search(text) or passes_gate("crypto", headline, summary)))


# ----------------------------------------------------------------------- market
def evidence_from_market(sink: RowSink, market: dict | None) -> tuple[list[str], str]:
    ids: list[str] = []
    parts: list[str] = []
    if not market:
        return ids, "market data unavailable"
    fg = market.get("fear_greed") or {}
    if fg.get("value") is not None:
        text = f"Crypto Fear & Greed index: {fg.get('value')} ({fg.get('label') or 'n/a'})."
        ids.append(sink.add("market", "market", text, data={"fear_greed": fg.get("value")}))
        parts.append(f"Fear&Greed {fg.get('value')} ({fg.get('label')})")
    prices = market.get("prices") or {}
    lines, pdata = [], {}
    for sym in ("BTC", "ETH", "SOL"):
        p = prices.get(sym) or {}
        usd = fmt_usd(p.get("usd"))
        if usd:
            ch = fmt_pct(p.get("change_24h_pct"))
            lines.append(f"{sym} {usd}" + (f" ({ch} 24h)" if ch else ""))
            pdata[f"{sym.lower()}_usd"] = p.get("usd")
            if ch:
                pdata[f"{sym.lower()}_change_24h_pct"] = p.get("change_24h_pct")
    if lines:
        ids.append(sink.add("market", "market", "Spot prices: " + "; ".join(lines) + ".", data=pdata))
        parts.extend(lines)
    return ids, "; ".join(parts) or "market data unavailable"
