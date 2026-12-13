"""Market fallback: GeckoTerminal + Birdeye when DexScreener fails (live from Render: HTTP 429 on every request)."""

import time

import pytest
import requests

import market_fallback as mf
import orchestrate as orch
import watch
from score import score_candidate

SOL = "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263"
WSOL = "So11111111111111111111111111111111111111112"
EVM = "0x6982508145454Ce325dDbE47a25d4ec3d2311933"
DAY_MS = 86_400_000


class FakeResp:
    def __init__(self, payload, status=200, headers=None):
        self._p, self.status_code, self.headers = payload, status, headers or {}

    def json(self):
        return self._p

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code}", response=self)


def _pool(addr, reserve, *, base=SOL, quote=WSOL, created="2023-01-01T00:00:00Z", h1=(30, 20), vol=1000.0, net="solana"):
    return {"id": f"{net}_{addr}", "type": "pool",
            "attributes": {"address": addr, "reserve_in_usd": str(reserve), "pool_created_at": created,
                           "base_token_price_usd": "0.5", "quote_token_price_usd": "150", "fdv_usd": "1000000",
                           "market_cap_usd": None,
                           "price_change_percentage": {"m5": "0.1", "h1": "-2", "h6": "1", "h24": "3"},
                           "transactions": {"h1": {"buys": h1[0], "sells": h1[1]}, "h24": {"buys": 300, "sells": 200}},
                           "volume_usd": {"h1": "100", "h24": str(vol)}},
            "relationships": {"base_token": {"data": {"id": f"{net}_{base}"}}, "quote_token": {"data": {"id": f"{net}_{quote}"}},
                              "dex": {"data": {"id": "orca"}}}}


def _gt_payload(pools):
    return {"data": pools, "included": [
        {"id": f"solana_{SOL}", "type": "token", "attributes": {"name": "Bonk", "symbol": "Bonk"}},
        {"id": f"solana_{WSOL}", "type": "token", "attributes": {"name": "Wrapped SOL", "symbol": "SOL"}},
        {"id": "orca", "type": "dex", "attributes": {"name": "Orca"}}]}


@pytest.fixture(autouse=True)
def _fresh_budget(monkeypatch):
    mf._GT_CALLS.clear()
    monkeypatch.setattr(orch, "BIRDEYE_MIN_INTERVAL_SECONDS", 0.0)


# ------------------------------------------------------------------ provider normalisation
def test_geckoterminal_sums_the_tokens_own_pools_and_uses_the_oldest_pool_date(monkeypatch):
    pools = [_pool("P1", 100_000, created="2026-05-01T00:00:00Z"),        # deepest pool, misdated (seen live for BONK)
             _pool("P2", 40_000, created="2022-12-25T00:00:00Z"),
             _pool("P3", 10, created="2024-01-01T00:00:00Z"),                # dead
             _pool("P4", 9_999_999, base="OTHER", quote=WSOL)]               # another token's pool: ignored
    monkeypatch.setattr(mf.requests, "get", lambda *a, **k: FakeResp(_gt_payload(pools)))
    d = mf.call_geckoterminal(SOL, "solana")
    assert d["found"] and d["source"] == "geckoterminal"
    assert d["liquidity_usd"] == 140_010 and d["best_pair_liquidity_usd"] == 100_000
    assert d["pair_created_at"] == mf._iso_ms("2022-12-25T00:00:00Z")
    assert d["buys_h1"] == 90 and d["sells_h1"] == 60 and d["volume_h24"] == 3000
    assert d["dead_pair_count"] == 1 and d["pair_count"] == 4
    assert d["base_token_symbol"] == "Bonk" and d["quote_token_symbol"] == "SOL" and d["dex_id"] == "Orca"
    assert d["price_change_h1"] == -2 and d["profile_claimed"] is None
    assert d["pair_url"] == "https://www.geckoterminal.com/solana/pools/P1"


def test_geckoterminal_quote_side_flips_trades_and_drops_base_figures(monkeypatch):
    pools = [_pool("P1", 50_000, base=WSOL, quote=SOL, h1=(10, 40))]
    monkeypatch.setattr(mf.requests, "get", lambda *a, **k: FakeResp(_gt_payload(pools)))
    d = mf.call_geckoterminal(SOL, "solana")
    assert d["token_role"] == "quote" and d["base_token_symbol"] == "Bonk"
    assert d["buys_h1"] == 40 and d["sells_h1"] == 10                       # selling WSOL for BONK is buying BONK
    assert d["price_usd"] == 150 and d["market_cap"] is None and d["price_change_h1"] is None


def test_geckoterminal_unknown_token_is_not_found(monkeypatch):
    monkeypatch.setattr(mf.requests, "get", lambda *a, **k: FakeResp({"errors": [{"status": "404"}]}, status=404))
    assert mf.call_geckoterminal(SOL, "solana") == {"found": False, "source": "geckoterminal"}


def test_geckoterminal_local_budget_fails_fast_instead_of_queueing(monkeypatch):
    monkeypatch.setattr(mf, "GT_CALLS_PER_MINUTE", 2)
    monkeypatch.setattr(mf.requests, "get", lambda *a, **k: FakeResp(_gt_payload([_pool("P1", 1)])))
    mf.call_geckoterminal(SOL, "solana")
    mf.call_geckoterminal(SOL, "solana")
    with pytest.raises(mf.SafeError, match="rate limited"):
        mf.call_geckoterminal(SOL, "solana")


def _birdeye(**over):
    d = {"price": 0.5, "liquidity": 4_000_000, "marketCap": 160_000_000, "fdv": 161_000_000, "v24hUSD": 270_000,
         "v1hUSD": 5_000, "buy1h": 470, "sell1h": 490, "buy24h": 10_000, "sell24h": 9_000, "priceChange1hPercent": 0.2,
         "priceChange24hPercent": 0.1, "priceChange4hPercent": 1.1, "holder": 1_022_040, "numberMarkets": 419,
         "name": "Bonk", "symbol": "Bonk", "extensions": {"twitter": "https://twitter.com/bonk_inu", "website": "https://bonkcoin.com"}}
    d.update(over)
    return {"success": True, "data": d}


def test_birdeye_maps_known_fields_and_leaves_missing_windows_unknown(monkeypatch):
    seen = {}

    def fake_get(url, params=None, headers=None, timeout=None):
        seen.update(url=url, headers=headers)
        return FakeResp(_birdeye())
    monkeypatch.setattr(mf.requests, "get", fake_get)
    d = mf.call_birdeye_market(EVM, "key", "ethereum")
    assert seen["headers"]["x-chain"] == "ethereum" and seen["headers"]["X-API-KEY"] == "key"
    assert d["found"] and d["source"] == "birdeye" and d["liquidity_usd"] == 4_000_000 and d["holder_count"] == 1_022_040
    assert d["buys_h1"] == 470 and d["volume_h24"] == 270_000 and d["pair_count"] == 419
    # Birdeye has 4h and 8h windows but no 6h one: unknown, not borrowed from a neighbour
    assert d["price_change_h6"] is None and d["volume_h6"] is None and d["buys_h6"] is None
    assert d["pair_created_at"] is None and d["dead_pair_count"] is None and d["profile_claimed"] is None
    assert d["socials"] == [{"type": "twitter", "url": "https://twitter.com/bonk_inu"}] and d["websites"] == ["https://bonkcoin.com"]


def test_birdeye_unknown_token_answers_200_with_nulls(monkeypatch):
    monkeypatch.setattr(mf.requests, "get", lambda *a, **k: FakeResp(_birdeye(price=None, liquidity=None, v24hUSD=None)))
    assert mf.call_birdeye_market(SOL, "key", "solana") == {"found": False, "source": "birdeye"}


# ------------------------------------------------------------------ merging
def test_merge_prefers_geckoterminal_and_records_sources_and_disagreements():
    gt = {"found": True, "source": "geckoterminal", "liquidity_usd": 1_260_000.0, "volume_h24": 160_000.0, "pair_created_at": 1,
          "holder_count": None, "price_usd": 0.5}
    be = {"found": True, "source": "birdeye", "liquidity_usd": 4_050_000.0, "volume_h24": 270_000.0, "pair_created_at": None,
          "holder_count": 1_022_040, "price_usd": 0.5}
    m = mf.merge_market({"geckoterminal": gt, "birdeye": be})
    assert m["found"] and m["fallback"] and m["source"] == "geckoterminal+birdeye"
    assert m["liquidity_usd"] == 1_260_000 and m["field_sources"]["liquidity_usd"] == "geckoterminal"
    assert m["holder_count"] == 1_022_040 and m["field_sources"]["holder_count"] == "birdeye"
    assert set(m["disagreements"]) == {"liquidity_usd"}          # 3.2x apart; volume (1.7x) and price agree
    assert mf.label_for(m["source"]) == "GeckoTerminal and Birdeye"


def test_merge_not_found_only_when_every_answer_says_so():
    assert mf.merge_market({}) is None
    m = mf.merge_market({"geckoterminal": {"found": False, "source": "geckoterminal"}, "birdeye": {"found": False, "source": "birdeye"}})
    assert m["found"] is False and m["source"] == "geckoterminal+birdeye"
    m = mf.merge_market({"geckoterminal": {"found": False}, "birdeye": {"found": True, "source": "birdeye", "liquidity_usd": 5.0, "buys_h24": 3}})
    assert m["found"] and m["source"] == "birdeye"


def test_idle_pools_are_not_a_live_market():
    # Benchmark: every token DexScreener had dropped but a fallback still listed had zero 24h volume and trades, some with
    # stale "liquidity" up to $477K. Counting those as markets gave a reported scam the "long-held" discount (50 -> 19).
    idle = {"found": True, "source": "geckoterminal", "liquidity_usd": 477_170.0, "volume_h24": 0.0, "buys_h24": 0, "sells_h24": 0,
            "pair_created_at": 1_600_000_000_000}
    m = mf.merge_market({"geckoterminal": idle, "birdeye": {"found": True, "source": "birdeye", "liquidity_usd": 407_942.0, "volume_h24": 0.0}})
    assert m["found"] is False and m["inactive"] and m["idle_on"] == ["geckoterminal", "birdeye"]


# ------------------------------------------------------------------ orchestrate + score
def _rate_limited(*a, **k):
    resp = FakeResp({}, status=429)
    raise requests.HTTPError("429", response=resp)


GT_RECORD = {"found": True, "source": "geckoterminal", "liquidity_usd": 900_000.0, "volume_h24": 400_000.0,
             "pair_created_at": (time.time() * 1000) - 900 * DAY_MS, "pair_count": 6, "dead_pair_count": 0, "buys_h1": 50,
             "sells_h1": 45, "price_change_h1": 0.5, "price_change_h6": 1.0, "base_token_symbol": "Bonk", "market_cap": 50_000_000.0,
             "profile_claimed": None, "socials": [], "websites": [], "pair_address": "POOL", "price_usd": 0.5}
BE_RECORD = {"found": True, "source": "birdeye", "liquidity_usd": 3_500_000.0, "volume_h24": 420_000.0, "holder_count": 900_000,
             "socials": [{"type": "twitter", "url": "https://twitter.com/x"}], "websites": [], "profile_claimed": None, "price_usd": 0.5}


def _authority(*a, **k):
    return {"found": True, "mint_authority_renounced": True, "freeze_authority_renounced": True}


def _patch_providers(monkeypatch, *, gt=GT_RECORD, be=BE_RECORD, dex=_rate_limited):
    calls = {"dex": 0, "gt": 0, "be": 0}

    def count(key, fn):
        def wrapped(*a, **k):
            calls[key] += 1
            return fn(*a, **k) if callable(fn) else dict(fn)
        return wrapped
    monkeypatch.setattr(orch, "call_dexscreener", count("dex", dex))
    monkeypatch.setattr(orch, "call_geckoterminal", count("gt", gt))
    monkeypatch.setattr(orch, "call_birdeye_market", count("be", be))
    monkeypatch.setattr(orch, "call_helius", _authority)
    monkeypatch.setattr(orch, "call_goplus_solana", lambda *a, **k: {"found": True, "holder_count": 900_000})
    return calls


def _run(birdeye_key="b"):
    out = orch.orchestrate_candidate({"claim_type": "contract_address", "contract_address": SOL, "chain": "solana"},
                                     helius_api_key="h", birdeye_api_key=birdeye_key).to_dict()
    return out, score_candidate(out)


def test_dexscreener_429_is_not_retried_and_both_fallbacks_run(monkeypatch):
    calls = _patch_providers(monkeypatch)
    out, scored = _run()
    tools = out["tool_results"]
    assert calls == {"dex": 1, "gt": 1, "be": 1}                  # one DexScreener attempt, not two
    assert tools["dexscreener"]["status"] == "unavailable" and tools["dexscreener"]["attempts"] == 1
    assert tools["geckoterminal"]["status"] == "ok" and tools["birdeye_market"]["status"] == "ok"
    m = tools["market"]["data"]
    assert m["source"] == "geckoterminal+birdeye" and m["liquidity_usd"] == 900_000 and m["holder_count"] == 900_000
    assert any(e["type"] == "market_fallback" for e in out["events"])
    reasons = " | ".join(scored.reasons)
    assert "market data below is from GeckoTerminal and Birdeye" in reasons
    assert "disagree on liquidity" in reasons and "GeckoTerminal's figure" in reasons
    assert scored.data_completeness == "partial"                  # never "fully verified" on fallback data
    assert scored.risk_score is not None and scored.risk_score <= 15


def test_dexscreener_success_never_calls_the_fallback(monkeypatch):
    calls = _patch_providers(monkeypatch, dex=lambda *a, **k: dict(GT_RECORD, source=None))
    out, _ = _run()
    assert calls["gt"] == 0 and calls["be"] == 0 and "market" not in out["tool_results"]


def test_dexscreener_not_listed_is_an_answer_not_an_outage(monkeypatch):
    calls = _patch_providers(monkeypatch, dex=lambda *a, **k: {"found": False})
    out, scored = _run()
    assert calls["gt"] == 0 and "not found on DexScreener" in " ".join(scored.reasons)


def test_fallback_without_birdeye_key_uses_geckoterminal_alone(monkeypatch):
    calls = _patch_providers(monkeypatch)
    out, scored = _run(birdeye_key=None)
    assert calls["be"] == 0 and out["tool_results"]["market"]["data"]["source"] == "geckoterminal"
    assert "from GeckoTerminal instead" in " ".join(scored.reasons)


def test_fallback_scores_low_liquidity_and_names_the_provider(monkeypatch):
    _patch_providers(monkeypatch, gt=dict(GT_RECORD, liquidity_usd=900.0), be={"found": False, "source": "birdeye"})
    _, scored = _run()
    assert any(r.startswith("low liquidity ($900)") for r in scored.reasons)


def test_every_provider_failing_reads_as_an_outage(monkeypatch):
    _patch_providers(monkeypatch, gt=_rate_limited, be=_rate_limited)
    out, scored = _run()
    assert "market" not in out["tool_results"]
    assert "market data unavailable from DexScreener and from GeckoTerminal and Birdeye" in " ".join(scored.reasons)


def test_idle_fallback_pools_score_like_a_dropped_listing(monkeypatch):
    idle = dict(GT_RECORD, volume_h24=0.0, buys_h24=0, sells_h24=0, buys_h1=0, sells_h1=0)
    _patch_providers(monkeypatch, gt=idle, be={"found": False, "source": "birdeye"})
    _, scored = _run()
    assert any("no trades in the last 24 hours on GeckoTerminal" in r for r in scored.reasons)
    assert scored.risk_score is None and "long history" not in " ".join(scored.reasons)


def test_both_fallbacks_say_no_market_means_no_score(monkeypatch):
    _patch_providers(monkeypatch, gt={"found": False, "source": "geckoterminal"}, be={"found": False, "source": "birdeye"})
    _, scored = _run()
    assert "not found on GeckoTerminal and Birdeye" in " ".join(scored.reasons) or scored.risk_score is None


def test_watch_snapshot_skips_fallback_liquidity_but_keeps_price(monkeypatch):
    _patch_providers(monkeypatch)
    out, scored = _run()
    snap = watch.snapshot({**out, "score": scored.to_dict()})
    assert "liquidity_usd" not in snap and snap["price_usd"] == 0.5 and "risk_score" not in snap


# ------------------------------------------------------------------ ticker search
def test_ticker_search_falls_back_and_says_who_answered(monkeypatch, app_module):
    def down(term):
        raise requests.HTTPError("429", response=FakeResp({}, status=429))
    monkeypatch.setattr(app_module, "search_dexscreener_by_ticker", down)
    monkeypatch.setattr(orch, "search_geckoterminal", lambda q, chains: [
        {"contract_address": SOL, "ticker": "Bonk", "name": "Bonk", "chain": "solana", "liquidity_usd": 1_000_000.0,
         "volume_h24": 300_000.0, "market_cap": 1.0, "pair_url": None, "socials": [], "source": "geckoterminal"},
        {"contract_address": "FAKE1111111111111111111111111111111111111", "ticker": "BONK", "name": "Bonk 2.0", "chain": "solana",
         "liquidity_usd": 900.0, "volume_h24": 5_000_000.0, "market_cap": 1.0, "pair_url": None, "socials": [], "source": "geckoterminal"}])
    monkeypatch.setattr(orch, "search_birdeye", lambda q, key, chains, gate=None: [
        {"contract_address": SOL, "ticker": "Bonk", "name": "Bonk", "chain": "solana", "liquidity_usd": 4_000_000.0,
         "volume_h24": 270_000.0, "market_cap": 1.0, "pair_url": None, "socials": [], "source": "birdeye"}])
    monkeypatch.setattr(app_module, "BIRDEYE_API_KEY", "b")
    cands, suggestions, down_flag = app_module._ticker_search_ex("BONK")
    assert not down_flag and cands[0]["contract_address"] == SOL         # wash-traded fake ($900 liquidity) ranks below
    assert cands[0]["search_provider"] == "geckoterminal+birdeye"
    assert app_module.search_provider_label("BONK") == "GeckoTerminal and Birdeye"


def test_ticker_search_outage_everywhere_is_still_an_outage(monkeypatch, app_module):
    def down(*a, **k):
        raise requests.ConnectionError("down")
    monkeypatch.setattr(app_module, "search_dexscreener_by_ticker", down)
    monkeypatch.setattr(orch, "search_geckoterminal", down)
    monkeypatch.setattr(orch, "search_birdeye", down)
    monkeypatch.setattr(app_module, "BIRDEYE_API_KEY", "b")
    assert app_module._ticker_search_ex("BONK") == ([], [], True)


# ------------------------------------------------------------------ Birdeye age (lower bound from price history)
def _history(*times):
    return {"success": True, "data": {"items": [{"unixTime": t, "value": 1.0} for t in times]}}


def test_birdeye_age_old_token_is_at_least_the_window(monkeypatch):
    now = 1_800_000_000
    since = now - mf.AGE_WINDOW_DAYS * 86400
    monkeypatch.setattr(mf.requests, "get", lambda *a, **k: FakeResp(_history(since + 3600, since + 8 * 86400)))
    d = mf.call_birdeye_age(EVM, "key", "ethereum", now=now)
    assert d["found"] and d["pair_created_at"] == since * 1000 and "at least 400 days" in d["pair_created_at_basis"]


def test_birdeye_age_counts_a_weekly_point_from_the_end_of_its_week(monkeypatch):
    now = 1_800_000_000
    first = now - 60 * 86400
    monkeypatch.setattr(mf.requests, "get", lambda *a, **k: FakeResp(_history(first)))
    assert mf.call_birdeye_age(EVM, "key", "ethereum", now=now)["pair_created_at"] == (first + 7 * 86400) * 1000


def test_birdeye_age_young_token_is_refined_by_the_hour(monkeypatch):
    now = 1_800_000_000
    calls = []

    def fake_get(url, params=None, headers=None, timeout=None):
        calls.append(params["type"])
        return FakeResp(_history(now - 2 * 86400) if params["type"] == "1W" else _history(now - 5 * 3600))
    monkeypatch.setattr(mf.requests, "get", fake_get)
    d = mf.call_birdeye_age(SOL, "key", "solana", now=now)
    assert calls == ["1W", "1H"] and d["pair_created_at"] == (now - 4 * 3600) * 1000     # end of the first hour: 4h old


def test_birdeye_age_is_asked_only_when_geckoterminal_has_no_pool_date(monkeypatch):
    seen = {"age": 0}

    def age(*a, **k):
        seen["age"] += 1
        return {"found": True, "source": "birdeye", "pair_created_at": (time.time() - 800 * 86400) * 1000,
                "pair_created_at_basis": "traded for at least 400 days (Birdeye price history)"}
    monkeypatch.setattr(orch, "call_birdeye_age", age)
    _patch_providers(monkeypatch)                                   # GeckoTerminal has a pool date
    _run()
    assert seen["age"] == 0
    orch._TOOL_CACHE.clear()
    _patch_providers(monkeypatch, gt=_rate_limited, be=dict(BE_RECORD, buys_h24=10))
    out, scored = _run()
    m = out["tool_results"]["market"]["data"]
    assert seen["age"] == 1 and m["field_sources"]["pair_created_at"] == "birdeye"
    assert "Birdeye price history" in m["pair_created_at_basis"] and scored.risk_score is not None


# ------------------------------------------------------------------ rules found by the benchmark
def test_bonding_curve_pools_are_left_out_of_liquidity(monkeypatch):
    curve = _pool("CURVE", 2054.81)
    curve["relationships"]["dex"]["data"]["id"] = "four-meme"
    payload = _gt_payload([curve])
    payload["included"].append({"id": "four-meme", "type": "dex", "attributes": {"name": "Four.meme"}})
    monkeypatch.setattr(mf.requests, "get", lambda *a, **k: FakeResp(payload))
    d = mf.call_geckoterminal(SOL, "solana")
    assert d["liquidity_usd"] is None and d["bonding_curve"] and d["bonding_curve_reserve_usd"] == 2054.81


def test_a_graduated_token_keeps_its_real_pool(monkeypatch):
    curve, amm = _pool("CURVE", 2169.0), _pool("AMM", 652.0)
    curve["relationships"]["dex"]["data"]["id"] = "pump-fun"
    payload = _gt_payload([curve, amm])
    payload["included"].append({"id": "pump-fun", "type": "dex", "attributes": {"name": "Pump.fun"}})
    monkeypatch.setattr(mf.requests, "get", lambda *a, **k: FakeResp(payload))
    d = mf.call_geckoterminal(SOL, "solana")
    assert d["liquidity_usd"] == 652.0 and d["bonding_curve"] is False and d["dead_pair_count"] == 0


def test_birdeye_liquidity_too_small_for_its_volume_is_unknown(monkeypatch):
    monkeypatch.setattr(mf.requests, "get", lambda *a, **k: FakeResp(_birdeye(liquidity=0.05, v24hUSD=68.0)))
    d = mf.call_birdeye_market(SOL, "key", "solana")
    assert d["liquidity_usd"] is None and d["reported_liquidity_usd"] == 0.05
    assert not mf.implausible_liquidity(704.0, 1.93) and not mf.implausible_liquidity(4_000_000, 270_000)


def test_birdeye_never_fills_a_curves_unknown_liquidity():
    gt = {"found": True, "source": "geckoterminal", "liquidity_usd": None, "bonding_curve": True, "volume_h24": 0.11, "buys_h24": 2}
    be = {"found": True, "source": "birdeye", "liquidity_usd": 0.05, "volume_h24": 0.11, "buys_h24": 2}
    m = mf.merge_market({"geckoterminal": gt, "birdeye": be})
    assert m["found"] and m["liquidity_usd"] is None and m["field_sources"]["liquidity_usd"] == "geckoterminal"
