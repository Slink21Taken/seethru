"""
QA regression tests for the token functions (Token check + Ask-by-token). Every test here pins a bug that was
found by driving the real app, with the live evidence in the docstring. All offline.
"""

import time

import pytest

import orchestrate as orch
import score as score_mod
import synthesize as syn
from known_assets import known_stablecoin

SOL = "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263"
WIF = "EKpQGSJtjMFqKZ9KQanSqYXRcF8fBopzLHYxdM65zcjm"
CLONE1 = "BonkUg9t46HnxF4erZzmnB4Ae6oEcDS4V66zqUoUhwWY"
CLONE2 = "So11111111111111111111111111111111111111112"
USDC_SOL = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
USDT_ETH = "0xdAC17F958D2ee523a2206206994597C13D831ec7"
USDS_ETH = "0xdC035D45d973E3EC169d2276DDab16f1e407384F"
PEPE_ETH = "0x6982508145454Ce325dDbE47a25d4ec3d2311933"
PEPE_PAIR = "0xa43fe16908251ee70ef74718545e4fe6c5ccec9f"
BSC_TOKEN = "0x0E09FaBB73Bd3Ade0a17ECC321fD13a19e81cE82"


class FakeResp:
    def __init__(self, payload, status=200):
        self._p, self.status_code = payload, status

    def json(self):
        return self._p

    def raise_for_status(self):
        if self.status_code >= 400:
            import requests
            raise requests.HTTPError("x", response=self)


def pair(chain, addr, sym, name=None, liq=1000, vol=0, pair_addr=None, quote=None, **extra):
    p = {"chainId": chain, "url": f"https://dexscreener.com/{chain}/{pair_addr or addr}",
         "pairAddress": pair_addr or "P" + addr[:8],
         "baseToken": {"address": addr, "symbol": sym, "name": name or sym},
         "quoteToken": quote or {"address": "So11111111111111111111111111111111111111112", "symbol": "SOL", "name": "Wrapped SOL"},
         "liquidity": {"usd": liq}, "volume": {"h24": vol}, "priceUsd": "1.0", "priceNative": "0.5",
         "marketCap": 1000, "fdv": 1000, "txns": {"h1": {"buys": 3, "sells": 7}}, "info": {}}
    p.update(extra)
    return p


# ---------------------------------------------------------------- GoPlus chain map

@pytest.mark.parametrize("chain,cid", [("bsc", "56"), ("polygon", "137"), ("arbitrum", "42161"), ("optimism", "10"),
                                       ("avalanche", "43114"), ("base", "8453"), ("ethereum", "1"), ("eth", "1"),
                                       ("BNB", "56")])
def test_goplus_supports_every_evm_chain_the_pipeline_vets(monkeypatch, chain, cid):
    """Live: a BSC token showed 'authority check unavailable (unexpected response format)' because goplus.py only knew base/ethereum."""
    import goplus
    seen = {}

    def fake_get(url, params=None, **k):
        seen["url"] = url
        return FakeResp({"code": 1, "result": {BSC_TOKEN.lower(): {"is_mintable": "0", "is_blacklisted": "0"}}})
    monkeypatch.setattr(goplus.requests, "get", fake_get)
    out = goplus.call_goplus(BSC_TOKEN, chain)
    assert seen["url"].endswith("/" + cid) and out["found"] is True and out["mint_authority_renounced"] is True


def test_goplus_unknown_chain_still_raises_clearly():
    import goplus
    with pytest.raises(ValueError):
        goplus.call_goplus(BSC_TOKEN, "solana")


# ---------------------------------------------------------------- DexScreener token role

def test_scanning_a_quote_token_reports_that_token_not_the_other_side(monkeypatch):
    """Live: Tether's USDT (0xdAC17F...) was shown as 'USDS' because baseToken of its deepest pool (USDS/USDT) was read blindly."""
    usdt = {"address": USDT_ETH, "symbol": "USDT", "name": "Tether USD"}
    deep = pair("ethereum", USDS_ETH, "USDS", "USDS Stablecoin", liq=50_000_000, quote=usdt,
                priceUsd="1.0004", priceNative="1.0002", marketCap=9_999, fdv=9_999,
                priceChange={"h1": 5.0}, txns={"h1": {"buys": 10, "sells": 90}})
    shallow = pair("ethereum", USDT_ETH, "USDT", "Tether USD", liq=2_000, marketCap=1, fdv=1, priceUsd="1.0")
    monkeypatch.setattr(orch.requests, "get", lambda *a, **k: FakeResp([deep, shallow]))
    d = orch.call_dexscreener(USDT_ETH, "ethereum")
    assert d["token_role"] == "quote"
    assert d["base_token_symbol"] == "USDT" and d["base_token_name"] == "Tether USD"
    assert d["quote_token_symbol"] == "USDS"
    assert abs(float(d["price_usd"]) - 1.0004 / 1.0002) < 1e-6          # the quote token's own USD price
    assert d["market_cap"] is None and d["fdv"] is None                  # those belong to the other token
    assert d["buys_h1"] == 90 and d["sells_h1"] == 10                    # a buy of the base token is a sale of the quote
    assert d["price_change_h1"] is None


def test_base_role_unchanged_and_case_insensitive_for_evm(monkeypatch):
    p = pair("ethereum", PEPE_ETH.lower(), "PEPE", liq=20_000_000)
    monkeypatch.setattr(orch.requests, "get", lambda *a, **k: FakeResp([p, pair("ethereum", PEPE_ETH, "PEPE", liq=5)]))
    d = orch.call_dexscreener(PEPE_ETH, "ethereum")
    assert d["token_role"] == "base" and d["base_token_symbol"] == "PEPE" and d["pair_count"] == 2
    assert d["dead_pair_count"] == 1


# ---------------------------------------------------------------- ticker search

def test_search_finds_dollar_prefixed_symbol_by_ticker_and_by_name(monkeypatch):
    """Live: 'WIF' returned only clones (the real dogwifhat is listed as '$WIF', and 'WIF' vs '$WIF' are different DexScreener
    searches); 'dogwifhat' returned only an Ethereum scam copy because only the SYMBOL was compared."""
    real = [pair("solana", WIF, "$WIF", "dogwifhat", liq=3_000_000, vol=600_000, pair_addr="PAIR_A"),
            pair("solana", WIF, "$WIF", "dogwifhat", liq=80_000, vol=150_000, pair_addr="PAIR_B")]
    clones = [pair("solana", CLONE1, "WIF", "catwifhat", liq=0, vol=45_000),
              pair("base", "0x22980B1Ae8d3d24b116E6b302AF1C6e780ec7982", "WIF", "World is Flat", liq=60_000, vol=0)]
    calls = []

    def fake_get(url, params=None, **k):
        calls.append(params["q"])
        return FakeResp({"pairs": clones if params["q"] == "WIF" else real})
    monkeypatch.setattr(orch.requests, "get", fake_get)

    res = orch.search_dexscreener_by_ticker("WIF")
    assert sorted(calls) == ["$WIF", "WIF"]
    top = res["candidates"][0]
    assert top["contract_address"] == WIF and top["ticker"] == "WIF"          # "$" stripped for display
    assert top["volume_h24"] == 750_000 and top["exact_match"] is True        # volume summed over its pairs
    assert [c["contract_address"] for c in res["candidates"]][:2] == [WIF, CLONE1]   # ranked by volume, not by fakeable liquidity

    calls.clear()
    monkeypatch.setattr(orch.requests, "get", lambda url, params=None, **k: FakeResp({"pairs": real}))
    by_name = orch.search_dexscreener_by_ticker("dogwifhat")
    assert by_name["candidates"][0]["contract_address"] == WIF and by_name["candidates"][0]["exact_match"] is True


def test_search_ranks_by_volume_not_by_fake_liquidity(monkeypatch):
    """Live: PEPE on Solana showed a $49M 'pool' with $0.43 of volume above the token that actually trades."""
    pairs = [pair("solana", CLONE1, "FOO", liq=49_000_000, vol=0.4), pair("solana", SOL, "FOO", liq=70_000, vol=500_000)]
    monkeypatch.setattr(orch.requests, "get", lambda *a, **k: FakeResp({"pairs": pairs}))
    assert [c["contract_address"] for c in orch.search_dexscreener_by_ticker("FOO")["candidates"]] == [SOL, CLONE1]


def test_search_secondary_dollar_query_failure_is_not_fatal(monkeypatch):
    def fake_get(url, params=None, **k):
        if params["q"].startswith("$"):
            raise ConnectionError("boom")
        return FakeResp({"pairs": [pair("solana", SOL, "FOO", vol=5)]})
    monkeypatch.setattr(orch.requests, "get", fake_get)
    assert orch.search_dexscreener_by_ticker("FOO")["found"] is True


def test_search_fuzzy_only_results_are_flagged_not_exact(monkeypatch):
    monkeypatch.setattr(orch.requests, "get", lambda *a, **k: FakeResp({"pairs": [pair("solana", SOL, "QWERTYUIOP", vol=9)]}))
    res = orch.search_dexscreener_by_ticker("qwerty")
    assert res["found"] and res["candidates"][0]["exact_match"] is False


def test_resolve_pair_address_maps_pair_to_base_token(monkeypatch):
    """Live: a pasted dexscreener.com/<chain>/<pairAddress> link scanned the PAIR as a token (Solana: 'no listing';
    Ethereum: GoPlus data about the pool contract itself)."""
    p = pair("ethereum", PEPE_ETH, "PEPE", "Pepe", liq=20_000_000, pair_addr=PEPE_PAIR)
    other = pair("pulsechain", "0xfoo", "PEPE", pair_addr=PEPE_PAIR, liq=3)
    monkeypatch.setattr(orch.requests, "get", lambda *a, **k: FakeResp({"pairs": [other, p]}))
    out = orch.resolve_pair_address(PEPE_PAIR.upper().replace("0X", "0x"), chain_hint="ethereum")
    assert out["contract_address"] == PEPE_ETH and out["chain"] == "ethereum" and out["ticker"] == "PEPE"
    monkeypatch.setattr(orch.requests, "get", lambda *a, **k: FakeResp({"pairs": [pair("solana", SOL, "X")]}))
    assert orch.resolve_pair_address(SOL) is None            # a token address is not a pair address


def test_helius_asset_without_token_info_is_unknown_not_renounced(monkeypatch):
    monkeypatch.setattr(orch.requests, "post", lambda *a, **k: FakeResp({"result": {"id": SOL, "interface": "V1_NFT"}}))
    d = orch.call_helius(SOL, "key")
    assert d == {"found": True, "mint_authority_renounced": None, "freeze_authority_renounced": None}


# ---------------------------------------------------------------- scoring

def _scored(chain, address, *, dex=None, auth_tool="helius", auth=None, ticker=None):
    tr = {"dexscreener": {"status": "ok", "data": {"found": True, "liquidity_usd": 2_000_000, "pair_created_at": 1_600_000_000_000,
                                                    "pair_count": 3, "dead_pair_count": 0, "buys_h1": 18, "sells_h1": 117,
                                                    "price_change_h1": 0.0, "price_change_h6": 0.0, "profile_claimed": True,
                                                    "socials": [], "websites": ["https://x"], "base_token_symbol": ticker or "USDC",
                                                    **(dex or {})}}}
    if auth is not None:
        tr[auth_tool] = {"status": "ok", "data": {"found": True, **auth}}
    return score_mod.score_candidate({"claim_type": "contract_address", "contract_address": address, "chain": chain,
                                      "ticker": ticker, "tool_results": tr}).to_dict()


def test_recognised_stablecoin_is_not_a_rug_signal_but_says_why():
    """Live: USDC scored 65/100 'High risk' (mint +30, freeze +15, '87% sell pressure' +20)."""
    out = _scored("solana", USDC_SOL, auth={"mint_authority_renounced": False, "freeze_authority_renounced": False})
    assert out["risk_score"] == 0 and out["data_completeness"] == "complete"
    assert out["recognised_asset"] == {"symbol": "USDC", "issuer": "Circle", "kind": "stablecoin"}
    text = " ".join(out["reasons"])
    assert "issuer" in text and "not assessed" in text and "NOT renounced" not in text and "sell pressure" not in text


def test_same_signals_on_an_unknown_token_still_score():
    out = _scored("solana", SOL, auth={"mint_authority_renounced": False, "freeze_authority_renounced": False}, ticker="XYZ")
    assert out["risk_score"] >= 30 + 15 and "recognised_asset" not in out


def test_stablecoin_allowlist_is_exact():
    assert known_stablecoin("solana", USDC_SOL)["symbol"] == "USDC"
    assert known_stablecoin("ethereum", USDT_ETH.lower())["issuer"] == "Tether"
    assert known_stablecoin("solana", USDC_SOL.lower()) is None          # base58 is case-sensitive
    assert known_stablecoin("base", USDT_ETH) is None                    # right address, wrong chain
    assert known_stablecoin(None, None) is None


def test_goplus_found_but_all_flags_unknown_is_not_complete():
    """Live: an ETH token with 'mint authority status unknown, freeze authority status unknown' was labelled verified/complete."""
    out = _scored("ethereum", PEPE_ETH, auth_tool="goplus", auth={"mint_authority_renounced": None, "freeze_authority_renounced": None},
                  ticker="PEPE")
    assert out["data_completeness"] == "partial" and out["verification"] == "partially_verified"
    ok = _scored("ethereum", PEPE_ETH, auth_tool="goplus", auth={"mint_authority_renounced": True, "freeze_authority_renounced": None},
                 ticker="PEPE")
    assert ok["data_completeness"] == "complete"


def test_dollar_prefixed_symbol_is_not_a_ticker_mismatch():
    out = _scored("solana", WIF, auth={"mint_authority_renounced": True, "freeze_authority_renounced": True},
                  dex={"base_token_symbol": "$WIF"}, ticker="WIF")
    assert not any("does not match" in r for r in out["reasons"])
    bad = _scored("solana", WIF, auth={"mint_authority_renounced": True, "freeze_authority_renounced": True},
                  dex={"base_token_symbol": "OTHER"}, ticker="WIF")
    assert any("does not match" in r for r in bad["reasons"])


# ---------------------------------------------------------------- dominant token (known gap #1)

A, B, C = SOL, CLONE1, CLONE2


def _c(addr, ticker, vol, liq, **extra):
    return {"claim_type": "contract_address", "contract_address": addr, "ticker": ticker, "chain": "solana",
            "source": "dexscreener_search", "search_stats": {"volume_h24": vol, "liquidity_usd": liq}, **extra}


def test_dominant_token_is_annotated_and_clones_still_get_the_bump(app_module):
    """Live: scanning 'BONK' gave the real Bonk (24h volume $478K) the same +35 clone penalty as a $1 volume copy."""
    cands = [_c(A, "BONK", 478_000, 175_000), _c(B, "BONK", 1, 1_700_000), _c(C, "BONK", 0, 30_000)]
    sizes = app_module._cluster_sizes_by_ticker(cands)
    assert sizes[A]["dominant"] is True and "dominant" not in sizes[B] and sizes[B]["leader"] == A

    real = app_module._apply_cluster_bump({"risk_score": 0, "reasons": []}, cands[0], sizes)
    assert real["risk_score"] == 0 and real["ticker_dominant"] is True
    assert "Confirm the contract address" in real["reasons"][-1] and "(+" not in real["reasons"][-1]
    assert "2 other tokens" in real["reasons"][-1]

    clone = app_module._apply_cluster_bump({"risk_score": 0, "reasons": []}, cands[1], sizes)
    assert clone["risk_score"] == app_module.WEIGHT_IMPERSONATION
    assert "far more real activity" in clone["reasons"][-1] and f"{A[:4]}...{A[-4:]}" in clone["reasons"][-1]
    assert "ticker_dominant" not in clone


@pytest.mark.parametrize("stats", [
    [(300_000, 50_000), (100_000, 50_000)],        # leader only 3x: not lopsided enough
    [(20_000, 50_000), (10, 50_000)],              # leader volume below the floor
    [(400_000, 1_000), (10, 50_000)],              # leader has no real pool
    [(0, 49_000_000), (0, 70_000)],                # nothing trades: liquidity alone proves nothing
])
def test_no_dominant_token_means_everyone_is_bumped(app_module, stats):
    cands = [_c(A, "FOO", *stats[0]), _c(B, "FOO", *stats[1])]
    sizes = app_module._cluster_sizes_by_ticker(cands)
    assert all("dominant" not in v and "leader" not in v for v in sizes.values())
    out = app_module._apply_cluster_bump({"risk_score": 0, "reasons": []}, cands[0], sizes)
    assert out["risk_score"] == app_module.WEIGHT_IMPERSONATION


def test_dominance_needs_stats_for_every_sibling(app_module):
    cands = [_c(A, "FOO", 900_000, 90_000), {**_c(B, "FOO", 0, 0)}]
    del cands[1]["search_stats"]                       # e.g. a Telegram-sourced sibling: we know nothing about it
    assert "leader" not in app_module._cluster_sizes_by_ticker(cands)[A]


def test_clone_copying_the_real_tokens_social_does_not_penalise_the_real_one(app_module):
    social = [{"type": "twitter", "url": "https://x.com/realproject"}]
    cands = [_c(A, "FOO", 900_000, 90_000, socials_hint=social), _c(B, "FOO", 5, 9_000, socials_hint=social)]
    sizes = app_module._cluster_sizes_by_ticker(cands)
    assert sizes[A]["shared_social"] is False and sizes[B]["shared_social"] is True
    assert app_module._apply_cluster_bump({"risk_score": 0, "reasons": []}, cands[0], sizes)["risk_score"] == 0
    assert app_module._apply_cluster_bump({"risk_score": 0, "reasons": []}, cands[1], sizes)["risk_score"] == 60


def test_dollar_and_plain_spellings_share_one_cluster(app_module):
    sizes = app_module._cluster_sizes_by_ticker([_c(A, "$WIF", 9, 9), _c(B, "WIF", 9, 9)])
    assert sizes[A]["cluster_size"] == 2


# ---------------------------------------------------------------- synthesize safety net

def _cand(ticker="PEPE", completeness="partial", name=None, **extra):
    c = {"claim_type": "contract_address", "ticker": ticker, "contract_address": PEPE_ETH, "chain": "ethereum", "summary": "x",
         "score": {"risk_score": 5, "bucket": "risk_scored", "reasons": [], "data_completeness": completeness},
         "tool_results": {"dexscreener": {"status": "ok", "data": {"found": True, "base_token_name": name or ticker, "liquidity_usd": 9}}}}
    c.update(extra)
    return c


@pytest.mark.parametrize("text", [
    "This is a verified “no‑risk” rating.",          # non-breaking hyphen (seen live)
    "Looks like a risk‑free token.",
    "It is rug‑proof.",
    "Zero risk here.", "Everything is all clear.", "It is completely fine to buy.",
])
def test_unicode_hyphen_variants_do_not_evade_the_hard_safety_check(text):
    """Live: the LLM wrote 'verified “no‑risk” rating' with U+2011 and no warning fired."""
    normalized = syn.normalize_for_check(text)
    assert syn.check_for_safe_claims(normalized), text


def test_violating_llm_answer_is_replaced_by_the_data_only_summary():
    out = syn.synthesize("is PEPE safe", [_cand()], llm_call_fn=lambda m: "PEPE is safe, a verified no‑risk token.")
    assert out["summary_source"] == "deterministic"
    assert "no-risk" not in out["answer"].lower() and "no‑risk" not in out["answer"]
    assert "is safe, a verified" not in out["answer"]
    assert any("wording Sentinel does not allow" in w for w in out["warnings"])
    assert "Sentinel note" in out["answer"]


def test_token_named_safe_something_is_not_a_false_positive():
    """Live: the pump.fun token 'Safe Inu' (SI) -- quoting its name is not a safety claim."""
    cand = _cand("SI", "complete", name="Safe Inu")
    out = syn.synthesize("check it", [cand], llm_call_fn=lambda m: "Safe Inu (SI) has $15,743 of liquidity and a 19 minute old pair.")
    assert out["summary_source"] == "llm" and out["warnings"] == []
    # ...but an actual claim about it is still caught
    bad = syn.synthesize("check it", [cand], llm_call_fn=lambda m: "Safe Inu is safe.")
    assert bad["summary_source"] == "deterministic"


def test_negated_disclaimers_survive_normalisation():
    out = syn.synthesize("q", [_cand()], llm_call_fn=lambda m: "PEPE is not safe to assume; the data is incomplete. No risk triggers fired.")
    assert out["summary_source"] == "llm" and out["warnings"] == []


def test_unverified_token_is_presented_without_a_score():
    """Live: a non-existent address was summarised as 'risk score 10/100' (the +10 'not found on DexScreener')."""
    c = _cand("ZZZ", "none")
    c["score"]["risk_score"] = 10
    msgs = syn.build_messages("q", [c])
    body = msgs[1]["content"]
    assert '"risk_score"' not in body and "UNVERIFIED" in body
    text = syn.deterministic_answer("q", [c])
    assert "not scored" in text and "10/100" not in text and "may not exist" in text


# ------------------------------------------------------------- degradation: creator history unavailable

PUMP_ADDR = "8jD3UzbyiB4W3uJw2A1DtNonTsgQXLhhJ294DcZFpump"


def _pump_scan(tool_results):
    from score import score_candidate
    return score_candidate({"claim_type": "contract_address", "contract_address": PUMP_ADDR, "chain": "solana",
                            "ticker": "X", "tool_results": tool_results})


def test_pump_fun_launch_says_when_creator_history_could_not_run():
    """Drill: BIRDEYE_API_KEY invalid -> meme-info 401 -> creator history never ran, yet the card read 'Fully verified'
    with no hint the single most important pump.fun signal was missing."""
    dex = {"status": "ok", "data": {"found": True, "liquidity_usd": 9000, "pair_count": 1, "pair_created_at": 1}}
    hel = {"status": "ok", "data": {"found": True, "mint_authority_renounced": True, "freeze_authority_renounced": True}}
    res = _pump_scan({"dexscreener": dex, "helius": hel,
                      "birdeye_meme_info": {"status": "unavailable", "error": "HTTP 401"}}).to_dict()
    assert any("creator-wallet history could not be checked" in r for r in res["reasons"])


def test_creator_history_note_not_added_for_ordinary_tokens_or_when_it_ran():
    dex = {"status": "ok", "data": {"found": True, "liquidity_usd": 9e6, "pair_count": 1}}
    hel = {"status": "ok", "data": {"found": True, "mint_authority_renounced": True, "freeze_authority_renounced": True}}
    from score import score_candidate
    plain = score_candidate({"claim_type": "contract_address", "contract_address": "So11111111111111111111111111111111111111112",
                             "chain": "solana", "ticker": "SOL", "tool_results": {"dexscreener": dex, "helius": hel}}).to_dict()
    assert not any("creator-wallet" in r for r in plain["reasons"])
    ran = _pump_scan({"dexscreener": dex, "helius": hel, "solscan_creator_history": {"status": "ok", "data": {"found": False}}}).to_dict()
    assert not any("could not be checked" in r for r in ran["reasons"])


def test_missing_liquidity_figure_downgrades_verified_to_partial():
    """Live: a fresh pump.fun token with liquidity_usd=None read 'Fully verified, 20/100'."""
    from score import score_candidate
    dex = {"status": "ok", "data": {"found": True, "liquidity_usd": None, "pair_count": 1, "pair_created_at": 1}}
    hel = {"status": "ok", "data": {"found": True, "mint_authority_renounced": True, "freeze_authority_renounced": True}}
    res = score_candidate({"claim_type": "contract_address", "contract_address": "So11111111111111111111111111111111111111112",
                           "chain": "solana", "ticker": "X", "tool_results": {"dexscreener": dex, "helius": hel}}).to_dict()
    assert res["data_completeness"] == "partial" and res["verification"] == "partially_verified"
    assert any("no liquidity figure" in r for r in res["reasons"])
    dex["data"]["liquidity_usd"] = 50_000
    ok = score_candidate({"claim_type": "contract_address", "contract_address": "So11111111111111111111111111111111111111112",
                          "chain": "solana", "ticker": "X", "tool_results": {"dexscreener": dex, "helius": hel}}).to_dict()
    assert ok["data_completeness"] == "complete"
