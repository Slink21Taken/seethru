"""Pure-function tests: HTML/URL/date handling, tickers, sentiment, categories, similarity, queries."""
from datetime import datetime, timedelta, timezone

import pytest

from news_coins import expand_query, extract_tickers, match_score, resolve_coin
from news_text import (canonical_key, classify, clean_title, normalize_url, parse_date, passes_gate,
                       sentiment, strip_html, themes_of, title_similarity, title_tokens, truncate, unwrap_bing)

NOW = datetime(2026, 12, 6, 12, 0, 0, tzinfo=timezone.utc)


# ---- HTML -------------------------------------------------------------------------------
def test_strip_html_decodes_entities_and_strips_boilerplate():
    raw = '<p>Spot ETFs &amp; BTC &#8211; heavy outflows.</p><script>alert(1)</script><p>The post X appeared first on <a href="https://x">Site</a>.</p>'
    out = strip_html(raw)
    assert out == "Spot ETFs & BTC – heavy outflows."
    assert "<" not in out and "alert" not in out


def test_strip_html_double_encoded_and_truncates_at_word_boundary():
    assert strip_html("Fish &amp;amp; Chips") == "Fish & Chips"
    long = "word " * 100
    out = strip_html(long, 300)
    assert len(out) <= 300 and out.endswith("…")


def test_clean_title_removes_outlet_suffix():
    assert clean_title("Bitcoin slides - Reuters", "Reuters") == "Bitcoin slides"
    assert clean_title("Bitcoin slides | CoinDesk", "CoinDesk") == "Bitcoin slides"
    assert clean_title("Bitcoin - the story", "Reuters") == "Bitcoin - the story"


# ---- URLs -------------------------------------------------------------------------------
def test_normalize_url_strips_tracking_and_rejects_unsafe_schemes():
    u = normalize_url("https://Example.com/a/b?utm_source=x&id=7&fbclid=zzz&utm_medium=y#frag")
    assert u == "https://example.com/a/b?id=7"
    for bad in ("javascript:alert(1)", "ftp://x.com/a", "data:text/html;base64,AAA", "//x.com/a", "", None, "file:///etc/passwd"):
        assert normalize_url(bad) is None


def test_canonical_key_ignores_scheme_www_and_trailing_slash():
    a = canonical_key("http://www.site.com/news/story/?utm_campaign=a")
    b = canonical_key("https://site.com/news/story")
    assert a == b


def test_unwrap_bing_redirect():
    url = "http://www.bing.com/news/apiclick.aspx?ref=FexRss&aid=&tid=abc&url=https%3a%2f%2fwww.livemint.com%2fa%2fb&c=1"
    assert unwrap_bing(url) == "https://www.livemint.com/a/b"


# ---- dates ------------------------------------------------------------------------------
def test_parse_date_respects_offsets_and_assumes_utc_for_naive():
    assert parse_date("Fri, 04 Dec 2026 08:55:00 -0500", NOW) == datetime(2026, 12, 4, 13, 55, tzinfo=timezone.utc)
    assert parse_date("2026-12-04T10:00:00+04:00", NOW) == datetime(2026, 12, 4, 6, 0, tzinfo=timezone.utc)
    assert parse_date("2026-12-04 07:55:00", NOW) == datetime(2026, 12, 4, 7, 55, tzinfo=timezone.utc)
    assert parse_date("20261204T110000Z", NOW) == datetime(2026, 12, 4, 11, 0, tzinfo=timezone.utc)
    assert parse_date("Friday, December 4, 2026 - 10:02", NOW) == datetime(2026, 12, 4, 10, 2, tzinfo=timezone.utc)


def test_parse_date_epoch_seconds_and_millis():
    ts = int(datetime(2026, 12, 4, 0, 0, tzinfo=timezone.utc).timestamp())
    assert parse_date(ts, NOW) == parse_date(ts * 1000, NOW) == datetime(2026, 12, 4, tzinfo=timezone.utc)


def test_parse_date_clamps_small_future_skew_and_rejects_garbage():
    assert parse_date(NOW + timedelta(hours=3), NOW) == NOW          # mislabelled tz -> now
    assert parse_date(NOW + timedelta(days=5), NOW) is None          # absurd future
    assert parse_date("not a date", NOW) is None
    assert parse_date("", NOW) is None and parse_date(None, NOW) is None
    assert parse_date("1999-01-01", NOW) is None


# ---- tickers ----------------------------------------------------------------------------
@pytest.mark.parametrize("title", [
    "NEAR announces new partnership with regional bank",
    "Number ONE priority for traders this quarter",
    "Click the link to read more about the sui generis doctrine",
    "DOGE cuts federal spending by $50B",
    "Friends of Solana Beach Library meet on Dec. 8",
    "Avalanche warning issued for the Alps",
    "Ripple effects of the rate decision",
    "Market Maker Wintermute rotates inventory",
    "THE SEC SAYS NEAR IS A SECURITY BIG NEWS TODAY ABOUT TOKENS",
])
def test_ticker_false_positive_guards(title):
    assert extract_tickers(title) == []


@pytest.mark.parametrize("title,expected", [
    ("Why $SUI is outperforming", "SUI"),
    ("LINK jumps as Chainlink integrates CCIP", "LINK"),
    ("NEAR Protocol price prediction", "NEAR"),
    ("Chainlink (LINK) hits a record", "LINK"),
    ("ETH/USDT hits 3,000", "ETH"),
    ("Solana (SOL) jumps 9% after upgrade", "SOL"),
    ("Avalanche AVAX surges after subnet upgrade", "AVAX"),
    ("$ONE rallies as Harmony relaunches", "ONE"),
])
def test_ticker_positive_matches(title, expected):
    assert expected in extract_tickers(title, crypto_ctx=True)


def test_ticker_list_context_and_name_priority():
    assert extract_tickers("BTC, ETH and DOGE rally after Fed") == ["BTC", "ETH", "DOGE"]
    assert extract_tickers("Bitcoin Cash and Bitcoin diverge")[:2] == ["BCH", "BTC"]


def test_weak_names_need_crypto_context():
    assert extract_tickers("Polygon opens a new office", "") == []
    assert extract_tickers("Polygon staking rewards rise", "") == ["POL"]
    assert extract_tickers("Polygon opens a new office", "", crypto_ctx=True) == ["POL"]


def test_resolve_coin_ambiguous_symbols_need_uppercase():
    assert resolve_coin("sol") == "SOL" and resolve_coin("Solana") == "SOL" and resolve_coin("$sol") == "SOL"
    assert resolve_coin("link") is None and resolve_coin("LINK") == "LINK" and resolve_coin("Chainlink") == "LINK"


# ---- sentiment --------------------------------------------------------------------------
def test_sentiment_labels_and_bounds():
    bull = sentiment("Bitcoin surges to record high as ETF inflows jump")
    bear = sentiment("Exchange hacked: $50M stolen as token plunges")
    neu = sentiment("Foundation publishes quarterly report")
    assert bull["label"] == "bullish" and bull["score"] > 0.15
    assert bear["label"] == "bearish" and bear["score"] < -0.15
    assert neu == {"label": "neutral", "score": 0.0}
    for s in (bull, bear, neu):
        assert -1.0 <= s["score"] <= 1.0


def test_sentiment_negation_and_phrases():
    assert sentiment("SEC rejects ETF")["label"] == "bearish"
    assert sentiment("Exchange avoids hack after not losing funds")["score"] > sentiment("Exchange suffers hack")["score"]
    assert sentiment("Fed signals rate cut")["label"] == "bullish"
    assert sentiment("Fed signals rate hike")["label"] == "bearish"
    assert sentiment("Bitcoin ETFs see $1.2 billion outflows as price falls below $42,000")["label"] == "bearish"


# ---- categories / gates / themes --------------------------------------------------------
@pytest.mark.parametrize("title,summary,hint,region,expected", [
    ("Protocol drained in $20M exploit", "", None, "global", "security"),
    ("VARA issues new licence to Dubai-based crypto exchange", "", None, "uae", "uae"),
    ("CBUAE advances digital dirham pilot", "", None, "global", "uae"),
    ("SEC sues exchange over unregistered securities", "", None, "global", "regulation"),
    ("Uniswap governance vote passes on fee switch", "", None, "global", "defi"),
    ("NFT marketplace volume rebounds", "", None, "global", "nft"),
    ("Fed holds rates, signals inflation concern", "", None, "global", "macro"),
    ("Bitcoin price rallies past resistance", "", None, "global", "markets"),
    ("Ethereum developers schedule hard fork", "", None, "global", "tech"),
    ("Company announces thing", "", None, "global", "other"),
])
def test_classify(title, summary, hint, region, expected):
    assert classify(title, summary, hint, region) == expected


def test_gate_keeps_only_relevant_items():
    assert passes_gate("crypto", "VARA issues new licence", "")
    assert not passes_gate("crypto", "Dubai property prices hit a record", "Real estate demand keeps climbing.")
    assert passes_gate("macro", "Fed holds interest rates", "")
    assert passes_gate(None, "anything", "")


def test_themes():
    assert "ETF" in themes_of("Bitcoin ETF flows turn negative")
    assert "Hacks & exploits" in themes_of("DeFi protocol exploited")


# ---- similarity -------------------------------------------------------------------------
def test_paraphrased_headlines_cluster_but_different_events_do_not():
    a = title_tokens("Bitcoin ETFs see $1.2 billion outflows as price falls below $42,000")
    b = title_tokens("Spot Bitcoin ETFs see $1.2B of outflows as Bitcoin plunges under $42K")
    c = title_tokens("Bitcoin ETFs lose $2 billion as BTC drops below $45,000 last month")
    d = title_tokens("Solana jumps 9% after Firedancer upgrade")
    assert title_similarity(a, b, True) >= 0.5
    assert title_similarity(a, d) < 0.3
    assert title_similarity(a, c) < title_similarity(a, b)


# ---- query expansion --------------------------------------------------------------------
def test_expand_query_kinds():
    assert expand_query("").is_empty and expand_query(None).is_empty and expand_query("   ").is_empty
    s = expand_query("SOL")
    assert s.kind == "ticker" and s.tickers == ["SOL"] and "Solana" in s.search_terms[0]
    assert expand_query("Solana").tickers == ["SOL"]
    v = expand_query("VARA")
    assert v.kind == "topic" and "Virtual Assets Regulatory Authority" in v.phrases
    p = expand_query("bitcoin etf")
    assert p.kind == "phrase" and len(p.groups) == 2 and {"bitcoin", "btc"} <= p.groups[0]
    assert expand_query("BONK2").kind == "token" and expand_query("BONK2").strict_token


def test_expand_query_sanitises_control_chars_and_length():
    s = expand_query("bit\x00coin\n etf " + "x" * 500)
    assert "\x00" not in s.raw and "\n" not in s.raw and len(s.raw) <= 120


def test_match_score_ticker_phrase_topic():
    sol = expand_query("SOL")
    assert match_score(sol, "Solana jumps 9%", "", ["SOL"], ["SOL"]) == 2.0
    assert match_score(sol, "NEAR announces partnership", "", [], []) == 0.0
    etf = expand_query("bitcoin etf")
    assert match_score(etf, "Spot Bitcoin ETFs see outflows", "", ["BTC"], ["BTC"]) > 0
    assert match_score(etf, "Ether ETF flows", "", ["ETH"], []) == 0.0
    vara = expand_query("VARA")
    assert match_score(vara, "Dubai's VARA licenses exchange", "", [], []) == 2.0
    assert match_score(vara, "Variable rate loans", "", [], []) == 0.0
    tok = expand_query("BONK2")
    assert match_score(tok, "Traders pile into $BONK2 today", "", [], []) > 0
    assert match_score(tok, "bonk2 is a word in lowercase prose", "", [], []) == 0.0
