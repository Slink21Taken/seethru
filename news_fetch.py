"""HTTP fetching, parsing and enrichment for the Seethru news engine.

``fetch_source(src, ctx)`` never raises: it returns a ``FetchResult`` with
either enriched ``Article`` objects (or a market-data fragment) or an error
string.  Politeness: conditional requests (ETag / Last-Modified, so an
unchanged feed costs the outlet an empty 304), per-host concurrency limits,
client-side spacing for GDELT and Google News, honouring ``Retry-After`` / 429 with host-level
back-off, a failure cool-down per source, a response-size cap and hard
per-source time limits.

CPU matters as much as the network here: Render's free plan gives 0.1 CPU, and
on 15 Dec 2026 one wave of 76 feeds cost over 5 s of CPU, so only 9 finished
inside the wave's time limit. Hence the shared TLS context, the expat feed
parser (feedparser is the fallback) and the skipping of old items before any
text analysis.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import time
import xml.etree.ElementTree as ET
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import quote, quote_plus, urlsplit

import certifi
import feedparser
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.ssl_ import create_urllib3_context

import news_sources as ns
from news_coins import extract_tickers
from news_text import (blend_sentiment, canonical_key, classify, clean_title, host_of, normalize_url,
                       parse_date, passes_gate, sentiment, strip_html, title_tokens, truncate, unwrap_bing, is_advert, is_reference_page)

log = logging.getLogger("sentinel.news.fetch")

USER_AGENT = "Seethru/1.0 (news aggregator)"
MAX_AGE_DAYS = 30
CONNECT_TIMEOUT = 3.05
_UTC = timezone.utc


class FetchError(Exception):
    """``ours=True``: the fetch was cut short by Seethru's own limits (the wave's shared deadline, a connection slot, request
    spacing), not by the outlet. Such a failure never starts or lengthens the outlet's cool-down."""

    def __init__(self, message: str, *, ours: bool = False, held: bool = False) -> None:
        super().__init__(message)
        self.ours = ours
        self.held = held        # not sent at all: the host asked us to wait a moment ago


_PLAIN_ERRORS = (
    (re.compile(r"429|503|asked us to wait", re.I), "asked us to slow down"),
    (re.compile(r"HTTP (?:401|403|405|406)|blocked|refuses", re.I), "refuses automated readers"),
    (re.compile(r"HTTP (?:404|410)", re.I), "has no feed at this address any more"),
    (re.compile(r"HTTP 5\d\d", re.I), "had a fault on its side"),
    (re.compile(r"time ?out|slow response|out of time|ran out", re.I), "did not answer in time"),
    (re.compile(r"TLS|connection|DNS|reset|refused|redirect", re.I), "could not be reached"),
    (re.compile(r"stale|frozen|no dates", re.I), "has stopped publishing"),
    (re.compile(r"excluded by choice", re.I), "left out on purpose: it publishes adverts and price guesses"),
    (re.compile(r"parse|HTML|JSON|not RSS|feed", re.I), "sent something we could not read"),
)


def plain_error(error: str | None) -> str | None:
    """What went wrong with a source, in words a reader understands ("HTTP 429" -> "asked us to slow down")."""
    if not error:
        return None
    return next((text for pattern, text in _PLAIN_ERRORS if pattern.search(error)), "did not answer")


class NotModified(Exception):
    """HTTP 304: the outlet says its feed has not changed since our last copy."""


BUSY = "not reached in time (Seethru's server was busy)"


# --------------------------------------------------------------------------
# Article model
# --------------------------------------------------------------------------
@dataclass(slots=True)
class Article:
    source_id: str                     # outlet id (registry id, or slug of the domain)
    source: str                        # outlet display name
    region: str                        # global | uae | mena | community
    title: str
    url: str
    published: datetime | None
    summary: str
    tickers: tuple = ()
    title_tickers: tuple = ()
    category: str = "other"
    sent: float = 0.0
    tokens: frozenset = frozenset()
    key: str = ""
    priority: int = 2
    kind: str = "outlet"               # outlet | database | syndicated | community | farm (all but outlet: shown, never counted)
    direct: bool = True                # url is the publisher's own article URL
    via: str = ""                      # registry source id that produced it
    trusted_search: bool = False
    fetched: float = 0.0


@dataclass
class FetchResult:
    source_id: str
    articles: list = field(default_factory=list)
    market: dict | None = None
    error: str | None = None
    duration_ms: int = 0
    fetched_at: float = 0.0
    skipped: bool = False              # not attempted (cool-down / back-off)
    ours: bool = False                 # error caused by Seethru's own limits, not by the outlet


# --------------------------------------------------------------------------
# Health tracking
# --------------------------------------------------------------------------
_HEALTH_LOCK = threading.Lock()
_HEALTH: dict[str, dict] = {}


def _health(sid: str) -> dict:
    h = _HEALTH.get(sid)
    if h is None:
        h = _HEALTH[sid] = {"last_status": "never", "last_ok_at": None, "last_article_count": 0, "last_error": None,
                            "fails": 0, "cooldown_until": 0.0, "last_duration_ms": None, "last_attempt": None}
    return h


def health_snapshot() -> dict[str, dict]:
    with _HEALTH_LOCK:
        return {k: dict(v) for k, v in _HEALTH.items()}


def reset_state() -> None:
    """Test helper: forget health, back-offs and host spacing."""
    with _HEALTH_LOCK:
        _HEALTH.clear()
    with _KEPT_LOCK:
        _KEPT.clear()
    with _HOST_LOCK:
        _BACKOFF.clear()
        for h in _HOSTS.values():
            h.next_ok = 0.0


def _record(sid: str, *, ok: bool, count: int = 0, error: str | None = None, dur_ms: int = 0, skipped: bool = False) -> None:
    now = time.time()
    with _HEALTH_LOCK:
        h = _health(sid)
        if skipped:
            return
        h["last_attempt"] = now
        h["last_duration_ms"] = dur_ms
        if ok:
            h.update(last_status="ok", last_ok_at=datetime.fromtimestamp(now, _UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                     last_article_count=count, last_error=None, fails=0, cooldown_until=0.0)
        else:
            h["fails"] += 1
            h.update(last_status="error", last_error=error)
            h["cooldown_until"] = now + min(30 * 2 ** (h["fails"] - 1), 600)


def cooldown_remaining(sid: str) -> float:
    with _HEALTH_LOCK:
        return max(0.0, _health(sid)["cooldown_until"] - time.time())


# --------------------------------------------------------------------------
# HTTP with politeness
# --------------------------------------------------------------------------
class _Host:
    __slots__ = ("sem", "next_ok", "min_interval", "lock")

    def __init__(self, limit: int, min_interval: float = 0.0):
        self.sem = threading.BoundedSemaphore(limit)
        self.next_ok = 0.0
        self.min_interval = min_interval
        self.lock = threading.Lock()


_HOST_LOCK = threading.Lock()
_HOSTS: dict[str, _Host] = {}
_BACKOFF: dict[str, float] = {}
# Google News: a dozen searches within a few seconds earned a 429 that took ten sources out at once (15 Dec 2026).
_HOST_LIMITS = {"news.google.com": (1, 2.0), "api.gdeltproject.org": (1, 5.0), "www.bing.com": (2, 0.0),
                "api.coingecko.com": (2, 0.0), "www.sec.gov": (2, 0.5)}


def _host(host: str) -> _Host:
    with _HOST_LOCK:
        h = _HOSTS.get(host)
        if h is None:
            limit, spacing = _HOST_LIMITS.get(host, (3, 0.0))
            h = _HOSTS[host] = _Host(limit, spacing)
        return h


def _retry_after(headers, default: float) -> float:
    ra = headers.get("Retry-After") if headers else None
    if not ra:
        return default
    try:
        return min(900.0, max(1.0, float(ra)))
    except ValueError:
        try:
            dt = parsedate_to_datetime(ra)
            return min(900.0, max(1.0, dt.timestamp() - time.time()))
        except Exception:
            return default


# --- conditional requests: what we remember about the last good copy of a fixed feed
@dataclass
class Validators:
    etag: str | None = None
    last_modified: str | None = None


@dataclass
class _Kept:
    validators: Validators
    digest: bytes
    articles: list
    market: dict | None


_KEPT_LOCK = threading.Lock()
_KEPT: "OrderedDict[str, _Kept]" = OrderedDict()      # url -> last good copy (query-driven URLs are not kept)
MAX_KEPT = 120

CA_BUNDLE = certifi.where()
_SSL_LOCK = threading.Lock()
_SSL_CTX = None


def _ssl_context():
    """One verifying TLS context for every outlet. requests re-reads the whole CA bundle for each connection, which cost about
    a second of CPU per wave."""
    global _SSL_CTX
    with _SSL_LOCK:
        if _SSL_CTX is None:
            ctx = create_urllib3_context()      # verifies certificates and host names by default
            ctx.load_verify_locations(cafile=CA_BUNDLE)
            _SSL_CTX = ctx
        return _SSL_CTX


class _SharedTLSAdapter(HTTPAdapter):
    def init_poolmanager(self, *args, **kw):
        kw["ssl_context"] = _ssl_context()
        return super().init_poolmanager(*args, **kw)

    def cert_verify(self, conn, url, verify, cert):
        super().cert_verify(conn, url, verify, cert)
        if verify is True:                      # default bundle: already loaded in the shared context
            conn.ca_certs = conn.ca_cert_dir = None


_TLS = threading.local()


def _session() -> requests.Session:
    s = getattr(_TLS, "s", None)
    if s is None:
        s = requests.Session()
        s.headers.update({"User-Agent": USER_AGENT,
                          "Accept": "application/rss+xml, application/atom+xml, application/xml;q=0.9, application/json;q=0.9, text/xml;q=0.8, */*;q=0.5"})
        ad = _SharedTLSAdapter(pool_connections=8, pool_maxsize=8, max_retries=0)
        s.mount("https://", ad)
        s.mount("http://", ad)
        s.max_redirects = 4
        _TLS.s = s
    return s


def http_get(url: str, *, timeout: float, max_bytes: int, deadline: float | None = None, connect: float = CONNECT_TIMEOUT,
             validators: Validators | None = None) -> bytes:
    """GET ``url``; raises FetchError with a short, URL-free message.

    ``validators`` (updated in place from the response) makes the request conditional: NotModified is raised on a 304."""
    host = (urlsplit(url).hostname or "").lower()
    with _HOST_LOCK:
        until = _BACKOFF.get(host, 0.0)
    if until > time.time():
        raise FetchError(f"asked us to wait ({int(until - time.time())} s left)", held=True)
    h = _host(host)
    own_limit = time.time() + timeout
    total_limit = min(own_limit, deadline) if deadline else own_limit
    cut_by_wave = total_limit < own_limit       # the wave's shared deadline, not this outlet's own timeout, ends the read
    # client-side spacing (GDELT asks for 1 request / 5 s)
    if h.min_interval:
        with h.lock:
            wait = max(0.0, h.next_ok - time.time())
            if time.time() + wait > total_limit:
                raise FetchError(BUSY, ours=True)
            h.next_ok = time.time() + wait + h.min_interval
        if wait:
            time.sleep(wait)
    if not h.sem.acquire(timeout=max(0.1, total_limit - time.time())):
        raise FetchError(BUSY, ours=True)
    if not deadline:
        # Nobody is waiting on this fetch. Waiting for our own slot is not the outlet's time, and on a starved CPU neither is most
        # of the rest: each read still has `timeout`, the whole body gets three times that before the outlet is called slow.
        total_limit = time.time() + 3 * timeout
    cond = {}
    if validators and validators.etag:
        cond["If-None-Match"] = validators.etag
    if validators and validators.last_modified:
        cond["If-Modified-Since"] = validators.last_modified
    try:
        resp = _session().get(url, timeout=(min(connect, timeout), timeout), stream=True, allow_redirects=True,
                              **({"headers": cond} if cond else {}))
        try:
            if resp.status_code == 304 and cond:
                raise NotModified()
            if resp.status_code in (429, 503):
                wait = _retry_after(resp.headers, 120.0 if resp.status_code == 429 else 60.0)
                with _HOST_LOCK:
                    _BACKOFF[host] = time.time() + wait
                raise FetchError(f"HTTP {resp.status_code}")
            if resp.status_code != 200:
                raise FetchError(f"HTTP {resp.status_code}")
            buf = bytearray()
            for chunk in resp.iter_content(65536):
                buf += chunk
                if len(buf) >= max_bytes:
                    break  # size cap: parse what we have (feedparser is lenient)
                if time.time() > total_limit:
                    raise FetchError(BUSY, ours=True) if cut_by_wave else FetchError("timeout (slow response)")
            if validators is not None:
                validators.etag, validators.last_modified = resp.headers.get("ETag"), resp.headers.get("Last-Modified")
            return bytes(buf)
        finally:
            resp.close()
    except (FetchError, NotModified):
        raise
    except requests.exceptions.ConnectTimeout:
        raise FetchError("connect timeout") from None
    except requests.exceptions.ReadTimeout:
        raise FetchError("read timeout") from None
    except requests.exceptions.SSLError:
        raise FetchError("TLS error") from None
    except requests.exceptions.TooManyRedirects:
        raise FetchError("too many redirects") from None
    except requests.exceptions.ConnectionError:
        raise FetchError("connection error (reset/refused)") from None
    except requests.exceptions.RequestException as e:
        raise FetchError(type(e).__name__) from None
    finally:
        h.sem.release()


# --------------------------------------------------------------------------
# Parsers: bytes -> list[raw dict]
#   raw: title, link, summary, published (any), outlet_name, outlet_domain, community, direct
# --------------------------------------------------------------------------
def _entry_date(e):
    return e.get("published_parsed") or e.get("updated_parsed") or e.get("published") or e.get("updated")


_ATOM = "{http://www.w3.org/2005/Atom}"
_RSS1 = "{http://purl.org/rss/1.0/}"
_DC_DATE = "{http://purl.org/dc/elements/1.1/}date"
_CONTENT = "{http://purl.org/rss/1.0/modules/content/}encoded"


def _text(el) -> str:
    return ("".join(el.itertext()) if len(el) else el.text or "").strip()


def _rss_item(item, ns_: str) -> dict:
    e: dict = {}
    for c in item:
        tag = c.tag[len(ns_):] if ns_ and isinstance(c.tag, str) and c.tag.startswith(ns_) else c.tag
        if tag == "title":
            e.setdefault("title", _text(c))
        elif tag == "link":
            e.setdefault("link", _text(c))
        elif tag == "description":
            e.setdefault("summary", _text(c))
        elif tag == _CONTENT:
            e.setdefault("content", [{"value": _text(c)}])
        elif tag == "pubDate":
            e.setdefault("published", _text(c))
        elif tag == _DC_DATE:
            e.setdefault("updated", _text(c))
        elif tag == "guid":
            e.setdefault("id", _text(c))
        elif tag == "source":
            e.setdefault("source", {"title": _text(c), "href": c.get("url", "")})
        elif tag == _ATOM + "link" and c.get("rel", "alternate") == "alternate":
            e.setdefault("_alt", c.get("href", ""))
        elif isinstance(tag, str) and tag.endswith("}Source"):      # Bing's News:Source
            e.setdefault("news_source", _text(c))
    if not e.get("link"):
        e["link"] = e.pop("_alt", "")
    return e


def _atom_entry(entry) -> dict:
    e: dict = {}
    for c in entry:
        tag = c.tag[len(_ATOM):] if isinstance(c.tag, str) and c.tag.startswith(_ATOM) else None
        if tag in ("title", "summary", "published", "updated", "id"):
            e.setdefault(tag, _text(c))
        elif tag == "content":
            e.setdefault("content", [{"value": _text(c)}])
        elif tag == "link" and c.get("rel", "alternate") == "alternate":
            e.setdefault("link", c.get("href", ""))
    return e


def _fast_entries(content: bytes) -> list | None:
    """RSS 2.0 / RSS 1.0 / Atom through expat, some 20 times cheaper than feedparser. None = not plain well-formed XML of a known
    kind (broken markup, a cut-off body, relative links, a DTD): let feedparser deal with it."""
    if b"<!DOCTYPE" in content[:4096] or b"<!ENTITY" in content:
        return None
    try:
        root = ET.fromstring(content.lstrip())
    except (ET.ParseError, ValueError, LookupError):
        return None
    if root.tag == "rss":
        out = [_rss_item(i, "") for i in root.iterfind("channel/item")]
    elif root.tag == "{http://www.w3.org/1999/02/22-rdf-syntax-ns#}RDF":
        out = [_rss_item(i, _RSS1) for i in root.iterfind(_RSS1 + "item")]
    elif root.tag == _ATOM + "feed":
        out = [_atom_entry(i) for i in root.iterfind(_ATOM + "entry")]
    else:
        return None
    if any(not str(e.get("link") or e.get("id") or "").startswith(("http://", "https://")) for e in out):
        return None
    return out


def parse_feed_entries(content: bytes) -> list:
    fast = _fast_entries(content)
    if fast:
        return fast
    d = feedparser.parse(content)
    if not d.entries:
        if d.get("bozo") or not d.get("version"):
            raise FetchError("not a parseable feed")
        return []
    return d.entries


def _parse_rss(content: bytes, src: ns.Source) -> list[dict]:
    out = []
    for e in parse_feed_entries(content):
        summary = e.get("summary") or ""
        if not summary and e.get("content"):
            try:
                summary = e["content"][0].get("value", "")
            except Exception:
                summary = ""
        link = e.get("link") or ""
        if not link and str(e.get("id", "")).startswith("http"):
            link = e["id"]
        out.append({"title": e.get("title", ""), "link": link, "summary": summary, "published": _entry_date(e)})
    return out


def _parse_gnews(content: bytes, src: ns.Source) -> list[dict]:
    out = []
    for e in parse_feed_entries(content):
        s = e.get("source") or {}
        out.append({"title": e.get("title", ""), "link": e.get("link", ""), "summary": "", "published": _entry_date(e),
                    "outlet_name": s.get("title") or "", "outlet_domain": host_of(s.get("href") or ""), "direct": False})
    return out


def _parse_bing(content: bytes, src: ns.Source) -> list[dict]:
    out = []
    for e in parse_feed_entries(content):
        link = unwrap_bing(e.get("link", ""))
        out.append({"title": e.get("title", ""), "link": link, "summary": e.get("summary", ""), "published": _entry_date(e),
                    "outlet_name": e.get("news_source", ""), "outlet_domain": host_of(link)})
    return out


def _json(content: bytes):
    try:
        return json.loads(content)
    except (ValueError, UnicodeDecodeError):
        raise FetchError("response was not JSON") from None


def _parse_gdelt(content: bytes, src: ns.Source) -> list[dict]:
    data = _json(content)
    out = []
    for a in (data.get("articles") or []) if isinstance(data, dict) else []:
        dom = (a.get("domain") or "").lower()
        out.append({"title": a.get("title", ""), "link": a.get("url", ""), "summary": "", "published": a.get("seendate"),
                    "outlet_name": dom, "outlet_domain": dom[4:] if dom.startswith("www.") else dom})
    return out


def _parse_hn(content: bytes, src: ns.Source) -> list[dict]:
    data = _json(content)
    out = []
    for h in (data.get("hits") or []) if isinstance(data, dict) else []:
        title = h.get("title") or h.get("story_title")
        oid = h.get("objectID")
        if not title or not oid:
            continue
        link = h.get("url") or f"https://news.ycombinator.com/item?id={oid}"
        summ = f"Hacker News discussion: {h.get('points') or 0} points, {h.get('num_comments') or 0} comments."
        out.append({"title": title, "link": link, "discussion": f"https://news.ycombinator.com/item?id={oid}", "summary": summ,
                    "published": h.get("created_at"), "community": "Hacker News", "community_id": "hackernews", "direct": True})
    return out


def _parse_lemmy(content: bytes, src: ns.Source) -> list[dict]:
    data = _json(content)
    out = []
    for p in (data.get("posts") or []) if isinstance(data, dict) else []:
        post = p.get("post") or {}
        if post.get("removed") or post.get("deleted") or post.get("nsfw"):
            continue
        link = post.get("url") or post.get("ap_id") or ""
        comm = (p.get("community") or {}).get("title") or "Lemmy"
        score = (p.get("counts") or {}).get("score", 0)
        summ = strip_html(post.get("body") or "") or f"Lemmy discussion in {comm} ({score} points)."
        out.append({"title": post.get("name", ""), "link": link, "discussion": post.get("ap_id") or link, "summary": summ,
                    "published": post.get("published"), "community": "Lemmy", "community_id": "lemmy", "direct": True})
    return out


def _fmt_usd(n: float) -> str:
    if n >= 1e9:
        return f"${n / 1e9:.1f}B"
    if n >= 1e6:
        return f"${n / 1e6:.1f}M"
    if n >= 1e3:
        return f"${n / 1e3:.1f}K"
    return f"${n:.0f}"


def _parse_llama_hacks(content: bytes, src: ns.Source) -> list[dict]:
    data = _json(content)
    if not isinstance(data, list):
        raise FetchError("unexpected hacks payload")
    rows = []
    for h in data:
        d = _num(h.get("date")) if isinstance(h, dict) else None
        if d:
            rows.append((d, h))
    data = [h for _, h in sorted(rows, key=lambda r: -r[0])[:60]]
    out = []
    for h in data:
        name = str(h.get("name", "")).strip()
        if not name:
            continue
        chains = h.get("chain") or []
        amt = h.get("amount") or 0
        title = f"{name} exploited" + (f" for {_fmt_usd(float(amt))}" if amt else "") + (f" on {chains[0]}" if chains else "")
        link = h.get("source") or ""
        if not normalize_url(link):
            link = "https://defillama.com/hacks?protocol=" + quote(name, safe="")
        desc = h.get("description") or " ".join(x for x in (h.get("classification"), h.get("technique")) if x)
        out.append({"title": title, "link": link, "summary": desc, "published": h.get("date")})
    return out


_PARSERS = {"rss": _parse_rss, "gnews": _parse_gnews, "bing": _parse_bing, "gdelt": _parse_gdelt, "hn": _parse_hn,
            "lemmy": _parse_lemmy, "llama_hacks": _parse_llama_hacks}


# --------------------------------------------------------------------------
# Market parsers: bytes -> dict fragment
# --------------------------------------------------------------------------
_CG_IDS = {"bitcoin": "BTC", "ethereum": "ETH", "solana": "SOL"}
_PAPRIKA_IDS = {"btc-bitcoin": "BTC", "eth-ethereum": "ETH", "sol-solana": "SOL"}


def _num(x):
    try:
        v = float(x)
        return v if v == v and abs(v) != float("inf") else None
    except (TypeError, ValueError):
        return None


def _parse_fng(content: bytes) -> dict:
    d = _json(content)
    row = (d.get("data") or [None])[0] if isinstance(d, dict) else None
    v = _num((row or {}).get("value"))
    if v is None:
        raise FetchError("no fear & greed value")
    return {"fear_greed": {"value": int(round(v)), "label": str(row.get("value_classification") or "")}}


def _parse_cg_price(content: bytes) -> dict:
    d = _json(content)
    prices = {}
    for cid, sym in _CG_IDS.items():
        row = d.get(cid) if isinstance(d, dict) else None
        usd = _num((row or {}).get("usd"))
        if usd is None:
            continue
        ch = _num((row or {}).get("usd_24h_change"))
        prices[sym] = {"usd": usd, "change_24h_pct": round(ch, 2) if ch is not None else None}
    if not prices:
        raise FetchError("no prices")
    return {"prices": prices}


def _parse_paprika(content: bytes) -> dict:
    d = _json(content)
    prices = {}
    for row in d if isinstance(d, list) else []:
        sym = _PAPRIKA_IDS.get(row.get("id"))
        if not sym:
            continue
        q = (row.get("quotes") or {}).get("USD") or {}
        usd = _num(q.get("price"))
        if usd is None:
            continue
        ch = _num(q.get("percent_change_24h"))
        prices[sym] = {"usd": usd, "change_24h_pct": round(ch, 2) if ch is not None else None}
    if not prices:
        raise FetchError("no prices")
    return {"prices": prices}


def _parse_cg_trending(content: bytes) -> dict:
    d = _json(content)
    out = []
    for i, c in enumerate((d.get("coins") or []) if isinstance(d, dict) else [], 1):
        it = c.get("item") or {}
        sym = str(it.get("symbol") or "").upper()
        if sym:
            out.append({"symbol": sym, "name": str(it.get("name") or sym), "rank": i})
    if not out:
        raise FetchError("no trending coins")
    return {"trending": out[:15]}


_MARKET_PARSERS = {"fng": _parse_fng, "cg_price": _parse_cg_price, "cg_trending": _parse_cg_trending, "paprika": _parse_paprika}


# --------------------------------------------------------------------------
# Raw -> enriched Article
# --------------------------------------------------------------------------
def _slug(domain: str) -> str:
    d = domain[4:] if domain.startswith("www.") else domain
    parts = d.split(".")
    base = parts[-2] if len(parts) >= 2 and parts[-1] in ("com", "org", "net", "io", "co", "ae", "uk", "gov") and len(parts) >= 2 else parts[0]
    if len(parts) >= 3 and parts[-2] in ("co", "com", "org", "gov") and len(parts[-1]) == 2:
        base = parts[-3]
    return re.sub(r"[^a-z0-9]+", "", base.lower()) or "unknown"


def _build(raw: dict, src: ns.Source, now: datetime, now_ts: float) -> Article | None:
    link_url = normalize_url(raw.get("link"))
    if not link_url:
        return None
    # community posts: dedupe/cluster on the shared link, but show the discussion page
    url = normalize_url(raw.get("discussion")) or link_url if raw.get("community") else link_url
    # --- outlet identity
    kind = "outlet"
    direct = raw.get("direct", True)
    priority = src.priority
    if raw.get("community"):
        sid, name, region, kind, priority = raw["community_id"], raw["community"], "community", "community", 0
    elif raw.get("outlet_domain") is not None and src.parser in ("gnews", "bing", "gdelt"):
        dom = raw.get("outlet_domain") or ""
        known = ns.domain_outlet(dom) if dom else None
        if known:
            sid, name, region, priority = known
        else:
            sid = _slug(dom) if dom else _slug(raw.get("outlet_name") or "unknown")
            name = raw.get("outlet_name") or dom or "Unknown"
            if name.lower().startswith("http"):
                name = host_of(name) or dom or "Unknown"
            region, priority = "global", 1
        if ns.is_content_farm(dom):
            kind = "farm"
        elif name.strip().lower() in ns.SYNDICATOR_NAMES or dom in ns.SYNDICATORS or any(dom.endswith("." + d) for d in ns.SYNDICATORS):
            kind = "syndicated"
    else:
        sid, name = ns.source_outlet(src)
        if src.kind == "api":
            kind = "database"             # a list of exploits, not somebody who reported one
        region = src.region
    pub = parse_date(raw.get("published"), now)
    if pub and (now_ts - pub.timestamp()) > MAX_AGE_DAYS * 86400:
        return None
    title = clean_title(raw.get("title"), raw.get("outlet_name") or name)
    if not title or len(title) < 8 or is_reference_page(title) or is_advert(title):
        return None
    summary = strip_html(raw.get("summary"), 300)
    if summary and summary.lower().rstrip(". ") == title.lower().rstrip(". "):
        summary = ""
    if not passes_gate(src.gate, title, summary):
        return None
    crypto_ctx = src.crypto and not raw.get("community")
    tickers = tuple(extract_tickers(title, summary, crypto_ctx=crypto_ctx, limit=12))
    title_tickers = tuple(extract_tickers(title, "", crypto_ctx=crypto_ctx, limit=12))
    cat = classify(title, summary, src.category, region)
    return Article(
        source_id=sid, source=name, region=region, title=title, url=url, published=pub, summary=summary,
        tickers=tickers, title_tickers=title_tickers, category=cat, sent=sentiment(title, summary)["score"],
        tokens=title_tokens(title), key=canonical_key(link_url) or link_url, priority=priority, kind=kind, direct=direct,
        via=src.id, trusted_search=src.trusted_search, fetched=now_ts)


def build_articles(raws: list[dict], src: ns.Source, now: datetime | None = None) -> list[Article]:
    now = now or datetime.now(_UTC)
    now_ts = now.timestamp()
    seen: set[str] = set()
    arts: list[Article] = []
    # Newest first, and stop once the source's quota is full: the text analysis of items that are dropped anyway was pure waste.
    dated = []
    for r in raws:
        try:
            pub = parse_date(r.get("published"), now)
        except Exception:  # noqa: BLE001 - one odd date must not lose the feed
            pub = None
        dated.append((pub.timestamp() if pub else 0.0, {**r, "published": pub}))
    dated.sort(key=lambda t: t[0], reverse=True)
    for _, r in dated:
        if len(arts) >= src.max_items:
            break
        try:
            a = _build(r, src, now, now_ts)
        except Exception as e:  # one bad entry must not lose the feed
            log.debug("bad entry from %s: %s", src.id, e)
            continue
        if a is None or a.key in seen:
            continue
        seen.add(a.key)
        arts.append(a)
    return arts


# --------------------------------------------------------------------------
# Public entry point
# --------------------------------------------------------------------------
def render_url(src: ns.Source, q_encoded: str = "", days: int = 3) -> str:
    return src.url.replace("{q}", q_encoded).replace("{days}", str(max(1, min(days, 30))))


def fetch_source(src: ns.Source, *, q_encoded: str = "", days: int = 3, force: bool = False,
                 deadline: float | None = None) -> FetchResult:
    t0 = time.time()
    res = FetchResult(source_id=src.id, fetched_at=t0)
    try:
        if not force:
            rem = cooldown_remaining(src.id)
            if rem > 0:
                with _HEALTH_LOCK:
                    last = _health(src.id)["last_error"]
                res.error = f"cooling down {int(rem)}s after error: {last}"
                res.skipped = True
                _record(src.id, ok=False, skipped=True)
                return res
        url = render_url(src, q_encoded, days)
        with _KEPT_LOCK:
            kept = None if src.query else _KEPT.get(url)
        val = None if src.query else Validators(kept.validators.etag, kept.validators.last_modified) if kept else Validators()
        body, digest = None, b""
        try:
            body = http_get(url, timeout=src.timeout, max_bytes=src.max_bytes, deadline=deadline,
                            connect=8.0 if src.slow else CONNECT_TIMEOUT, validators=val)
            digest = hashlib.sha1(body).digest()
        except NotModified:
            pass
        if kept and (body is None or digest == kept.digest):        # unchanged: nothing to parse or analyse again
            res.articles, res.market = kept.articles, kept.market
        elif src.role == "market":
            res.market = _MARKET_PARSERS[src.parser](body)
        else:
            res.articles = build_articles(_PARSERS[src.parser](body, src), src)
        if val is not None and body is not None:
            with _KEPT_LOCK:
                _KEPT[url] = _Kept(val, digest, res.articles, res.market)
                _KEPT.move_to_end(url)
                while len(_KEPT) > MAX_KEPT:
                    _KEPT.popitem(last=False)
        count = len(res.market) if src.role == "market" else len(res.articles)
        res.duration_ms = int((time.time() - t0) * 1000)
        _record(src.id, ok=True, count=count, dur_ms=res.duration_ms)
    except FetchError as e:
        res.error = str(e)
        if e.held:
            # The host refused another request a moment ago, so this one was never sent. It says nothing about this source: no
            # failure is recorded, and it is tried again as soon as the wait is over (all Google searches used to fail together).
            res.skipped = True
            return res
        if e.ours:
            # Seethru ran out of time, not the outlet: no cool-down, and the outlet is tried early in the next wave.
            res.ours = True
            res.duration_ms = int((time.time() - t0) * 1000)
            return res
    except Exception as e:  # parser bug / unexpected payload: isolate to this source
        log.warning("source %s failed: %s: %s", src.id, type(e).__name__, e)
        res.error = f"parse error ({type(e).__name__})"
    if res.error and not res.skipped:
        res.duration_ms = int((time.time() - t0) * 1000)
        _record(src.id, ok=False, error=res.error, dur_ms=res.duration_ms)
    return res
