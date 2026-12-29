"""A few wallets that hold most of a token are flagged on EVERY token: any chain, any age, any size. Offline.

The review found it on TRUMP (one wallet 63%, top ten 87%, score 0 in green). These tests go from the provider's raw rows to the
label on the page, so that neither the parser, the score nor the label can lose it again for some other token."""

import json
import pathlib
import shutil
import subprocess

import pytest

import goplus
import score as sc
import verdict

OLD = (sc._time.time() - 4 * 365 * 86400) * 1000
CHAINS = ("solana", "ethereum", "bsc", "polygon", "arbitrum", "optimism", "base", "avalanche")
# Shares as GoPlus sends them (fractions). Each of these spreads leaves the supply in a few hands.
FEW_HANDS = {
    "one wallet with 63%, ten with 87%": [.63, .12, .04, .02, .02, .01, .01, .01, .005, .005],
    "ten wallets with 87%, none above 9%": [.09, .09, .09, .09, .09, .09, .09, .08, .08, .08],
    "two wallets with 45% and 40%": [.45, .40],
    "one wallet with 49%": [.49, .01],
    "one wallet with 100%": [1.0],
}
BINANCE = "0xf977814e90da44bfa03b6295a0616a897441acec"


def _address(chain: str, i: int) -> str:
    return f"{'ABCDEFGHJKLMNPQRSTUVWXYZ'[i]}" * 40 if chain == "solana" else f"0x{i + 1:040x}"


def _rows(chain, shares, **extra):
    return [{"account" if chain == "solana" else "address": _address(chain, i), "percent": str(s), "is_locked": 0,
             **({} if chain == "solana" else {"is_contract": 0}), **extra} for i, s in enumerate(shares)]


def _report(chain, rows, *, established=True, address=None):
    """A token without any other warning sign, so that only its holders can raise the score."""
    holders = goplus._holder_summary(rows, set())
    market = {"found": True, "liquidity_usd": 40_000_000 if established else 120_000, "volume_h24": 9_000_000 if established else 60_000,
              "market_cap": 900_000_000 if established else 700_000, "pair_created_at": OLD, "pair_count": 30, "dead_pair_count": 0,
              "price_change_h1": 0.1, "price_change_h24": 0.4, "txns_h1_buys": 40, "txns_h1_sells": 38, "has_socials": True}
    common = {"found": True, "holder_count": 700_000 if established else 900, "lp_locked_percent": 99.0, "lp_top_unlocked_percent": 0.0, **holders}
    authority = {"found": True, "mint_authority_renounced": True, "freeze_authority_renounced": True}
    ok = lambda data: {"status": "ok", "data": data}
    tools = {"dexscreener": ok(market), "sell_test": ok({"found": True, "verdict": "sellable", "tested": 3, "rejected": 0})}
    if chain == "solana":
        tools |= {"helius": ok(authority), "goplus_solana": ok({**common, "permanent_delegate": False, "non_transferable": False})}
    else:
        tools |= {"goplus": ok({**common, **authority, "is_honeypot": False, "owner_renounced": True, "hidden_owner": False, "is_open_source": True,
                                "can_take_back_ownership": False, "owner_change_balance": False, "transfer_pausable": False})}
    candidate = {"claim_type": "contract_address", "chain": chain, "contract_address": address or _address(chain, 23), "tool_results": tools}
    result = sc.score_candidate(candidate).to_dict()
    return verdict.finish({**candidate, "score": {**result, "copy_checked": True}})


@pytest.mark.parametrize("established", [True, False], ids=["old and widely held", "small"])
@pytest.mark.parametrize("spread", FEW_HANDS)
@pytest.mark.parametrize("chain", CHAINS)
def test_a_few_wallets_with_most_of_the_supply_are_never_low_risk(chain, spread, established):
    score = _report(chain, _rows(chain, FEW_HANDS[spread]), established=established)["score"]
    assert score["risk_score"] >= 16 and score["verdict"]["band"] not in ("low", "incomplete", "unscored"), (score["risk_score"], score["reasons"])
    assert any("of supply" in r and "(+" in r for r in score["reasons"])


@pytest.mark.parametrize("chain", CHAINS)
def test_a_widely_spread_token_is_not_flagged(chain):
    score = _report(chain, _rows(chain, [.02] * 10))["score"]
    assert score["risk_score"] == 0 and score["verdict"]["band"] == "low"


def test_more_concentration_never_scores_lower():
    scores = [_report("solana", _rows("solana", [share / 100, .05, .05]))["score"]["risk_score"] for share in range(5, 90, 5)]
    assert scores == sorted(scores) and scores[-1] == sc.WEIGHT_HOLDER_CONCENTRATION + sc.WEIGHT_MAJORITY_WALLET


def test_one_owner_with_several_accounts_is_one_wallet():
    rows = _rows("solana", [.30, .33, .01])
    rows[1]["account"] = rows[0]["account"]
    assert goplus._holder_summary(rows, set())["largest_unlabelled_percent"] == 63.0


@pytest.mark.parametrize("chain", CHAINS)
def test_unknown_holders_are_not_called_low_risk(chain):
    """GoPlus sometimes knows how many holders there are, but not how much the largest ones have."""
    score = _report(chain, [])["score"]
    assert score["risk_score"] == 0 and score["verdict"] == {"band": "incomplete", "label": "Incomplete", "open": ["holders"]}
    assert "holders" in score["questions"]["missing"]


def test_contracts_that_hold_most_of_the_supply_are_said_and_never_low():
    """Live: ASTER's wallets hold 4%, because several contracts hold the rest."""
    rows = _rows("ethereum", [.35, .28, .02])
    rows[0]["is_contract"] = rows[1]["is_contract"] = 1
    score = _report("ethereum", rows)["score"]
    assert score["verdict"]["band"] == "incomplete" and any("contracts hold 63% of supply" in r for r in score["reasons"])
    rows[0]["is_locked"] = 1                         # a lock that GoPlus recognises answers the question
    assert _report("ethereum", rows)["score"]["verdict"]["band"] == "low"


@pytest.mark.parametrize("chain", CHAINS)
def test_holders_are_shown_even_when_no_market_and_no_authority_data_exist(chain):
    """Live: one wallet held 100% of ALFW, and the page said "No source knows this address"."""
    tools = {"dexscreener": {"status": "ok", "data": {"found": False}}}
    key = "goplus_solana" if chain == "solana" else "goplus"
    if chain == "solana":
        tools["helius"] = {"status": "ok", "data": {"found": False}}

    def report(holders):
        tools[key] = {"status": "ok", "data": holders}
        candidate = {"claim_type": "contract_address", "chain": chain, "contract_address": _address(chain, 23), "tool_results": tools}
        return verdict.finish({**candidate, "score": sc.score_candidate(candidate).to_dict()})["score"]
    known = report({"found": True, "holder_count": 12, "mint_authority_renounced": None, "freeze_authority_renounced": None,
                    **goplus._holder_summary(_rows(chain, [1.0]), set())})
    assert known["data_completeness"] == "partial" and known["verdict"]["band"] == "elevated" and known["risk_score"] >= 35
    assert report({"found": False})["data_completeness"] == "none"            # nothing is known: that stays "Nothing found"


def test_a_published_exchange_wallet_is_not_one_owner():
    rows = _rows("ethereum", [.55, .02])
    rows[0]["address"] = BINANCE
    score = _report("ethereum", rows)["score"]
    assert score["risk_score"] == 0 and any("exchange wallets (Binance)" in r for r in score["reasons"])


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_the_report_shows_it_as_a_warning():
    findings = pathlib.Path(__file__).resolve().parent.parent / "frontend" / "src" / "components" / "findings.js"
    out = {}
    for chain in ("solana", "base"):
        scored = _report(chain, _rows(chain, FEW_HANDS["ten wallets with 87%, none above 9%"]))
        code = f"""import {{ buildReport }} from '{findings.as_uri()}'
const c = {json.dumps(scored)}
console.log(JSON.stringify(buildReport(c, c.tool_results.dexscreener.data).rows.find((r) => r.id === 'holders')))"""
        run = subprocess.run(["node", "--input-type=module", "-e", code], capture_output=True, text=True, timeout=30)
        assert run.returncode == 0, run.stderr
        out[chain] = json.loads(run.stdout)
    assert all(r["status"] == "bad" and r["points"] == sc.WEIGHT_HOLDER_CONCENTRATION and "87%" in r["answer"] for r in out.values()), out
