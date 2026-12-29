"""Production guard rails (prod.py): CORS lockdown, rate limits, concurrency caps,
disabled routes, refresh stripping, request ids and query-free access logs."""
from __future__ import annotations

import asyncio
import json
import logging

import httpx
import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

import prod


def make_app() -> FastAPI:
    app = FastAPI()
    prod.install(app)

    @app.get("/query")
    def query():
        return {"ok": True}

    @app.get("/query/stream")
    def query_stream():
        return {"ok": True}

    @app.post("/agent/stream")
    def agent():
        return {"ok": True}

    @app.get("/slow")  # not classified -> never limited
    def slow():
        return {"ok": True}

    @app.get("/feed")
    def feed():
        return {"feed": True}

    @app.get("/echo")
    def echo(request: Request):
        return {"qs": dict(request.query_params)}

    @app.get("/scan/token")
    async def slow_scan():
        await asyncio.sleep(0.25)
        return {"ok": True}

    return app


@pytest.fixture
def prod_env(monkeypatch):
    monkeypatch.setenv("SENTINEL_ENV", "prod")
    monkeypatch.delenv("RATE_LIMIT_ENABLED", raising=False)
    monkeypatch.setenv("RATE_LIMIT_EXPENSIVE_PER_MIN", "6")   # bucket capacity = 3
    monkeypatch.setenv("RATE_LIMIT_AGENT_PER_MIN", "6")
    return monkeypatch


# ---------------------------------------------------------------- CORS / docs
def test_cors_open_in_dev(monkeypatch):
    monkeypatch.delenv("SENTINEL_ENV", raising=False)
    assert prod.cors_kwargs()["allow_origins"] == ["*"]
    assert prod.docs_kwargs() == {}


def test_cors_locked_in_prod(prod_env):
    prod_env.setenv("ALLOWED_ORIGINS", "https://sentinel.vercel.app/, https://sentinel.example.com")
    prod_env.setenv("ALLOWED_ORIGIN_REGEX", r"https://sentinel-.*\.vercel\.app")
    kw = prod.cors_kwargs()
    assert kw["allow_origins"] == ["https://sentinel.vercel.app", "https://sentinel.example.com"]
    assert kw["allow_origin_regex"] == r"https://sentinel-.*\.vercel\.app"
    assert "*" not in kw["allow_origins"] and "*" not in kw["allow_methods"]
    assert kw["allow_credentials"] is False


def test_cors_prod_without_origins_allows_none(prod_env, caplog):
    prod_env.delenv("ALLOWED_ORIGINS", raising=False)
    prod_env.delenv("ALLOWED_ORIGIN_REGEX", raising=False)
    with caplog.at_level(logging.WARNING, logger="sentinel.prod"):
        kw = prod.cors_kwargs()
    assert kw["allow_origins"] == [] and kw["allow_origin_regex"] is None
    assert "ALLOWED_ORIGINS is empty" in caplog.text


def test_docs_disabled_in_prod(prod_env):
    assert prod.docs_kwargs() == {"docs_url": None, "redoc_url": None, "openapi_url": None}


def test_classify():
    assert prod.classify("/health") is None and prod.classify("/ready") is None and prod.classify("/sources") is None
    assert prod.classify("/agent/stream") == "agent" and prod.classify("/claims/check") == "agent"
    for p in ("/scan/token/stream", "/query/stream", "/query", "/news/briefing", "/news/briefing/stream"):
        assert prod.classify(p) == "expensive", p
    assert prod.classify("/echo") is None


# ---------------------------------------------------------------- rate limits
def test_rate_limit_off_in_dev(monkeypatch):
    monkeypatch.delenv("SENTINEL_ENV", raising=False)
    monkeypatch.delenv("RATE_LIMIT_ENABLED", raising=False)
    c = TestClient(make_app())
    assert all(c.get("/query").status_code == 200 for _ in range(60))


def test_rate_limit_429_with_retry_after(prod_env):
    c = TestClient(make_app())
    codes = [c.get("/query").status_code for _ in range(5)]
    assert codes[:3] == [200, 200, 200] and codes[3:] == [429, 429]
    r = c.get("/query")
    assert r.status_code == 429 and int(r.headers["retry-after"]) >= 1
    assert "Too many requests" in r.json()["detail"]
    assert c.get("/echo").status_code == 200          # unclassified route stays open


def test_rate_limit_sse_gets_friendly_frames(prod_env):
    c = TestClient(make_app())
    for _ in range(3):
        assert c.get("/query/stream").status_code == 200
    r = c.get("/query/stream")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
    assert "event: error" in r.text and '"step": "rate_limit"' in r.text and "event: done" in r.text
    assert int(r.headers["retry-after"]) >= 1


def test_a_refusal_says_when_to_try_again(prod_env):
    c = TestClient(make_app())
    for _ in range(3):
        c.get("/query/stream")
    r = c.get("/query/stream")
    frame = json.loads(r.text.split("data: ", 1)[1].split("\n", 1)[0])
    assert frame["step"] == "rate_limit" and frame["retry_after"] == int(r.headers["retry-after"])


def test_header_prices_never_count_as_a_check(prod_env):
    assert prod.classify("/market") is None
    c = TestClient(make_app())
    assert all(c.get("/market").status_code == 404 for _ in range(30))      # not routed in this small app, and never a 429


def test_agent_class_has_its_own_bucket(prod_env):
    c = TestClient(make_app())
    for _ in range(3):
        assert c.post("/agent/stream").status_code == 200
    assert c.post("/agent/stream").status_code == 429
    assert c.get("/query").status_code == 200          # separate bucket, still has tokens


def test_exempt_paths_never_limited(prod_env):
    c = TestClient(make_app())
    assert all(c.get("/ready").status_code == 200 for _ in range(30))


def test_per_ip_concurrency_cap(prod_env):
    prod_env.setenv("RATE_LIMIT_ENABLED", "0")        # isolate the concurrency cap
    prod_env.setenv("MAX_CONCURRENT_PER_IP", "1")
    prod_env.setenv("RATE_LIMIT_ENABLED", "1")
    prod_env.setenv("RATE_LIMIT_EXPENSIVE_PER_MIN", "600")

    async def run():
        transport = httpx.ASGITransport(app=make_app())
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as ac:
            return await asyncio.gather(ac.get("/scan/token"), ac.get("/scan/token"))

    answers = asyncio.run(run())
    codes = sorted(r.status_code for r in answers)
    assert codes == [200, 503]
    assert next(r for r in answers if r.status_code == 503).json()["retry_after"] == prod.BUSY_RETRY_SECONDS


def test_waiting_for_a_slot_does_not_use_up_the_allowance(prod_env):
    prod_env.setenv("MAX_CONCURRENT_PER_IP", "1")              # and 3 requests in a row (6 a minute)

    async def run():
        transport = httpx.ASGITransport(app=make_app())
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as ac:
            held = asyncio.create_task(ac.get("/scan/token"))
            await asyncio.sleep(0.05)
            refused = [(await ac.get("/scan/token")).status_code for _ in range(8)]
            await held
            return refused, [(await ac.get("/query")).status_code for _ in range(3)]

    refused, after = asyncio.run(run())
    assert refused == [503] * 8                                # never a 429 while waiting
    assert after == [200, 200, 429]                            # only the held request counted


def test_global_concurrency_cap_releases_slots(prod_env):
    prod_env.setenv("MAX_CONCURRENT_EXPENSIVE", "1")
    prod_env.setenv("RATE_LIMIT_EXPENSIVE_PER_MIN", "600")
    prod_env.setenv("MAX_CONCURRENT_PER_IP", "5")

    async def run():
        transport = httpx.ASGITransport(app=make_app())
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as ac:
            first = await asyncio.gather(ac.get("/scan/token"), ac.get("/scan/token"))
            again = await ac.get("/scan/token")        # slot must have been released
            return first, again

    first, again = asyncio.run(run())
    assert sorted(r.status_code for r in first) == [200, 503]
    assert again.status_code == 200


# ------------------------------------------------- disabled routes / refresh
def test_feed_hidden_in_prod_open_in_dev(prod_env, monkeypatch):
    assert TestClient(make_app()).get("/feed").status_code == 404
    monkeypatch.setenv("SENTINEL_ENV", "dev")
    assert TestClient(make_app()).get("/feed").json() == {"feed": True}


def test_refresh_ignored_in_prod_without_admin_token(prod_env):
    prod_env.setenv("ADMIN_TOKEN", "s3cret")
    c = TestClient(make_app())
    assert c.get("/echo?refresh=true&q=btc").json()["qs"] == {"q": "btc"}
    assert c.get("/echo?refresh=true&q=btc", headers={"x-admin-token": "wrong"}).json()["qs"] == {"q": "btc"}
    assert c.get("/echo?refresh=true&q=btc", headers={"x-admin-token": "s3cret"}).json()["qs"] == {"refresh": "true", "q": "btc"}


def test_refresh_never_honoured_without_configured_token(prod_env):
    prod_env.delenv("ADMIN_TOKEN", raising=False)
    c = TestClient(make_app())
    assert "refresh" not in c.get("/echo?refresh=true", headers={"x-admin-token": ""}).json()["qs"]


def test_refresh_untouched_in_dev(monkeypatch):
    monkeypatch.delenv("SENTINEL_ENV", raising=False)
    assert TestClient(make_app()).get("/echo?refresh=true").json()["qs"] == {"refresh": "true"}


# ------------------------------------------------------------ ids and logging
def test_request_id_header_on_every_response(prod_env):
    c = TestClient(make_app())
    ids = {c.get("/echo").headers["x-request-id"] for _ in range(3)}
    assert len(ids) == 3 and all(len(i) == 12 for i in ids)
    assert c.get("/query").headers.get("x-request-id")


def test_access_log_has_path_but_never_query_string(prod_env, caplog):
    c = TestClient(make_app())
    with caplog.at_level(logging.INFO, logger="sentinel.access"):
        c.get("/echo?q=DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263")
    text = caplog.text
    assert "/echo" in text and "DezXAZ8z" not in text and "q=" not in text
    line = json.loads(next(r.message for r in caplog.records if r.name == "sentinel.access"))
    assert line["status"] == 200 and line["path"] == "/echo" and line["rid"]


# ------------------------------------------------------------------- /ready
def test_ready_on_real_app(monkeypatch):
    monkeypatch.setenv("SENTINEL_NEWS_PREWARM", "0")
    import app as app_module
    r = TestClient(app_module.app).get("/ready")
    body = r.json()
    assert r.status_code == 200 and body["status"] == "ok"
    assert {"degraded", "env", "uptime_s", "rss_mb", "news_sources_enabled"} <= body.keys()
    assert r.headers.get("x-request-id")
