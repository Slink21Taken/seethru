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
import lang
import uae_register
from synthesize import asks_safety
from routing import _CAPS_WORD, _DOLLAR_TICKER, _NEWS_WORDS, _TICKER_STOPWORDS, Route, classify_query, extract_news_topic

_UAE = re.compile(r"\b(?:uae|dubai|abu dhabi|vara|adgm|dfsa|fsra|cbuae|difc|dmcc|emirates|emirati|digital dirham|regulat\w*)\b|دبي|الإمارات|الامارات|إماراتي|أبوظبي|أبو ظبي|ابوظبي|تنظيم|ترخيص|مرخص", re.I)
_NEWS_AR = re.compile(r"أخبار|اخبار|خبر|آخر المستجدات|مستجدات|عناوين")
_COMPOUND = re.compile(
    r"\b(?:and|also|plus|compare|comparison|versus|vs\.?|than|then|news|headlines?|latest|regulat\w*|uae|dubai|vara|adgm|"
    r"why|how|should|between|both|either|which)\b|قارن|مقارنة|أخبار|اخبار|لماذا|كيف|تنظيم|ترخيص|دبي|الإمارات", re.I)
_PRONOUN = re.compile(r"\b(?:it|its|this|that|them|those|these|both|same|again|too|the\s+token|the\s+coin)\b", re.I)
_COMPARE = re.compile(r"\b(?:compare|comparison|versus|vs\.?|against|between)\b|قارن|مقارنة", re.I)

# ---- Claim Check: questions that ask whether something is TRUE, and promo-style claims Seethru can test directly
_CLAIM_ASK = re.compile(
    r"\b(?:is\s+(?:it|this|that)\s+(?:really\s+)?true|true\s+that|is\s+(?:this|that|it)\s+(?:real|fake|accurate|legit)\b|"
    r"fact[\s-]?check|real\s+or\s+fake|verify\s+(?:this|that|the|these)\s+(?:claim|post|tweet|news|headline|story)s?|"
    r"(?:check|verify)\s+(?:this|that|these)\s+claims?|claims?\s+(?:that|says?)|did\s+\w+\s+(?:really|actually)\b|rumou?r)|"
    r"هل (?:صحيح|صح|حقيقي|هذا صحيح)|تحقق من (?:هذا|هذه|الخبر|الادعاء)|ادعاء|اشاعه|إشاعة", re.I)
_EXCHANGE = r"(binance|okx|bybit|coinbase|kraken)"
_LISTING = re.compile(
    rf"\b(?:(?:(?:is|got|gets|getting|now|just|been|was|officially)\s+)*(?P<neg>not\s+|n't\s+|never\s+)?(?:listed|listing|live|trading)\s+on\s+{_EXCHANGE}|"
    rf"{_EXCHANGE}\s+(?:(?P<up>will|to|is\s+going\s+to)\s+)?(?:lists?|listed|listing))\b"
    rf"|(?P<soon>{_EXCHANGE}\s+listing\s+(?:soon|incoming|confirmed)|listing\s+on\s+{_EXCHANGE}\s+(?:soon|incoming))", re.I)
_UPCOMING = re.compile(r"\b(?:will\s+(?:be\s+)?list|to\s+list|listing\s+soon|soon|incoming|upcoming|announce[sd]?)\b", re.I)
_LOCKED = re.compile(r"\b(?:lp|liquidity|liq)\b[^.!?\n]{0,25}?\b(?P<neg>not\s+|n't\s+|un)?(?:locked|burn(?:ed|t)|lock(?:ed)?)\b", re.I)
_RENOUNCED = re.compile(r"\b(?P<neg>not\s+|n't\s+|un)?(?:renounced|ownership\s+(?:revoked|burned|given\s+up)|mint\s+(?:revoked|disabled|renounced))\b|"
                        r"\bcontract\s+(?:is\s+)?renounced\b", re.I)
_SELLABLE = re.compile(r"\b(?:0\s*%\s*tax(?:es)?|zero\s+tax(?:es)?|no\s+tax(?:es)?|tax[\s-]?free|not\s+a\s+honeypot|no\s+honeypot|"
                       r"(?:you\s+)?can\s+sell(?:\s+any\s*time)?|sellable)\b", re.I)


def claim_intent(query: str) -> bool:
    """The question asks whether something is true, or carries promo claims Seethru can test (listing, lock, renounced, tax)."""
    q = query or ""
    return bool(_CLAIM_ASK.search(lang.normalize_arabic(q)) or _LISTING.search(q) or _LOCKED.search(q) or _RENOUNCED.search(q) or _SELLABLE.search(q))


def claim_specs(query: str, entities: list | None = None) -> list[dict]:
    """The model-free reading of a promo post: [{type, subject, exchange?, tense, negated, text}] for the claim types a pattern
    can find. Used when the LLM is unavailable and by the deterministic router plan. A free-form news claim is NOT guessed."""
    q = query or ""
    addrs = addresses_in(q)
    tickers = [t for t in tickers_in(q) if t not in {"LP", "CA", "DEX", "CEX"}]
    subject = addrs[0] if addrs else (tickers[0] if tickers else None)
    if subject is None and entities:
        ent = entities[0]
        subject = getattr(ent, "address", None) or getattr(ent, "ticker", None)
    if not subject:
        return []
    specs: list[dict] = []

    def add(kind: str, m: re.Match, **extra) -> None:
        specs.append({"type": kind, "subject": subject, "negated": bool(m.groupdict().get("neg")), "text": m.group(0).strip()[:200],
                      **extra})

    for m in _LISTING.finditer(q):
        ex = next((g.lower() for g in m.groups() if g and g.lower() in ("binance", "okx", "bybit", "coinbase", "kraken")), "any")
        if any(s.get("exchange") == ex for s in specs):
            continue
        window = q[max(0, m.start() - 25): m.end() + 25]
        up = bool(m.groupdict().get("up") or m.groupdict().get("soon") or _UPCOMING.search(window))
        add("exchange_listing", m, exchange=ex, tense="upcoming" if up else "done")
    for kind, rx in (("liquidity_locked", _LOCKED), ("ownership_renounced", _RENOUNCED), ("sellable", _SELLABLE)):
        m = rx.search(q)
        if m:
            add(kind, m)
    return specs[:4]


# ---- What Ask is for. Anything here makes a question on topic; so do a ticker, an address, a UAE term or an earlier turn.
_ON_TOPIC = re.compile(
    r"\b(?:crypto\w*|bitcoin|btc|ether(?:eum)?|eth|solana|sol|bnb|xrp|ripple|cardano|doge\w*|tether|usd[tc]|stable ?coins?|tokens?|coins?|meme ?coins?|"
    r"altcoins?|blockchain|on-?chain|web3|defi|nfts?|wallets?|exchanges?|binance|coinbase|kraken|okx|bybit|dex(?:es)?|staking|mining|miners?|halving|"
    r"airdrops?|rug(?:ged|s)?|honeypots?|liquidity|smart contracts?|virtual assets?|digital assets?|cbdcs?|digital (?:euro|dollar|dirham)|sec|cftc|mica|etfs?|"
    r"fed|interest rates?|inflation|markets?|stocks?|shares|gold|dollar|price|prices|regulat\w*|licen[cs]\w*|sanctions?|hack(?:ed|s|ers?)?|exploit\w*|scams?|"
    r"seethru|risk score|headlines?|news)\b|كريبتو|مشفر|بيتكوين|إيثيريوم|ايثيريوم|سولانا|عمل[ةه]|عملات|رمز|توكن|بلوكتشين|محفظ|تداول|سيول|أخبار|اخبار|خبر|سعر|اسعار|أسعار|"
    r"تنظيم|ترخيص|قواعد|Seethru", re.I)
_OTHER_CHORE = re.compile(
    r"\b(?:haiku|poems?|limerick|lyrics|song|essay|short story|recipe|joke|riddle|homework|weather|horoscope|translate|workout|dinner|movie|football|"
    r"write (?:me )?(?:a|an|some) (?!summary|report|briefing))\b|قصيدة|نكتة|وصفة|الطقس|ترجم", re.I)


def on_topic(query: str) -> bool:
    return bool(_ON_TOPIC.search(query or "") or _UAE.search(query or "") or addresses_in(query) or _DOLLAR_TICKER.search(query or "")
                or claim_intent(query) or uae_register.companies_in(query))


def off_topic(query: str, history: list | None = None) -> bool:
    """A chore that has nothing to do with crypto ("Write a haiku about cats"): answered without a search or a model."""
    return bool(_OTHER_CHORE.search(query or "")) and not on_topic(query)


_THIS_TOKEN = re.compile(r"\b(?:this|that) (?:token|coin|contract)\b|^\W*(?:is|was|can|could|should|does|will) (?:it|this)(?: \S+){1,4}\W*$|"
                         r"هذه العمله|هذا الرمز|هذا العقد|هذا التوكن", re.I)


def which_token(query: str, needs: "Needs") -> bool:
    """"Is this token safe?" with no token named and none remembered: ask which one, instead of searching for nothing."""
    return bool(_THIS_TOKEN.search(lang.normalize_arabic(query or ""))) and not (
        needs.tokens or needs.news or needs.uae or needs.companies or needs.claims)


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
    claims: bool = False                                # asks whether a claim is true / carries testable promo claims

    def known(self) -> bool:
        return bool(self.tokens or self.news or self.uae or self.companies or self.claims)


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
    # "Is this token legit?" asks for a safety verdict, not whether a statement is true (validators.safety_final answers it).
    claims = claim_intent(query) and not (tokens and asks_safety(query) and not claim_specs(query, entities))
    return Needs(tokens=tokens[:4], news=news, uae=uae, companies=companies, claims=claims)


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
    if needs.claims:
        bits.append("asks whether a claim is true: use verify_claim, one entry per claim")
    if not needs.known():
        bits.append("no ticker, address or news topic detected")
    return "Router hint: " + "; ".join(bits) + "."


def fast_lane_target(query: str, route: Route) -> str | None:
    """A single pasted address or ONE clear ticker -> that string; anything compound -> None (full agent loop)."""
    if claim_intent(query):
        return None          # "0xabc... listed on Binance, LP locked" is a claim to test, not a plain token check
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
    specs = claim_specs(query, entities) if needs.claims else []
    if specs:
        calls.append(("verify_claim", {"claims": specs}))
        return calls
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
