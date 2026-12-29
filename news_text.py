"""Text utilities for the Seethru news engine: HTML stripping, URL
canonicalisation, date parsing, title tokenisation / similarity, crypto-aware
sentiment, category classification and theme detection.

Everything here is pure and deterministic (no network, no clock except
``parse_date``'s future-date clamp, which accepts ``now``).
"""
from __future__ import annotations

import calendar
import html
import math
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit, urlunsplit

# --------------------------------------------------------------------------
# HTML -> plain text
# --------------------------------------------------------------------------
_BLOCK_TAGS = {"p", "br", "div", "li", "ul", "ol", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "table", "figure"}
_SKIP_TAGS = {"script", "style", "noscript", "iframe", "svg", "head"}


class _TextExtractor(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in _SKIP_TAGS:
            self._skip += 1
        elif tag in _BLOCK_TAGS:
            self.parts.append(" ")

    def handle_endtag(self, tag):
        if tag in _SKIP_TAGS and self._skip:
            self._skip -= 1
        elif tag in _BLOCK_TAGS:
            self.parts.append(" ")

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)


_BOILERPLATE_RES = [
    re.compile(r"\bThe post .{0,300}? appeared first on [^.]{0,120}\.?", re.I | re.S),
    re.compile(r"\bAppeared first on [^.]{0,120}\.?", re.I),
    re.compile(r"\s*(?:\[\s*(?:…|\.\.\.|&#8230;|&hellip;)\s*\]|(?:\.\.\.|…)\s*(?:Read more|Continue reading|Read the full story)[^.]{0,40})\s*$", re.I),
    re.compile(r"\b(?:Read more|Continue reading|Click here to read more|Read the full (?:article|story))\b[^.]{0,60}$", re.I),
    re.compile(r"\bSubscribe to (?:our )?newsletter\b.*$", re.I),
]
# every pattern above needs one of these (or a "]"), lower-case
_BOILERPLATE_HINTS = ("first on", "read more", "continue reading", "read the full", "subscribe to")
_ZW_RE = re.compile("[​‌‍⁠﻿­]")
_WS_RE = re.compile(r"\s+")


def strip_html(text: str | None, max_len: int | None = None) -> str:
    """HTML -> plain text. Strips tags/scripts, decodes entities (twice, for
    double-encoded feeds), removes WordPress boilerplate, collapses spaces."""
    if not text:
        return ""
    s = str(text)
    for _ in range(2):  # double-encoded entities (&amp;amp; -> &amp; -> &)
        if "&" in s and re.search(r"&(?:#\d+|#x[0-9a-fA-F]+|[a-zA-Z]{2,8});", s):
            s = html.unescape(s)
        else:
            break
    if "<" in s:
        p = _TextExtractor()
        try:
            p.feed(s)
            p.close()
            s = "".join(p.parts)
        except Exception:  # malformed markup: fall back to regex
            s = re.sub(r"<[^>]*>", " ", s)
    s = html.unescape(s)
    s = _ZW_RE.sub("", s)
    s = s.replace("\xa0", " ")
    s = _WS_RE.sub(" ", s).strip()
    low = s.lower()
    if "]" in s or any(w in low for w in _BOILERPLATE_HINTS):      # the regexes are costly and almost never match
        for r in _BOILERPLATE_RES:
            s = r.sub("", s).strip()
    if max_len is not None:
        s = truncate(s, max_len)
    return s


def truncate(s: str, n: int) -> str:
    if len(s) <= n:
        return s
    cut = s[: n - 1]
    sp = cut.rfind(" ")
    if sp > n * 0.6:
        cut = cut[:sp]
    return cut.rstrip(" ,;:-.") + "…"


def clean_title(title: str | None, outlet: str | None = None) -> str:
    """Plain-text title with a trailing ' - Outlet' / ' | Outlet' removed."""
    t = strip_html(title)
    if outlet:
        o = re.escape(outlet.strip())
        t2 = re.sub(r"\s+[-–—|:]\s+" + o + r"\s*$", "", t, flags=re.I)
        if t2:
            t = t2
    return t[:300]


# Price tickers, converters, "how to buy" and chart-idea pages come back from news searches but report nothing. Left in, they
# were BONK's only two "news stories" and reached token cards, alerts and the agent as evidence.
_REFERENCE_PAGE = re.compile(
    r"\blive (?:exchange rate|price|chart|\w+ price\b)|\bexchange rate\b.*\bto\b|\bto\b.*\blive exchange rate\b|"
    r"\bprice today\b.*(?:\||live|chart|quotes?|market cap)|\bprices?\b\s*(?:,|&|and)\s*(?:live )?charts?\b|\bprice (?:chart|history)\b|"
    r"\bquotes? (?:&|and) news\b|^\s*(?:convert|buy|swap|exchange) [\d.]*\s*[\w ()]{1,40}\b(?:to|with|for) [\w ()]+(?:\||$)|"
    r"\([A-Z0-9]{2,12}\)\s*[-\u2013]\s*\$[\d.,]+\s*$|\bcrypto prediction market\b|\bhow to buy\b|"
    r"\b(?:exchange|broker|wallet) review 20\d\d\b|\bby \w*(?:Labs|Trader|Trades|_FX)\s*$|\border blocks?\b|^\s*#\w+|"
    r"\bstock quote\b|\bred packet code\b|\bexchange review\b.*\bbuy\b|\([A-Z]{3,5} - [A-Z]{3,5}\)\s*$", re.I)


def is_reference_page(title: str) -> bool:
    """True for a price page, converter, chart idea or product page rather than a report about something that happened."""
    return bool(_REFERENCE_PAGE.search(title or ""))


# Advertising written as news. Live, on token reports: "5 Best Crypto Presales to Buy Now Before 2027", "20+ Best Bonk Coin (BONK)
# Casinos & Gambling Sites". A report ABOUT such a scheme (a lawsuit, a hack) is news and stays.
_ADVERT = re.compile(
    r"\bpre-?sales?\b|\bcasinos?\b|\bgambling\b|\bbetting sites?\b|\bsportsbooks?\b|\b(?:promo|bonus|referral) codes?\b|"
    r"\b(?:best|top)\b.{0,30}\b(?:crypto\w*|coins?|altcoins?|tokens?|memecoins?)\b.{0,20}\b(?:to (?:buy|invest|watch)|for 20\d\d)\b|"
    r"\b(?:next|potential)\s+(?:\d+x|100x|1000x|big (?:crypto|coin))\b|\b\d{2,5}x\b.{0,20}\b(?:gains?|returns?|potential|crypto|coin)\b", re.I)
_FORECAST = re.compile(
    r"\bprice (?:prediction|forecast|outlook|target)s?\b|\b(?:could|can|will|may|might) .{0,30}\b(?:hit|reach|explode|surge to|soar to)\b.{0,15}\$|"
    r"\bis (?:it )?(?:a good time|too late) to buy\b|\bshould you buy\b|\bpredicts?\b.{0,40}\bprice\b|"
    # not a forecast but no news either: a page that only shows a price ("Pepe Price (PEPE) in US Dollars and Euros")
    r"\bprice \([a-z0-9]{2,10}\)|\bprice in (?:usd|us dollars|euros?)\b|\blive price\b|\bprice today\b.{0,40}\b(?:chart|market cap)\b", re.I)
_REPORTED_CASE = re.compile(
    r"\b(?:sec|cftc|fbi|doj|police|court|judge|lawsuit|sued?|sues|charge[sd]?|fraud\w*|scams?|ponzi|hack\w*|exploit\w*|stolen|stole|drain\w*|arrest\w*|"
    r"ban(?:s|ned)?|fined?|regulat\w*|warn\w*|investigat\w*|sanction\w*|illegal\w*|launder\w*|seiz\w*)\b", re.I)


def is_advert(title: str) -> bool:
    """True for a presale, casino or "best coins to buy" piece, unless it reports a case or a warning."""
    return bool(_ADVERT.search(title or "")) and not _REPORTED_CASE.search(title or "")


def is_forecast(title: str) -> bool:
    """True for a price prediction: an opinion about the future that has no place next to the facts of a token report."""
    return bool(_FORECAST.search(title or "")) and not _REPORTED_CASE.search(title or "")


# --------------------------------------------------------------------------
# URLs
# --------------------------------------------------------------------------
_TRACKING_PARAMS = {
    "fbclid", "gclid", "dclid", "msclkid", "mc_cid", "mc_eid", "igshid", "yclid", "_hsenc", "_hsmi",
    "ref", "ref_src", "ref_url", "referrer", "source", "src", "cmpid", "ocid", "ito", "taid", "oc",
    "__twitter_impression", "s_cid", "cid", "campaign", "spm", "share", "amp", "guccounter",
    "guce_referrer", "guce_referrer_sig", "syn", "utm", "partner", "partnerid", "mkt_tok", "vero_id",
    "wt.mc_id", "xtor", "sr_share", "output", "outputtype", "feature", "fromrss",
}
_SAFE_SCHEMES = {"http", "https"}


def _is_tracking(key: str) -> bool:
    k = key.lower()
    return k.startswith("utm_") or k.startswith("utm-") or k in _TRACKING_PARAMS or k.startswith("syn-")


def normalize_url(url: str | None) -> str | None:
    """Clean, display-safe URL: http/https only, tracking params removed,
    fragment dropped. Returns None for anything unsafe or malformed."""
    if not url:
        return None
    u = str(url).strip()
    if not u or len(u) > 2048 or any(c in u for c in "\x00\r\n\t "):
        # whitespace inside a URL: take the first token only if it looks sane
        u = u.split()[0] if u.split() else ""
        if not u or len(u) > 2048 or "\x00" in u:
            return None
    try:
        parts = urlsplit(u)
    except ValueError:
        return None
    scheme = parts.scheme.lower()
    if scheme not in _SAFE_SCHEMES or not parts.netloc:
        return None
    host = (parts.hostname or "").lower()
    if not host or "." not in host and host != "localhost":
        return None
    netloc = host
    if parts.port and parts.port not in (80, 443):
        netloc = f"{host}:{parts.port}"
    q = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if not _is_tracking(k)]
    query = urlencode(q, doseq=True)
    path = parts.path or "/"
    return urlunsplit((scheme, netloc, path, query, ""))


def canonical_key(url: str | None) -> str | None:
    """Dedup key: scheme/www/trailing-slash/case-insensitive host, sorted params."""
    n = normalize_url(url)
    if not n:
        return None
    p = urlsplit(n)
    host = p.hostname or ""
    if host.startswith("www."):
        host = host[4:]
    path = p.path.rstrip("/") or "/"
    q = sorted(parse_qsl(p.query, keep_blank_values=True))
    # google news article ids are case sensitive; everything else: path as-is
    return f"{host}{path}" + (("?" + urlencode(q)) if q else "")


def host_of(url: str | None) -> str:
    n = normalize_url(url)
    if not n:
        return ""
    h = urlsplit(n).hostname or ""
    return h[4:] if h.startswith("www.") else h


def unwrap_bing(url: str | None) -> str | None:
    """Bing News RSS links are apiclick redirects with the real URL in ``url=``."""
    if not url or "bing.com/news/apiclick" not in url:
        return url
    try:
        q = dict(parse_qsl(urlsplit(url).query))
        real = unquote(q.get("url", ""))
        return real or url
    except Exception:
        return url


# --------------------------------------------------------------------------
# Dates
# --------------------------------------------------------------------------
_UTC = timezone.utc
_DATE_FORMATS = (
    "%A, %B %d, %Y - %H:%M", "%A, %d %B %Y - %H:%M", "%a, %d %b %Y %H:%M:%S", "%d %b %Y %H:%M:%S",
    "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y/%m/%d %H:%M:%S", "%d/%m/%Y %H:%M", "%B %d, %Y %H:%M",
    "%Y%m%dT%H%M%SZ", "%Y%m%d%H%M%S", "%Y-%m-%d", "%B %d, %Y", "%d %B %Y",
)


def parse_date(value, now: datetime | None = None) -> datetime | None:
    """Best-effort tz-aware UTC datetime. Accepts struct_time, datetime, epoch
    (s or ms), RFC-822, ISO-8601 and a handful of odd CMS formats. Naive
    values are taken as UTC. Future timestamps beyond +30 min are treated as
    mislabelled timezones (clamped to now if < 26 h ahead, else None)."""
    if value is None or value == "":
        return None
    now = now or datetime.now(_UTC)
    dt: datetime | None = None
    try:
        if isinstance(value, datetime):
            dt = value
        elif hasattr(value, "tm_year"):  # time.struct_time (feedparser: already UTC)
            dt = datetime.fromtimestamp(calendar.timegm(value), tz=_UTC)
        elif isinstance(value, (int, float)):
            v = float(value)
            if v > 1e11:  # milliseconds
                v /= 1000.0
            dt = datetime.fromtimestamp(v, tz=_UTC)
        else:
            s = str(value).strip()
            if re.fullmatch(r"\d{9,13}", s):
                return parse_date(int(s), now)
            dt = None
            try:
                dt = parsedate_to_datetime(s)
            except (TypeError, ValueError, IndexError):
                dt = None
            if dt is None:
                try:
                    dt = datetime.fromisoformat(s.replace("Z", "+00:00").replace(" UTC", "+00:00"))
                except ValueError:
                    dt = None
            if dt is None:
                s2 = re.sub(r"\s+(GMT|UTC|Z)$", "", s)
                for fmt in _DATE_FORMATS:
                    try:
                        dt = datetime.strptime(s2, fmt)
                        break
                    except ValueError:
                        continue
    except (OverflowError, OSError, ValueError):
        return None
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=_UTC)
    dt = dt.astimezone(_UTC)
    if dt.year < 2005:
        return None
    if dt > now + timedelta(minutes=30):
        if dt <= now + timedelta(hours=26):
            return now
        return None
    return dt


def iso_z(dt: datetime | None) -> str | None:
    return dt.astimezone(_UTC).strftime("%Y-%m-%dT%H:%M:%SZ") if dt else None


# --------------------------------------------------------------------------
# Title tokens & similarity (for clustering)
# --------------------------------------------------------------------------
_STOPWORDS = set("""
a an the and or but if of to in on at by for with from as is are was were be been being it its this that these those
after before amid over under into out up down than then so such not no nor too very can could may might will would shall should
says say said saying report reports reported reportedly according new newly latest today now just also more most less
why how what when who whom which where here there about around via per vs versus us we our you your he she they them his her
has have had do does did get gets got set sets may as while during despite amid following ahead
""".split())

_SYNONYMS = {
    "btc": "bitcoin", "eth": "ethereum", "ether": "ethereum", "sol": "solana", "doge": "dogecoin",
    "cryptocurrencies": "crypto", "cryptocurrency": "crypto", "cryptos": "crypto",
    # direction verbs -> canonical classes (cluster paraphrased headlines)
    "plunge": "fall", "plummet": "fall", "tumble": "fall", "slump": "fall", "sink": "fall", "crash": "fall",
    "drop": "fall", "slide": "fall", "dip": "fall", "decline": "fall", "tank": "fall", "slip": "fall",
    "fall": "fall", "retreat": "fall", "lose": "fall", "loss": "fall",
    "surge": "rise", "soar": "rise", "jump": "rise", "rally": "rise", "climb": "rise", "rise": "rise",
    "spike": "rise", "rocket": "rise", "leap": "rise", "gain": "rise", "pump": "rise", "rebound": "rise",
    "approve": "approve", "approval": "approve", "greenlight": "approve", "greenlights": "approve",
    "sue": "sue", "lawsuit": "sue", "suit": "sue",
    "hack": "hack", "exploit": "hack", "drain": "hack", "stolen": "hack", "theft": "hack", "breach": "hack",
    "below": "below", "under": "below", "beneath": "below",
    "billion": "bn", "million": "mn",
    "dollars": "usd", "dollar": "usd",
}
_NUM_RE = re.compile(r"\d[\d,]*(?:\.\d+)?\s*[kKmMbB]?\b")
_TOKEN_RE = re.compile(r"[a-z0-9]+")


def _stem(w: str) -> str:
    if len(w) > 5 and w.endswith("ing"):
        w = w[:-3]
    elif len(w) > 4 and w.endswith("ies"):
        w = w[:-3] + "y"
    elif len(w) > 4 and w.endswith("ed"):
        w = w[:-2]
    elif len(w) > 3 and w.endswith("es") and not w.endswith(("ses", "ees")):
        w = w[:-2]
    elif len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
        w = w[:-1]
    return w


# "goes live in", "starts operations", "opens in", "debuts" and "launches" are one event told five ways (live: Kraken's UAE
# launch was shown as five separate single-outlet stories).
_LAUNCH_PHRASES = re.compile(
    r"\b(?:goes|go|went|going|is now|now) live\b|\b(?:starts?|started|begins?|began)(?: \w+)? operations?\b|\blaunch(?:es|ed|ing)?\b|"
    r"\bopens?(?: its doors)? in\b|\bdebuts?(?: in)?\b|\brolls? out\b|\broll(?:s|ed)? out\b")


def title_tokens(title: str | None) -> frozenset[str]:
    if not title:
        return frozenset()
    t = unicodedata.normalize("NFKC", title).lower()
    t = re.sub(r"(?<=\d),(?=\d{3}\b)", "", t)  # 42,000 -> 42000
    t = re.sub(r"(\d+(?:\.\d+)?)\s*k\b", lambda m: str(int(float(m.group(1)) * 1000)), t)
    t = re.sub(r"(\d+(?:\.\d+)?)\s*(?:m|mn)\b", lambda m: f"{m.group(1)}m", t)
    t = t.replace("’", "'")
    t = re.sub(r"'s\b", "", t)
    t = _LAUNCH_PHRASES.sub(" launch ", t)
    out = set()
    for w in _TOKEN_RE.findall(t):
        if w in _STOPWORDS or len(w) < 2 and not w.isdigit():
            continue
        w = _SYNONYMS.get(w, w)
        w = _stem(w)
        w = _SYNONYMS.get(w, w)
        if w in _STOPWORDS:
            continue
        out.add(w)
    return frozenset(out)


def numbers_in(tokens: frozenset[str]) -> frozenset[str]:
    return frozenset(t for t in tokens if t[0].isdigit() and len(t) >= 2)


# Words that say "which asset / what kind of article", not "which event". Two headlines that overlap ONLY on these are about the
# same topic, not the same story (live: "Is Solana the Crypto to Beat in 2027?" was merged with "Solana's quantum backup keys get
# a March 31, 2027 target" and a 4th outlet was counted as corroboration).
_GENERIC_TITLE_TOKENS = frozenset({
    "bitcoin", "btc", "ethereum", "ether", "eth", "solana", "sol", "xrp", "ripple", "bnb", "cardano", "ada", "dogecoin", "doge",
    "tether", "usdt", "usdc", "crypto", "cryptocurrency", "cryptocurrencies", "coin", "token", "market", "price", "prediction",
    "forecast", "today", "news", "analysis", "update", "week", "day", "year", "month", "report", "say", "new", "get", "make",
})
_YEAR_TOKEN = re.compile(r"^(?:19|20)\d\d$")


def distinctive_overlap(shared) -> int:
    """How many shared tokens identify the EVENT (not the asset, the year or the article genre)."""
    return sum(1 for t in shared if t not in _GENERIC_TITLE_TOKENS and not _YEAR_TOKEN.match(t))


def title_similarity(a: frozenset[str], b: frozenset[str], shared_tickers: bool = False) -> float:
    """0..~1.1 token similarity with ticker bonus and numeric-conflict penalty."""
    if not a or not b:
        return 0.0
    shared = a & b
    inter = len(shared)
    if inter < 2:
        return 0.0
    small = min(len(a), len(b))
    if inter < 3 and small > 4:
        return 0.0
    jacc = inter / len(a | b)
    overlap = inter / small
    distinct = distinctive_overlap(shared)
    if distinct < 3 and jacc < 0.6 and not (distinct == 2 and jacc >= 0.35):
        return 0.0          # same topic / asset / year only: not evidence of the same story
    sim = max(jacc, 0.85 * overlap if small >= 4 else jacc)
    if shared_tickers and distinct >= 3:
        sim += 0.1          # a tie-breaker for real overlap, never a way to cross the threshold on generic words
    na, nb = numbers_in(a), numbers_in(b)
    if na and nb and not (na & nb):
        sim -= 0.25
    return sim


# --------------------------------------------------------------------------
# Sentiment (deterministic, crypto-aware lexicon)
# --------------------------------------------------------------------------
_POS_PHRASES = {
    "all-time high": 2.0, "all time high": 2.0, "record high": 2.0, "new high": 1.5, "rate cut": 1.5, "rate cuts": 1.5,
    "etf approval": 1.5, "etf approved": 1.5, "spot etf approved": 2.0, "net inflows": 1.5, "strong inflows": 1.5,
    "buy the dip": 1.0, "short squeeze": 1.0, "breaks out": 1.5, "breakout": 1.2, "price target raised": 1.2,
    "legal win": 1.5, "wins case": 1.5, "case dismissed": 1.5, "charges dropped": 1.5, "clears the way": 1.2,
    "gets approval": 1.5, "receives license": 1.2, "secures license": 1.2, "grants license": 1.2, "regulatory clarity": 1.2,
    "snaps losing streak": 1.0, "adds to holdings": 1.0, "strategic reserve": 1.0, "mass adoption": 1.2, "institutional adoption": 1.2,
}
_NEG_PHRASES = {
    "all-time low": -2.0, "all time low": -2.0, "record low": -2.0, "new low": -1.5, "year low": -1.5, "month low": -1.2,
    "pulls the plug": -1.5, "pull the plug": -1.5, "revenue squeeze": -1.2, "losing streak": -1.2, "excess reserves have fallen": -1.5,
    "raises interest rates": -1.0, "raises rates": -1.0,
    "rate hike": -1.5, "rate hikes": -1.5, "sell-off": -1.8, "sell off": -1.8, "net outflows": -1.5, "heavy outflows": -1.5,
    "rug pull": -2.5, "exit scam": -2.5, "ponzi scheme": -2.5, "money laundering": -1.5, "cease and desist": -1.5,
    "price target cut": -1.2, "death cross": -1.5, "lower low": -1.0, "fear and greed": 0.0, "extreme fear": -1.2,
    "files for bankruptcy": -2.5, "chapter 11": -2.0, "freezes withdrawals": -2.5, "halts withdrawals": -2.5,
    "suspends withdrawals": -2.5, "under investigation": -1.5, "sues": -1.0, "enforcement action": -1.5,
    "security breach": -2.0, "private key": -0.5, "flash crash": -2.0, "bank run": -2.0, "depeg": -2.0, "de-peg": -2.0,
    "loses peg": -2.0, "lost its peg": -2.0, "wiped out": -1.8, "liquidations": -1.2, "mass liquidation": -2.0,
}
_POS_WORDS = {
    "surge": 1.5, "surges": 1.5, "surged": 1.5, "soar": 1.8, "soars": 1.8, "soared": 1.8, "rally": 1.4, "rallies": 1.4, "rallied": 1.4,
    "jump": 1.2, "jumps": 1.2, "jumped": 1.2, "climb": 1.0, "climbs": 1.0, "climbed": 1.0, "rise": 0.8, "rises": 0.8, "rose": 0.8,
    "gain": 1.0, "gains": 1.0, "gained": 1.0, "bullish": 1.8, "rebound": 1.2, "rebounds": 1.2, "recover": 1.0, "recovers": 1.0,
    "recovery": 1.0, "boost": 1.0, "boosts": 1.0, "approval": 1.0, "approved": 1.0, "approves": 1.0, "adopt": 0.8, "adopts": 0.8,
    "adoption": 0.8, "partnership": 0.8, "partners": 0.6, "launch": 0.5, "launches": 0.5, "launched": 0.5, "upgrade": 0.8,
    "upgrades": 0.8, "inflow": 1.0, "inflows": 1.0, "accumulate": 1.0, "accumulates": 1.0, "accumulation": 1.0, "outperform": 1.2,
    "outperforms": 1.2, "milestone": 1.0, "record": 0.8, "ath": 1.5, "breakout": 1.2, "optimism": 1.0, "optimistic": 1.0,
    "wins": 1.0, "win": 0.8, "victory": 1.2, "positive": 0.8, "growth": 0.8, "expands": 0.6, "expansion": 0.6, "licensed": 0.8,
    "licence": 0.6, "license": 0.6, "pump": 0.8, "pumps": 0.8, "moon": 1.0, "buy": 0.4, "buys": 0.6, "bought": 0.6,
    "greenlight": 1.2, "greenlights": 1.2, "clarity": 0.8, "support": 0.3, "supports": 0.4, "invest": 0.5, "invests": 0.6,
    "profit": 0.8, "profits": 0.8, "strong": 0.6, "stronger": 0.8, "strength": 0.6, "resilient": 0.8, "resilience": 0.8,
}
_NEG_WORDS = {
    "plunge": -1.8, "plunges": -1.8, "plunged": -1.8, "crash": -2.0, "crashes": -2.0, "crashed": -2.0, "tumble": -1.5,
    "tumbles": -1.5, "tumbled": -1.5, "slump": -1.5, "slumps": -1.5, "slumped": -1.5, "drop": -1.0, "drops": -1.0,
    "dropped": -1.0, "fall": -0.9, "falls": -0.9, "fell": -0.9, "slide": -1.0, "slides": -1.0, "sink": -1.2, "sinks": -1.2,
    "decline": -1.0, "declines": -1.0, "dip": -0.7, "dips": -0.7, "dump": -1.5, "dumps": -1.5, "dumped": -1.5,
    "selloff": -1.8, "bearish": -1.8, "hack": -2.0, "hacked": -2.2, "hacks": -2.0, "exploit": -1.8, "exploited": -2.0,
    "exploits": -1.8, "stolen": -2.0, "drained": -2.0, "theft": -1.8, "breach": -1.5, "scam": -2.0, "scams": -2.0,
    "fraud": -2.0, "fraudulent": -2.0, "rug": -1.5, "lawsuit": -1.2, "sued": -1.2, "sue": -1.0, "ban": -1.5, "bans": -1.5,
    "banned": -1.5, "crackdown": -1.5, "charges": -0.8, "charged": -1.2, "indicted": -1.8, "arrested": -1.5, "outflow": -1.0,
    "outflows": -1.0, "liquidation": -1.2, "liquidated": -1.2, "bankrupt": -2.2, "bankruptcy": -2.2, "insolvency": -2.0,
    "insolvent": -2.0, "collapse": -2.2, "collapses": -2.2, "collapsed": -2.2, "warns": -0.8, "warning": -0.8, "warn": -0.8,
    "fear": -1.0, "fears": -1.0, "panic": -1.5, "loss": -1.0, "losses": -1.0, "lose": -0.8, "loses": -0.8, "lost": -0.8,
    "downgrade": -1.2, "downgrades": -1.2, "reject": -1.2, "rejects": -1.2, "rejected": -1.2, "rejection": -1.2, "delay": -0.8,
    "delays": -0.8, "delayed": -0.8, "probe": -1.0, "probes": -1.0, "investigation": -1.0, "investigates": -1.0, "fine": -0.6,
    "fined": -1.2, "fines": -1.0, "penalty": -1.0, "penalties": -1.0, "sanction": -1.2, "sanctions": -1.2, "sanctioned": -1.2,
    "vulnerability": -1.2, "vulnerable": -1.0, "attack": -1.5, "attacker": -1.5, "attacks": -1.5, "exploiter": -1.8,
    "depeg": -2.0, "crisis": -1.5, "risk": -0.4, "risks": -0.5, "threat": -0.8, "threatens": -0.8, "shutdown": -1.2,
    "shuts": -1.0, "suspends": -1.0, "suspended": -1.0, "halts": -1.0, "halted": -1.0, "weak": -0.6, "weaker": -0.8,
    "tumbling": -1.5, "plummets": -2.0, "plummet": -2.0, "plummeted": -2.0, "slashed": -1.0, "slashes": -1.0, "cuts": -0.4,
    "disappoint": -1.0, "disappoints": -1.0, "bleeds": -1.2, "bleeding": -1.2, "capitulation": -1.5, "rekt": -1.5,
    # QA pass: verbs/nouns missing from the lexicon made "Hackers drain $50 million" and "Ethereum dipped below $1,500" neutral
    "dipped": -0.7, "dipping": -0.7, "slipped": -0.9, "slips": -0.9, "slipping": -0.9, "retreats": -0.9, "retreated": -0.9,
    "drain": -1.8, "drains": -1.8, "draining": -1.8, "hackers": -1.8, "hacker": -1.6, "flaw": -1.2, "flaws": -1.2,
    "weakness": -0.8, "weaknesses": -1.0, "rout": -1.5, "nosedive": -1.8, "tanks": -1.5, "tanked": -1.5, "lowest": -0.8,
    "shed": -1.0, "sheds": -1.0, "shedding": -1.0, "shelves": -1.0, "shelved": -1.0, "scraps": -1.0, "scrapped": -1.0, "wipeout": -1.8,
    "falter": -1.2, "falters": -1.2, "faltered": -1.2, "faltering": -1.2, "struggle": -0.8, "struggles": -0.8, "extortion": -1.8,
    "outage": -1.2, "outages": -1.2, "squeeze": -0.6, "manipulated": -1.0, "manipulation": -1.2,
    "exploiters": -1.8, "stole": -2.0, "steals": -2.0, "stolen": -2.0,
}
_NEGATORS = {"not", "no", "never", "without", "fails", "failed", "fail", "denies", "denied", "deny", "avoids", "avoid", "averts", "avert", "halts", "stops", "ends"}
_INTENSIFY = {"record": 1.25, "massive": 1.3, "sharp": 1.25, "huge": 1.25, "biggest": 1.25, "largest": 1.2, "major": 1.15, "steep": 1.25, "historic": 1.2}
_SENT_WORD_RE = re.compile(r"[a-z][a-z\-']*")


def _score_text(text: str) -> float:
    t = text.lower()
    total = 0.0
    for ph, w in _POS_PHRASES.items():
        if ph in t:
            total += w
            t = t.replace(ph, " ")
    for ph, w in _NEG_PHRASES.items():
        if ph in t:
            total += w
            t = t.replace(ph, " ")
    words = _SENT_WORD_RE.findall(t)
    for i, w in enumerate(words):
        val = _POS_WORDS.get(w)
        if val is None:
            val = _NEG_WORDS.get(w)
        if val is None:
            continue
        # negation within the 2 preceding words flips polarity (and dampens)
        if any(p in _NEGATORS for p in words[max(0, i - 2):i]):
            val = -val * 0.7
        elif i > 0 and words[i - 1] in _INTENSIFY:
            val *= _INTENSIFY[words[i - 1]]
        total += val
    return total


def sentiment(title: str, summary: str = "") -> dict:
    """{'label': bullish|bearish|neutral, 'score': -1..1}; title weighs 2x."""
    raw = 2.0 * _score_text(title or "") + 1.0 * _score_text(summary or "")
    score = raw / (abs(raw) + 3.0) if raw else 0.0   # smooth squash into (-1, 1)
    score = max(-1.0, min(1.0, score))
    label = "bullish" if score >= 0.15 else "bearish" if score <= -0.15 else "neutral"
    return {"label": label, "score": round(score, 2)}


def mixed_signals(title: str) -> bool:
    """Good news about one thing and bad news about another in one headline ("Dollar gains and stocks falter")."""
    words = _SENT_WORD_RE.findall((title or "").lower())
    return any(_POS_WORDS.get(w, 0) >= 0.7 for w in words) and any(_NEG_WORDS.get(w, 0) <= -0.7 for w in words)


def blend_sentiment(scores: list[float], *, titles: list[str] | None = None, about_crypto: bool = True) -> dict:
    """The mood of one story. ``confident`` is what decides whether the page shows it: a clear score, headlines that agree with each
    other, no mixed message, and a story that is about crypto at all (a strong dollar is not a bullish crypto story)."""
    if not scores:
        return {"label": "neutral", "score": 0.0, "confident": False}
    s = sum(scores) / len(scores)
    agree = sum(1 for x in scores if x * s > 0) / len(scores)
    confident = about_crypto and abs(s) >= 0.3 and agree >= 0.75 and not any(mixed_signals(t) for t in titles or [])
    return {"label": "bullish" if s >= 0.15 else "bearish" if s <= -0.15 else "neutral", "score": round(s, 2), "confident": confident}


# --------------------------------------------------------------------------
# Relevance gates (keep general-purpose outlets to crypto/finance items)
# --------------------------------------------------------------------------
_CRYPTO_WORDS = (
    r"crypto\w*|bitcoin\w*|\bbtc\b|ethereum|\beth\b|\bether\b|blockchain\w*|\btoken\w*|stablecoin\w*|digital[- ]assets?|virtual[- ]assets?|"
    r"web3|\bdefi\b|\bnfts?\b|altcoin\w*|binance|coinbase|\bvara\b|digital dirham|\bcbdc\w*|"
    r"tokeni[sz]\w*|memecoin\w*|solana|\bxrp\b|ripple|dogecoin|\bsatoshi\b|\bmining rigs?\b|\bledger\b|spot etf|bitcoin etf|ether etf|"
    r"microstrategy|\bstrategy inc\b|tether|circle internet|\bdao\b|\bdex\b|fintech|payment token|digital currency|digital dirhams?"
)
_MACRO_WORDS = (
    r"\bfed\b|federal reserve|\bfomc\b|powell|rate cuts?|rate hikes?|interest rates?|inflation|\bcpi\b|\bpce\b|treasury yields?|tariffs?|recession|"
    r"jobs report|nonfarm|payrolls|\bgdp\b|\becb\b|bank of england|bank of japan|central bank|dollar index|\bdxy\b|\betfs?\b|\bsec\b|"
    r"nasdaq|s&p 500|stock market|wall street|safe[- ]haven|gold price|oil price|\bopec\b|sanctions|debt ceiling|quantitative|liquidity"
)
_POLICY_WORDS = (
    r"\bfomc\b|monetary policy|interest rates?|federal funds|discount rate|balance sheet|inflation|stress test|payments?\b|stablecoin|"
    r"\bbasel\b|capital requirements?|rate decision|minutes|projections|digital euro|tokeni[sz]|\bfedwire\b|\bfednow\b"
)
GATES = {
    "policy": re.compile(_CRYPTO_WORDS + "|" + _POLICY_WORDS, re.I),
    "crypto": re.compile(_CRYPTO_WORDS, re.I),
    "macro": re.compile(_CRYPTO_WORDS + "|" + _MACRO_WORDS, re.I),
}


# These also regulate banks, insurers and flats (live: "Abu Dhabi introduces new index-based framework for residential tenancy
# renewals", issued by ADGM, was shown as crypto news), so they only count next to a crypto company.
_GENERAL_REGULATOR = re.compile(r"\badgm\b|\bdfsa\b|\bfsra\b|\bcbuae\b", re.I)


def passes_gate(gate: str | None, title: str, summary: str) -> bool:
    if not gate:
        return True
    rx = GATES.get(gate)
    if rx is None:
        return True
    text = f"{title}\n{summary or ''}"
    return bool(rx.search(text) or (_GENERAL_REGULATOR.search(text) and _COMPANY_RE.search(text)))


# --------------------------------------------------------------------------
# Category classification
# --------------------------------------------------------------------------
CATEGORIES = ("markets", "regulation", "defi", "nft", "security", "tech", "uae", "macro", "other")
_CAT_RULES: dict[str, re.Pattern] = {
    "security": re.compile(
        r"\bhack(?:ed|s|er|ers)?\b|\bexploit(?:ed|s|er)?\b|\bdrain(?:ed|s)?\b|\bstolen\b|\btheft\b|\brug[- ]?pull\b|\bphishing\b|\bscam(?:s|med)?\b|"
        r"\bmalware\b|\bransomware\b|\bbreach(?:ed)?\b|\bvulnerabilit\w+|\bsecurity incident\b|\bde-?peg(?:ged|s)?\b|\bdrainer\b|\bsim[- ]swap\b|"
        r"\bextort\w*|\bblackmail\w*|\bransoms?\b|\blaunder\w*|\bkidnap\w*|\bscammers?\b|\blazarus\b|\bbug bounty\b|\battack(?:er|ers|ed)?\b|\bpoisoning\b|\bcompromised\b|\bfraud\b", re.I),
    "regulation": re.compile(
        r"\bregulat\w+|\blawsuit\b|\bsues?\b|\bsued\b|\bcourt\b|\bjudge\b|\bsec\b|\bcftc\b|\bdoj\b|\bfatf\b|\bmica\b|\bcompliance\b|\blegislat\w+|"
        r"\bbill\b|\bsenate\b|\bcongress\b|\blicen[sc]e[ds]?\b|\bban(?:s|ned)?\b|\bcrackdown\b|\bindict\w+|\bsettle(?:s|ment|d)?\b|\bsanction\w*|"
        r"\bgovernment\b|\blawmakers?\b|\bpolicy\b|\bcharges?\b|\bprosecut\w+|\bcommission\b|\bfinancial conduct\b|\bapproves?\b.*\betf\b|\bkyc\b|\baml\b|\bsupervis\w+|"
        r"\bfdic\b|\bocc\b|\bgenius act\b|\bclarity act\b|\b(?:final|proposed|new|crypto|custody) rules?\b|\brulemaking\b|\bregistration\b|\bfined?\b|\bfines\b|"
        r"\bcrypto reforms?\b|\bregulatory\b", re.I),
    "nft": re.compile(r"\bnfts?\b|\bopensea\b|\bblur\b|\bordinals?\b|\bcollectibles?\b|\bpudgy\b|\bbored ape\b|\bmint(?:ed|ing)?\b|\bmetaverse\b", re.I),
    "defi": re.compile(
        r"\bdefi\b|\bdex\b|\bliquidity pool\b|\byield\b|\bstaking\b|\brestaking\b|\bliquid staking\b|\blending\b|\buniswap\b|\baave\b|\bcurve\b|\blido\b|"
        r"\btvl\b|\bamm\b|\bperpetual\w*|\bperps?\b|\bdao\b|\bgovernance\b|\bairdrop\w*|\bstablecoin\w*|\btokeni[sz]\w+|\bhyperliquid\b|\bmakerdao\b|\bpendle\b|\beigenlayer\b", re.I),
    "tech": re.compile(
        r"\bupgrade\b|\bhard fork\b|\bmainnet\b|\btestnet\b|\blayer[- ]?[123]\b|\bl2\b|\brollups?\b|\bzk\b|\bprotocol\b|\bdeveloper\w*|\bopen[- ]source\b|\bcode\b|"
        r"\btransactions?\b|\bhash ?rate\b|\bblock size\b|\bmin(?:ers?|ing)\b|\bquantum\b|\bencryption\b|\bcryptograph\w+|\bai\b|\bartificial intelligence\b|\bnode\b|\bvalidator\w*|\bconsensus\b|\bbitcoin core\b|\bbip-?\d+|\beip-?\d+|\bsdk\b|\bwallet\b", re.I),
    "macro": re.compile(
        r"\bfed\b|\bfomc\b|federal reserve|\binflation\b|\bcpi\b|\binterest rates?\b|\brate (?:cut|hike)s?\b|\btreasury\b|\btariffs?\b|\brecession\b|\bjobs report\b|\bgdp\b|"
        r"\becb\b|\bcentral bank\b|\bdollar\b|\bnasdaq\b|\bs&p\b|\bstocks?\b|\bwall street\b|\boil\b|\bgold\b|\bpowell\b|\byields?\b|\bbonds?\b|\bequities\b|\bgeopolit\w+", re.I),
    "markets": re.compile(
        r"\bprice\b|\bpump(?:s|ed)?\b|\bdump(?:s|ed)?\b|\brall(?:y|ies|ied)\b|\bsurg\w+|\bplung\w+|\bcrash\w*|\bsoar\w*|\bjump\w*|\btumbl\w+|\bsell-?off\b|\bliquidations?\b|\betf\b|\binflows?\b|"
        r"\boutflows?\b|\bmarkets?\b|\bdrops?\b|\bfalls?\b|\bsheds?\b|\bdips?\b|\bdeclin\w+|\bgains?\b|\brises?\b|\bslides?\b|\blowest\b|\bwhales?\b|\bopen interest\b|\bfutures\b|\boptions\b|\bmarket cap\b|\bvolume\b|\bbull\w*|\bbear\w*|\bath\b|\ball-time high\b|\bsupport\b|\bresistance\b|\btreasury\b|\bholdings?\b|\bfear\b|\bgreed\b|\btrader\w*|\banalyst\w*|\bforecast\b|\bprediction\b", re.I),
}
_UAE_GEO = re.compile(
    r"\buae\b|\bu\.a\.e\b|united arab emirates|\bdubai\b|abu dhabi|\bsharjah\b|\bras al khaimah\b|\bemirates\b|\bemirati\b|\bvara\b|\badgm\b|\bdfsa\b|\bfsra\b|\bcbuae\b|"
    r"\bdifc\b|\bdmcc\b|digital dirham|\bgulf\b|\bgcc\b|\bsaudi\b|\bbahrain\b|\bqatar\b|\boman\b|\bkuwait\b|\bsca\b.*\buae\b|\bmena\b|middle east", re.I)
_UAE_CORE = re.compile(r"\buae\b|united arab emirates|\bdubai\b|abu dhabi|\bvara\b|\badgm\b|\bdfsa\b|\bfsra\b|\bcbuae\b|\bdifc\b|\bdmcc\b|digital dirham|\bemirates\b|\bemirati\b", re.I)
_PRIORITY = ["security", "uae", "regulation", "nft", "defi", "macro", "tech", "markets"]


def classify(title: str, summary: str = "", hint: str | None = None, region: str | None = None) -> str:
    """Classify into contract categories. ``hint`` is the source's category
    prior; ``region`` is the outlet's region (uae/mena boost the `uae` class)."""
    title = title or ""
    summary = summary or ""
    scores: dict[str, float] = {}
    for cat, rx in _CAT_RULES.items():
        t = len(rx.findall(title))
        s = len(rx.findall(summary))
        sc = 2.0 * min(t, 3) + 0.6 * min(s, 3)
        if sc:
            scores[cat] = sc
    # What an outlet usually writes about only breaks a tie: a DeFi outlet also covers extortion and Bitcoin's transaction record,
    # and both were tagged DeFi. The word of an official body or a dedicated search is enough on its own.
    if hint in _CAT_RULES and (hint in scores or hint in ("regulation", "security", "macro")):
        scores[hint] = scores.get(hint, 0.0) + 1.2
    # UAE / Gulf: needs an explicit geographic signal
    core_t = len(_UAE_CORE.findall(title))
    core_s = len(_UAE_CORE.findall(summary))
    geo = len(_UAE_GEO.findall(title + " " + summary))
    uae = 0.0
    if core_t:
        uae = 3.0 + core_t
    elif core_s >= 2 or (core_s and region in ("uae", "mena")):
        uae = 2.5
    elif region == "uae" and geo:
        uae = 2.0          # a Gulf outlet writing about the Gulf; one writing about India or Cuba is not UAE news
    if uae:
        # UAE regulatory / crypto-in-the-Gulf items; a pure hack stays `security`
        if scores.get("security", 0) >= 4.0 and not (region == "uae" and core_t):
            pass
        else:
            scores["uae"] = uae
    if not scores:
        # A feed that searches for UAE news also returns items about other countries: never label those "uae" on the feed's word.
        if hint == "uae" and not geo and region not in ("uae", "mena"):
            return "other"
        return hint if hint in ("uae", "markets") else "other"
    best = max(scores.items(), key=lambda kv: (kv[1], -_PRIORITY.index(kv[0]) if kv[0] in _PRIORITY else -99))
    return best[0]


def subject_region(title: str, summary: str = "") -> str | None:
    """"uae", "mena" or None: where the story takes place, not where it was printed."""
    if _UAE_CORE.search(title or "") or len(_UAE_CORE.findall(summary or "")) >= 2:
        return "uae"
    return "mena" if _UAE_GEO.search(title or "") else None


# --------------------------------------------------------------------------
# One event, told differently: company + what happened to it
# --------------------------------------------------------------------------
_COMPANIES = (
    "binance", "bitget", "bybit", "okx", "kraken", "coinbase", "kucoin", "crypto.com", "gemini", "bitfinex", "bitstamp", "deribit", "robinhood",
    "upbit", "bithumb", "htx", "mexc", "gate.io", "bitmex", "bitpanda", "bitoasis", "hashkey", "hextrust", "hex trust", "bitgo", "fireblocks",
    "circle", "tether", "paxos", "ripple", "consensys", "metamask", "trezor", "chainalysis", "blackrock", "fidelity", "grayscale",
    "revolut", "paypal", "visa", "mastercard", "stripe", "moonpay", "animoca", "polygon", "aave", "uniswap", "hyperliquid", "nexo", "wintermute", "flowdesk",
    "securitize", "standard chartered", "laser digital", "worldcoin", "telegram", "microstrategy", "metaplanet", "bitmine",
)
_COMPANY_RE = re.compile(r"(?<![\w.])(" + "|".join(re.escape(c) for c in sorted(_COMPANIES, key=len, reverse=True)) + r")(?![\w])", re.I)
_EVENTS = (
    ("licence", re.compile(r"\blicen[sc]\w*|\bauthori[sz]ation\b|\bregulatory approval\b|\b(?:vara|adgm|fsra|dfsa|mica)\b.{0,30}\b(?:approv\w+|nod|greenlight)|"
                           r"\b(?:approv\w+|nod|greenlight)\b.{0,30}\b(?:vara|adgm|fsra|dfsa|mica|regulator)\b", re.I)),
    ("hack", re.compile(r"\bhack\w*|\bexploit\w*|\bdrain(?:ed|s)?\b|\bstolen\b|\bbreach\w*", re.I)),
    ("penalty", re.compile(r"\bfine[sd]?\b|\bpenalt\w+|\bsettle[sd]?\b|\bsettlement\b", re.I)),
    ("takeover", re.compile(r"\bacquir\w+|\bacquisition\b|\btakeover\b|\bto buy\b|\bbuys\b", re.I)),
)
_PRELIMINARY = re.compile(r"\bin-?principle\b|\bpreliminary\b|\binitial approval\b|\bapplies\b|\bapplication\b|\bseeks?\b", re.I)
_PLACES = (("uae", re.compile(r"\buae\b|\bdubai\b|\babu dhabi\b|\bvara\b|\badgm\b|\bfsra\b|\bdfsa\b|\bemirates\b", re.I)),
           ("eu", re.compile(r"\bmica\b|\beu\b|\beurop\w+|\bmalta\b|\baustria\b|\bluxembourg\b|\bgermany\b|\bfrance\b", re.I)),
           ("us", re.compile(r"\bus\b|\bu\.s\.|\bnew york\b|\boccs?\b|\bamerican?\b", re.I)),
           ("asia", re.compile(r"\bhong kong\b|\bsingapore\b|\bjapan\b|\bkorea\b|\bindia\b|\bthailand\b|\bvietnam\b", re.I)))


def event_key(title: str) -> tuple | None:
    """(company, event, place, preliminary) when a headline is about one company and one kind of event; None otherwise.
    "Bitget Secured Full VARA License" and "Bitget's Dubai Entity Receives VARA License" have the same key."""
    companies = list(dict.fromkeys(m.group(1).lower() for m in _COMPANY_RE.finditer(title or "")))
    events = [name for name, rx in _EVENTS if rx.search(title or "")]
    if len(companies) != 1 or len(events) != 1:
        return None
    places = [name for name, rx in _PLACES if rx.search(title)]
    if len(places) > 1 or (events[0] == "licence" and not places):
        return None
    return companies[0], events[0], places[0] if places else None, bool(_PRELIMINARY.search(title))


def same_text(a: frozenset[str], b: frozenset[str]) -> bool:
    """Two headlines (or summaries) that are one text: reprinted, or shortened by a word or two."""
    if a == b:
        return len(a) >= 6          # two outlets can both write "Bitcoin falls below $60,000" on their own
    small, shared = min(len(a), len(b)), len(a & b)
    return small >= 7 and shared / len(a | b) >= 0.85


# --------------------------------------------------------------------------
# Themes (for `topics`)
# --------------------------------------------------------------------------
THEMES: dict[str, re.Pattern] = {
    "ETF": re.compile(r"\betfs?\b|exchange-traded", re.I),
    "Regulation": re.compile(r"\bregulat\w+|\bsec\b|\bcftc\b|\bmica\b|\blegislat\w+|\bcongress\b|\bsenate\b|\blawsuit\b", re.I),
    "Stablecoins": re.compile(r"\bstablecoins?\b|\busdt\b|\busdc\b|\btether\b|\bpyusd\b|\bdepeg", re.I),
    "Hacks & exploits": re.compile(r"\bhack(?:ed|s)?\b|\bexploit(?:ed|s)?\b|\bdrain(?:ed)?\b|\bstolen\b|\brug[- ]?pull\b|\bphishing\b", re.I),
    "AI": re.compile(r"\bai\b|artificial intelligence|\bopenai\b|\bllm\b|\bchatgpt\b|\bnvidia\b", re.I),
    "Memecoins": re.compile(r"\bmeme ?coins?\b|\bpump\.fun\b|\bpepe\b|\bbonk\b|\bdogwifhat\b", re.I),
    "DeFi": re.compile(r"\bdefi\b|decentrali[sz]ed finance|\bdex\b|\byield\b|\bliquid staking\b|\bTVL\b", re.I),
    "NFTs": re.compile(r"\bnfts?\b|\bopensea\b|\bordinals?\b", re.I),
    "Layer 2": re.compile(r"\blayer[- ]?2\b|\bl2\b|\brollups?\b|\barbitrum\b|\boptimism\b|\bbase\b network", re.I),
    "Mining": re.compile(r"\bmin(?:er|ers|ing)\b|\bhash ?rate\b|\basic\b", re.I),
    "CBDC": re.compile(r"\bcbdc\w*|digital dirham|digital euro|digital yuan|digital rupee|central bank digital", re.I),
    "Treasuries & institutions": re.compile(r"\bmicrostrategy\b|\bstrategy\b.*\bbitcoin\b|\btreasury (?:reserve|strategy|company)\b|\bblackrock\b|\bfidelity\b|\bgrayscale\b|\bvaneck\b", re.I),
    "Airdrops": re.compile(r"\bairdrops?\b|\btoken generation\b|\btge\b", re.I),
    "Quantum risk": re.compile(r"\bquantum\b|\bencryption\b.*\bai\b|\bcryptograph", re.I),
    "UAE & Gulf": _UAE_CORE,
    "Macro": re.compile(r"\bfed\b|\bfomc\b|federal reserve|\binflation\b|\binterest rates?\b|\btariffs?\b|\bpowell\b", re.I),
}


def themes_of(title: str, summary: str = "") -> list[str]:
    text = f"{title} {summary}"
    return [n for n, rx in THEMES.items() if rx.search(text)]


def recency_weight(age_hours: float | None, tau: float = 18.0) -> float:
    if age_hours is None:
        return 0.25
    return math.exp(-max(0.0, age_hours) / tau)
