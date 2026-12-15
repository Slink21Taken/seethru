"""
Shared pytest fixtures for the Seethru backend suite.

Guarantees (every test, automatically):
  * OFFLINE: any socket connection to a non-loopback host raises, so a test
    that forgets to monkeypatch a provider fails loudly instead of hitting
    DexScreener / Groq / RSS feeds.
  * The Telegram DB is never touched: WARM_STORE_DB points at a throw-away
    file inside pytest's tmp dir (sentinel.db is read-only for the project).
  * No LLM: llm_client.chat raises LLMUnavailable unless a test installs a fake.
  * All in-process caches are cleared between tests.
"""

from __future__ import annotations

import json
import os
import socket
import tempfile

import pytest

# Must be set before `app` is imported anywhere.
_TMP_DB = os.path.join(tempfile.mkdtemp(prefix="sentinel-test-"), "test_sentinel.db")
os.environ["WARM_STORE_DB"] = _TMP_DB
os.environ["WATCH_DB"] = os.path.join(os.path.dirname(_TMP_DB), "test_watch.db")
os.environ["SENTINEL_WATCH_SCHEDULER"] = "0"      # tests call watch.run_due themselves
os.environ["SENTINEL_NEWS_PREWARM"] = "0"   # start-up pre-warm would hit the (blocked) network from a background thread
for _k in ("GROQ_API_KEY",):
    os.environ.setdefault(_k, "test-key-not-real")

_real_connect = socket.socket.connect
_LOOPBACK = {"127.0.0.1", "::1", "localhost", "0.0.0.0"}


def _guarded_connect(self, address):
    host = address[0] if isinstance(address, tuple) else address
    if isinstance(host, str) and host not in _LOOPBACK and not host.startswith("/"):
        raise RuntimeError(f"network access is disabled in tests (tried to connect to {host!r})")
    return _real_connect(self, address)


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    monkeypatch.setattr(socket.socket, "connect", _guarded_connect)
    yield


@pytest.fixture(autouse=True)
def _no_llm_and_clean_caches(monkeypatch):
    import llm_client

    def _down(*a, **k):
        raise llm_client.LLMUnavailable("tests: LLM disabled")

    monkeypatch.setattr(llm_client, "chat", _down)
    monkeypatch.setattr(llm_client, "chat_tools", _down)   # agent loop: tool calling is down too
    llm_client.reset_daily_usage()
    monkeypatch.delenv("LLM_DAILY_TOKEN_BUDGET", raising=False)

    import briefing, orchestrate, news_service
    import app as app_module
    import cache as cache_module
    # Every TTLCache self-registers, so new agent/claims caches are cleared without editing this list.
    cache_module.clear_registered()
    for cache in (briefing._CACHE, orchestrate._TOOL_CACHE, news_service._NEWS_CONTEXT_CACHE,
                  app_module._CHAIN_RESOLVE_CACHE, app_module._TICKER_SEARCH_CACHE):
        cache.clear()
    yield


@pytest.fixture
def app_module():
    import app
    return app


@pytest.fixture
def client(app_module):
    from fastapi.testclient import TestClient
    with TestClient(app_module.app, raise_server_exceptions=False) as c:
        yield c


from backend_helpers import make_payload, make_story, parse_sse  # noqa: E402


@pytest.fixture
def sse():
    return parse_sse


@pytest.fixture
def patch_aggregator(monkeypatch):
    """Install a fake news_aggregator.aggregate_news / list_sources (contract section 1)."""
    import news_aggregator

    calls: list[dict] = []

    def install(payload=None, *, sources=None, raises: Exception | None = None, per_query=None):
        def fake_aggregate(query=None, *, hours=72, max_stories=30, category=None, refresh=False, patient=False):
            calls.append({"query": query, "hours": hours, "max_stories": max_stories,
                          "category": category, "refresh": refresh})
            if raises:
                raise raises
            if per_query is not None:
                p = per_query(query)
                return {**p, "query": query}
            return {**(payload if payload is not None else make_payload()), "query": query, "window_hours": hours}

        monkeypatch.setattr(news_aggregator, "aggregate_news", fake_aggregate)
        monkeypatch.setattr(news_aggregator, "list_sources",
                            (lambda: sources) if sources is not None else (lambda: [{"id": "ct", "name": "Cointelegraph"}]))
        return calls

    return install
