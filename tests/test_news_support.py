"""Shared helpers for the offline news-engine tests (no network, no sleeping).

``install_world`` swaps the real source registry for a small fixture registry
and routes every HTTP call to canned fixtures in tests/fixtures/news/.
"""
from __future__ import annotations

import re
import time
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path

import news_aggregator as na
import news_fetch as nf
import news_sources as ns

FIX = Path(__file__).parent / "fixtures" / "news"
_UNITS = {"h": 3600, "m": 60, "d": 86400}


def _delta(spec: str) -> timedelta:
    m = re.fullmatch(r"(-?\d+)([hmd])", spec)
    return timedelta(seconds=int(m.group(1)) * _UNITS[m.group(2)])


def _tz(off: str) -> timezone:
    sign = -1 if off.startswith("-") else 1
    digits = off.lstrip("+-").replace(":", "")
    return timezone(sign * timedelta(hours=int(digits[:2]), minutes=int(digits[2:4])))


def render(text: str) -> str:
    """Replace @@KIND:offset[:tz]@@ placeholders by timestamps relative to now."""
    now = datetime.now(timezone.utc).replace(microsecond=0)

    def sub(m: re.Match) -> str:
        kind, *args = m.group(1).split(":", 1)[0], *m.group(1).split(":")[1:]
        if kind == "RFC":
            return format_datetime(now + _delta(args[0]), usegmt=True)
        if kind == "RFC_OFFSET":     # same instant, written with a +0400 zone
            return format_datetime((now + _delta(args[0])).astimezone(_tz("+0400")))
        if kind == "RFC_TZ":
            return format_datetime((now + _delta(args[0])).astimezone(_tz(args[1])))
        if kind == "ISO":
            return (now + _delta(args[0])).strftime("%Y-%m-%dT%H:%M:%SZ")
        if kind == "ISO_OFFSET":
            return (now + _delta(args[0])).astimezone(_tz(args[1] + ":" + args[2] if len(args) > 2 else args[1])).isoformat()
        if kind == "EPOCH":
            return str(int((now + _delta(args[0])).timestamp()))
        raise ValueError(kind)

    return re.sub(r"@@(.+?)@@", sub, text)


def load(name: str) -> bytes:
    return render((FIX / name).read_text(encoding="utf-8")).encode("utf-8")


def _rss(id, name, url, parser="rss", **kw) -> ns.Source:
    return ns.Source(id=id, name=name, kind=kw.pop("kind", "rss"), region=kw.pop("region", "global"), url=url, parser=parser, **kw)


def world_sources() -> list[ns.Source]:
    return [
        _rss("cointelegraph", "Cointelegraph", "https://ct.test/rss", domain="cointelegraph.com", priority=3),
        _rss("decrypt", "Decrypt", "https://decrypt.test/feed", domain="decrypt.co", priority=3),
        _rss("theblock", "The Block", "https://theblock.test/rss.xml", domain="theblock.co", priority=3),
        _rss("gulfnews", "Gulf News", "https://gulfnews.test/stories.rss", region="uae", gate="crypto", crypto=False, domain="gulfnews.com"),
        _rss("sec_press", "SEC Press Releases", "https://sec.test/rss", gate="crypto", crypto=False, domain="sec.gov", category="regulation", priority=3),
        _rss("gn_fixed", "Google News: bitcoin", "https://gnews.test/rss?q=bitcoin", parser="gnews", kind="search", crypto=False, trusted_search=True),
        ns.Source(id="hn_crypto", name="Hacker News", kind="api", region="community", url="https://hn.test/fixed", parser="hn",
                  priority=0, crypto=False),
        ns.Source(id="gn_query", name="Google News (query)", kind="search", region="global", parser="gnews", query=True,
                  url="https://gnews.test/rss?q={q}&days={days}", crypto=False, trusted_search=True),
        ns.Source(id="hn_search", name="Hacker News (query)", kind="search", region="community", parser="hn", query=True,
                  url="https://hn.test/search?q={q}", priority=0, crypto=False),
        ns.Source(id="llama_hacks", name="DefiLlama Hacks", kind="api", region="global", url="https://llama.test/hacks",
                  parser="llama_hacks", category="security"),
        ns.Source(id="fear_greed", name="Fear & Greed", kind="api", region="global", url="https://fng.test/", parser="fng", role="market"),
        ns.Source(id="coingecko_price", name="CoinGecko prices", kind="api", region="global", url="https://cg.test/price", parser="cg_price", role="market"),
        ns.Source(id="coingecko_trending", name="CoinGecko trending", kind="api", region="global", url="https://cg.test/trending",
                  parser="cg_trending", role="market"),
        ns.Source(id="coinpaprika_price", name="CoinPaprika", kind="api", region="global", url="https://paprika.test/tickers",
                  parser="paprika", role="market"),
    ]


ROUTES = {
    "ct.test": "cointelegraph.xml", "decrypt.test": "decrypt.xml", "theblock.test": "theblock.xml",
    "gulfnews.test": "gulfnews.xml", "sec.test": "sec.xml", "gnews.test": "gnews.xml", "hn.test": "hn.json",
    "llama.test": "llama_hacks.json", "fng.test": "fng.json", "cg.test/price": "cg_price.json",
    "cg.test/trending": "cg_trending.json", "paprika.test": "paprika.json",
}


class FakeNet:
    """Replacement for news_fetch.http_get; records every URL requested."""

    def __init__(self):
        self.calls: list[str] = []
        self.fail: dict[str, str] = {}      # url substring -> error message
        self.fail_all: str | None = None
        self.overrides: dict[str, bytes] = {}

    def __call__(self, url, *, timeout, max_bytes, deadline=None, connect=3.05, validators=None):
        self.calls.append(url)
        if self.fail_all:
            raise nf.FetchError(self.fail_all)
        for sub, msg in self.fail.items():
            if sub in url:
                raise nf.FetchError(msg)
        for sub, body in self.overrides.items():
            if sub in url:
                return body
        for sub, fname in ROUTES.items():
            if sub in url:
                return load(fname)
        raise nf.FetchError("HTTP 404")

    def count(self, sub: str) -> int:
        return sum(1 for u in self.calls if sub in u)


def install_world(monkeypatch) -> FakeNet:
    srcs = world_sources()
    monkeypatch.setattr(ns, "SOURCES", srcs)
    monkeypatch.setattr(ns, "BY_ID", {s.id: s for s in srcs})
    idx = {}
    for s in srcs:
        if s.enabled and s.domain and s.role == "articles" and s.kind == "rss":
            idx.setdefault(s.domain, s)
    monkeypatch.setattr(ns, "_DOMAIN_INDEX", idx)
    monkeypatch.setattr(na, "_QUERY_TRUSTED", {s.id for s in srcs if s.query and s.trusted_search})
    net = FakeNet()
    monkeypatch.setattr(nf, "http_get", net)
    na.clear_caches()
    return net
