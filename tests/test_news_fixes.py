"""Regression tests for the second audit (12 Dec 2026): every title below was returned by a live search."""
from datetime import datetime, timezone

import pytest

import news_aggregator as na
import news_text as nt
from test_qa_news import _gn_article


def _story_of(*arts):
    clusters = na._cluster([a for a in arts if a])
    return [na._story(c, datetime.now(timezone.utc).timestamp(), {}) for c in clusters]


def test_two_reposts_are_never_corroboration():
    title = "Kraken goes live in the UAE"
    [s] = _story_of(_gn_article(title, "kraken.com", "Kraken Blog", "https://a.example/1"),
                    _gn_article(title, "finance.biggo.com", "BigGo Finance", "https://a.example/2"))
    assert s["source_count"] == 1 and s["independent_count"] == 0 and s["trust"]["level"] == "single_source"
    assert s["trust"]["note"].startswith("Only reposts and community posts") and "no outlet was found" in s["trust"]["note"]


@pytest.mark.parametrize("name,domain", [("PrimeXBT", "primexbt.com"), ("WEEX", ""), ("Cryptonews.net", "cryptonews.net"), ("Robinhood", "")])
def test_brokers_and_link_aggregators_do_not_count_as_outlets(name, domain):
    assert _gn_article("Solana activates SIMD-0433 on mainnet this week", domain, name, "https://a.example/1").kind == "syndicated"


@pytest.mark.parametrize("title", [
    "Bonk Price Today | Live BONK Price, Chart & Market Data", "Bonk (BONK) Price Today | Quotes & News", "The Real Pepe (PEPE) - $0.00003228",
    "1 RENT to XRP - RentCoin to Ripple Live Exchange Rate", "Convert 0.01 TRUMP (OFFICIAL TRUMP) to USD (United States Dollar)",
    "Buy LCX Token with Tether | LCX/USDT Live Price & Chart", "XRP price at Dec 12, 2026 at 12pm EST Crypto Prediction Market",
    "HOW-TO: test Bitcoin's order blocks: 44% vs 52% any candle for BINANCE:BTCUSDT by SignalPilotLabs", "#hyperliquidburns52mhype5.21%ofsupply",
    "Binance Exchange Review 2026: Fees, Features and Security", "COIN Stock Quote Price and Forecast",
    "United States dollar - USD Coin (USD - USDC)", "Binance Red Packet Code 13 December 2026: Gift Claim Guide"])
def test_price_pages_and_converters_are_not_news(title):
    assert nt.is_reference_page(title) and _gn_article(title, "example.com", "Example", "https://a.example/1") is None


@pytest.mark.parametrize("title", [
    "Kraken goes live in UAE after VARA full market approval", "Fed Meeting Live Updates: Officials Raise Interest Rates Again, Defying Trump",
    "Blockchain.com secures full crypto exchange registration in Nigeria", "Bitcoin price drops below $47,000 as traders flee to dollars",
    "PEPE Rises 1.39% on $23.25 Million in Binance Spot Volume, Below Five-Day Average", "Bitcoin holders sent 99,000 BTC to exchanges as ETFs bled billions",
    "Tether to Acquire a Stake in Ethena Labs as It Expands Its DeFi Footprint", "Trump Media Sends Another 150 BTC to Binance as Its Wallet Shrinks by 39%",
    "Coinbase to buy Deribit for $2.9 billion", "SEC opens review of exchange rules"])
def test_real_headlines_survive_the_reference_page_filter(title):
    assert not nt.is_reference_page(title)


def test_one_launch_told_in_different_words_is_one_story():
    stories = _story_of(_gn_article("Kraken launches in UAE after VARA approval, offers AED trading", "cryptobriefing.com", "Crypto Briefing", "https://a.example/1"),
                        _gn_article("Kraken goes live in UAE after VARA full market approval", "thefintechtimes.com", "The Fintech Times", "https://a.example/2"))
    assert len(stories) == 1 and stories[0]["source_count"] == 2
    assert len(_story_of(_gn_article("Kraken launches in UAE after VARA approval", "a.com", "A Daily", "https://a.example/1"),
                         _gn_article("Bybit launches in Turkey after regulator approval", "b.com", "B Daily", "https://a.example/2"))) == 2


@pytest.mark.parametrize("title,label", [
    ("Triple-leveraged Bitcoin ETF sheds 16.5% on first day of trading", "bearish"), ("Trump's approval rating on inflation just hit a new all-time low", "bearish"),
    ("Goldman pulls the plug on its Bitcoin income ETF before it ever launches", "bearish"), ("XRP Open Interest Crashes to Its Two-Year Low", "bearish"),
    ("Bitcoin hits new all-time high as inflows surge", "bullish")])
def test_sentiment(title, label):
    assert nt.sentiment(title)["label"] == label


def test_categories():
    assert nt.classify("U.S. FDIC's approval of GENIUS Act rule means most regulators are set for stablecoins") == "regulation"
    for title in ("Israel Faces Uncertainty Over Crypto Rules Under New Leadership", "Edinburgh Napier appoints blockchain expert to bridge Crypto Valley"):
        assert nt.classify(title, "", "uae", "global") != "uae", "a UAE search feed also returns other countries"
    assert nt.classify("Kraken goes live in the UAE", "", "uae", "global") == "uae"


def test_engine_only_matches_are_a_capped_last_resort(monkeypatch):
    trusted = next(iter(na._QUERY_TRUSTED))

    def arts(related):
        out = []
        for i in range(9):
            a = _gn_article(f"Completely different topic number {i} about orchard farming", "coingabbar.com", "CoinGabbar", f"https://a.example/{i}")
            a.via = trusted
            out.append(a)
        words = ["Alpha", "Bravo", "Charlie", "Delta", "Echo", "Foxtrot"]
        out += [_gn_article(f"{words[i]} network airdrop opens for {words[i]} stakers", f"site{i}.com", f"Site {i}", f"https://b.example/{i}") for i in range(related)]
        return out

    def run(related):
        res = na.nf.FetchResult(source_id="x", articles=arts(related))
        monkeypatch.setattr(na, "_collect", lambda *a, **k: {"sources": [1], "used": {"x": res}, "fresh_ok": ["x"], "failed": [], "stale": [], "pending": []})
        return [s["headline"] for s in na.aggregate_news("airdrop", refresh=True)["stories"]]
    assert all("airdrop" in h for h in run(6))
    assert sum("orchard" in h for h in run(1)) == 1


@pytest.mark.parametrize("q", ["Fed", "the fed", "FOMC", "interest rates", "rate hike"])
def test_macro_words_are_topics_not_unknown_tokens(q):
    """Live: "Did the Fed raise rates?" found nothing while 17 outlets reported it."""
    from news_coins import expand_query, match_score
    spec = expand_query(q)
    assert spec.kind == "topic" and match_score(spec, "Federal Reserve raises interest rates as inflation remains elevated", "", []) > 0
    assert match_score(spec, "Solana activates SIMD-0433 on mainnet", "", []) == 0


@pytest.mark.parametrize("q,advice", [("Should I buy ethereum now?", True), ("is BONK a good investment?", True), ("Is it worth buying SOL", True),
                                      ("هل أشتري بيتكوين الآن؟", True), ("Who buys ethereum?", False), ("Compare $WIF and $BONK", False), ("Is $BONK safe?", True)])
def test_advice_questions_get_a_clear_refusal_written_by_code(q, advice):
    from sentinel_agent.validators import advice_notice
    assert bool(advice_notice(q)) is advice
