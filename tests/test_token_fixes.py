"""Regression tests for the Dec 2026 audit: pool totals, contract traps, holders / LP lock, clone rule, agent cache key."""
import time

import pytest

import goplus
import orchestrate as orch
import score as sc
from sentinel_agent import loop
from sentinel_agent.schemas import AgentRequest
from test_backend_score import GOOD_AUTH, NOW_MS, _cand, _dex, _tr

SOL = "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263"
EVM = "0x6982508145454Ce325dDbE47a25d4ec3d2311933"


class _Resp:
    def __init__(self, payload):
        self._p = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self._p


def _pair(addr, *, liq, buys, sells, vol=1000, base=SOL, quote="USDC", price="1"):
    return {"chainId": "solana", "pairAddress": addr, "baseToken": {"address": base, "symbol": "Bonk", "name": "Bonk"},
            "quoteToken": {"address": quote, "symbol": "Q"}, "priceUsd": price, "priceNative": "1",
            "liquidity": {"usd": liq}, "volume": {"h24": vol}, "txns": {"h1": {"buys": buys, "sells": sells}}}


# ------------------------------------------------------------------ pool totals
def test_activity_is_summed_over_every_pool_not_read_from_the_deepest(monkeypatch):
    """Live: BONK's deepest pool showed 110 sells of 117 trades while all pools together were 56% sells."""
    pairs = [_pair("p1", liq=180_000, buys=7, sells=110, vol=44_700), _pair("p2", liq=90_000, buys=107, sells=33, vol=86_000)]
    monkeypatch.setattr(orch.requests, "get", lambda *a, **k: _Resp(pairs))
    d = orch.call_dexscreener(SOL, "solana")
    assert (d["buys_h1"], d["sells_h1"]) == (114, 143)
    assert d["liquidity_usd"] == 270_000 and d["best_pair_liquidity_usd"] == 180_000 and d["volume_h24"] == 130_700
    assert d["pairs_truncated"] is False
    r = sc.score_candidate(_cand({"dexscreener": _tr(**{**d, "pair_created_at": NOW_MS - 400 * 86400_000}), "helius": GOOD_AUTH}))
    assert not any("sell pressure" in x and "(+2" in x for x in r.reasons)


def test_pools_priced_by_another_token_cannot_inflate_the_total(monkeypatch):
    """A pool where the scanned token is only the QUOTE side is priced by the other (possibly fake) token."""
    pairs = [_pair("p1", liq=50_000, buys=5, sells=5),
             _pair("fake", liq=40_000, buys=9, sells=9, vol=9e9, base="FakeToken1111111111111111111111111111111111", quote=SOL)]
    monkeypatch.setattr(orch.requests, "get", lambda *a, **k: _Resp(pairs))
    d = orch.call_dexscreener(SOL, "solana")
    assert d["liquidity_usd"] == 50_000 and d["volume_h24"] == 1000 and d["buys_h1"] == 5


def test_ten_trades_are_too_few_to_call_a_dump():
    r = sc.score_candidate(_cand({"dexscreener": _dex(buys_h1=2, sells_h1=8), "helius": GOOD_AUTH}))
    assert r.risk_score == 0 and any("too few trades" in x for x in r.reasons)


def test_junk_pools_cannot_raise_the_score_of_a_deep_token():
    dead = dict(pair_count=20, dead_pair_count=12)
    deep = sc.score_candidate(_cand({"dexscreener": _dex(liquidity_usd=3_000_000, **dead), "helius": GOOD_AUTH}))
    thin = sc.score_candidate(_cand({"dexscreener": _dex(liquidity_usd=50_000, **dead), "helius": GOOD_AUTH}))
    assert deep.risk_score == 0 and thin.risk_score == sc.WEIGHT_DEAD_PAIRS


# --------------------------------------------------------------- contract traps
def _evm(**security):
    base = {"found": True, "mint_authority_renounced": True, "freeze_authority_renounced": True, "is_honeypot": False}
    return sc.score_candidate(_cand({"dexscreener": _dex(), "goplus": _tr(**{**base, **security})}, chain="ethereum"))


@pytest.mark.parametrize("trap", [{"is_honeypot": True}, {"sell_tax": "0.99"}, {"sell_tax": "1"}])
def test_a_token_that_cannot_be_sold_is_severe_whatever_its_liquidity(trap):
    r = _evm(**trap)
    assert r.risk_score >= sc.UNSELLABLE_FLOOR and r.to_dict()["unsellable"] is True
    assert any("may be unable to sell" in x for x in r.reasons)


def test_reason_points_add_up_to_the_score():
    import re
    for r in (_evm(is_honeypot=True), _evm(sell_tax="0.18", buy_tax="0.30"), _evm(sell_tax="0.99", is_open_source=False)):
        points = sum(int(n) for x in r.reasons for n in re.findall(r"\(\+(\d+)\)$", x))
        assert abs(points - r.risk_score) <= 1, r.reasons


def test_ordinary_taxes_and_unknown_taxes_are_neutral():
    assert _evm(sell_tax="0.03", buy_tax="0.03").risk_score == 0
    assert _evm(sell_tax="", buy_tax=None).risk_score == 0


def test_owner_powers_are_capped_and_ignored_once_ownership_is_renounced():
    full = dict(hidden_owner=True, can_take_back_ownership=True, owner_change_balance=True, transfer_pausable=True)
    assert _evm(**full).risk_score == sc.MAX_OWNER_POWERS
    assert _evm(owner_change_balance=True, transfer_pausable=True, owner_renounced=True).risk_score == 0


def test_stablecoin_issuer_powers_are_not_rug_signals():
    usdc = "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48"
    c = _cand({"dexscreener": _dex(base_token_symbol="USDC"), "goplus": _tr(found=True, mint_authority_renounced=False,
              freeze_authority_renounced=False, owner_change_balance=True, is_proxy=True, top10_holder_percent=70.0)}, chain="ethereum")
    c.update(contract_address=usdc, ticker="USDC")
    assert sc.score_candidate(c).risk_score == 0


def _solana(dex=None, **security):
    return sc.score_candidate(_cand({"dexscreener": _dex(**(dex or {})), "helius": GOOD_AUTH, "goplus_solana": _tr(found=True, **security)}))


def test_token_2022_traps():
    assert _solana(transfer_fee_percent=60.0).risk_score >= sc.UNSELLABLE_FLOOR
    assert _solana(non_transferable=True).risk_score >= sc.UNSELLABLE_FLOOR
    assert _solana(default_account_frozen=True).risk_score >= sc.UNSELLABLE_FLOOR
    assert _solana(permanent_delegate=True).risk_score == sc.WEIGHT_PERMANENT_DELEGATE


def test_holder_risk_is_charged_on_every_token_and_a_long_history_only_discounts_the_pool():
    facts = dict(top10_holder_percent=65.0, lp_top_unlocked_percent=95.0, lp_locked_percent=0.0)
    assert _solana(holder_count=300, **facts).risk_score == sc.WEIGHT_HOLDER_CONCENTRATION + sc.WEIGHT_LP_WITHDRAWABLE
    old = {"liquidity_usd": 3_000_000, "pair_created_at": NOW_MS - 400 * 86400_000, "volume_h24": 900_000}
    r = _solana(dex=old, holder_count=250_000, **facts)
    # C1: a long history used to waive the holder points altogether, on the guess that the big wallets were exchanges.
    assert r.risk_score == sc.WEIGHT_HOLDER_CONCENTRATION + round(sc.WEIGHT_LP_WITHDRAWABLE * sc.ESTABLISHED_POWER_FACTOR)
    assert any("65% of supply" in x for x in r.reasons)
    # an airdrop to many wallets alone does not buy the discount
    assert _solana(dex={"pair_created_at": NOW_MS - 86400_000 * 2}, holder_count=250_000, **facts).risk_score > 0


def test_goplus_solana_outage_is_stated_and_never_downgrades_the_card():
    r = sc.score_candidate(_cand({"dexscreener": _dex(), "helius": GOOD_AUTH, "goplus_solana": _tr("unavailable")}))
    assert r.data_completeness == "complete" and r.risk_score == 0
    assert any("holder, LP-lock" in x and "unavailable" in x for x in r.reasons)


# --------------------------------------------------------------- GoPlus parsing
def test_goplus_evm_parsing(monkeypatch):
    zero, dead = goplus.ZERO_ADDRESS, "0x000000000000000000000000000000000000dEaD"
    token = {"is_mintable": "0", "is_blacklisted": "1", "owner_address": zero, "hidden_owner": "0", "can_take_back_ownership": "0",
             "is_honeypot": "0", "sell_tax": "0.05", "holder_count": "1200", "honeypot_with_same_creator": "0",
             "holders": [{"address": dead, "percent": "0.5", "is_contract": 0, "is_locked": 0},
                         {"address": "0xpool", "percent": "0.2", "is_contract": 1, "is_locked": 0},
                         {"address": "0xwhale", "percent": "0.12", "is_contract": 0, "is_locked": 0}],
             "lp_holders": [{"address": dead, "percent": "0.6", "is_locked": 0, "NFT_list": None},
                            {"address": "0xteam", "percent": "0.4", "is_contract": 0, "is_locked": 0, "NFT_list": None}]}
    monkeypatch.setattr(goplus.requests, "get", lambda *a, **k: _Resp({"code": 1, "result": {EVM.lower(): token}}))
    d = goplus.call_goplus(EVM, "ethereum")
    assert d["top10_holder_percent"] == 12.0 and d["top_holders"] == [{"address": "0xwhale", "percent": 12.0}]
    assert d["lp_locked_percent"] == 60.0 and d["lp_top_unlocked_percent"] == 40.0
    assert d["freeze_authority_renounced"] is True, "a blacklist nobody can call any more is not an active power (PEPE)"
    token["owner_address"] = "0x1111111111111111111111111111111111111111"
    assert goplus.call_goplus(EVM, "ethereum")["freeze_authority_renounced"] is False


def test_goplus_solana_parsing(monkeypatch):
    token = {"holder_count": "900", "holders": [{"account": "POOL", "percent": "0.3"}, {"account": "W1", "percent": "0.2"}],
             "dex": [{"id": "POOL", "tvl": "1000", "burn_percent": 75}, {"id": "X", "tvl": "5", "burn_percent": 0}],
             "lp_holders": [{"account": "T", "percent": "0.8", "is_locked": 0}], "default_account_state": "1", "non_transferable": "0",
             "transfer_fee": {"current_fee_rate": {"fee_rate": "0.0269"}}, "balance_mutable_authority": {"status": "1"}, "creators": []}
    monkeypatch.setattr(goplus.requests, "get", lambda *a, **k: _Resp({"code": 1, "result": {SOL: token}}))
    d = goplus.call_goplus_solana(SOL)
    assert d["top10_holder_percent"] == 20.0 and d["lp_locked_percent"] == 75.0 and d["lp_top_unlocked_percent"] == 20.0
    assert d["transfer_fee_percent"] == 2.69 and d["permanent_delegate"] is True and d["default_account_frozen"] is False


@pytest.mark.parametrize("code,message", [(4029, "rate limited"), (5000, "provider error"), (None, "provider error")])
def test_goplus_rate_limit_on_http_200_is_an_outage_not_an_unknown_token(monkeypatch, code, message):
    """Live: after ~10 calls GoPlus answers 200 {"code": 4029}. That was cached as "no data for this token"."""
    monkeypatch.setattr(goplus.requests, "get", lambda *a, **k: _Resp({"code": code, "message": "too many requests", "result": None}))
    for fn, args in ((goplus.call_goplus, (EVM, "ethereum")), (goplus.call_goplus_solana, (SOL,))):
        with pytest.raises(goplus.SafeError, match=message):
            fn(*args)
    monkeypatch.setattr(orch, "call_dexscreener", lambda *a: {"found": False})
    out = orch.orchestrate_candidate({"claim_type": "contract_address", "contract_address": EVM, "chain": "ethereum"})
    assert out.tool_results["goplus"].status == "unavailable"
    monkeypatch.setattr(goplus.requests, "get", lambda *a, **k: _Resp({"code": 1, "result": {EVM.lower(): {"is_honeypot": "1"}}}))
    out = orch.orchestrate_candidate({"claim_type": "contract_address", "contract_address": EVM, "chain": "ethereum"})
    assert out.tool_results["goplus"].data["is_honeypot"] is True, "the failure must not have been cached"


@pytest.mark.parametrize("payload", [{"code": 1, "result": {}}, {"code": 1, "result": {SOL: {"holders": "x", "dex": None}}}])
def test_goplus_solana_odd_payloads_never_crash(monkeypatch, payload):
    monkeypatch.setattr(goplus.requests, "get", lambda *a, **k: _Resp(payload))
    d = goplus.call_goplus_solana(SOL)
    assert d["found"] is False or d["top10_holder_percent"] is None


# ------------------------------------------------------------------- clone rule
def test_quiet_day_does_not_turn_the_real_token_into_its_own_clone(app_module):
    """Live numbers: WIF, $3.2M liquidity, traded 7.9x the busiest clone (the rule wanted 10x) and was charged +35."""
    real = {"volume_h24": 56_771, "liquidity_usd": 3_242_833}
    clone = {"volume_h24": 7_220, "liquidity_usd": None}
    assert app_module._pick_dominant({"real": real, "clone": clone}) == "real"
    # a fake deep pool without the trading, or trading without the depth, is still not enough
    assert app_module._pick_dominant({"a": {"volume_h24": 30_000, "liquidity_usd": 49_000_000}, "b": {"volume_h24": 20_000, "liquidity_usd": 10_000}}) is None
    assert app_module._pick_dominant({"a": {"volume_h24": 56_000, "liquidity_usd": 120_000}, "b": {"volume_h24": 7_000, "liquidity_usd": 90_000}}) is None


# -------------------------------------------------------------- agent cache key
def test_same_follow_up_in_two_conversations_does_not_share_an_answer():
    def req(topic):
        return AgentRequest(query="why is that?", history=[{"role": "user", "text": topic}])
    assert loop.cache_key(req("Tell me about the Binance hack")) != loop.cache_key(req("Tell me about VARA licences"))
    assert loop.cache_key(req("Same  Topic")) == loop.cache_key(req("same topic"))


# ============================================================ second audit (12 Dec 2026)
OLD = NOW_MS - 400 * 86400_000


def test_sell_count_without_a_price_drop_is_ordinary_trading():
    """Live: USD1, PYUSD and BONK were charged up to +17 for "sell pressure" while their price did not move."""
    flat = sc.score_candidate(_cand({"dexscreener": _dex(buys_h1=20, sells_h1=180, price_change_h1=-0.3), "helius": GOOD_AUTH}))
    dump = sc.score_candidate(_cand({"dexscreener": _dex(buys_h1=20, sells_h1=180, price_change_h1=-12.0), "helius": GOOD_AUTH}))
    assert flat.risk_score == 0 and any("price held" in x for x in flat.reasons)
    assert dump.risk_score == sc.WEIGHT_SELL_PRESSURE


def test_issuer_powers_count_a_third_for_an_established_token_and_fully_for_a_new_one():
    """Live: USDG 85, sUSDe 75, wstETH 65."""
    powers = dict(mint_authority_renounced=False, freeze_authority_renounced=False, hidden_owner=True, owner_change_balance=True,
                  is_honeypot=False, creator_made_honeypots=True)

    def run(**dex_and_holders):
        holders = dex_and_holders.pop("holder_count")
        return sc.score_candidate(_cand({"dexscreener": _dex(**dex_and_holders), "goplus": _tr(found=True, holder_count=holders, **powers)}, chain="ethereum"))
    new = run(holder_count=900)
    old = run(holder_count=40_000, liquidity_usd=12_000_000, volume_h24=800_000, pair_created_at=OLD)
    assert new.risk_score == 30 + 15 + 25 + 5 and old.risk_score in (23, 24)
    assert any("counted at a third" in x for x in old.reasons) and not any("honeypot" in x for x in old.reasons)
    deep_but_fewer_holders = run(holder_count=12_000, liquidity_usd=34_000_000, volume_h24=800_000, pair_created_at=OLD)
    assert deep_but_fewer_holders.risk_score == old.risk_score


@pytest.mark.parametrize("fake", [dict(pair_created_at=NOW_MS - 20 * 86400_000), {}])
def test_one_faked_property_does_not_make_a_token_established(fake):
    dex = {**dict(liquidity_usd=12_000_000, volume_h24=800_000, pair_created_at=OLD), **fake}
    holders = 40_000 if fake else 300
    r = sc.score_candidate(_cand({"dexscreener": _dex(**dex), "goplus": _tr(found=True, holder_count=holders, mint_authority_renounced=False,
                                  freeze_authority_renounced=True)}, chain="ethereum"))
    assert r.risk_score >= 30


@pytest.mark.parametrize("dex,holders,points", [
    (dict(liquidity_usd=872_000_000, volume_h24=120), 500, 30),                                               # nobody trades against it
    (dict(liquidity_usd=1_998_000_000, volume_h24=860_000, market_cap=2_000_000_000, pair_created_at=NOW_MS - 86400_000), None, 60),    # "World"
    (dict(liquidity_usd=126_400_000, volume_h24=95_000, market_cap=127_000_000), 32, 60),                     # "DOG"
    (dict(liquidity_usd=3_900_000, volume_h24=120_000, market_cap=4_200_000), 43, 60),                        # a copy of PEPE
    (dict(liquidity_usd=160_000, volume_h24=9_000), 8, 30),
    (dict(liquidity_usd=8_000_000, volume_h24=139_000, market_cap=28_000_000), 92_683, 0),                    # BOME, real
    (dict(liquidity_usd=2_400_000, volume_h24=7_300, market_cap=28_000_000), 2_256, 0),                       # MTX, real and quiet
    (dict(liquidity_usd=90_000, volume_h24=1, market_cap=100_000), 900, sc.WEIGHT_NO_TRADING)])               # too small to look staged, but nobody trades it
def test_staged_markets(dex, holders, points):
    base = {"pair_created_at": NOW_MS - 60 * 86400_000}
    r = _solana(dex={**base, **dex}, holder_count=holders)
    assert r.risk_score == points, r.reasons


@pytest.mark.parametrize("symbol", ["USDC", "$USDC", " usdc ", "USDT"])
def test_a_token_that_borrows_a_stablecoin_symbol_is_flagged(symbol):
    r = sc.score_candidate({**_cand({"dexscreener": _dex(base_token_symbol=symbol), "helius": GOOD_AUTH}), "ticker": None})
    assert r.risk_score == sc.WEIGHT_IMITATES_STABLECOIN and r.to_dict()["imitates"]["symbol"] in ("USDC", "USDT")


def test_the_real_stablecoin_and_other_symbols_are_not_imitations():
    from known_assets import imitates_stablecoin
    assert imitates_stablecoin("solana", "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v", "USDC") is None
    assert imitates_stablecoin("solana", SOL, "USDCX") is None and imitates_stablecoin("solana", SOL, None) is None


def test_credible_activity_needs_volume_and_liquidity():
    real, wash, invented = (dict(volume_h24=v, liquidity_usd=q) for v, q in ((292_709, 3_113_493), (877_527, 1_602), (60, 5_659_749_360)))
    assert sorted([wash, invented, real], key=orch.credible_activity, reverse=True)[0] is real
    assert orch.credible_activity(None) == 0 and orch.credible_activity({"volume_h24": 5, "liquidity_usd": None}) == 0


@pytest.fixture
def pasted(app_module, monkeypatch):
    """Score an address pasted by the user, with a fake search result for its ticker."""
    def run(dex, others, *, address=SOL, chain="solana"):
        def orchestrate(candidate, **kw):
            return orch.OrchestrationResult(candidate=candidate, tool_results={
                "dexscreener": orch.ToolResult("dexscreener", "ok", {**_dex()["data"], **dex}, attempts=1),
                "helius": orch.ToolResult("helius", "ok", GOOD_AUTH["data"], attempts=1)}, events=[])
        monkeypatch.setattr(app_module, "orchestrate_candidate", orchestrate)
        monkeypatch.setattr(app_module, "search_dexscreener_by_ticker", lambda term: {"found": True, "candidates": [
            {"contract_address": a, "chain": c, "exact_match": True, "ticker": "FOO", "volume_h24": v, "liquidity_usd": q} for a, c, v, q in others]})
        app_module._TICKER_SEARCH_CACHE.clear()
        cand = {"claim_type": "contract_address", "contract_address": address, "chain": chain, "ticker": None, "source": "regex_detected"}
        return app_module._orchestrate_and_score(cand, {})["score"]
    return run


BIG = "EKpQGSJtjMFqKZ9KQanSqYXRcF8fBopzLHYxdM65zcjm"


def test_pasting_the_address_of_a_clone_warns_like_a_ticker_search_does(pasted):
    """Live: fake WIF contracts scored 8 to 12 when pasted by address."""
    s = pasted(dict(volume_h24=7_000, liquidity_usd=60_000), [(BIG, "solana", 290_000, 3_100_000), (SOL, "solana", 7_000, 60_000)])
    assert s["risk_score"] == 35 and any("likely a clone or impersonator" in r for r in s["reasons"])


def test_pasting_the_real_token_is_not_penalised_for_its_clones(pasted):
    s = pasted(dict(volume_h24=290_000, liquidity_usd=3_100_000), [(BIG, "solana", 7_000, 60_000), (SOL, "solana", 290_000, 3_100_000)])
    assert s["risk_score"] == 0 and s["ticker_dominant"] is True


def test_namesakes_without_a_clear_leader_or_on_another_chain_cost_nothing(pasted):
    assert pasted(dict(volume_h24=50_000, liquidity_usd=90_000), [(BIG, "solana", 60_000, 95_000)])["risk_score"] == 0
    s = pasted(dict(volume_h24=5_000, liquidity_usd=90_000), [(EVM, "ethereum", 1_000_000, 22_000_000)])
    assert s["risk_score"] == 0 and any("trades on ethereum" in r for r in s["reasons"])


def test_impersonation_lookup_outage_is_harmless(pasted, app_module, monkeypatch):
    def down(term):
        raise RuntimeError("x")
    pasted({}, [])
    monkeypatch.setattr(app_module, "search_dexscreener_by_ticker", down)
    app_module._TICKER_SEARCH_CACHE.clear()
    assert app_module._impersonation_of({"contract_address": SOL, "chain": "solana"}, {"base_token_symbol": "FOO"}) is None      # "not checked", not "no copies"


def test_searching_a_stablecoin_lists_the_issuers_contracts_first(app_module, monkeypatch):
    """DexScreener's search for USDC returns only look-alikes."""
    monkeypatch.setattr(app_module, "search_dexscreener_by_ticker", lambda term: {"found": True, "candidates": [
        {"contract_address": SOL, "chain": "solana", "exact_match": True, "ticker": "USDC", "volume_h24": 60_000, "liquidity_usd": 48_000_000}]})
    found, _, _ = app_module._ticker_search_ex("$usdc")
    assert found[0]["contract_address"].startswith("EPjFWdd5") and found[-1]["contract_address"] == SOL


@pytest.mark.parametrize("symbol,name,imitates", [("ERC20-USDC", "USDC", True), ("UC", "USD Coin", True), ("TETH", "Tether USD", True), ("USDC.e", "Bridged USDC", True),
                                                  ("aUSDC", "Aave USDC", False), ("USDCAT", "USD Cat", False), ("CASH", "My Coin", False)])
def test_imitation_by_name_or_partial_symbol(symbol, name, imitates):
    """Live: "ERC20-USDC", named "USDC", reported $48.9M of liquidity and scored low."""
    from known_assets import imitates_stablecoin
    assert bool(imitates_stablecoin("solana", SOL, symbol, name)) is imitates


def test_an_established_bridged_stablecoin_is_context_not_a_warning():
    dex = dict(base_token_symbol="USDC.e", liquidity_usd=20_000_000, volume_h24=3_000_000, pair_created_at=OLD)
    r = sc.score_candidate({**_cand({"dexscreener": _dex(**dex), "goplus": _tr(found=True, holder_count=900_000, mint_authority_renounced=True,
                                                                            freeze_authority_renounced=True)}, chain="ethereum"), "ticker": None})
    assert r.risk_score == 0 and any("bridged" in x for x in r.reasons)


def test_a_long_history_discounts_issuer_powers_but_not_market_warnings():
    """Live: MANA (272,000 holders, years old) trades mostly on exchanges and scored 44."""
    def run(holders, age_days, **dex):
        return sc.score_candidate(_cand({"dexscreener": _dex(liquidity_usd=90_000, volume_h24=4_000, pair_created_at=NOW_MS - age_days * 86400_000, **dex),
                                         "goplus": _tr(found=True, holder_count=holders, mint_authority_renounced=False, freeze_authority_renounced=True)}, chain="ethereum"))
    assert run(272_000, 900).risk_score == 10 and run(272_000, 90).risk_score == 30 and run(900, 900).risk_score == 30
    staged = sc.score_candidate(_cand({"dexscreener": _dex(liquidity_usd=2_900_000, volume_h24=34, pair_created_at=NOW_MS - 900 * 86400_000),
                                       "goplus": _tr(found=True, holder_count=24_000, mint_authority_renounced=True, freeze_authority_renounced=True)}, chain="ethereum"))
    assert staged.risk_score == sc.WEIGHT_STAGED_MARKET_ONE


def test_a_token_without_a_market_gets_no_score_instead_of_a_low_one():
    """Live: drained Solana tokens scored 10, "low risk", because nothing is wrong with their contracts."""
    r = sc.score_candidate(_cand({"dexscreener": _tr(found=False), "helius": GOOD_AUTH}))
    assert r.risk_score is None and r.to_dict()["no_market"] is True and any("no live market" in x for x in r.reasons)
    bad = sc.score_candidate(_cand({"dexscreener": _tr(found=False), "goplus": _tr(found=True, mint_authority_renounced=False,
                                    freeze_authority_renounced=False)}, chain="ethereum"))
    assert bad.risk_score == 55, "a contract that is bad by itself keeps its score"
    down = sc.score_candidate(_cand({"dexscreener": _tr("unavailable"), "helius": GOOD_AUTH}))
    assert down.risk_score == 0 and "no_market" not in down.to_dict(), "an outage is not an absence of a market"
