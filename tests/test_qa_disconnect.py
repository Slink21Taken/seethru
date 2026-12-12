"""
End-to-end: a browser tab that closes / cancels mid-scan must stop the server doing work.
Runs the real ASGI app under a real uvicorn on a loopback port and drops a raw TCP connection (the
earlier coverage was a unit test of the helper only). Offline: providers are faked.
"""

import socket
import threading
import time
import urllib.parse

import pytest
import uvicorn

import orchestrate as orch

ADDRS = ["DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263", "EKpQGSJtjMFqKZ9KQanSqYXRcF8fBopzLHYxdM65zcjm",
         "So11111111111111111111111111111111111111112", "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",
         "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB", "BonkUg9t46HnxF4erZzmnB4Ae6oEcDS4V66zqUoUhwWY"]


@pytest.fixture
def live_server(app_module, monkeypatch):
    calls = {"orch": [], "llm": 0}

    def fake_orch(candidate, **kw):
        calls["orch"].append(candidate["contract_address"])
        time.sleep(0.4)
        tr = {"dexscreener": orch.ToolResult("dexscreener", "ok", {"found": True, "liquidity_usd": 9e6, "pair_count": 1,
                                                                    "base_token_symbol": "T"}, attempts=1)}
        return orch.OrchestrationResult(candidate=candidate, tool_results=tr, events=[])

    def fake_llm(messages):
        calls["llm"] += 1
        return "summary"

    monkeypatch.setattr(app_module, "orchestrate_candidate", fake_orch)
    monkeypatch.setattr(app_module, "groq_llm_call_fn", fake_llm)
    monkeypatch.setattr(app_module, "news_context_for_term", lambda t: None)
    monkeypatch.setattr(app_module, "CANDIDATE_CONCURRENCY", 1)
    monkeypatch.setattr(app_module, "_feed_status", lambda: {"fresh": False, "message": "off"})
    monkeypatch.setattr(app_module, "search_dexscreener_by_ticker", lambda term: {
        "found": True, "candidates": [{"contract_address": a, "ticker": "FOO", "name": "Foo", "chain": "solana",
                                       "liquidity_usd": 10, "volume_h24": 0, "exact_match": True, "socials": []} for a in ADDRS]})
    monkeypatch.setattr(app_module, "MAX_TICKER_SEARCH_RESULTS", 6)

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app_module.app, host="127.0.0.1", port=port, log_level="warning"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    assert server.started
    yield port, calls
    server.should_exit = True
    t.join(timeout=5)


def _open(port, query):
    s = socket.create_connection(("127.0.0.1", port), timeout=10)
    s.sendall(f"GET /scan/token/stream?query={urllib.parse.quote(query)} HTTP/1.1\r\nHost: x\r\n\r\n".encode())
    return s


def _read_until(s, marker: bytes, timeout=10.0) -> bytes:
    buf, t0 = b"", time.time()
    while marker not in buf and time.time() - t0 < timeout:
        buf += s.recv(4096)
    return buf


def test_client_disconnect_stops_remaining_candidates_and_the_summary(live_server):
    port, calls = live_server
    s = _open(port, "$FOO")
    assert b"event: candidate" in _read_until(s, b"event: candidate")
    s.close()                                  # the user pressed Cancel / closed the tab
    time.sleep(3.0)                            # a full scan would take 6 x 0.4s = 2.4s plus the summary
    assert len(calls["orch"]) < 6, f"server kept scanning after disconnect: {len(calls['orch'])} candidates"
    assert calls["llm"] == 0, "server still wrote an LLM summary for a client that left"


def test_completed_scan_runs_everything(live_server):
    """Control: the same scan, left alone, does all the work (so the test above is not vacuous)."""
    port, calls = live_server
    s = _open(port, "$FOO")
    buf = _read_until(s, b"event: done", timeout=20)
    s.close()
    assert b"event: done" in buf and len(calls["orch"]) == 6 and calls["llm"] == 1
