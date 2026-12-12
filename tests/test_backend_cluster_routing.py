"""app.py clone-cluster bump logic + routing.py query classification."""

import pytest

import routing

A, B, C = ("DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263", "EKpQGSJtjMFqKZ9KQanSqYXRcF8fBopzLHYxdM65zcjm",
           "So11111111111111111111111111111111111111112")


def cand(addr, ticker, chain="solana", socials=None, **extra):
    c = {"claim_type": "contract_address", "contract_address": addr, "ticker": ticker, "chain": chain}
    if socials is not None:
        c["socials_hint"] = socials
    c.update(extra)
    return c


# ---- cluster pre-pass -----------------------------------------------------------

def test_no_cluster_for_unique_tickers(app_module):
    assert app_module._cluster_sizes_by_ticker([cand(A, "BONK"), cand(B, "WIF")]) == {}


def test_numeric_suffix_siblings_form_a_cluster(app_module):
    sizes = app_module._cluster_sizes_by_ticker([cand(A, "CYBERTIGER43"), cand(B, "CYBERTIGER28"), cand(C, "OTHER")])
    assert sizes[A] == {"cluster_size": 2, "shared_social": False} and sizes[B]["cluster_size"] == 2
    assert C not in sizes


def test_same_address_twice_is_not_a_cluster(app_module):
    assert app_module._cluster_sizes_by_ticker([cand(A, "BONK"), cand(A, "BONK")]) == {}


def test_same_ticker_on_different_chains_is_not_a_cluster(app_module):
    """Multichain deployments of one project are not clones (and ticker search is multi-chain)."""
    assert app_module._cluster_sizes_by_ticker([cand(A, "PEPE", "ethereum"), cand(B, "PEPE", "solana")]) == {}


def test_non_contract_claims_ignored(app_module):
    n = {"claim_type": "news_claim", "ticker": "BTC", "contract_address": None}
    assert app_module._cluster_sizes_by_ticker([n, n]) == {}


def test_shared_social_detected_from_dexscreener_url_shape(app_module):
    """Regression: DexScreener socials are {type,url}; the old code read a non-existent 'handle' key."""
    s1 = [{"type": "twitter", "url": "https://twitter.com/ScamToken/"}]
    s2 = [{"type": "twitter", "url": "https://x.com/scamtoken?ref=1"}]
    sizes = app_module._cluster_sizes_by_ticker([cand(A, "PEPE", socials=s1), cand(B, "PEPE", socials=s2)])
    assert sizes[A]["shared_social"] is True


def test_generic_platform_homepages_do_not_count_as_shared(app_module):
    s = [{"type": "twitter", "url": "https://x.com"}, {"type": "telegram", "url": "https://t.me/"}]
    sizes = app_module._cluster_sizes_by_ticker([cand(A, "PEPE", socials=s), cand(B, "PEPE", socials=s)])
    assert sizes[A]["shared_social"] is False


def test_social_handles_from_post_orchestration_tool_data(app_module):
    c = cand(A, "PEPE")
    c["tool_results"] = {"dexscreener": {"data": {"socials": [{"url": "https://x.com/foo"}]}}}
    d = cand(B, "PEPE", socials=[{"type": "twitter", "url": "https://twitter.com/FOO"}])
    assert app_module._cluster_sizes_by_ticker([c, d])[A]["shared_social"] is True


@pytest.mark.parametrize("raw,expected", [
    ("https://twitter.com/Foo/", "x.com/foo"), ("x.com/foo", "x.com/foo"), ("@Foo", "foo"),
    ("https://www.t.me/Bar?x=1", "t.me/bar"), ("https://x.com", None), ("", None), (None, None)])
def test_social_normalisation(app_module, raw, expected):
    assert app_module._normalize_social_handle(raw) == expected


def test_bump_applies_base_weight_and_reason(app_module):
    sizes = {A: {"cluster_size": 3, "shared_social": False}}
    out = app_module._apply_cluster_bump({"risk_score": 10, "reasons": []}, cand(A, "X"), sizes)
    assert out["risk_score"] == 10 + app_module.WEIGHT_IMPERSONATION
    assert out["impersonation_cluster_size"] == 3 and out["impersonation_shared_social"] is False
    assert "3 different contracts" in out["reasons"][-1]


def test_bump_with_shared_social_adds_confirmed_weight(app_module):
    sizes = {A: {"cluster_size": 2, "shared_social": True}}
    out = app_module._apply_cluster_bump({"risk_score": 0, "reasons": []}, cand(A, "X"), sizes)
    assert out["risk_score"] == app_module.WEIGHT_IMPERSONATION + app_module.WEIGHT_IMPERSONATION_CONFIRMED_SOCIAL
    assert "same social handle" in out["reasons"][-1]


def test_bump_caps_at_100_and_skips_unscored_and_non_members(app_module):
    sizes = {A: {"cluster_size": 2, "shared_social": True}}
    assert app_module._apply_cluster_bump({"risk_score": 90, "reasons": []}, cand(A, "X"), sizes)["risk_score"] == 100
    unscored = app_module._apply_cluster_bump({"risk_score": None, "reasons": []}, cand(A, "X"), sizes)
    assert unscored["risk_score"] is None                    # None must not become 35
    other = {"risk_score": 5, "reasons": []}
    assert app_module._apply_cluster_bump(other, cand(B, "Y"), sizes)["risk_score"] == 5


# ---- routing -----------------------------------------------------------------------

@pytest.mark.parametrize("q,kind,extra", [
    ("DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263", "token_address", {}),
    ("check 0x6982508145454Ce325dDbE47a25d4ec3d2311933 please", "token_address", {}),
    ("PEPE", "token_ticker", {"ticker": "PEPE"}),
    ("$wif", "token_ticker", {"ticker": "WIF"}),
    ("what do you know about PENGUS", "token_ticker", {"ticker": "PENGUS"}),
    ("is $BONK being called right now", "token_ticker", {"ticker": "BONK"}),
    ("is bonk safe?", "token_ticker", {"ticker": "BONK"}),
    ("check bonk", "token_ticker", {"ticker": "BONK"}),
    ("any news on the digital euro", "news", {"topic": "digital euro"}),
    ("what’s circulating about a Bitcoin ETF", "news", {"topic": "bitcoin etf"}),
    ("bitcoin", "news", {}),
    ("latest news", "news", {"topic": None}),
    ("tell me about dubai crypto regulation", "news", {"topic": "dubai crypto regulation"}),
    ("news on $SOL", "news", {"topic": "SOL"}),
    ("hello", "general", {}),
    ("what’s being called in the last hour", "general", {}),
])
def test_classify_query(q, kind, extra):
    r = routing.classify_query(q)
    assert r.kind == kind
    for k, v in extra.items():
        assert getattr(r, k) == v, (q, k, getattr(r, k))


def test_empty_and_weird_inputs_do_not_crash():
    for q in ("", "   ", "​", "a" * 500, "\x00\x01", "$", "$$$", "0x", "\U0001F680" * 10):
        assert routing.classify_query(q).kind in {"general", "news", "token_ticker", "token_address"}


def test_extract_news_topic_generic_queries_have_no_topic():
    assert routing.extract_news_topic("what is happening in the market today") is None
    assert routing.extract_news_topic("crypto news") is None


def test_search_derived_cluster_uses_honest_wording(app_module):
    sizes = {A: {"cluster_size": 4, "shared_social": False}}
    out = app_module._apply_cluster_bump({"risk_score": 0, "reasons": []},
                                         cand(A, "PEPE", source="dexscreener_search"), sizes)
    assert out["risk_score"] == app_module.WEIGHT_IMPERSONATION
    assert "confirm the exact contract address" in out["reasons"][-1] and "circulating" not in out["reasons"][-1]
