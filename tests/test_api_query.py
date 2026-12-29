"""HTTP tests for the token / news / Ask pipelines: routing, SSE ordering, concurrency, isolation, sanitization."""

import json
import time

import pytest

import orchestrate as orch
from backend_helpers import make_payload, make_story

SOL = "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263"
WIF = "EKpQGSJtjMFqKZ9KQanSqYXRcF8fBopzLHYxdM65zcjm"
SIB = "So11111111111111111111111111111111111111112"
EVM = "0x6982508145454Ce325dDbE47a25d4ec3d2311933"
STALE = {"fresh": False, "last_ingested_at": "2026-10-21T15:49:59+00:00", "age_hours": 1096.0,
         "message": "The Telegram channel feed is offline (newest message was ingested 46 days ago)."}
FRESH = {"fresh": True, "last_ingested_at": "2026-12-06T08:00:00+00:00", "age_hours": 1.0, "message": ""}


def ok_result(candidate, symbol="BONK", delay=0.0):
    if delay:
        time.sleep(delay)
    tr = {
        "dexscreener": orch.ToolResult("dexscreener", "ok", {
            "found": True, "liquidity_usd": 200_000, "pair_created_at": int(time.time() * 1000) - 40 * 86400_000,
            "pair_count": 2, "dead_pair_count": 0, "buys_h1": 50, "sells_h1": 40, "price_change_h1": 1.0,
            "price_change_h6": 2.0, "profile_claimed": True, "socials": [], "websites": ["https://a"],
            "base_token_symbol": symbol, "base_token_name": symbol.title()}, attempts=1),
        "helius": orch.ToolResult("helius", "ok", {"found": True, "mint_authority_renounced": True,
                                                    "freeze_authority_renounced": True}, attempts=1),
    }
    return orch.OrchestrationResult(candidate=candidate, tool_results=tr, events=[])


@pytest.fixture
def pipe(app_module, monkeypatch):
    """Fake orchestrate + LLM + feed so pipeline tests are deterministic and offline."""
    state = {"orch_calls": [], "delays": {}, "raise_for": set()}

    def fake_orch(candidate, **kw):
        addr = candidate.get("contract_address")
        state["orch_calls"].append(addr)
        if addr in state["raise_for"]:
            raise RuntimeError("boom https://h/?api-key=SECRETKEY123")
        return ok_result(candidate, symbol=candidate.get("ticker") or "BONK", delay=state["delays"].get(addr, 0))

    monkeypatch.setattr(app_module, "orchestrate_candidate", fake_orch)
    monkeypatch.setattr(app_module, "groq_llm_call_fn", lambda m: "Summary: checked, data verified.")
    monkeypatch.setattr(app_module, "_feed_status", lambda: STALE)
    monkeypatch.setattr(app_module, "_resolve_chain_for_pasted_evm",
                        lambda c: {**c, "chain": "base"} if c.get("chain_guess") == "evm" else c)
    state["search"] = {}

    def fake_search(term):
        state["search_terms"] = state.get("search_terms", []) + [term]
        return state["search"].get(term.strip().lstrip("$").upper(), {"found": False, "candidates": []})
    monkeypatch.setattr(app_module, "search_dexscreener_by_ticker", fake_search)
    return state


def cands(*triples):
    return {"found": True, "candidates": [
        {"contract_address": a, "ticker": t, "name": t, "chain": ch, "liquidity_usd": 1000, "exact_match": True,
         "socials": []} for a, t, ch in triples]}


def run(client, sse, url, **params):
    r = client.get(url, params=params)
    assert r.status_code == 200, r.text
    return r, sse(r.text)


def names(events):
    return [e for e, _ in events if e != "comment"]


# --------------------------------------------------------------------- token flow

def test_token_address_stream_order_and_done_shape(client, sse, pipe):
    r, ev = run(client, sse, "/scan/token/stream", query=SOL)
    assert names(ev) == ["stage", "stage", "stage", "candidate", "stage", "stage", "stage", "done"]
    steps = [(d["step"], d["status"]) for e, d in ev if e == "stage"]
    assert steps[0] == ("retrieve", "running") and ("orchestrate", "running") in steps and steps[-1] == ("synthesize", "done")
    cand = next(d for e, d in ev if e == "candidate")
    assert {"index", "total", "label", "candidate"} <= set(cand)
    c = cand["candidate"]
    assert c["score"]["data_completeness"] == "complete"
    # H3: the fixture has no holder, pool or sell data, so the report must not call itself verified
    assert c["score"]["verification"] == "partially_verified" and c["score"]["questions"]["answered"] < c["score"]["questions"]["total"] == 9
    assert c["ticker"] == "BONK" and c["ticker_source"] == "onchain_symbol"   # pasted address gets the on-chain symbol
    done = ev[-1][1]
    assert {"answer", "warnings", "candidates"} <= set(done) and done["ok"] is True and len(done["candidates"]) == 1
    assert done["summary_source"] == "llm" and done["channel_feed"]["fresh"] is False


def test_pasted_evm_address_chain_is_resolved(client, sse, pipe):
    _, ev = run(client, sse, "/scan/token/stream", query=f"check {EVM}")
    c = next(d for e, d in ev if e == "candidate")["candidate"]
    assert c["chain"] == "base"


def test_ticker_query_uses_search_not_dbs_unrelated_rows(client, sse, pipe):
    pipe["search"]["PEPE"] = cands((WIF, "PEPE", "ethereum"))
    _, ev = run(client, sse, "/scan/token/stream", query="what do you know about PEPE")
    assert pipe["search_terms"] == ["PEPE"]
    assert ev[-1][1]["candidates"][0]["ticker"] == "PEPE"


def test_unknown_ticker_gives_clear_message_not_an_error(client, sse, pipe):
    _, ev = run(client, sse, "/scan/token/stream", query="$NOSUCHCOIN")
    done = ev[-1][1]
    assert done["candidates"] == [] and "NOSUCHCOIN" in done["answer"] and done["ok"] is True
    assert "error" not in names(ev)


def test_token_mode_with_nothing_recognisable_gives_token_help_not_feed_jargon(client, sse, pipe):
    """QA: Token check must not answer garbage with "the Telegram channel feed is offline ... 46 days ago"."""
    _, ev = run(client, sse, "/scan/token/stream", query="paste a contract address to check")
    done = ev[-1][1]
    assert "Telegram" not in done["answer"] and "offline" not in done["answer"]
    assert "contract address" in done["answer"] and "ticker" in done["answer"]
    assert done["candidates"] == [] and done["channel_feed"]["fresh"] is False   # feed health is still reported as data


def test_candidates_run_concurrently_and_stream_as_they_finish(client, sse, pipe):
    pipe["search"]["FOO"] = cands((SOL, "FOO", "solana"), (WIF, "FOO1", "solana"), (SIB, "FOO2", "solana"))
    pipe["delays"] = {SOL: 0.6, WIF: 0.05, SIB: 0.25}
    t = time.monotonic()
    _, ev = run(client, sse, "/scan/token/stream", query="$FOO")
    elapsed = time.monotonic() - t
    order = [d["index"] for e, d in ev if e == "candidate"]
    assert order == [1, 2, 0]                                   # completion order, not input order
    assert elapsed < 0.9, f"sequential? {elapsed:.2f}s"
    assert [c["contract_address"] for c in ev[-1][1]["candidates"]] == [SOL, WIF, SIB]   # final list keeps input order
    assert all(d["total"] == 3 for e, d in ev if e == "candidate")


def test_bounded_concurrency(client, sse, pipe, app_module, monkeypatch):
    monkeypatch.setattr(app_module, "CANDIDATE_CONCURRENCY", 1)
    pipe["search"]["FOO"] = cands((SOL, "FOO", "solana"), (WIF, "FOO", "solana"))
    pipe["delays"] = {SOL: 0.2, WIF: 0.2}
    t = time.monotonic()
    run(client, sse, "/scan/token/stream", query="$FOO")
    assert time.monotonic() - t >= 0.38


def test_one_failing_candidate_is_isolated_and_sanitized(client, sse, pipe):
    pipe["search"]["FOO"] = cands((SOL, "FOO", "solana"), (WIF, "FOO", "solana"), (SIB, "FOO", "solana"))
    pipe["raise_for"] = {WIF}
    r, ev = run(client, sse, "/scan/token/stream", query="$FOO")
    cands_ev = [d for e, d in ev if e == "candidate"]
    assert len(cands_ev) == 3 and "error" not in names(ev)         # a frontend closes the stream on `error`
    bad = next(d["candidate"] for d in cands_ev if d["candidate"]["contract_address"] == WIF)
    assert bad["score"]["risk_score"] is None and bad["score"]["verification"] == "unverified"
    assert bad["score"]["data_completeness"] == "none"
    assert "SECRETKEY123" not in r.text and "boom" not in r.text
    assert ev[-1][0] == "done" and ev[-1][1]["ok"] is True and len(ev[-1][1]["candidates"]) == 3


def test_hung_candidate_times_out_but_scan_completes(client, sse, pipe, app_module, monkeypatch):
    monkeypatch.setattr(app_module, "CANDIDATE_TIMEOUT_SECONDS", 0.15)
    pipe["search"]["FOO"] = cands((SOL, "FOO", "solana"), (WIF, "FOO", "solana"))
    pipe["delays"] = {SOL: 1.0}
    _, ev = run(client, sse, "/scan/token/stream", query="$FOO")
    by_addr = {c["contract_address"]: c for c in ev[-1][1]["candidates"]}
    assert by_addr[SOL]["score"]["verification"] == "unverified" and by_addr[WIF]["score"]["verification"] == "partially_verified"


def test_llm_failure_still_delivers_done_with_candidates(client, sse, pipe, app_module, monkeypatch):
    """Regression: synthesize errors used to emit `error` and return WITHOUT `done`, dropping scored candidates."""
    def down(m):
        raise RuntimeError("429 ?api-key=SECRETKEY123")
    monkeypatch.setattr(app_module, "groq_llm_call_fn", down)
    r, ev = run(client, sse, "/scan/token/stream", query=SOL)
    done = ev[-1]
    assert done[0] == "done" and done[1]["summary_source"] == "deterministic" and len(done[1]["candidates"]) == 1
    assert "error" not in names(ev) and "SECRETKEY123" not in r.text
    assert any("unavailable" in w for w in done[1]["warnings"])


def test_retrieval_failure_is_sanitized_error_then_done(client, sse, pipe, app_module, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("sqlite password=hunter2")
    monkeypatch.setattr(app_module, "_retrieve_rows", boom)
    r, ev = run(client, sse, "/scan/token/stream", query="what is being called")
    assert "error" in names(ev) and names(ev)[-1] == "done" and ev[-1][1]["ok"] is False
    assert "hunter2" not in r.text


def test_keepalive_during_slow_candidate(client, sse, pipe, app_module, monkeypatch):
    monkeypatch.setattr(app_module, "KEEPALIVE_SECONDS", 0.05)
    pipe["delays"] = {SOL: 0.4}
    r, ev = run(client, sse, "/scan/token/stream", query=SOL)
    assert r.text.count(": keepalive") >= 2 and ev[-1][0] == "done"


# ---------------------------------------------------------------- news_context

def _story_about(term):
    return make_story(7, headline=f"{term} surges as exchanges list it", summary=f"{term} trading volume jumps.",
                      tickers=[term])


def test_news_context_attached_with_contract_shape(client, sse, pipe, patch_aggregator):
    stories = [_story_about("BONK"), make_story(8, headline="BONK again", tickers=["BONK"]),
               make_story(9, headline="More BONK", tickers=["BONK"]), make_story(10, headline="BONK 4", tickers=["BONK"]),
               make_story(11, headline="Unrelated", tickers=["BTC"])]
    calls = patch_aggregator(make_payload(stories))
    _, ev = run(client, sse, "/scan/token/stream", query=SOL)
    ctx = next(d for e, d in ev if e == "candidate")["candidate"]["news_context"]
    assert set(ctx) == {"story_count", "outlet_count", "stories"}
    assert ctx["story_count"] == 4 and ctx["outlet_count"] == 2 and len(ctx["stories"]) == 3     # max 3
    assert set(ctx["stories"][0]) == {"id", "headline", "url", "source_count", "outlets", "via_google", "published_at", "sentiment"}
    assert calls and calls[0]["query"] == "BONK" and calls[0]["max_stories"] == 5


def test_news_context_omitted_when_nothing_relevant_or_aggregator_down(client, sse, pipe, patch_aggregator):
    patch_aggregator(make_payload([make_story(1, headline="Sample story (stub)", tickers=["ETH"])]))
    _, ev = run(client, sse, "/scan/token/stream", query=SOL)
    assert "news_context" not in next(d for e, d in ev if e == "candidate")["candidate"]
    patch_aggregator(raises=RuntimeError("down"))
    import news_service
    news_service._NEWS_CONTEXT_CACHE.clear()
    _, ev = run(client, sse, "/scan/token/stream", query=SOL)
    assert ev[-1][0] == "done" and "news_context" not in ev[-1][1]["candidates"][0]


def test_news_context_never_slows_the_scan_and_can_be_fetched_afterwards(client, sse, pipe, monkeypatch):
    import news_aggregator
    lookups = []

    def slow(*a, **k):
        lookups.append(a or k)
        time.sleep(1.2)
        return make_payload([_story_about("BONK")])
    monkeypatch.setattr(news_aggregator, "aggregate_news", slow)
    t = time.monotonic()
    _, ev = run(client, sse, "/scan/token/stream", query=SOL)
    assert time.monotonic() - t < 0.9
    first = next(d for e, d in ev if e == "candidate")["candidate"]
    assert "news_context" not in first and first["news_pending"] == "BONK"
    late = client.get("/news/context", params={"term": first["news_pending"]})
    assert late.status_code == 200 and late.json()["news_context"]["stories"][0]["headline"].startswith("BONK surges")
    assert len(lookups) == 1, "the page must join the lookup that the report started, not start another"
    _, again = run(client, sse, "/scan/token/stream", query=SOL)
    second = next(d for e, d in again if e == "candidate")["candidate"]
    assert second["news_context"]["story_count"] == 1 and "news_pending" not in second


def test_news_context_endpoint_nothing_found_bad_input_and_timeout(client, app_module, monkeypatch):
    monkeypatch.setattr(app_module, "news_context_for_term", lambda t: None)
    assert client.get("/news/context", params={"term": "ZZZ"}).json() == {"term": "ZZZ", "news_context": None}
    assert client.get("/news/context").status_code == 422
    assert client.get("/news/context", params={"term": "x" * 41}).status_code == 422
    monkeypatch.setattr(app_module, "NEWS_CONTEXT_LATE_SECONDS", 0.05)
    monkeypatch.setattr(app_module, "news_context_for_term", lambda t: time.sleep(0.3))
    assert client.get("/news/context", params={"term": "ZZZ"}).status_code == 504


def test_news_context_endpoint_is_rate_limited_like_other_lookups():
    import prod
    assert prod.classify("/news/context") == "expensive"


# --------------------------------------------------------------------- Ask routing

def test_ask_news_question_routes_to_briefing(client, sse, pipe, patch_aggregator):
    calls = patch_aggregator(make_payload([make_story(1, headline="Digital euro pilot expands")]))
    r, ev = run(client, sse, "/query/stream", query="any news on the digital euro")
    assert pipe["orch_calls"] == []                                   # no token pipeline
    assert calls[0]["query"] == "digital euro"
    done = ev[-1][1]
    assert {"answer", "warnings", "candidates"} <= set(done) and done["candidates"] == []   # legacy shape
    assert done["stories"] and done["briefing"]["key_points"]                              # additive fields
    assert "Digital euro pilot expands" in done["answer"] and "story00001" not in done["answer"]
    assert {"stories", "briefing"} <= set(names(ev))


def test_ask_news_topic_without_hits_falls_back_to_general_with_note(client, sse, pipe, patch_aggregator):
    calls = patch_aggregator(per_query=lambda q: make_payload([] if q else [make_story(1)]))
    _, ev = run(client, sse, "/query/stream", query="news on the zorblax protocol")
    assert [c["query"] for c in calls] == ["zorblax protocol", None]
    done = ev[-1][1]
    assert "No stories matched" in done["answer"] and done["stories"]


def test_ask_ticker_routes_to_token_pipeline(client, sse, pipe, patch_aggregator):
    patch_aggregator()
    pipe["search"]["PEPE"] = cands((SOL, "PEPE", "ethereum"))
    _, ev = run(client, sse, "/query/stream", query="PEPE")
    assert pipe["search_terms"] == ["PEPE"] and ev[-1][1]["candidates"][0]["ticker"] == "PEPE"
    assert "stories" not in ev[-1][1]


def test_ask_address_routes_to_token_pipeline(client, sse, pipe):
    _, ev = run(client, sse, "/query/stream", query=f"is {SOL} ok?")
    assert pipe["orch_calls"] == [SOL]


def test_ask_general_with_stale_feed_says_offline_and_shows_live_news(client, sse, pipe, patch_aggregator):
    patch_aggregator()
    _, ev = run(client, sse, "/query/stream", query="what’s being called in the last hour")
    done = ev[-1][1]
    assert "channel feed is offline" in done["answer"] and "no news found" not in done["answer"].lower()
    assert "paste its contract address" in done["answer"]
    assert done["stories"] and done["channel_feed"]["fresh"] is False


def test_ask_general_with_fresh_feed_uses_legacy_db_flow(client, sse, pipe, app_module, monkeypatch, patch_aggregator):
    patch_aggregator()
    monkeypatch.setattr(app_module, "_feed_status", lambda: FRESH)

    class Row:
        claim_type, ticker, contract_address, chain = "contract_address", "ROWTOK", SOL, "solana"
        confidence, summary, source, message_timestamp = 0.9, "call", "tg", "2026-12-06T07:00:00Z"

    class Res:
        candidates = [Row()]
    monkeypatch.setattr(app_module, "_retrieve_rows", lambda mode, q, store: Res())
    _, ev = run(client, sse, "/query/stream", query="what’s being called in the last hour")
    assert pipe["orch_calls"] == [SOL] and ev[-1][1]["candidates"][0]["ticker"] == "ROWTOK"


def test_address_less_db_row_is_resolved_via_ticker_search(app_module, pipe):
    pipe["search"]["WIFX"] = cands((WIF, "WIFX", "solana"))
    out = app_module._resolve_address_less([{"claim_type": "contract_address", "ticker": "WIFX",
                                             "contract_address": None, "chain": None, "summary": "call"}])
    assert out[0]["contract_address"] == WIF and "not confirmed" in out[0]["summary"]
    unresolved = app_module._resolve_address_less([{"claim_type": "contract_address", "ticker": "NOPE",
                                                    "contract_address": None}])
    assert unresolved[0]["contract_address"] is None


def test_legacy_news_mode_with_stale_feed_returns_live_briefing(client, sse, pipe, patch_aggregator):
    patch_aggregator()
    _, ev = run(client, sse, "/scan/news/stream", query="any news on the digital euro")
    done = ev[-1][1]
    assert "channel feed is offline" in done["answer"] and done["stories"] and done["candidates"] == []


# ------------------------------------------------------- non-streaming + validation

def test_post_endpoints_keep_response_shape(client, pipe, patch_aggregator):
    patch_aggregator()
    pipe["search"]["PEPE"] = cands((SOL, "PEPE", "ethereum"))
    for path, q in (("/scan/token", SOL), ("/query", "PEPE"), ("/scan/news", "bitcoin etf")):
        r = client.post(path, json={"query": q})
        assert r.status_code == 200, (path, r.text)
        body = r.json()
        assert {"answer", "warnings", "candidates"} <= set(body), path


@pytest.mark.parametrize("body", [{"query": ""}, {"query": "   "}, {"query": "​‍"}, {"query": "x" * 501},
                                  {}, {"query": 5}])
def test_post_validation_422(client, body):
    assert client.post("/query", json=body).status_code == 422


def test_get_stream_validation_422(client):
    for url in ("/query/stream", "/scan/token/stream?query=", "/scan/news/stream?query=" + "x" * 501,
                "/query/stream?query=%E2%80%8B%E2%80%8B"):
        assert client.get(url).status_code == 422, url


def test_weird_unicode_query_is_handled(client, sse, pipe, patch_aggregator):
    patch_aggregator()
    r = client.get("/query/stream", params={"query": "any news on \U0001F680 the digital euro \x00‮"})
    assert r.status_code == 200 and sse(r.text)[-1][0] == "done"


def test_feed_param_bounds_and_health(client):
    assert client.get("/feed", params={"limit": 0}).status_code == 422
    assert client.get("/feed", params={"hours": 100000}).status_code == 422
    h = client.get("/health").json()
    assert h["status"] == "ok"


def test_unhandled_error_returns_generic_500(client, app_module, monkeypatch):
    monkeypatch.setattr(app_module, "_feed_status", lambda: (_ for _ in ()).throw(KeyError("secret=1")))
    r = client.get("/health")
    assert r.status_code in (200, 500) and "secret" not in r.text


def test_client_disconnect_stops_work_before_synthesis(app_module, pipe, monkeypatch):
    """Live finding: after the client left, the scan still ran the LLM synthesis (wasted quota)."""
    import asyncio
    llm_calls = []
    monkeypatch.setattr(app_module, "groq_llm_call_fn", lambda m: llm_calls.append(1) or "x")

    class Req:
        def __init__(self):
            self.n = 0

        async def is_disconnected(self):
            self.n += 1
            return self.n >= 2          # client present for the first check, gone afterwards

    async def scenario():
        seen = []
        with pytest.raises(app_module.ClientGone):
            async for ev, data in app_module._events(SOL, "token", Req()):
                seen.append(ev)
        return seen

    seen = asyncio.run(scenario())
    assert not llm_calls and "done" not in seen
