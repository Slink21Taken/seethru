"""call_news_corroboration: legacy shape, distinct-outlet counting, strictness, failure semantics."""
import pytest

import news_aggregator as na
import news_corroboration as nc
import news_fetch as nf
from test_news_support import FakeNet, install_world, load

LEGACY_KEYS = {"found", "corroborating_post_count", "sample_titles"}


@pytest.fixture()
def net(monkeypatch) -> FakeNet:
    return install_world(monkeypatch)


def test_legacy_keys_and_additive_fields(net):
    r = nc.call_news_corroboration("SOL")
    assert LEGACY_KEYS <= set(r) and {"sources", "articles"} <= set(r)
    assert r["found"] is True and isinstance(r["corroborating_post_count"], int)
    assert 1 <= len(r["sample_titles"]) <= 3
    for a in r["articles"]:
        assert {"source", "title", "url", "published_at"} <= set(a)


def test_corroborating_count_is_distinct_independent_outlets(net):
    r = nc.call_news_corroboration("bitcoin etf")
    # Cointelegraph (feed + Google News + HN link counted once), Decrypt, The Block, Reuters;
    # Yahoo Finance (syndicator) and Hacker News (community) are not outlets
    assert r["corroborating_post_count"] == 4
    assert sorted(r["sources"]) == ["Cointelegraph", "Decrypt", "Reuters", "The Block"]
    assert r["community_mentions"] >= 1
    assert len(r["sources"]) == len(set(r["sources"]))


def test_ticker_guard_applies_to_corroboration(net):
    # NEAR appears only as the English word in the fixtures -> must not be corroborated
    r = nc.call_news_corroboration("NEAR")
    assert r["found"] is False and r["corroborating_post_count"] == 0 and r["sample_titles"] == []


def test_unknown_ticker_is_not_found(net):
    r = nc.call_news_corroboration("MOONCAT9")
    assert r["found"] is False and r["corroborating_post_count"] == 0


def test_empty_query(net):
    for q in ("", "   ", None):
        r = nc.call_news_corroboration(q)
        assert r["found"] is False and r["corroborating_post_count"] == 0 and r["sample_titles"] == []


def test_warm_call_makes_no_network_requests_when_pool_has_enough_outlets(net):
    nc.call_news_corroboration("bitcoin etf")
    n = len(net.calls)
    nc.call_news_corroboration("bitcoin etf")
    nc.call_news_corroboration("BTC")
    assert len(net.calls) == n, "cache-backed: no network once the pool is warm and coverage is sufficient"


def test_recall_step_runs_only_for_thinly_covered_queries(net):
    nc.call_news_corroboration("solana")          # 3 outlets in pool (2 + SEC) -> may skip; pool-only call first
    base = net.count("gnews.test/rss?q=bitcoin")
    nc.call_news_corroboration("VARA")            # thin coverage -> query-driven recall
    assert net.count("days=") >= 1
    assert net.count("gnews.test/rss?q=bitcoin") == base


def test_raises_when_every_source_is_down_and_nothing_cached(net):
    net.fail_all = "connection error (reset/refused)"
    with pytest.raises(RuntimeError):
        nc.call_news_corroboration("SOL")


def test_survives_partial_outage(net):
    net.fail["decrypt.test"] = "HTTP 503"
    r = nc.call_news_corroboration("solana")
    assert r["found"] is True and "decrypt" in r["feeds_failed"]


def test_feeds_override_uses_only_given_feeds(net):
    net.overrides["custom.test"] = load("decrypt.xml")
    r = nc.call_news_corroboration("bitcoin", feeds={"Custom": "https://custom.test/feed", "Broken": "https://broken.test/x"})
    assert r["found"] is True and r["corroborating_post_count"] == 1 and r["sources"] == ["Custom"]
    assert r["feeds_checked"] == 2 and r["feeds_failed"] == ["Broken"]
    assert net.count("ct.test") == 0, "shared pool must not be touched in override mode"


def test_sample_titles_are_unique_and_plain_text(net):
    r = nc.call_news_corroboration("BTC")
    assert len(r["sample_titles"]) == len(set(r["sample_titles"]))
    assert all("<" not in t for t in r["sample_titles"])


def test_dead_cryptocurrency_cv_path_is_gone():
    assert not hasattr(nc, "_call_cryptocurrency_cv") and not hasattr(nc, "CRYPTOCURRENCY_CV_BASE")
