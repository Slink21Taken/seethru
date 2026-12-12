"""Coin / entity alias tables, ticker extraction and query expansion.

Part of the Sentinel news engine (see API_CONTRACT.md section 1).

Design notes
------------
* ``extract_tickers`` is deliberately conservative.  Many coin symbols are
  ordinary English words or acronyms (NEAR, ONE, LINK, SUI, DOT, OP, ETC,
  DOGE-the-agency, ...).  Those are *ambiguous* and are only accepted when
  there is explicit crypto context: a cashtag (``$LINK``), a ``Name (SYM)``
  pattern, a trailing context word (``LINK token``), a trading-pair suffix
  (``LINK/USDT``) or the coin's unambiguous name (``Chainlink``).
* Names that are also common words (Avalanche, Polygon, Stellar, Cosmos, ...)
  are *weak*: they are accepted only capitalised AND when the text has crypto
  context.
* ``expand_query`` turns user input (ticker, name, phrase or regulation topic)
  into a ``QuerySpec`` used both to filter the article pool and to build
  query-driven source URLs.  Everything user-controlled is only ever used as an
  *encoded parameter value*, never to build a URL structure.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

# --------------------------------------------------------------------------
# Coin table:  SYMBOL | names (';' separated, '~' prefix = weak name) | flags
#   flags:  A = symbol is ambiguous (needs cashtag / context)
# --------------------------------------------------------------------------
_COIN_TABLE = """
BTC|Bitcoin;Bitcoin Core|
ETH|Ethereum;~Ether;Ethereum Foundation|
USDT|Tether;USDT|
BNB|BNB Chain;Binance Coin;BNB Smart Chain|
XRP|XRP Ledger;~Ripple|
SOL|Solana|
USDC|USD Coin;USDC|
DOGE|Dogecoin|A
TRX|~Tron;TRX|
ADA|Cardano|A
HYPE|Hyperliquid|A
AVAX|~Avalanche;Avalanche AVAX|
LINK|Chainlink|A
SUI|Sui Network;~Sui|A
XLM|~Stellar;Stellar Lumens|
BCH|Bitcoin Cash|
TON|Toncoin;The Open Network|A
LTC|Litecoin|
DOT|Polkadot|A
SHIB|Shiba Inu|
UNI|Uniswap|A
AAVE|Aave|
NEAR|NEAR Protocol;Near Protocol|A
ICP|Internet Computer|A
APT|Aptos|A
ETC|Ethereum Classic|A
XMR|Monero|
ATOM|~Cosmos;Cosmos Hub|A
FIL|Filecoin|A
ARB|Arbitrum|A
OP|~Optimism;OP Mainnet|A
INJ|Injective|A
TAO|Bittensor|A
RENDER|Render Network|A
IMX|Immutable X|A
STX|Stacks blockchain|A
HBAR|Hedera|
VET|VeChain|A
ALGO|Algorand|
FTM|Fantom|
SEI|Sei Network;~Sei|A
TIA|Celestia|A
PEPE|~Pepe;Pepe coin|
WIF|dogwifhat|A
BONK|~Bonk|
FLOKI|Floki|
JUP|~Jupiter;Jupiter exchange|A
PYTH|Pyth Network|A
ONDO|Ondo Finance;Ondo|A
ENA|Ethena|A
LDO|Lido DAO;~Lido|A
MKR|MakerDAO|
CRV|Curve Finance;Curve DAO|A
COMP|Compound Finance|A
SNX|Synthetix|
GMX|GMX|
DYDX|dYdX|
RUNE|THORChain|A
CAKE|PancakeSwap|A
SAND|The Sandbox|A
MANA|Decentraland|A
AXS|Axie Infinity|
GALA|Gala Games|A
APE|ApeCoin;Ape Coin|A
GRT|The Graph|A
ENS|Ethereum Name Service|A
LUNA|~Terra;Terra Luna|A
LUNC|Terra Classic;Luna Classic|
FET|Fetch.ai;Artificial Superintelligence Alliance|A
WLD|Worldcoin|A
TRUMP|Official Trump;TRUMP memecoin|A
PENGU|Pudgy Penguins|A
POL|Polygon Ecosystem Token;~Polygon|A
MATIC|MATIC|
KAS|Kaspa|
ZEC|Zcash|
DASH|Dash coin|A
XTZ|Tezos|
EOS|EOS network|A
NEO|NEO blockchain|A
IOTA|IOTA|
FLOW|Flow blockchain|A
THETA|Theta Network|A
KAVA|Kava|
EGLD|MultiversX;Elrond|
CRO|Cronos;Crypto.com Coin|A
OKB|OKB|
LEO|UNUS SED LEO|A
WBTC|Wrapped Bitcoin|
STETH|stETH|
XDC|XDC Network|
QNT|Quant network|A
MNT|Mantle|A
BGB|Bitget Token|
PI|Pi Network|A
WLFI|World Liberty Financial|
USDE|Ethena USDe|
DAI|Dai stablecoin|A
PYUSD|PayPal USD;PYUSD|
RLUSD|Ripple USD;RLUSD|
FDUSD|FDUSD|
CHZ|Chiliz|
BLUR|Blur marketplace|A
JASMY|JasmyCoin;JASMY|
BTT|BitTorrent|A
ONE|Harmony ONE|A
SC|Siacoin|A
ZIL|Zilliqa|
ENJ|Enjin|
CELO|Celo|A
ROSE|Oasis Network|A
MINA|Mina Protocol|A
AR|Arweave|A
ZRO|LayerZero|A
STRK|Starknet|A
ZK|zkSync|A
W|Wormhole|A
ETHFI|Ether.fi|A
EIGEN|EigenLayer|A
PENDLE|Pendle|
JTO|Jito|A
MOVE|Movement Labs|A
VIRTUAL|Virtuals Protocol|A
AI16Z|ai16z|
GOAT|Goatseus Maximus|A
MOG|Mog Coin|A
BRETT|Brett memecoin|A
POPCAT|Popcat|
TURBO|Turbo memecoin|A
SPX|SPX6900|A
XAUT|Tether Gold|
PAXG|PAX Gold|
BERA|Berachain|
IP|Story Protocol|A
KAITO|Kaito|A
SHELL|Shell protocol|A
"""

# Words that, directly after / before an ambiguous symbol, make it a coin.
_CTX_AFTER = {
    "token", "tokens", "coin", "coins", "price", "prices", "protocol", "network", "chain",
    "ecosystem", "staking", "etf", "etfs", "blockchain", "mainnet", "airdrop", "futures",
    "perpetual", "perp", "whales", "whale", "holders", "foundation", "labs", "dao", "rally",
    "rallies", "surges", "jumps", "drops", "falls", "slides", "soars", "plunges", "pumps",
}
_CTX_BEFORE_RE = r"(?:buy|sell|sold|bought|long|short|stake|staking|holding|hold|trade|trading)"

_CRYPTO_CTX_RE = re.compile(
    r"\b(crypto\w*|bitcoin\w*|ethereum|blockchain|token\w*|coin\w*|defi|web3|onchain|on-chain|"
    r"altcoin\w*|stablecoin\w*|nft\w*|wallet|exchange|mining|miner\w*|staking|airdrop|memecoin\w*|"
    r"layer[- ]?[12]|dex|dao|ledger|satoshi)\b",
    re.I,
)


@dataclass(frozen=True)
class Coin:
    symbol: str
    names: tuple[str, ...]          # strong names (case-insensitive)
    weak_names: tuple[str, ...]     # weak names (capitalised + crypto context)
    ambiguous: bool


def _parse_table() -> dict[str, Coin]:
    out: dict[str, Coin] = {}
    for line in _COIN_TABLE.strip().splitlines():
        sym, names, flags = line.split("|")
        strong, weak = [], []
        for n in names.split(";"):
            n = n.strip()
            if not n:
                continue
            (weak if n.startswith("~") else strong).append(n.lstrip("~"))
        out[sym] = Coin(sym, tuple(strong), tuple(weak), "A" in flags)
    return out


COINS: dict[str, Coin] = _parse_table()

# Display names for queries ("SOL" -> "Solana"): first strong name, else first weak
PRIMARY_NAME: dict[str, str] = {}
for _s, _c in COINS.items():
    cands = [n for n in _c.names if n.upper() != _s] or list(_c.names) or list(_c.weak_names)
    PRIMARY_NAME[_s] = (cands or [_s])[0]
PRIMARY_NAME.update({"BTC": "Bitcoin", "ETH": "Ethereum", "XRP": "XRP", "BNB": "BNB",
                     "SOL": "Solana", "DOGE": "Dogecoin", "ADA": "Cardano", "LINK": "Chainlink"})

# strong-name regex (case-insensitive) -> symbol
_STRONG_NAME_MAP: dict[str, str] = {}
_WEAK_NAME_MAP: dict[str, str] = {}
for _s, _c in COINS.items():
    for _n in _c.names:
        if _n.upper() != _s:  # bare symbols are handled by the symbol path
            _STRONG_NAME_MAP.setdefault(_n.lower(), _s)
    for _n in _c.weak_names:
        _WEAK_NAME_MAP.setdefault(_n, _s)
# "Bitcoin Cash" must beat "Bitcoin": handled by longest-first alternation.
_STRONG_RE = re.compile(
    r"(?<![\w$])(" + "|".join(re.escape(n) for n in sorted(_STRONG_NAME_MAP, key=len, reverse=True)) + r")(?![\w])",
    re.I,
)
_WEAK_RE = re.compile(
    r"(?<![\w$])(" + "|".join(re.escape(n) for n in sorted(_WEAK_NAME_MAP, key=len, reverse=True)) + r")(?![\w])"
)
_CASHTAG_RE = re.compile(r"(?<![\w$])\$([A-Za-z][A-Za-z0-9]{1,9})(?![\w])")
_UPPER_RE = re.compile(r"(?<![\w$.\-/])([A-Z][A-Z0-9]{1,9})(?![\w])")
_PAIR_RE = re.compile(r"(?<![\w$])([A-Z][A-Z0-9]{1,9})[/\-](?:USDT|USDC|USD|BTC|ETH|PERP)\b")


# phrases that look like a coin name but are not (places, idioms, products)
_NEGATIVE_RE = re.compile(
    r"Solana Beach|Sui generis|Terra Firma|Terra Nova|Polygon Mall|Tron Legacy|Avalanche (?:warning|danger|rescue|risk|control)|"
    r"Stellar (?:Blade|performance|results|year)|Cosmos (?:Hotel|Cinema|Ice)|Ripple effects?|Bitcoin Beach(?= hotel)", re.I)


def _is_shouting(text: str) -> bool:
    letters = [c for c in text if c.isalpha()]
    return len(letters) >= 12 and sum(c.isupper() for c in letters) / len(letters) > 0.8


def has_crypto_context(text: str) -> bool:
    return bool(_CRYPTO_CTX_RE.search(text))


def _ambiguous_symbol_ok(text: str, m: re.Match) -> bool:
    """Context test for an ambiguous UPPERCASE symbol occurrence."""
    sym = m.group(1)
    start, end = m.span(1)
    after = text[end:end + 24]
    before = text[max(0, start - 24):start]
    # "Chainlink (LINK)" / "(LINK)"
    if before.endswith("(") and after.startswith(")"):
        return True
    # trading pair LINK/USDT
    if re.match(r"[/\-](?:USDT|USDC|USD|BTC|ETH|PERP)\b", after):
        return True
    nxt = re.match(r"\s+([A-Za-z]+)", after)
    if nxt and nxt.group(1).lower() in _CTX_AFTER:
        return True
    # list of coins: "BTC, ETH and DOGE" / "DOGE, SHIB"
    m2 = re.match(r"\s*(?:,|/|&|and)\s*\$?([A-Z][A-Z0-9]{1,9})\b", after)
    if m2 and m2.group(1) in COINS and not COINS[m2.group(1)].ambiguous:
        return True
    m3 = re.search(r"\b\$?([A-Z][A-Z0-9]{1,9})\s*(?:,|/|&|and)\s*$", before)
    if m3 and m3.group(1) in COINS and not COINS[m3.group(1)].ambiguous:
        return True
    if re.search(_CTX_BEFORE_RE + r"\s+$", before, re.I):
        return True
    return False


def extract_tickers(title: str, summary: str = "", *, crypto_ctx: bool = False, limit: int = 5) -> list[str]:
    """Return known coin tickers mentioned in title/summary, most prominent first.

    ``crypto_ctx`` says the text is known to come from a crypto-specific outlet
    (weak names such as "Avalanche" are then trusted if capitalised).
    """
    title = title or ""
    summary = summary or ""
    seen: dict[str, float] = {}

    def add(sym: str, weight: float, pos: int):
        score = weight - pos / 100000.0
        if sym not in seen or score > seen[sym]:
            seen[sym] = score

    for part, w in ((title, 3.0), (summary, 1.0)):
        if not part:
            continue
        part_orig = part
        part = _NEGATIVE_RE.sub(" ", part)
        ctx = crypto_ctx or has_crypto_context(part) or (part_orig is summary and has_crypto_context(title))
        shouting = _is_shouting(part)
        # 1. cashtags -- explicit, accepted even for ambiguous symbols
        for m in _CASHTAG_RE.finditer(part):
            sym = m.group(1).upper()
            if sym in COINS:
                add(sym, w + 0.5, m.start())
        # 2. strong names (case-insensitive)
        for m in _STRONG_RE.finditer(part):
            sym = _STRONG_NAME_MAP[m.group(1).lower()]
            add(sym, w, m.start())
        # 3. weak names -- capitalised and crypto context
        if ctx:
            for m in _WEAK_RE.finditer(part):
                add(_WEAK_NAME_MAP[m.group(1)], w - 0.3, m.start())
        # 4. UPPERCASE symbols
        for m in _UPPER_RE.finditer(part):
            sym = m.group(1)
            coin = COINS.get(sym)
            if not coin:
                continue
            if coin.ambiguous:
                if shouting or not _ambiguous_symbol_ok(part, m):
                    continue
            elif shouting and len(sym) <= 2:
                continue
            add(sym, w - 0.1, m.start())
        for m in _PAIR_RE.finditer(part):
            if m.group(1) in COINS:
                add(m.group(1), w, m.start())
    # summary-only tickers: keep only when title found nothing, or repeated
    ordered = sorted(seen.items(), key=lambda kv: -kv[1])
    in_title = [s for s, sc in ordered if sc >= 2.0]
    if in_title:
        rest = [s for s, sc in ordered if sc < 2.0 and _count_mentions(summary, s) >= 2]
        return (in_title + rest)[:limit]
    return [s for s, _ in ordered][:limit]


def _count_mentions(text: str, sym: str) -> int:
    coin = COINS[sym]
    pats = [re.escape(sym)] + [re.escape(n) for n in coin.names + coin.weak_names]
    return len(re.findall(r"(?<![\w$])(?:\$?" + "|".join(pats) + r")(?![\w])", text, re.I if not coin.ambiguous else 0))


def resolve_coin(token: str) -> str | None:
    """Map 'sol', 'SOL', '$sol', 'Solana', 'solana' -> 'SOL' (or None).

    Ambiguous symbols (LINK, NEAR, ONE, ...) only resolve when typed in
    UPPERCASE, as a cashtag, or via an unambiguous name ("Chainlink").
    """
    raw = (token or "").strip()
    t = raw.lstrip("$")
    if not t:
        return None
    up = t.upper()
    coin = COINS.get(up)
    if coin is not None:
        if not coin.ambiguous or raw.startswith("$") or t.isupper():
            return up
    low = t.lower()
    if low in _STRONG_NAME_MAP:
        return _STRONG_NAME_MAP[low]
    for n, s in _WEAK_NAME_MAP.items():
        if n.lower() == low:
            return s
    return None


# --------------------------------------------------------------------------
# Regulation / topic aliases:  key -> (match phrases, search strings)
# --------------------------------------------------------------------------
TOPIC_ALIASES: dict[str, dict] = {
    "vara": {"phrases": ["VARA", "Virtual Assets Regulatory Authority"], "search": ["Dubai VARA crypto", "VARA virtual assets Dubai"]},
    "adgm": {"phrases": ["ADGM", "Abu Dhabi Global Market"], "search": ["ADGM digital assets", "Abu Dhabi ADGM crypto"]},
    "fsra": {"phrases": ["FSRA", "Financial Services Regulatory Authority"], "search": ["ADGM FSRA crypto"]},
    "dfsa": {"phrases": ["DFSA", "Dubai Financial Services Authority"], "search": ["DFSA crypto Dubai"]},
    "cbuae": {"phrases": ["CBUAE", "Central Bank of the UAE", "UAE central bank"], "search": ["CBUAE digital dirham", "UAE central bank crypto"]},
    "digital dirham": {"phrases": ["digital dirham"], "search": ["CBUAE digital dirham"]},
    "sca": {"phrases": ["SCA", "Securities and Commodities Authority"], "search": ["UAE SCA crypto Securities and Commodities Authority"]},
    "mica": {"phrases": ["MiCA", "Markets in Crypto-Assets"], "search": ["MiCA crypto regulation"]},
    "sec": {"phrases": ["SEC", "Securities and Exchange Commission"], "search": ["SEC crypto"]},
    "cftc": {"phrases": ["CFTC", "Commodity Futures Trading Commission"], "search": ["CFTC crypto"]},
    "fatf": {"phrases": ["FATF", "Financial Action Task Force"], "search": ["FATF crypto travel rule"]},
    "etf": {"phrases": ["ETF", "ETFs", "exchange-traded fund"], "search": ["crypto ETF"]},
    "cbdc": {"phrases": ["CBDC", "central bank digital currency"], "search": ["CBDC central bank digital currency"]},
    "stablecoin": {"phrases": ["stablecoin", "stablecoins"], "search": ["stablecoin"]},
    "defi": {"phrases": ["DeFi", "decentralized finance"], "search": ["DeFi"]},
    "uae": {"phrases": ["UAE", "United Arab Emirates", "Dubai", "Abu Dhabi"], "search": ["UAE crypto", "Dubai crypto"]},
    "dubai": {"phrases": ["Dubai"], "search": ["Dubai crypto"]},
    # macro words: without these "Fed" was looked up as a crypto token called FED and found nothing
    **{k: {"phrases": ["Fed", "FOMC", "Federal Reserve", "rate hike", "rate hikes", "rate cut", "rate cuts", "interest rate", "interest rates"], "search": ["Federal Reserve interest rates"]}
       for k in ("fed", "the fed", "fomc", "federal reserve", "interest rates", "interest rate", "fed rate", "fed rates", "rate hike", "rate cut")},
    "inflation": {"phrases": ["inflation", "CPI", "consumer prices"], "search": ["US inflation CPI"]},
    "cpi": {"phrases": ["inflation", "CPI", "consumer prices"], "search": ["US inflation CPI"]},
    "tariffs": {"phrases": ["tariff", "tariffs"], "search": ["tariffs markets"]},
}

# phrase-token aliases for AND-group matching ("bitcoin etf" -> {bitcoin|btc} AND {etf|etfs})
_TOKEN_GROUPS = [
    {"bitcoin", "btc"}, {"ethereum", "eth", "ether"}, {"solana", "sol"}, {"ripple", "xrp"},
    {"dogecoin", "doge"}, {"etf", "etfs"}, {"stablecoin", "stablecoins"},
    {"regulation", "regulations", "regulatory", "regulator", "regulators"},
    {"hack", "hacked", "hacks", "exploit", "exploited", "exploits", "breach"},
    {"dubai", "uae", "emirates"}, {"binance", "bnb"}, {"cardano", "ada"},
]
_TOKEN_GROUP_OF: dict[str, set[str]] = {}
for _g in _TOKEN_GROUPS:
    for _t in _g:
        _TOKEN_GROUP_OF[_t] = _g

_STOP = {"the", "a", "an", "of", "for", "and", "or", "in", "on", "to", "is", "are", "news", "latest", "about", "price", "today", "what", "why"}

MAX_QUERY_LEN = 120


def sanitize_query(q: str | None) -> str:
    """Normalise user input: strip control chars, collapse whitespace, cap length."""
    if not q:
        return ""
    q = re.sub(r"[\x00-\x1f\x7f]", " ", str(q))
    q = re.sub(r"\s+", " ", q).strip()
    return q[:MAX_QUERY_LEN]


@dataclass
class QuerySpec:
    raw: str
    norm: str                       # cache key: lowercase collapsed
    kind: str                       # empty | ticker | topic | phrase | token
    tickers: list[str] = field(default_factory=list)
    groups: list[set[str]] = field(default_factory=list)   # AND of OR-token-groups (phrase kind)
    phrases: list[str] = field(default_factory=list)       # literal alias phrases (topic kind)
    search_terms: list[str] = field(default_factory=list)  # strings for query-driven sources
    token: str = ""                 # for unknown single-token queries
    strict_token: bool = False      # unknown short token: uppercase/cashtag only
    original: str = ""              # the user's own text when the query was translated (Arabic -> English); raw is then English

    @property
    def is_empty(self) -> bool:
        return self.kind == "empty"


_ARABIC_RE = re.compile(r"[\u0600-\u06FF\u0750-\u077F\uFB50-\uFDFF\uFE70-\uFEFF]")
_ARABIC_MARKS = re.compile(r"[\u064B-\u065F\u0670\u0640]")           # tashkeel + tatweel


_GEO_TOPICS = {"dubai", "uae"}


def _norm_arabic(text: str) -> str:
    t = _ARABIC_MARKS.sub("", text)
    t = re.sub("[\u0623\u0625\u0622]", "\u0627", t)                  # alef variants -> alef
    return t.replace("\u0649", "\u064A").replace("\u0629", "\u0647")  # alef maksura -> ya, ta marbuta -> ha


# Arabic news queries ("دبي", "بيتكوين") otherwise only match Arabic-language articles, which the English-language
# sources almost never carry, so the search came back empty. Keys are written in normalised form (_norm_arabic).
_ARABIC_TERMS: dict[str, str] = {
    "دبي": "Dubai", "ابوظبي": "Abu Dhabi", "ابو ظبي": "Abu Dhabi", "الامارات": "UAE", "امارات": "UAE",
    "الامارات العربيه المتحده": "UAE", "بيتكوين": "Bitcoin", "بتكوين": "Bitcoin", "ايثريوم": "Ethereum", "ايثيريوم": "Ethereum",
    "اثيريوم": "Ethereum", "ايثر": "Ethereum", "سولانا": "Solana", "ريبل": "XRP", "تيثر": "Tether", "دوجكوين": "Dogecoin",
    "دوغكوين": "Dogecoin", "بينانس": "Binance", "باينانس": "Binance", "كاردانو": "Cardano",
    "عملات رقميه": "crypto", "عمله رقميه": "crypto", "العملات الرقميه": "crypto", "العملات المشفره": "crypto", "عملات مشفره": "crypto",
    "كريبتو": "crypto", "كربتو": "crypto", "العملات المستقره": "stablecoin", "عملات مستقره": "stablecoin",
    "فارا": "VARA", "سلطه تنظيم الاصول الافتراضيه": "VARA", "سوق ابوظبي العالمي": "ADGM", "مصرف الامارات المركزي": "CBUAE",
    "المصرف المركزي": "CBUAE", "الاصول الرقميه": "digital assets", "الاصول الافتراضيه": "digital assets", "الدرهم الرقمي": "digital dirham",
    "تنظيم": "regulation", "لوائح": "regulation", "ترخيص": "license", "صندوق المؤشرات": "ETF", "صناديق المؤشرات": "ETF",
}
_ARABIC_FILLER = {"اخبار", "خبر", "عن", "في", "من", "مع", "على", "الى", "اخر", "احدث", "ما", "هي", "هو", "و", "ال"}


def translate_arabic_query(q: str) -> str | None:
    """'اخبار دبي' -> 'Dubai'; None when the query is not Arabic or contains words we cannot translate."""
    if not _ARABIC_RE.search(q or ""):
        return None
    words = _norm_arabic(q).split()
    out: list[str] = []
    i = 0
    while i < len(words):
        for n in (4, 3, 2, 1):                              # longest alias first
            chunk = " ".join(words[i:i + n])
            alias = _ARABIC_TERMS.get(chunk) or (_ARABIC_TERMS.get(chunk[2:]) if chunk.startswith("\u0627\u0644") else None)
            if alias:
                out.append(alias)
                i += n
                break
        else:
            w = words[i]
            if w in _ARABIC_FILLER:
                i += 1
            elif _ARABIC_RE.search(w):
                return None                                 # an Arabic word we cannot translate: search it literally
            else:
                out.append(w)                               # Latin word mixed into the query (e.g. "ابوظبي VARA")
                i += 1
    text = " ".join(dict.fromkeys(out)).strip()
    return text or None


def expand_query(query: str | None) -> QuerySpec:
    """Turn user input into a QuerySpec (ticker / topic / token / phrase)."""
    q = sanitize_query(query)
    if not q:
        return QuerySpec(raw="", norm="", kind="empty")
    english = translate_arabic_query(q)
    if english and english.lower() != q.lower():
        spec = expand_query(english)
        spec.original = q
        return spec
    norm = q.lower()
    spec = QuerySpec(raw=q, norm=norm, kind="phrase")

    # 1. regulation / theme topic alias (exact key)
    key = norm.strip("$ ")
    if key not in TOPIC_ALIASES and key.endswith("s") and key[:-1] in TOPIC_ALIASES:
        key = key[:-1]                                      # "stablecoins" -> the stablecoin topic
    if key in TOPIC_ALIASES:
        t = TOPIC_ALIASES[key]
        spec.kind = "topic"
        spec.phrases = list(t["phrases"])
        spec.search_terms = list(t["search"])
        return spec

    # 2. coin ticker / coin name
    sym = resolve_coin(q)
    if sym:
        spec.kind = "ticker"
        spec.tickers = [sym]
        spec.search_terms = [f"{PRIMARY_NAME.get(sym, sym)} crypto"]
        return spec

    toks = re.findall(r"[\w$.\-]+", q, flags=re.UNICODE)
    meaningful = [t for t in toks if t.lower() not in _STOP]

    # 3. single unknown token (project name / small-cap ticker)
    if len(meaningful) <= 1:
        tok = (meaningful[0] if meaningful else q).lstrip("$")
        spec.kind = "token"
        spec.token = tok
        spec.strict_token = len(tok) <= 4 or (tok.isupper() and len(tok) <= 6)
        spec.search_terms = [f"{tok} crypto" if len(tok) > 4 else f"{tok} cryptocurrency token"]
        return spec

    # 4. phrase -> AND of alias groups; known coin names widen their group
    groups: list[set[str]] = []
    for t in meaningful:
        low = t.lower().lstrip("$")
        g = set(_TOKEN_GROUP_OF.get(low, {low}))
        s = resolve_coin(t)
        if s:
            g.add(s.lower())
            for n in COINS[s].names:
                if " " not in n:
                    g.add(n.lower())
        groups.append(g)
    spec.groups = groups
    spec.search_terms = [q]
    spec.tickers = [s for s in (resolve_coin(t) for t in meaningful) if s]
    return spec


_RE_CACHE: dict[tuple, re.Pattern] = {}


def _cached_word_re(term: str, cs: bool) -> re.Pattern:
    k = (term, cs)
    p = _RE_CACHE.get(k)
    if p is None:
        if len(_RE_CACHE) > 1024:
            _RE_CACHE.clear()
        p = _RE_CACHE[k] = re.compile(
            r"(?<![\w$])" + re.escape(term) + r"(?:s|es)?(?![\w])", 0 if cs else re.I)
    return p


def match_score(spec: QuerySpec, title: str, summary: str, tickers: list[str],
                title_tickers: list[str] | None = None) -> float:
    """0 = no match; >0 = match strength (title hits weigh more).

    ``tickers`` are the article's guarded ticker extraction (full list).
    """
    if spec.is_empty:
        return 1.0
    title = title or ""
    summary = summary or ""
    text = f"{title} . {summary}"
    if spec.kind == "ticker":
        sym = spec.tickers[0]
        if sym in tickers:
            return 2.0 if title_tickers is not None and sym in title_tickers else 1.0
        return 0.0
    if spec.kind == "topic":
        best = 0.0
        for ph in spec.phrases:
            p = _cached_word_re(ph, ph.isupper() and len(ph) <= 6)
            if p.search(title):
                best = max(best, 2.0)
            elif p.search(summary):
                best = max(best, 1.0)
        if best and spec.norm.strip("$ ") in _GEO_TOPICS:
            # "Dubai" / "UAE" name a place, not a crypto subject: a prison release or a football score must not pass
            # just because it says Dubai (seen live: the Dubai query led with "Two British men freed after 18 years").
            from news_text import GATES
            if not GATES["crypto"].search(text):
                return 0.0
        return best
    if spec.kind == "token":
        tok = spec.token
        if spec.strict_token:
            up = _cached_word_re(tok.upper(), True)
            cash = re.compile(r"(?<![\w$])\$" + re.escape(tok) + r"(?![\w])", re.I)
            if up.search(title) or cash.search(title):
                return 2.0
            if up.search(summary) or cash.search(summary):
                return 1.0
            return 0.0
        p = _cached_word_re(tok, False)
        if p.search(title):
            return 2.0
        return 1.0 if p.search(summary) else 0.0
    # phrase: every group must hit somewhere
    hit_title = 0
    for g in spec.groups:
        in_title = any(_cached_word_re(t, False).search(title) for t in g)
        if not in_title and not any(_cached_word_re(t, False).search(text) for t in g):
            return 0.0
        hit_title += 1 if in_title else 0
    if spec.tickers and title_tickers and any(t in title_tickers for t in spec.tickers):
        hit_title += 1
    return 1.0 + hit_title / max(1, len(spec.groups))


def encode_query_param(value: str) -> str:
    """URL-encode a user-derived value for use as a single query-parameter value."""
    from urllib.parse import quote_plus
    return quote_plus(sanitize_query(value), safe="")
