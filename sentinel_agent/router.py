"""
sentinel_agent/router.py -- the deterministic side of routing (no LLM, no app internals).

routing.classify_query gives a coarse Route. This module turns it into
  * ``hint``            -- one line handed to the planner as a prompt hint;
  * ``fast_lane_target``-- a pasted address or ONE clear ticker is handled with ZERO planning-LLM calls;
  * ``plan_calls``      -- the deterministic fallback plan (used when the model is malformed twice, or answers with
                           no tool call before any evidence exists), executed through the same executor;
  * ``Needs``           -- what the question visibly asks for, used for the cheap coverage check that lets the loop
                           skip the final "am I done?" planner turn (every skipped turn saves ~2k tokens of the
                           free tier's 8k/minute).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from address_detect import EVM_PATTERN, SOLANA_PATTERN
import uae_register
from routing import _CAPS_WORD, _DOLLAR_TICKER, _NEWS_WORDS, _TICKER_STOPWORDS, Route, classify_query, extract_news_topic

_UAE = re.compile(r"\b(?:uae|dubai|abu dhabi|vara|adgm|dfsa|fsra|cbuae|difc|dmcc|emirates|emirati|digital dirham|regulat\w*)\b|دبي|الإمارات|الامارات|إماراتي|أبوظبي|أبو ظبي|ابوظبي|تنظيم|ترخيص|مرخص", re.I)
_NEWS_AR = re.compile(r"أخبار|اخبار|خبر|آخر المستجدات|مستجدات|عناوين")
_COMPOUND = re.compile(
    r"\b(?:and|also|plus|compare|comparison|versus|vs\.?|than|then|news|headlines?|latest|regulat\w*|uae|dubai|vara|adgm|"
    r"why|how|should|between|both|either|which)\b|قارن|مقارنة|أخبار|اخبار|لماذا|كيف|تنظيم|ترخيص|دبي|الإمارات", re.I)
_PRONOUN = re.compile(r"\b(?:it|its|this|that|them|those|these|both|same|again|too|the\s+token|the\s+coin)\b", re.I)
_COMPARE = re.compile(r"\b(?:compare|comparison|versus|vs\.?|against|between)\b|قارن|مقارنة", re.I)


def classify(query: str) -> Route:
    return classify_query(query)


def addresses_in(text: str) -> list[str]:
    seen: list[str] = []
    for m in list(EVM_PATTERN.finditer(text or "")) + list(SOLANA_PATTERN.finditer(text or "")):
        if m.group(0) not in seen:
            seen.append(m.group(0))
    return seen


def tickers_in(text: str) -> list[str]:
    out: list[str] = []
    for m in _DOLLAR_TICKER.finditer(text or ""):
        t = m.group(1).upper()
        if t not in out:
            out.append(t)
    if not out:
        for w in _CAPS_WORD.findall(text or ""):
            if w not in _TICKER_STOPWORDS and w not in out and not _UAE.fullmatch(w):
                out.append(w)
    return out


@dataclass
class Needs:
    tokens: list[str] = field(default_factory=list)     # tickers (UPPER) / addresses (lower) the question names
    news: bool = False
    uae: bool = False
    companies: list[str] = field(default_factory=list)  # companies whose UAE licence is asked about

    def known(self) -> bool:
        return bool(self.tokens or self.news or self.uae or self.companies)


def derive_needs(query: str, entities: list | None = None) -> Needs:
    addrs = [a.lower() if len(a) > 20 else a for a in addresses_in(query)]
    tickers = [t for t in tickers_in(query) if t not in {a.upper() for a in addrs}]
    tokens = [*addrs, *tickers][:3]
    for ent in (entities or []) if _PRONOUN.search(query or "") else []:
        t = getattr(ent, "ticker", None) or getattr(ent, "address", None)
        if t:
            t = t.upper() if len(t) <= 20 else t.lower()
            if t not in tokens:
                tokens.append(t)
    uae = bool(_UAE.search(query or ""))
    news = bool(_NEWS_WORDS.search(query or "") or _NEWS_AR.search(query or "")) and not uae       # a UAE-regulation search already covers "news"
    companies = uae_register.companies_in(query) if uae else []
    tokens = [t for t in tokens if t.lower() not in {c.lower() for c in companies}]      # "Is OKX licensed ..." is about the company
    return Needs(tokens=tokens[:4], news=news, uae=uae, companies=companies)


def hint(route: Route, needs: Needs) -> str:
    bits = [f"query looks like: {route.kind.replace('_', ' ')} ({route.reason})"]
    if needs.tokens:
        bits.append("tokens named: " + ", ".join(needs.tokens))
    if needs.news:
        bits.append("asks for news")
    if needs.uae:
        bits.append("asks about UAE / regulation")
    if needs.companies:
        bits.append("asks whether these companies are licensed: " + ", ".join(needs.companies))
    if not needs.known():
        bits.append("no ticker, address or news topic detected")
    return "Router hint: " + "; ".join(bits) + "."


def fast_lane_target(query: str, route: Route) -> str | None:
    """A single pasted address or ONE clear ticker -> that string; anything compound -> None (full agent loop)."""
    if route.kind == "token_address":
        addrs = addresses_in(query)
        if len(addrs) == 1 and not re.search(r"\b(?:compare|vs\.?|versus|and|also|news|regulat\w*)\b", re.sub(r"https?://\S+", "", query), re.I):
            return addrs[0]
        return None
    if route.kind == "token_ticker" and route.ticker:
        cashtags = {m.group(1).upper() for m in _DOLLAR_TICKER.finditer(query)}
        if len(cashtags) > 1 or addresses_in(query) or _COMPOUND.search(query):
            return None
        return route.ticker
    return None


def plan_calls(route: Route, query: str, entities: list | None = None) -> list[tuple[str, dict]]:
    """The deterministic plan: [(tool, args-without-why)] built only from the router's reading of the query."""
    needs = derive_needs(query, entities)
    calls: list[tuple[str, dict]] = []
    tokens = needs.tokens
    if tokens:
        if len(tokens) == 2 and _COMPARE.search(query):
            calls.append(("compare_tokens", {"a": tokens[0], "b": tokens[1]}))
        else:
            calls.append(("check_token", {"queries": tokens[:3]}))
    elif route.kind in ("token_address", "token_ticker"):
        target = route.address or route.ticker
        if target:
            calls.append(("check_token", {"queries": [target]}))
    elif _PRONOUN.search(query or "") and entities:
        refs = [getattr(e, "ticker", None) or getattr(e, "address", None) for e in entities]
        refs = [r for r in refs if r][:2]
        if refs:
            calls.append(("check_token", {"queries": refs}))
    topic = route.topic or extract_news_topic(query)
    if needs.companies:
        calls.append(("check_uae_licence", {"companies": needs.companies}))
    if needs.uae:
        calls.append(("uae_regulatory_search", {"queries": [topic] if topic and not tokens else []}))
    if needs.news or (not calls and route.kind in ("news", "general") and not route.reason.startswith("token wording")):
        queries = [t for t in tokens if not len(t) > 20][:2] if needs.news and tokens else ([topic] if topic else [])
        calls.append(("search_news", {"queries": queries}))
    return calls
