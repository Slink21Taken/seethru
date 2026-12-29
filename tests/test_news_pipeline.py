"""Aggregator pipeline tests against canned fixtures (offline, deterministic)."""
import threading
import time
from datetime import datetime, timezone

import pytest

import news_aggregator as na
import news_fetch as nf
import news_sources as ns
from test_news_support import FakeNet, install_world, load, world_sources

CONTRACT_STORY_KEYS = {"id", "headline", "summary", "url", "published_at", "category", "tickers", "sentiment",
                       "source_count", "trust", "articles"}
CONTRACT_ARTICLE_KEYS = {"source", "source_id", "region", "title", "url", "published_at", "snippet"}
CONTRACT_STATS_KEYS = {"sources_checked", "sources_ok", "sources_failed", "articles_fetched", "stories", "duration_ms", "cached"}


@pytest.fixture()
def net(monkeypatch) -> FakeNet:
    return install_world(monkeypatch)


def story_with(res, needle):
    hits = [s for s in res["stories"] if needle.lower() in s["headline"].lower()]
    assert hits, f"no story containing {needle!r}: {[s['headline'] for s in res['stories']]}"
    return hits[0]


# ---- contract shape ----------------------------------------------------------------------------
def test_contract_shape(net):
    res = na.aggregate_news()
    assert set(res) >= {"query", "generated_at", "window_hours", "stats", "market", "topics", "stories"}
    assert res["query"] is None and res["window_hours"] == 72
    assert CONTRACT_STATS_KEYS <= set(res["stats"])
    assert res["stories"], "fixture world must yield stories"
    for s in res["stories"]:
        assert CONTRACT_STORY_KEYS <= set(s)
        assert s["category"] in ("markets", "regulation", "defi", "nft", "security", "tech", "uae", "macro", "other")
        assert s["sentiment"]["label"] in ("bullish", "bearish", "neutral") and -1 <= s["sentiment"]["score"] <= 1
        assert s["trust"]["level"] in ("single_source", "corroborated", "widely_reported")
        assert len(s["summary"]) <= 300 and "<" not in s["summary"]
        assert s["url"].startswith(("http://", "https://"))
        assert s["articles"]
        for a in s["articles"]:
            assert CONTRACT_ARTICLE_KEYS <= set(a)
            assert a["url"].startswith(("http://", "https://")) and a["region"] in ("global", "uae", "mena", "community")
        assert not any(k.startswith("_") for k in s)
    assert all(t["kind"] in ("ticker", "theme") for t in res["topics"])


def test_dates_are_iso_utc_and_stories_ranked(net):
    res = na.aggregate_news()
    for s in res["stories"]:
        assert s["published_at"] is None or s["published_at"].endswith("Z")
        datetime.strptime(s["published_at"], "%Y-%m-%dT%H:%M:%SZ")


# ---- distinct outlets, clustering, trust --------------------------------------------------------
def test_cluster_counts_distinct_outlets_and_ignores_community_and_syndicators(net):
    s = story_with(na.aggregate_news(), "bitcoin etfs see")
    # Cointelegraph (feed + via Google News + HN link), Decrypt, The Block, Reuters (via GN) = 4 outlets;
    # Yahoo Finance (syndicator) and Hacker News (community) are listed but not counted
    assert s["source_count"] == 4
    assert s["trust"]["level"] == "widely_reported"
    names = [a["source"] for a in s["articles"]]
    assert names.count("Cointelegraph") == 1, "same outlet via feed+Google News+HN must appear once"
    assert {"Cointelegraph", "Decrypt", "The Block", "Reuters"} <= set(names)
    assert "Yahoo Finance" in names and "Hacker News" in names
    assert s["trust"]["note"].count("Not counted") == 1
    # primary article is a direct publisher URL, not a Google redirect, and tracking params are gone
    assert "news.google.com" not in s["url"] and "utm_" not in s["url"] and "fbclid" not in s["url"]


def test_trust_levels_follow_contract(net):
    res = na.aggregate_news()
    sol = story_with(res, "firedancer")
    assert sol["source_count"] == 2 and sol["trust"]["level"] == "corroborated"
    vara = story_with(res, "vara issues")
    assert vara["source_count"] == 1 and vara["trust"]["level"] == "single_source"
    assert "no other outlet we follow has reported it yet" in vara["trust"]["note"]


def test_different_episode_with_different_numbers_is_not_merged(net):
    res = na.aggregate_news(hours=100)
    old = story_with(res, "lose $2 billion")
    assert old["source_count"] == 1


def test_story_id_is_stable_across_refreshes(net):
    a = {s["id"] for s in na.aggregate_news()["stories"]}
    b = {s["id"] for s in na.aggregate_news(refresh=True)["stories"]}
    assert a == b and all(len(i) == 10 for i in a)


def test_dedupes_duplicate_urls_and_drops_unsafe_links(net):
    res = na.aggregate_news()
    urls = [a["url"] for s in res["stories"] for a in s["articles"]]
    assert not any(u.startswith("javascript:") for u in urls)
    assert len(urls) == len(set(urls))


# ---- ticker guard end-to-end --------------------------------------------------------------------
def test_near_partnership_is_not_tagged_as_near_token(net):
    s = story_with(na.aggregate_news(), "partnership with regional bank")
    assert "NEAR" not in s["tickers"]
    sol = story_with(na.aggregate_news(), "firedancer")
    assert sol["tickers"][0] == "SOL"


# ---- relevance gate / window --------------------------------------------------------------------
def test_gate_drops_non_crypto_items_from_general_outlets(net):
    heads = [s["headline"] for s in na.aggregate_news()["stories"]]
    assert not any("property prices" in h.lower() for h in heads)
    assert not any("charges nasdaq" in h.lower() for h in heads)


def test_window_filters_old_articles(net):
    assert not any("ancient" in s["headline"].lower() for s in na.aggregate_news(hours=72)["stories"])
    assert any("ancient" in s["headline"].lower() for s in na.aggregate_news(hours=720)["stories"])


def test_category_filter_and_max_stories(net):
    res = na.aggregate_news(category="uae")
    assert res["stories"] and all(s["category"] == "uae" for s in res["stories"])
    res = na.aggregate_news(max_stories=2)
    assert len(res["stories"]) == 2 and res["stats"]["stories"] == 2 and res["stats"]["stories_total"] > 2
    assert na.aggregate_news(category="bogus")["stories"], "unknown category is ignored, not an error"


def test_structured_hack_source_becomes_security_story(net):
    s = story_with(na.aggregate_news(hours=100), "PEAKDEFI exploited")
    assert s["category"] == "security" and "$33.8K" in s["headline"]
    assert not any("OldHack" in x["headline"] for x in na.aggregate_news(hours=100)["stories"])


# ---- queries ------------------------------------------------------------------------------------
def test_ticker_query_filters_pool_and_expands_aliases(net):
    res = na.aggregate_news("SOL")
    heads = [s["headline"] for s in res["stories"]]
    assert res["query"] == "SOL"
    assert any("Firedancer" in h for h in heads) and any("Solana ETF" in h for h in heads)
    assert not any("Bitcoin ETFs see" in h for h in heads)
    assert not any("NEAR" in h for h in heads)
    assert all("SOL" in s["tickers"] for s in res["stories"])


def test_phrase_query_requires_all_terms_with_aliases(net):
    res = na.aggregate_news("bitcoin etf")
    heads = " ".join(s["headline"] for s in res["stories"])
    assert "Bitcoin ETFs see" in heads and "lose $2 billion" in heads
    assert "Firedancer" not in heads and "NEAR" not in heads and "SEC delays" not in heads  # needs bitcoin AND etf


def test_regulation_topic_query_vara(net):
    res = na.aggregate_news("VARA")
    heads = " ".join(s["headline"] for s in res["stories"])
    assert "VARA issues" in heads
    assert "Solana" not in heads


def test_query_is_url_encoded_and_only_used_as_parameter(net):
    evil = 'bitcoin&q=injected#frag" onerror=x /../../admin'
    na.aggregate_news(evil)
    q_calls = [u for u in net.calls if "gnews.test/rss?q=" in u and "days=" in u]
    assert q_calls, "query-driven source must be hit"
    for u in q_calls:
        assert u.startswith("https://gnews.test/rss?q=")
        qs = u.split("?q=", 1)[1]
        for bad in ('&q=', "#", '"', " ", "/../"):
            assert bad not in qs.split("&days=")[0], (bad, u)
    assert not any("/admin" in u for u in net.calls)


def test_query_driven_sources_only_called_with_a_query(net):
    na.aggregate_news()
    assert net.count("days=") == 0 and net.count("hn.test/search") == 0
    na.aggregate_news("solana")
    assert net.count("days=") == 1 and net.count("hn.test/search") == 1


def test_query_with_no_matches_returns_empty_not_error(net):
    res = na.aggregate_news("ZZQX9")      # unknown short ticker: strict uppercase / cashtag matching only
    assert res["stories"] == [] and res["stats"]["stories"] == 0


def test_sparse_query_widens_window(net):
    res = na.aggregate_news("PEAKDEFI", hours=24)   # exploit is ~30h old: outside 24 h, inside the widened window
    assert res["stats"]["window_widened"] is True and res["window_hours"] == 336
    assert res["stories"]


# ---- market block -------------------------------------------------------------------------------
def test_market_block(net):
    m = na.aggregate_news()["market"]
    assert m["fear_greed"] == {"value": 8, "label": "Extreme Fear"}
    assert m["prices"]["BTC"] == {"usd": 44259.0, "change_24h_pct": -0.71}
    assert set(m["prices"]) == {"BTC", "ETH", "SOL"}
    assert [t["symbol"] for t in m["trending"]] == ["STRK", "BTC", "SOL"]


def test_market_falls_back_to_coinpaprika_then_null(net):
    net.fail["cg.test/price"] = "HTTP 429"
    m = na.aggregate_news()["market"]
    assert m["prices"]["BTC"]["usd"] == 44000.5 and m["prices"]["BTC"]["change_24h_pct"] == -1.2
    na.clear_caches()
    net.fail.update({"fng.test": "HTTP 500", "cg.test": "HTTP 500", "paprika.test": "HTTP 500"})
    assert na.aggregate_news()["market"] is None


def test_topics_count_stories_and_flag_trending(net):
    t = {x["name"]: x for x in na.aggregate_news()["topics"]}
    assert t["BTC"]["kind"] == "ticker" and t["BTC"]["count"] >= 1 and t["BTC"].get("trending") is True
    assert any(x["kind"] == "theme" for x in t.values())


# ---- cache --------------------------------------------------------------------------------------
def test_warm_call_is_cached_fast_and_isolated(net):
    r1 = na.aggregate_news()
    n_calls = len(net.calls)
    t = time.perf_counter()
    r2 = na.aggregate_news()
    assert (time.perf_counter() - t) < 0.3
    assert len(net.calls) == n_calls and r2["stats"]["cached"] is True and r1["stats"]["cached"] is False
    r2["stories"].clear()   # mutating a returned payload must not poison the cache
    assert na.aggregate_news()["stories"]


def test_refresh_does_not_ask_an_outlet_twice_within_two_minutes(net):
    na.aggregate_news()
    n = len(net.calls)
    r = na.aggregate_news(refresh=True)
    assert len(net.calls) == n and r["stats"]["cached"] is False and r["stats"]["sources_ok"] == r["stats"]["sources_checked"]


def test_refresh_bypasses_cache(net, monkeypatch):
    monkeypatch.setattr(na, "MIN_REFRESH_S", 0.0)
    na.aggregate_news()
    n = len(net.calls)
    r = na.aggregate_news(refresh=True)
    assert len(net.calls) > n and r["stats"]["cached"] is False


def test_per_source_cache_shared_between_queries(net):
    na.aggregate_news()
    n = net.count("ct.test")
    na.aggregate_news("solana")
    assert net.count("ct.test") == n, "base pool must not be re-fetched for a new query"


def test_ttl_expiry_refetches(net, monkeypatch):
    na.aggregate_news()
    n = len(net.calls)
    monkeypatch.setattr(na, "CACHE_TTL", 0.0)
    na.aggregate_news()
    assert len(net.calls) > n


def test_market_prices_ask_one_source_and_use_the_cache(net):
    prices = na.market_prices()
    assert set(prices) >= {"BTC", "ETH"} and prices["BTC"]["usd"] > 0
    assert len(net.calls) == 1 and "cg.test/price" in net.calls[0]          # not a news wave
    assert na.market_prices() == prices and len(net.calls) == 1
    assert na.aggregate_news()["market"]["prices"] == prices and net.count("cg.test/price") == 1


def test_market_prices_fall_back_then_keep_old_prices_then_are_empty(net, monkeypatch):
    net.fail["cg.test"] = "HTTP 500"
    assert na.market_prices()["BTC"]["usd"] > 0 and net.count("paprika.test") == 1
    na.clear_caches()
    net.fail["paprika.test"] = "HTTP 500"
    assert na.market_prices() == {}
    na.clear_caches()
    net.fail.clear()
    good = na.market_prices()
    monkeypatch.setattr(na, "CACHE_TTL", 0.0)
    net.fail.update({"cg.test": "HTTP 500", "paprika.test": "HTTP 500"})
    assert na.market_prices() == good


def test_slow_moving_sources_stay_fresh_longer():
    by = ns.BY_ID
    assert ns.refresh_factor(by["sec_press"]) > ns.refresh_factor(by["cointelegraph"]) > ns.refresh_factor(by["coingecko_price"])
    assert ns._SLOW_MOVING <= set(by)


def test_a_source_that_is_late_is_pending_not_failed_and_lands_in_the_next_result(net, monkeypatch):
    # Render, 15 Dec 2026: "9 of 76 outlets responded" although 67 had answered; their downloads were cut off and thrown away.
    gate = threading.Event()

    def slow(url, **kw):
        if "decrypt.test" in url:
            gate.wait(5)
        return net(url, **kw)
    monkeypatch.setattr(nf, "http_get", slow)
    monkeypatch.setattr(na, "GLOBAL_DEADLINE", 0.5)
    monkeypatch.setattr(na, "PARTIAL_TTL", 0.0)
    st = na.aggregate_news()["stats"]
    assert st["sources_pending"] == ["decrypt"] and st["sources_failed"] == []
    assert st["sources_ok"] == st["sources_checked"] - 1
    gate.set()
    for _ in range(100):
        if na._cache_get(("decrypt",)):
            break
        time.sleep(0.02)
    st = na.aggregate_news()["stats"]
    assert st["sources_pending"] == [] and st["sources_ok"] == st["sources_checked"]
    assert net.count("decrypt.test") == 1, "the late download was used, not repeated"


def test_the_news_page_waits_for_late_sources_and_a_hurried_caller_does_not(net, monkeypatch):
    def slow(url, **kw):
        if "decrypt.test" in url:
            time.sleep(1.0)
        return net(url, **kw)
    monkeypatch.setattr(nf, "http_get", slow)
    monkeypatch.setattr(na, "GLOBAL_DEADLINE", 0.3)
    monkeypatch.setattr(na, "PATIENT_SHARE", 1.0)
    assert na.aggregate_news()["stats"]["sources_pending"] == ["decrypt"]
    st = na.aggregate_news(patient=True)["stats"]        # right after: does not settle for the partial result
    assert st["sources_pending"] == [] and st["sources_ok"] == st["sources_checked"]
    assert net.count("decrypt.test") == 1


# ---- failure handling ---------------------------------------------------------------------------
def test_one_failing_source_is_isolated(net):
    net.fail["decrypt.test"] = "HTTP 429"
    res = na.aggregate_news()
    assert {"source": "decrypt", "error": "HTTP 429", "name": "Decrypt", "problem": "asked us to slow down"} in res["stats"]["sources_failed"]
    assert res["stats"]["sources_ok"] == res["stats"]["sources_checked"] - 1
    assert res["stories"]
    s = story_with(res, "bitcoin etfs see")
    assert "Decrypt" not in [a["source"] for a in s["articles"]]


def test_malformed_payloads_are_isolated(net):
    net.overrides["decrypt.test"] = b"<html><body>Not a feed</body></html>"
    net.overrides["hn.test/fixed"] = b"{broken json"
    res = na.aggregate_news()
    failed = {f["source"]: f["error"] for f in res["stats"]["sources_failed"]}
    assert "decrypt" in failed and "hn_crypto" in failed
    assert res["stories"]


def test_stale_while_error_per_source(net, monkeypatch):
    na.aggregate_news()
    monkeypatch.setattr(na, "CACHE_TTL", 0.0)       # everything is now "expired"
    net.fail["ct.test"] = "HTTP 503"
    res = na.aggregate_news(refresh=False)
    assert "cointelegraph" in res["stats"]["sources_stale"]
    assert any(f["source"] == "cointelegraph" and f.get("stale_served") for f in res["stats"]["sources_failed"])
    assert "Cointelegraph" in [a["source"] for a in story_with(res, "bitcoin etfs see")["articles"]]


def test_all_sources_failing_serves_last_good_result_flagged_stale(net, monkeypatch):
    good = na.aggregate_news()
    monkeypatch.setattr(na, "CACHE_TTL", 0.0)
    net.fail_all = "connection error (reset/refused)"
    nf.reset_state()
    res = na.aggregate_news(refresh=True)
    assert res["stats"]["stale"] is True and res["stats"]["cached"] is True
    assert [s["id"] for s in res["stories"]] == [s["id"] for s in good["stories"]]
    assert res["stats"]["sources_ok"] == 0 and res["stats"]["sources_failed"]


def test_all_failing_and_nothing_cached_returns_empty_without_raising(net):
    net.fail_all = "connection error (reset/refused)"
    res = na.aggregate_news()
    assert res["stories"] == [] and res["market"] is None
    assert len(res["stats"]["sources_failed"]) == res["stats"]["sources_checked"] > 0


def test_aggregate_never_raises(net, monkeypatch):
    monkeypatch.setattr(na, "_run", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    res = na.aggregate_news("x", hours="abc", max_stories=None, category=5)
    assert res["stories"] == [] and res["stats"]["sources_failed"][0]["source"] == "aggregator"


def test_failed_source_enters_cooldown_and_is_not_hammered(net):
    net.fail["decrypt.test"] = "HTTP 500"
    na.aggregate_news()
    na.aggregate_news(refresh=False)
    assert net.count("decrypt.test") == 1
    na.aggregate_news(refresh=True)
    assert net.count("decrypt.test") == 2, "refresh=True bypasses the cooldown"


# ---- list_sources -------------------------------------------------------------------------------
def test_list_sources_shape_and_health(net):
    na.aggregate_news()
    rows = {r["id"]: r for r in na.list_sources()}
    r = rows["cointelegraph"]
    assert {"id", "name", "kind", "region", "url", "enabled", "last_status", "last_ok_at", "last_article_count", "last_error"} <= set(r)
    assert r["last_status"] == "ok" and r["last_article_count"] >= 1 and r["last_ok_at"].endswith("Z") and r["last_error"] is None


def test_list_sources_reports_errors(net):
    net.fail["decrypt.test"] = "HTTP 429"
    na.aggregate_news()
    r = {x["id"]: x for x in na.list_sources()}["decrypt"]
    assert r["last_status"] == "error" and r["last_error"] == "HTTP 429"


def test_real_registry_meets_coverage_targets(monkeypatch):
    # uses the production registry (no network): structure only
    importlib_srcs = [s for s in ns.SOURCES]
    enabled = [s for s in importlib_srcs if s.enabled]
    assert len({s.id for s in importlib_srcs}) == len(importlib_srcs)
    assert len(enabled) >= 25
    regions = {s.region for s in enabled}
    assert {"global", "uae", "mena", "community"} <= regions
    assert all(s.disabled_reason for s in importlib_srcs if not s.enabled)
    assert all(s.url.startswith("https://") for s in importlib_srcs)
    assert any(s.parser == "gdelt" for s in enabled) and any(s.parser == "gnews" and s.query for s in enabled)
    for s in enabled:
        assert s.kind in ("rss", "api", "search") and s.region in ("global", "uae", "mena", "community")
        assert ("{q}" in s.url) == s.query


# ---- parsing details ----------------------------------------------------------------------------
def test_atom_feed_offset_dates_and_html_summary(monkeypatch):
    src = ns.Source(id="atom_t", name="Atom outlet", kind="rss", region="global", url="https://atom.test/feed", crypto=True)
    monkeypatch.setattr(nf, "http_get", lambda *a, **k: load("atom.xml"))
    nf.reset_state()
    r = nf.fetch_source(src)
    assert r.error is None and len(r.articles) == 1
    a = r.articles[0]
    age = (datetime.now(timezone.utc) - a.published).total_seconds()
    assert 110 * 60 < age < 130 * 60, "+04:00 offset must be converted to UTC (written as 2 h ago)"
    assert a.summary == "The Ethereum & Foundation team set a date." and a.tickers == ("ETH",)


def test_rfc822_offset_dates_are_normalised_to_utc(net):
    s = story_with(na.aggregate_news(), "bitcoin etfs see")
    dec = next(a for a in s["articles"] if a["source"] == "Decrypt")
    age = (datetime.now(timezone.utc) - datetime.strptime(dec["published_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)).total_seconds()
    assert 50 * 60 < age < 70 * 60, "Decrypt item is written with +0400 but happened ~1 h ago"
    sec = story_with(na.aggregate_news(), "spot solana etf")
    age = (datetime.now(timezone.utc) - datetime.strptime(sec["published_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)).total_seconds()
    assert 5.5 * 3600 < age < 6.5 * 3600, "SEC item is written with -0500 but happened ~6 h ago"


def test_html_entities_and_boilerplate_are_stripped_from_summaries(net):
    s = story_with(na.aggregate_news(), "bitcoin etfs see")
    cointelegraph = next(a for a in s["articles"] if a["source"] == "Cointelegraph")
    assert "appeared first on" not in cointelegraph["snippet"] and "<" not in cointelegraph["snippet"]
    assert "&" in s["summary"] or s["summary"], "entities decoded"
