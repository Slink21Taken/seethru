"""safety.py: error sanitization, secret redaction, query cleaning; orchestrate error hygiene."""

import logging

import pytest
import requests

import orchestrate
from safety import (SafeError, clean_text, install_log_redaction, is_retryable, public_error, redact,
                    safe_error_message, RedactingFilter)

KEY = "abcd1234secretKEYvalue"


def _http_error(status, url=f"https://mainnet.helius-rpc.com/?api-key={KEY}"):
    resp = requests.Response()
    resp.status_code = status
    resp.url = url
    return requests.HTTPError(f"{status} Client Error: for url: {url}", response=resp)


def test_safe_error_message_never_contains_url_or_key():
    for exc in (_http_error(401), _http_error(429), _http_error(503),
                requests.ConnectionError(f"HTTPSConnectionPool(host='x', port=443): url /?api-key={KEY}"),
                requests.Timeout(f"timed out ?api-key={KEY}"),
                ValueError(f"bad json near api-key={KEY}"), RuntimeError(KEY)):
        msg = safe_error_message(exc)
        assert KEY not in msg and "http" not in msg.lower().replace("http 4", "").replace("http 5", "")
    assert safe_error_message(_http_error(401)) == "HTTP 401"
    assert "rate limited" in safe_error_message(_http_error(429))
    assert safe_error_message(requests.Timeout("x")) == "request timed out"
    assert safe_error_message(SafeError("invalid contract address")) == "invalid contract address"


def test_retry_policy_only_for_transient_errors():
    assert is_retryable(_http_error(503)) and is_retryable(requests.Timeout())
    assert not is_retryable(_http_error(401)) and not is_retryable(_http_error(404))
    assert not is_retryable(ValueError("bad payload"))


def _rate_limited(retry_after=None):
    err = _http_error(429)
    if retry_after is not None:
        err.response.headers["Retry-After"] = retry_after
    return err


def test_a_429_is_retried_only_when_the_provider_asks_for_a_short_wait():
    # Live from Render: DexScreener answered every attempt with 429 and no Retry-After. An immediate retry only spent more of
    # the same quota; the fallback providers are the answer, not a second identical request.
    assert not is_retryable(_rate_limited())
    assert is_retryable(_rate_limited("1"))               # Birdeye sends Retry-After: 1
    assert not is_retryable(_rate_limited("30"))
    assert not is_retryable(_rate_limited("Wed, 21 Oct 2026 07:28:00 GMT"))


def test_call_with_retry_error_is_sanitized_and_401_not_retried():
    """Regression: ToolResult.error was str(exc) -> leaked ?api-key=... into API responses."""
    calls = []

    def boom():
        calls.append(1)
        raise _http_error(401)

    events = []
    res = orchestrate._call_with_retry("helius", boom, events)
    assert res.status == "unavailable" and res.error == "HTTP 401"
    assert len(calls) == 1 and res.attempts == 1          # 401 is not retried
    assert KEY not in repr(events) and KEY not in repr(res)


def test_call_with_retry_retries_transient_once():
    calls = []

    def flaky():
        calls.append(1)
        if len(calls) == 1:
            raise requests.Timeout(f"timeout api-key={KEY}")
        return {"found": True}

    res = orchestrate._call_with_retry("dexscreener", flaky, [])
    assert res.status == "ok" and res.attempts == 2


def test_redact_scrubs_env_secret_and_patterns(monkeypatch):
    monkeypatch.setenv("HELIUS_API_KEY", "super-secret-helius-key-12345")
    assert "super-secret" not in redact("GET https://x/?foo=1&api-key=super-secret-helius-key-12345 failed")
    assert "gsk_" not in redact("auth gsk_ABCDEFGHIJKLMNOP123456 bad")
    assert "xyz" not in redact("X-API-KEY: xyz123456789")


def test_logging_filter_redacts_tracebacks(monkeypatch, caplog):
    f = RedactingFilter()
    try:
        raise RuntimeError(f"failed url https://h/?api-key={KEY}")
    except RuntimeError:
        import sys
        rec = logging.LogRecord("t", logging.ERROR, __file__, 1, "boom api-key=%s", (KEY,), sys.exc_info())
    f.filter(rec)
    assert KEY not in rec.getMessage() and KEY not in (rec.exc_text or "")


def test_clean_text_handles_weird_unicode_and_controls():
    assert clean_text("  hello\x00 ​wor‮ld\n\t ") == "hello world"
    assert clean_text("​‌‍") == ""
    assert clean_text(None) == "" and clean_text("") == ""
    assert clean_text("x" * 900, max_len=500) == "x" * 500
    assert clean_text("ＢＯＮＫ") == "BONK"          # NFKC full-width -> ASCII
    assert clean_text("emoji \U0001F680 ok") == "emoji \U0001F680 ok"


def test_public_error_is_generic():
    for step in ("retrieve", "orchestrate", "synthesize", "fetch", "briefing", "stream", "unknown"):
        assert public_error(step) and "Traceback" not in public_error(step)


def test_invalid_address_never_reaches_a_request(monkeypatch):
    def no_network(*a, **k):
        raise AssertionError("must not call out")
    monkeypatch.setattr(orchestrate.requests, "get", no_network)
    with pytest.raises(SafeError):
        orchestrate.call_dexscreener("../../etc/passwd", "solana")
    with pytest.raises(SafeError):
        orchestrate.call_dexscreener("abc def", "solana")
