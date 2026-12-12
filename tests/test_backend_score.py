"""score.py: completeness / edge cases when tools fail or return empty data."""

import time

import score as sc

SOL = "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263"
NOW_MS = int(time.time() * 1000)


def _tr(status="ok", **data):
    return {"tool": "t", "status": status, "data": data or None, "error": None, "attempts": 1}


def _dex(**over):
    d = {"found": True, "liquidity_usd": 200_000, "pair_created_at": NOW_MS - 30 * 86400_000, "pair_count": 3,
         "dead_pair_count": 0, "buys_h1": 100, "sells_h1": 90, "price_change_h1": 1.0, "price_change_h6": 2.0,
         "profile_claimed": True, "socials": [{"type": "twitter", "url": "https://x.com/a"}], "websites": ["https://a"],
         "base_token_symbol": "FOO"}
    d.update(over)
    return _tr(**d)


def _cand(tools, chain="solana", **extra):
    return {"claim_type": "contract_address", "contract_address": SOL, "chain": chain, "ticker": "FOO",
            "tool_results": tools, "events": [], **extra}


GOOD_AUTH = _tr(found=True, mint_authority_renounced=True, freeze_authority_renounced=True)


def test_all_checks_ok_is_complete_and_verified_not_safe():
    r = sc.score_candidate(_cand({"dexscreener": _dex(), "helius": GOOD_AUTH}))
    assert r.data_completeness == "complete" and r.risk_score == 0
    d = r.to_dict()
    assert d["verification"] == "verified"
    assert "safe" not in repr(d).lower().replace("unsafe", "")


def test_helius_ok_but_found_false_is_not_complete():
    """Regression: Helius JSON-RPC error body (HTTP 200, found:false) counted as ok -> 'complete'."""
    r = sc.score_candidate(_cand({"dexscreener": _dex(), "helius": _tr(found=False)}))
    assert r.data_completeness == "partial"
    assert r.to_dict()["verification"] == "partially_verified"


def test_dexscreener_ok_but_not_listed_is_not_complete():
    r = sc.score_candidate(_cand({"dexscreener": _tr(found=False), "helius": GOOD_AUTH}))
    assert r.data_completeness == "partial"


def test_missing_helius_key_is_partial_not_complete():
    """Regression: a skipped (no-key) authority check used to drop out of the expected set -> 'complete'."""
    cand = _cand({"dexscreener": _dex()})
    cand["events"] = [{"type": "tool_skipped", "tool": "helius", "reason": "no_api_key_configured"}]
    assert sc.score_candidate(cand).data_completeness == "partial"


def test_unknown_or_unsupported_chain_can_never_be_complete():
    """Regression: chain None/other only expected DexScreener, so it could read 'complete' with zero authority data."""
    for chain in (None, "other", "tron"):
        r = sc.score_candidate(_cand({"dexscreener": _dex()}, chain=chain))
        assert r.data_completeness == "partial", chain


def test_every_tool_unavailable_is_none_and_unverified_with_zero_score():
    r = sc.score_candidate(_cand({"dexscreener": _tr("unavailable"), "helius": _tr("unavailable")}))
    assert r.data_completeness == "none" and r.risk_score == 0
    assert r.to_dict()["verification"] == "unverified"
    assert any("unavailable" in x for x in r.reasons)


def test_no_tools_called_at_all():
    r = sc.score_candidate(_cand({}))
    assert r.data_completeness == "none" and r.to_dict()["verification"] == "unverified"


def test_evm_chain_aliases_expect_goplus():
    r = sc.score_candidate(_cand({"dexscreener": _dex(), "goplus": GOOD_AUTH}, chain="eth"))
    assert r.data_completeness == "complete"


def test_risk_signals_accumulate_and_cap_at_100():
    bad = _dex(liquidity_usd=10, pair_created_at=NOW_MS - 60_000, pair_count=10, dead_pair_count=9,
               buys_h1=1, sells_h1=99, price_change_h1=-40, price_change_h6=5, profile_claimed=False,
               socials=[], websites=[], base_token_symbol="OTHER")
    auth = _tr(found=True, mint_authority_renounced=False, freeze_authority_renounced=False, is_honeypot=True)
    r = sc.score_candidate(_cand({"dexscreener": bad, "goplus": auth}, chain="ethereum"))
    assert r.risk_score == 100
    assert any("honeypot" in x for x in r.reasons) and any("impersonation" in x for x in r.reasons)


def test_partial_data_fields_missing_are_neutral_not_penalised():
    sparse = _tr(found=True, liquidity_usd=None, pair_created_at=None, pair_count=None, dead_pair_count=None,
                 buys_h1=None, sells_h1=None, price_change_h1=None, price_change_h6=None, profile_claimed=None)
    r = sc.score_candidate(_cand({"dexscreener": sparse, "helius": GOOD_AUTH}))
    assert r.risk_score == 0
    assert any("neutral" in x or "unknown" in x for x in r.reasons)


def test_few_trades_do_not_trigger_sell_pressure():
    r = sc.score_candidate(_cand({"dexscreener": _dex(buys_h1=0, sells_h1=4), "helius": GOOD_AUTH}))
    assert r.risk_score == 0 and any("too few trades" in x for x in r.reasons)


def test_news_claim_scoring_unchanged_and_ticker_less_is_informational():
    r = sc.score_candidate({"claim_type": "news_claim", "ticker": None, "tool_results": {}})
    assert r.bucket == "informational" and r.risk_score is None
    r2 = sc.score_candidate({"claim_type": "news_claim", "ticker": "BTC",
                             "tool_results": {"cryptopanic": _tr(corroborating_post_count=0, found=False)}})
    assert r2.risk_score == sc.WEIGHT_NO_CORROBORATION and r2.data_completeness == "complete"
    r3 = sc.score_candidate({"claim_type": "news_claim", "ticker": "BTC",
                             "tool_results": {"cryptopanic": _tr("unavailable")}})
    assert r3.risk_score == 0 and r3.data_completeness == "none"


def test_ambiguous_and_unknown_claim_types_are_unscored():
    assert sc.score_candidate({"claim_type": "ambiguous"}).bucket == "unscored"
    r = sc.score_candidate({"claim_type": "weird"})
    assert r.risk_score is None and r.to_dict()["verification"] == "unverified"


def test_creator_history_reasons_only_when_tool_ok():
    hist = _tr(found=True, sibling_tokens_checked=4, siblings_abandoned_looking=4, lookback_days=None)
    r = sc.score_candidate(_cand({"dexscreener": _dex(), "helius": GOOD_AUTH, "solscan_creator_history": hist}))
    assert r.risk_score == sc.WEIGHT_SERIAL_ABANDONER
