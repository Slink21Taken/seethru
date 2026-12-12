"""orchestrate.py: creator-history fix, parallelism, skip semantics, chain handling, search."""

import time

import pytest

import orchestrate as orch

SOL = "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263"
CREATOR = "2t8AvLKVgfYhRK8b9ykujpBcZNUFfy3Rth9WFDf1HpQQ"
SIB1 = "So11111111111111111111111111111111111111112"
SIB2 = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
EVM = "0x6982508145454Ce325dDbE47a25d4ec3d2311933"
PUMP = "FdKdpz11GsTofLaNiddrhxrsE4APZYSSfLFqQ9YKpump"


class FakeResp:
    def __init__(self, payload, status=200):
        self._p, self.status_code = payload, status

    def json(self):
        return self._p

    def raise_for_status(self):
        if self.status_code >= 400:
            import requests
            raise requests.HTTPError("x", response=self)


def _create_event(mint, name="T"):
    return {"programName": "pump", "instructionName": "CreateEvent",
            "decoded": {"args": {"mint": mint, "name": name, "symbol": name}}}


def test_creator_history_actually_finds_siblings(monkeypatch):
    """Regression: `if not created_mints: return` ran BEFORE the loop that fills it -> always 'nothing found'."""
    payload = {"data": [{"parsed": {"instructions": [_create_event(SIB1), _create_event(SIB2), _create_event(SOL)]}}]}
    monkeypatch.setattr(orch.httpx, "post", lambda *a, **k: FakeResp(payload))
    liq = {SIB1: 10.0, SIB2: 90_000.0}
    monkeypatch.setattr(orch, "call_dexscreener",
                        lambda addr, chain=None: {"found": True, "liquidity_usd": liq.get(addr)})
    res = orch.call_solscan_creator_history(CREATOR, "k", dexscreener_chain="solana", exclude_mint=SOL)
    assert res["found"] is True
    assert res["other_tokens_created"] == 2          # the scanned mint itself is excluded
    assert res["sibling_tokens_checked"] == 2
    assert res["siblings_abandoned_looking"] == 1    # only SIB1 (<$50)


def test_creator_history_outage_is_unavailable_not_clean(monkeypatch):
    """Regression: transport errors returned found=False, narrated as 'first launch / clean creator'."""
    def boom(*a, **k):
        raise orch.httpx.ConnectError("down ?api-key=SECRETKEYVALUE")
    monkeypatch.setattr(orch.httpx, "post", boom)
    with pytest.raises(Exception):
        orch.call_solscan_creator_history(CREATOR, "k")
    res = orch._call_with_retry("solscan_creator_history",
                                lambda: orch.call_solscan_creator_history(CREATOR, "k"), [])
    assert res.status == "unavailable" and "SECRET" not in (res.error or "")


def test_creator_history_no_creations_is_found_false(monkeypatch):
    monkeypatch.setattr(orch.httpx, "post", lambda *a, **k: FakeResp({"data": []}))
    res = orch.call_solscan_creator_history(CREATOR, "k")
    assert res["found"] is False and res["other_tokens_created"] == 0


def test_candidate_without_address_is_skipped_not_clean():
    out = orch.orchestrate_candidate({"claim_type": "contract_address", "ticker": "FOO", "contract_address": None,
                                      "chain": "solana", "summary": "call"}, helius_api_key="k", birdeye_api_key="b")
    assert out.tool_results == {}
    assert any(e.get("reason") == "no_contract_address" for e in out.events)


def test_chain_aliases_resolved_for_dexscreener(monkeypatch):
    seen = {}

    def fake_get(url, **k):
        seen["url"] = url
        return FakeResp([])
    monkeypatch.setattr(orch.requests, "get", fake_get)
    assert orch.call_dexscreener(EVM, "eth")["found"] is False
    assert "/token-pairs/v1/ethereum/" in seen["url"]       # "eth" is not a DexScreener chainId


def test_phase1_tools_run_in_parallel_and_events_stay_ordered(monkeypatch):
    def slow(name):
        def fn(*a, **k):
            time.sleep(0.3)
            return {"found": True, "mint_authority_renounced": True, "freeze_authority_renounced": True,
                    "creator": None}
        return fn
    monkeypatch.setattr(orch, "call_dexscreener", slow("dex"))
    monkeypatch.setattr(orch, "call_helius", slow("helius"))
    monkeypatch.setattr(orch, "call_birdeye_meme_info", slow("meme"))
    t = time.monotonic()
    monkeypatch.setattr(orch, "BIRDEYE_MIN_INTERVAL_SECONDS", 0.0)
    out = orch.orchestrate_candidate({"claim_type": "contract_address", "contract_address": PUMP, "chain": "solana"},
                                     helius_api_key="h", birdeye_api_key="b")
    elapsed = time.monotonic() - t
    assert elapsed < 0.75, f"tools ran sequentially ({elapsed:.2f}s)"
    assert list(out.tool_results) == ["dexscreener", "helius", "goplus_solana", "birdeye_meme_info"]
    assert out.events[0]["type"] == "orchestration_start" and out.events[-1]["type"] == "orchestration_end"


def test_hung_tool_hits_deadline_and_is_marked_unavailable(monkeypatch):
    monkeypatch.setattr(orch, "CANDIDATE_TOOL_DEADLINE_SECONDS", 0.2)
    monkeypatch.setattr(orch, "call_dexscreener", lambda *a, **k: time.sleep(1.5) or {"found": True})
    monkeypatch.setattr(orch, "call_helius", lambda *a, **k: {"found": True, "mint_authority_renounced": True,
                                                                "freeze_authority_renounced": True})
    # distinct address: the abandoned worker thread finishes later and writes the global tool cache
    out = orch.orchestrate_candidate({"claim_type": "contract_address", "contract_address": SIB2, "chain": "solana"},
                                     helius_api_key="h")
    assert out.tool_results["dexscreener"].status == "unavailable"
    assert out.tool_results["helius"].status == "ok"


def test_successful_tool_calls_are_cached(monkeypatch):
    n = {"c": 0}

    def fake(addr, chain=None):
        n["c"] += 1
        return {"found": True}
    monkeypatch.setattr(orch, "call_dexscreener", fake)
    cand = {"claim_type": "contract_address", "contract_address": SOL, "chain": "solana"}
    orch.orchestrate_candidate(cand)
    orch.orchestrate_candidate(cand)
    assert n["c"] == 1


def test_failures_are_not_cached(monkeypatch):
    n = {"c": 0}

    def flaky(addr, chain=None):
        n["c"] += 1
        raise orch.requests.Timeout("t")
    monkeypatch.setattr(orch, "call_dexscreener", flaky)
    cand = {"claim_type": "contract_address", "contract_address": SOL, "chain": "solana"}
    orch.orchestrate_candidate(cand)
    first = n["c"]
    orch.orchestrate_candidate(cand)
    assert n["c"] == first * 2


def test_evm_chain_dispatches_goplus_and_other_chain_skips(monkeypatch):
    monkeypatch.setattr(orch, "call_dexscreener", lambda *a, **k: {"found": True})
    monkeypatch.setattr(orch, "call_goplus", lambda addr, chain: {"found": True, "mint_authority_renounced": True,
                                                                   "freeze_authority_renounced": True})
    out = orch.orchestrate_candidate({"claim_type": "contract_address", "contract_address": EVM, "chain": "Base"})
    assert set(out.tool_results) == {"dexscreener", "goplus"}
    out2 = orch.orchestrate_candidate({"claim_type": "contract_address", "contract_address": SOL, "chain": "other"})
    assert set(out2.tool_results) == {"dexscreener"}


def _search_payload():
    def pair(chain, addr, sym, liq, socials=None):
        return {"chainId": chain, "url": "u", "baseToken": {"address": addr, "symbol": sym, "name": sym},
                "liquidity": {"usd": liq}, "info": {"socials": socials or []}}
    return {"pairs": [
        pair("ethereum", EVM, "PEPE", 20_000_000),
        pair("solana", SOL, "PEPE", 5_000, [{"type": "twitter", "url": "https://x.com/fake"}]),
        pair("solana", SIB1, "PEPEGOLD", 900_000_000),     # fuzzy, must not outrank exact matches
        pair("tron", "T123", "PEPE", 99_999_999),           # unsupported chain, skipped
    ]}


def test_ticker_search_is_multichain_exact_first_and_strips_dollar(monkeypatch):
    seen = []

    def fake_get(url, params=None, **k):
        seen.append(params["q"])
        return FakeResp(_search_payload())
    monkeypatch.setattr(orch.requests, "get", fake_get)
    res = orch.search_dexscreener_by_ticker(" $pepe ")
    # a bare ticker is searched both ways: DexScreener treats "WIF" and "$WIF" as different searches
    assert sorted(seen) == ["$pepe", "pepe"]
    assert [c["chain"] for c in res["candidates"]] == ["ethereum", "solana"]
    assert all(c["exact_match"] for c in res["candidates"])
    assert res["candidates"][1]["socials"][0]["url"] == "https://x.com/fake"


def test_resolve_evm_chain_picks_deepest_liquidity(monkeypatch):
    payload = {"pairs": [
        {"chainId": "base", "baseToken": {"address": EVM}, "liquidity": {"usd": 50}},
        {"chainId": "bsc", "baseToken": {"address": EVM}, "liquidity": {"usd": 5000}},
        {"chainId": "solana", "baseToken": {"address": EVM}, "liquidity": {"usd": 10 ** 9}},
    ]}
    monkeypatch.setattr(orch.requests, "get", lambda *a, **k: FakeResp(payload))
    assert orch.resolve_evm_chain(EVM) == "bsc"
    monkeypatch.setattr(orch.requests, "get", lambda *a, **k: FakeResp({"pairs": None}))
    assert orch.resolve_evm_chain(EVM) is None


def test_birdeye_meme_info_only_for_pumpfun_style_addresses(monkeypatch):
    """Live finding: calling Birdeye for every Solana token tripped its free-tier rate limit (HTTP 429)."""
    called = []
    monkeypatch.setattr(orch, "call_dexscreener", lambda *a, **k: {"found": True})
    monkeypatch.setattr(orch, "call_helius", lambda *a, **k: {"found": True})
    monkeypatch.setattr(orch, "call_birdeye_meme_info", lambda *a, **k: called.append(a) or {"found": False})
    out = orch.orchestrate_candidate({"claim_type": "contract_address", "contract_address": SOL, "chain": "solana"},
                                     helius_api_key="h", birdeye_api_key="b")
    assert not called and "birdeye_meme_info" not in out.tool_results
    assert any(e.get("reason") == "not_pumpfun_address" for e in out.events)
    orch.orchestrate_candidate({"claim_type": "contract_address", "contract_address": PUMP, "chain": "solana"},
                               helius_api_key="h", birdeye_api_key="b")
    assert len(called) == 1


def test_birdeye_gate_spaces_calls(monkeypatch):
    monkeypatch.setattr(orch, "BIRDEYE_MIN_INTERVAL_SECONDS", 0.15)
    orch._BIRDEYE_LAST_CALL[0] = 0.0
    t = time.monotonic()
    orch._birdeye_gate(); orch._birdeye_gate(); orch._birdeye_gate()
    assert time.monotonic() - t >= 0.29
