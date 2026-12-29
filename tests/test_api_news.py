"""HTTP contract tests for the news endpoints: /news/briefing, /news/briefing/stream, /sources."""

import json
import time

import pytest

from backend_helpers import make_payload, make_story


def test_briefing_returns_aggregate_payload_with_null_briefing(client, patch_aggregator):
    calls = patch_aggregator()
    r = client.get("/news/briefing", params={"query": "bitcoin etf", "hours": 24, "category": "markets",
                                             "limit": 5, "refresh": "true"})
    assert r.status_code == 200
    body = r.json()
    assert body["briefing"] is None                       # fast path: no LLM
    assert body["query"] == "bitcoin etf" and body["window_hours"] == 24
    assert len(body["stories"]) == 2 and body["stats"]["sources_ok"] == 4
    assert calls == [{"query": "bitcoin etf", "hours": 24, "max_stories": 5, "category": "markets", "refresh": True}]


def test_briefing_defaults(client, patch_aggregator):
    calls = patch_aggregator()
    assert client.get("/news/briefing").status_code == 200
    assert calls[0] == {"query": None, "hours": 72, "max_stories": 30, "category": None, "refresh": False}


def test_briefing_blank_query_means_no_filter_and_unicode_is_cleaned(client, patch_aggregator):
    calls = patch_aggregator()
    client.get("/news/briefing", params={"query": "   "})
    client.get("/news/briefing", params={"query": "ＢＩＴＣ​ \x00eth"})
    assert calls[0]["query"] is None
    assert calls[1]["query"] == "BITC eth"


@pytest.mark.parametrize("params", [
    {"hours": 0}, {"hours": 721}, {"hours": "abc"}, {"limit": 0}, {"limit": 101},
    {"category": "bogus"}, {"query": "x" * 201}, {"query": "​​​"},
])
def test_briefing_validation_errors_are_422(client, patch_aggregator, params):
    patch_aggregator()
    r = client.get("/news/briefing", params=params)
    assert r.status_code == 422
    assert r.json()["detail"]                               # clear, structured message


def test_every_category_in_the_contract_is_accepted(client, patch_aggregator):
    patch_aggregator()
    for cat in ("markets", "regulation", "defi", "nft", "security", "tech", "uae", "macro", "other"):
        assert client.get("/news/briefing", params={"category": cat}).status_code == 200


def test_aggregator_crash_degrades_to_empty_payload_not_500(client, patch_aggregator):
    patch_aggregator(raises=RuntimeError("kaboom ?api-key=SECRET123"))
    r = client.get("/news/briefing")
    assert r.status_code == 200
    body = r.json()
    assert body["stories"] == [] and body["stats"]["sources_failed"]
    assert "SECRET123" not in r.text and "kaboom" not in r.text


def test_sources_endpoint(client, patch_aggregator):
    patch_aggregator(sources=[{"id": "a", "name": "A"}, {"id": "b", "name": "B"}])
    r = client.get("/sources")
    assert r.status_code == 200 and r.json() == {"count": 2, "sources": [{"id": "a", "name": "A"}, {"id": "b", "name": "B"}]}


def test_sources_failure_degrades(client, monkeypatch):
    import news_aggregator

    def boom():
        raise RuntimeError("secret")
    monkeypatch.setattr(news_aggregator, "list_sources", boom)
    r = client.get("/sources")
    assert r.status_code == 200 and r.json()["count"] == 0 and "secret" not in r.text


# ---------------------------------------------------------------- SSE ---------

def _stream(client, url, **params):
    r = client.get(url, params=params)
    assert r.headers["content-type"].startswith("text/event-stream")
    return r


def test_briefing_stream_framing_and_event_order(client, sse, patch_aggregator):
    patch_aggregator()
    r = _stream(client, "/news/briefing/stream", query="bitcoin")
    assert r.headers.get("cache-control") == "no-cache"
    # strict framing: every block is "event: <name>\ndata: <json>" separated by a blank line
    for block in r.text.strip().split("\n\n"):
        lines = block.split("\n")
        assert lines[0].startswith("event: ") and lines[1].startswith("data: ") and len(lines) == 2
        json.loads(lines[1][6:])
    events = sse(r.text)
    names = [e for e, _ in events]
    assert names == ["stage", "stage", "stage", "stage", "stories", "stage", "briefing", "stage", "done"]
    stages = [(d["step"], d["status"]) for e, d in events if e == "stage"]
    assert stages == [("fetch", "running"), ("fetch", "done"), ("cluster", "running"), ("cluster", "done"),
                      ("synthesize", "running"), ("synthesize", "done")]
    assert all("label" in d for e, d in events if e == "stage")
    done = events[-1][1]
    assert done["ok"] is True and isinstance(done["duration_ms"], int)


def test_briefing_stream_story_ids_exist_in_stories_payload(client, sse, patch_aggregator, monkeypatch):
    import llm_client
    stories = [make_story(1), make_story(2, outlets=("Decrypt",))]
    patch_aggregator(make_payload(stories))
    out = {"headline": "H", "summary_md": "Both happened [1][2][7].",
           "key_points": [{"text": "First [1]", "story_ids": ["story00001", "INVENTED"]},
                          {"text": "Second [2]", "story_ids": ["story00002"]},
                          {"text": "Ghost [3]", "story_ids": ["ghost"]}]}
    monkeypatch.setattr(llm_client, "chat", lambda m, **k: (json.dumps(out), "openai/gpt-oss-120b"))
    events = sse(_stream(client, "/news/briefing/stream").text)
    payload = next(d for e, d in events if e == "stories")
    briefing = next(d for e, d in events if e == "briefing")
    ids = {s["id"] for s in payload["stories"]}
    assert briefing["model"] == "openai/gpt-oss-120b" and briefing["source"] == "llm"
    assert briefing["key_points"] and all(set(kp["story_ids"]) <= ids for kp in briefing["key_points"])
    assert "[7]" not in briefing["summary_md"]
    assert {"headline", "summary_md", "key_points", "model", "generated_at"} <= set(briefing)


def test_briefing_stream_llm_down_still_delivers_stories_and_extractive_briefing(client, sse, patch_aggregator):
    patch_aggregator()                                       # conftest: llm_client.chat raises LLMUnavailable
    events = sse(_stream(client, "/news/briefing/stream").text)
    names = [e for e, _ in events]
    assert "stories" in names and "briefing" in names and names[-1] == "done"
    briefing = next(d for e, d in events if e == "briefing")
    assert briefing["source"] == "extractive" and briefing["degraded"] and briefing["key_points"]
    assert events[-1][1]["ok"] is True


def test_briefing_stream_rate_limited_llm(client, sse, patch_aggregator, monkeypatch):
    import llm_client
    patch_aggregator()

    class Limited(Exception):
        status_code = 429

    def limited(m, **k):
        raise Limited("429")
    monkeypatch.setattr(llm_client, "chat", limited)
    events = sse(_stream(client, "/news/briefing/stream").text)
    assert next(d for e, d in events if e == "briefing")["source"] == "extractive"


def test_briefing_stream_garbage_llm_output(client, sse, patch_aggregator, monkeypatch):
    import llm_client
    patch_aggregator()
    monkeypatch.setattr(llm_client, "chat", lambda m, **k: ("not json at all", "x"))
    events = sse(_stream(client, "/news/briefing/stream").text)
    assert next(d for e, d in events if e == "briefing")["source"] == "extractive"


def test_briefing_stream_total_fetch_failure_emits_sanitized_error_then_done_not_ok(client, sse, patch_aggregator):
    patch_aggregator(raises=RuntimeError("kaboom https://x/?api-key=SECRET123"))
    r = _stream(client, "/news/briefing/stream")
    events = sse(r.text)
    names = [e for e, _ in events]
    assert "error" in names and names[-1] == "done"
    err = next(d for e, d in events if e == "error")
    assert err["step"] == "fetch" and err["message"]
    assert events[-1][1]["ok"] is False
    assert "SECRET123" not in r.text and "kaboom" not in r.text
    assert "stories" in names                                # an (empty) stories payload still arrives


def test_briefing_stream_no_results_is_ok(client, sse, patch_aggregator):
    patch_aggregator(make_payload([]))
    events = sse(_stream(client, "/news/briefing/stream", query="zzzz").text)
    assert events[-1][1]["ok"] is True
    assert next(d for e, d in events if e == "briefing")["headline"] == "No stories found"


def test_briefing_stream_validation(client, patch_aggregator):
    patch_aggregator()
    assert client.get("/news/briefing/stream", params={"hours": 9999}).status_code == 422
    assert client.get("/news/briefing/stream", params={"category": "x"}).status_code == 422


def test_briefing_stream_emits_keepalive_comments_while_waiting(client, sse, patch_aggregator, app_module, monkeypatch):
    monkeypatch.setattr(app_module, "KEEPALIVE_SECONDS", 0.05)
    import news_aggregator
    patch_aggregator()
    inner = news_aggregator.aggregate_news

    def slow(*a, **k):
        time.sleep(0.4)
        return inner(*a, **k)
    monkeypatch.setattr(news_aggregator, "aggregate_news", slow)
    r = _stream(client, "/news/briefing/stream")
    assert r.text.count(": keepalive\n\n") >= 3
    events = sse(r.text)
    first_comment = next(i for i, (e, _) in enumerate(events) if e == "comment")
    stories_at = next(i for i, (e, _) in enumerate(events) if e == "stories")
    assert first_comment < stories_at                        # heartbeat arrives BEFORE the slow stage finishes
    assert events[-1][0] == "done"


def test_pump_stops_when_client_disconnects(app_module):
    import asyncio

    class GoneRequest:
        async def is_disconnected(self):
            return True

    async def scenario():
        async def slow():
            await asyncio.sleep(5)
        gen = app_module._pump(slow(), GoneRequest())
        original = app_module.KEEPALIVE_SECONDS
        app_module.KEEPALIVE_SECONDS = 0.05
        try:
            with pytest.raises(app_module.ClientGone):
                async for _ in gen:
                    pass
        finally:
            app_module.KEEPALIVE_SECONDS = original

    asyncio.run(scenario())


def test_unexpected_generator_failure_ends_with_sanitized_error_and_done(client, sse, patch_aggregator, app_module, monkeypatch):
    patch_aggregator()

    def explode(*a, **k):
        raise RuntimeError("db password=hunter2")
    monkeypatch.setattr(app_module, "generate_briefing", explode)
    r = _stream(client, "/news/briefing/stream")
    events = sse(r.text)
    # generate_briefing raising is absorbed into an extractive briefing; the stream still completes
    assert events[-1][0] == "done"
    assert "hunter2" not in r.text


# ---------------------------------------------------------------- GET /market
def test_market_shares_one_lookup_between_all_open_pages(app_module, monkeypatch):
    import asyncio

    import httpx
    import news_aggregator
    calls = []

    def slow_prices():
        calls.append(1)
        time.sleep(0.2)
        return {"BTC": {"usd": 1.0, "change_24h_pct": 0.5}}

    monkeypatch.setattr(news_aggregator, "market_prices", slow_prices)

    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app_module.app), base_url="http://t") as ac:
            return await asyncio.gather(*(ac.get("/market") for _ in range(25)))

    answers = asyncio.run(run())
    assert len(calls) == 1
    assert all(r.status_code == 200 and r.json() == {"prices": {"BTC": {"usd": 1.0, "change_24h_pct": 0.5}}} for r in answers)


def test_market_failure_is_an_empty_answer_without_details(client, monkeypatch):
    import news_aggregator

    def broken():
        raise RuntimeError("kaboom ?api-key=SECRET123")

    monkeypatch.setattr(news_aggregator, "market_prices", broken)
    r = client.get("/market")
    assert r.status_code == 200 and r.json() == {"prices": {}}


def test_opening_pages_warms_the_news_at_most_once_per_interval(app_module, monkeypatch):
    import news_aggregator
    started = []
    monkeypatch.setenv("SENTINEL_NEWS_PREWARM", "1")
    monkeypatch.setattr(news_aggregator, "prewarm", lambda *a, **k: started.append(1))
    monkeypatch.setattr(app_module, "_news_warmed_at", None)
    for _ in range(5):
        app_module._prewarm_news()
    assert len(started) == 1
    monkeypatch.setattr(app_module, "_news_warmed_at", time.monotonic() - app_module.NEWS_WARM_EVERY_SECONDS - 1)
    app_module._prewarm_news()
    assert len(started) == 2
