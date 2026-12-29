"""Seethru's own sell simulation: reading node replies, the verdict rules, and how the score uses it."""
import pytest

import orchestrate as orch
import score as sc
import sell_test as st
from test_backend_score import _cand, _dex, _tr

TOKEN, POOL, CREATOR = ("0x" + c * 40 for c in "abc")
HOLDERS = ["0x" + f"{i:x}" * 40 for i in range(1, 8)]
OK = {"result": "0x" + "0" * 63 + "1"}
REVERT = {"error": {"code": 3, "message": "execution reverted: not allowed"}}


@pytest.fixture
def node(monkeypatch):
    seen = {"sales": []}

    def install(sale_reply, balance=10_000):
        def calls(url, batch):
            if batch[0]["data"].startswith(st._BALANCE_OF):
                return [{"result": hex(balance)} for _ in batch]
            seen["sales"] = batch
            return [sale_reply(i) for i in range(len(batch))]
        monkeypatch.setattr(st, "_calls", calls)
        return seen
    return install


def run(holders=HOLDERS, pools=(POOL,), chain="ethereum"):
    return st.simulate_sales(chain, TOKEN, list(holders), list(pools), {CREATOR})


@pytest.mark.parametrize("reply,expected", [
    (OK, True), ({"result": "0x"}, True), ({"result": "0x" + "0" * 64}, False), (REVERT, False),
    ({"error": {"code": -32000, "message": "execution reverted"}}, False), ({"error": {"code": -32005, "message": "rate limit"}}, None),
    ({"error": "header not found"}, None), ({}, None), ({"result": None}, None), ({"result": "0xzz"}, None)])
def test_reading_one_reply(reply, expected):
    assert st._outcome(reply) is expected


def test_verdicts(node):
    node(lambda i: REVERT)
    assert run() == {"found": True, "verdict": "blocked", "tested": 6, "rejected": 6, "sales": [{"holder": h, "ok": False} for h in HOLDERS[:6]]}
    node(lambda i: OK)
    assert run()["verdict"] == "sellable"
    node(lambda i: REVERT if i == 0 else OK)
    assert run()["verdict"] == "mixed"


def test_each_holder_keeps_their_own_result(node):
    """The report draws one lane per holder, so a result must not move to another wallet when one could not be tested."""
    node(lambda i: [REVERT, {}, OK, OK, OK, OK][i])
    out = run()
    assert [s["ok"] for s in out["sales"]] == [False, None, True, True, True, True] and [s["holder"] for s in out["sales"]] == HOLDERS[:6]
    assert (out["tested"], out["rejected"], out["verdict"]) == (5, 1, "mixed")


def test_a_busy_node_or_too_little_data_is_unknown_never_a_verdict(node):
    node(lambda i: {"error": {"code": -32005, "message": "limit exceeded"}})
    assert run()["verdict"] == "unknown"
    node(lambda i: REVERT if i == 0 else {})
    assert run()["verdict"] == "unknown", "one rejected wallet may simply be blacklisted"
    node(lambda i: REVERT)
    assert run(holders=HOLDERS[:1])["verdict"] == "unknown" and run(pools=())["verdict"] == "unknown" and run(chain="solana")["verdict"] == "unknown"
    node(lambda i: REVERT, balance=0)
    assert run()["verdict"] == "unknown"


def test_creator_pool_and_token_are_never_the_tested_sellers(node):
    seen = node(lambda i: OK)
    run(holders=[CREATOR, POOL, TOKEN, *HOLDERS[:3]])
    assert [c["from"] for c in seen["sales"]] == HOLDERS[:3]
    assert all(c["to"] == TOKEN and c["data"].startswith("0xa9059cbb" + st._word(POOL)) and int(c["data"][-64:], 16) == 100 for c in seen["sales"])


def test_only_read_only_calls_are_ever_made(monkeypatch):
    bodies = []

    class R:
        def raise_for_status(self): ...
        def json(self): return [{"id": 0, **OK}]
    monkeypatch.setattr(st.requests, "post", lambda url, json, timeout: bodies.append(json) or R())
    st._calls("https://node.example", [{"to": TOKEN, "data": "0x"}])
    assert [c["method"] for c in bodies[0]] == ["eth_call"]


def _score(verdict, rejected, honeypot):
    return sc.score_candidate(_cand({"dexscreener": _dex(), "goplus": _tr(found=True, mint_authority_renounced=True, freeze_authority_renounced=True, is_honeypot=honeypot),
                                     "sell_test": _tr(found=True, verdict=verdict, tested=6, rejected=rejected)}, chain="ethereum"))


def test_score_uses_the_test():
    for honeypot in (False, None, True):
        r = _score("blocked", 6, honeypot)
        assert r.risk_score == sc.UNSELLABLE_FLOOR and r.to_dict()["unsellable"]
    disputed = _score("sellable", 0, True)           # live: GoPlus called SAND a honeypot
    assert disputed.risk_score == sc.WEIGHT_HONEYPOT_DISPUTED and "unsellable" not in disputed.to_dict()
    assert _score("sellable", 0, False).risk_score == 0 and _score("mixed", 1, False).risk_score == 0
    assert _score("unknown", 0, True).risk_score >= sc.UNSELLABLE_FLOOR, "without a test the scanner's flag stands"


def test_orchestration_runs_it_after_goplus_and_survives_an_outage(monkeypatch):
    sec = {"found": True, "holder_sample": HOLDERS, "pools": [POOL], "creator_address": CREATOR, "owner_address": None}
    monkeypatch.setattr(orch, "call_dexscreener", lambda *a: {"found": False})
    monkeypatch.setattr(orch, "call_goplus", lambda *a: sec)
    got = {}
    monkeypatch.setattr(orch, "simulate_sales", lambda chain, token, holders, pools, exclude: got.update(exclude=exclude) or {"found": True, "verdict": "sellable", "tested": 6, "rejected": 0})
    cand = {"claim_type": "contract_address", "contract_address": TOKEN, "chain": "ethereum"}
    assert orch.orchestrate_candidate(cand).tool_results["sell_test"].data["verdict"] == "sellable" and got["exclude"] == {CREATOR}
    orch._TOOL_CACHE.clear()

    def down(*a):
        raise orch.requests.ConnectionError("x")
    monkeypatch.setattr(orch, "simulate_sales", down)
    out = orch.orchestrate_candidate(cand)
    assert out.tool_results["sell_test"].status == "unavailable" and out.tool_results["goplus"].status == "ok"
