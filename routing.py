"""
routing.py -- deterministic query router for the "Ask" flow.

Why not just the LLM intent parser (intent.py)? It costs a Groq call before
anything useful happens, it only decides between "memecoin calls" and "news
claims" *in the Telegram DB* (which can be offline), and it cannot tell that
``PEPE`` is a token to look up while ``digital euro`` is a news topic. This
router decides, cheaply and testably:

    contract address in the text         -> token_address
    $TICKER / bare ticker / "check X"    -> token_ticker
    news-ish question                    -> news   (+ extracted topic)
    anything else                        -> general

``general`` falls through to the legacy Telegram-DB intent flow when that feed
is fresh, otherwise to the live news briefing.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from address_detect import detect_contract_address

# Assets people mean when they type a bare name: a news question, not a
# DexScreener ticker search (which would return wrapped/clone tokens).
MAJOR_ASSETS = {
    "btc", "bitcoin", "eth", "ethereum", "ether", "sol", "solana", "bnb", "xrp", "ripple", "ada",
    "cardano", "doge", "dogecoin", "usdt", "tether", "usdc", "crypto", "cryptocurrency", "defi",
    "nft", "nfts", "web3", "stablecoin", "stablecoins", "market", "markets", "news",
}

_NON_TICKER_WORDS = {"hello", "hi", "hey", "help", "thanks", "thank", "test", "ping", "yo", "gm", "what", "why", "how", "who", "when", "where", "ok", "okay", "yes", "no"}

_ARABIC_GREETING = re.compile(r"^(?:مرحبا|مرحبًا|أهلا|أهلًا|اهلا|هلا|سلام|السلام عليكم|صباح الخير|مساء الخير|شكرا|شكرًا)[\s!.،]*$")

_TICKER_STOPWORDS = {
    "THE", "AND", "FOR", "NOT", "ARE", "WHAT", "WHY", "HOW", "WHO", "ANY", "NEW", "NOW", "ALL", "CAN",
    "SEC", "ETF", "ETFS", "USD", "USA", "UAE", "CEO", "FED", "GDP", "CPI", "IPO", "API", "NFT", "DEFI",
    "AI", "US", "UK", "EU", "OK", "RWA", "KYC", "AML", "ATH", "FUD", "TVL", "DEX", "CEX", "DAO", "CBDC",
    "TOKEN", "COIN", "NEWS", "CHECK", "SCAN", "VERIFY", "SAFE", "RUG", "THIS", "THAT", "WITH", "FROM",
    "BTC", "ETH", "SOL", "BNB", "XRP", "ADA", "DOGE", "USDT", "USDC",
    # intensifiers that follow "is" in "this token is completely safe" (seen live: ticker "COMPLETELY")
    "COMPLETELY", "TOTALLY", "REALLY", "ACTUALLY", "DEFINITELY", "VERY", "STILL", "JUST", "ALSO", "ALWAYS",
    "NEVER", "ABSOLUTELY", "ENTIRELY", "FULLY", "PERFECTLY", "TRULY", "SURELY", "PROBABLY", "MAYBE", "ONLY",
}

_NEWS_WORDS = re.compile(
    r"\b(news|headlines?|latest|breaking|today|happening|happened|update|updates|announce[sd]?|announcement|"
    r"regulat\w*|sec|etf|etfs|lawsuit|sued|hack(?:ed|s)?|exploit(?:ed)?|breach|partnership|listing|"
    r"delist\w*|adoption|ban(?:ned|s)?|approv\w*|fed|rates?|inflation|stablecoins?|cbdc|digital euro|"
    r"trending|rally|crash|surge|plunge|market|markets|why is|what'?s (?:going on|happening)|"
    r"dubai|uae|abu dhabi|vara|adgm|institutional|bill|law|court|summit|conference|outlook)\b",
    re.IGNORECASE,
)
_TOKEN_WORDS = re.compile(
    r"\b(scan|verify|check|rug(?:ged|pull)?|honeypot|contract|address|mint|liquidity|token|coin|memecoin|"
    r"meme|pump\.?fun|ape|gem|scam|legit|safe|called|ca)\b",
    re.IGNORECASE,
)

_DOLLAR_TICKER = re.compile(r"(?<![\w$])\$([A-Za-z][A-Za-z0-9]{1,14})\b")
_CMD_TICKER = re.compile(
    r"\b(?:check|verify|scan|analy[sz]e|vet|audit|research|look\s+up|lookup)\s+(?:out\s+)?(?:the\s+)?"
    r"(?:token\s+|coin\s+)?\$?([A-Za-z][A-Za-z0-9]{1,14})\b",
    re.IGNORECASE,
)
_IS_X_PATTERN = re.compile(
    r"\bis\s+\$?([A-Za-z][A-Za-z0-9]{1,14})\s+(?:safe|legit|a\s+scam|a\s+rug|rugged|a\s+honeypot|real|verified|good)\b",
    re.IGNORECASE,
)
_ABOUT_PATTERN = re.compile(
    r"\b(?:know\s+about|tell\s+me\s+about|info\s+(?:on|about)|what\s+is)\s+\$?([A-Za-z][A-Za-z0-9]{1,14})\s*\??$",
    re.IGNORECASE,
)
_BARE = re.compile(r"^\$?([A-Za-z][A-Za-z0-9]{1,14})$")
_CAPS_WORD = re.compile(r"\b([A-Z][A-Z0-9]{2,11})\b")

_FILLER = re.compile(
    r"\b(any|anything|something|the|a|an|latest|recent|newest|breaking|news|headlines?|updates?|on|about|"
    r"regarding|for|what'?s|whats|what|is|are|was|were|there|happening|happened|going|go|with|in|of|to|at|"
    r"today|tonight|now|right|currently|current|tell|show|give|me|us|please|circulating|trending|"
    r"summar(?:y|ize|ise)|brief|briefing|overview|report|any\s+news|do|you|know|i|my|should|would|"
    r"can|could|has|have|had|been|this|that|week|day|days|hours?|last|past|so|far|new|more|latest)\b",
    re.IGNORECASE,
)
_GENERIC_TOPICS = {"crypto", "cryptocurrency", "cryptocurrencies", "market", "markets", "news", "today", "the market"}


@dataclass
class Route:
    kind: str                 # "token_address" | "token_ticker" | "news" | "general"
    ticker: str | None = None
    address: str | None = None
    topic: str | None = None  # news topic filter (None = top headlines)
    reason: str = ""


def extract_news_topic(text: str) -> str | None:
    """'any news on the digital euro' -> 'digital euro'; 'what is happening' -> None."""
    t = (text or "").lower().replace("\u2019", "").replace("'", "")
    t = re.sub(r"[^\w\s$.\-+/]", " ", t)
    t = _FILLER.sub(" ", t)
    t = re.sub(r"\s+", " ", t).strip(" .-+/")
    if len(t) < 3 or t in _GENERIC_TOPICS:
        return None
    return t[:80]


def _clean_ticker(raw: str | None) -> str | None:
    if not raw:
        return None
    t = raw.strip().lstrip("$")
    if not (2 <= len(t) <= 15):
        return None
    if t.upper() in _TICKER_STOPWORDS or t.lower() in MAJOR_ASSETS:
        return None
    return t.upper()


def classify_query(text: str) -> Route:
    text = (text or "").replace("\u2019", "'").strip()
    if not text:
        return Route("general", reason="empty")

    if _ARABIC_GREETING.match(text):
        return Route("general", reason="greeting / non-ticker word")

    detected = detect_contract_address(text)
    if detected:
        return Route("token_address", address=detected.address, reason="contract address in query")

    has_news = bool(_NEWS_WORDS.search(text))
    has_token = bool(_TOKEN_WORDS.search(text))

    m = _DOLLAR_TICKER.search(text)
    if m:
        tk = m.group(1)
        if has_news and not has_token:
            return Route("news", topic=tk.upper(), reason="news question about a $ticker")
        return Route("token_ticker", ticker=tk.upper().lstrip("$"), reason="$ticker in query")

    bare = _BARE.match(text)
    if bare:
        word = bare.group(1)
        if word.lower() in _NON_TICKER_WORDS:
            return Route("general", reason="greeting / non-ticker word")
        if word.lower() in MAJOR_ASSETS:
            return Route("news", topic=None if word.lower() in _GENERIC_TOPICS else word, reason="major asset name")
        return Route("token_ticker", ticker=word.upper(), reason="bare ticker")

    for pat in (_CMD_TICKER, _IS_X_PATTERN, _ABOUT_PATTERN):
        m = pat.search(text)
        if m:
            tk = _clean_ticker(m.group(1))
            if tk and (has_token or pat is not _ABOUT_PATTERN or m.group(1).isupper()):
                return Route("token_ticker", ticker=tk, reason="token question about a name")

    if has_news:
        return Route("news", topic=extract_news_topic(text), reason="news keywords")

    caps = [w for w in _CAPS_WORD.findall(text) if w not in _TICKER_STOPWORDS]
    if caps and has_token:
        return Route("token_ticker", ticker=caps[0], reason="ALLCAPS ticker with token wording")

    if has_token:
        return Route("general", reason="token wording without a ticker")
    return Route("general", topic=extract_news_topic(text), reason="no strong signal")
