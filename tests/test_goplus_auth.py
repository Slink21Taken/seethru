"""GoPlus paid-plan sign-in: access token, reuse, keyless fallback, and no secret in logs."""

import logging

import pytest

import goplus
import safety

KEY, SECRET = "test-app-key-123", "test-app-secret-456789"
EVM = "0x" + "ab" * 20


class _Resp:
    def __init__(self, payload, status=200):
        self._payload, self.status_code = payload, status

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


@pytest.fixture(autouse=True)
def _fresh_token(monkeypatch):
    monkeypatch.setattr(goplus, "_token", {"value": None, "expires_at": 0.0, "retry_at": 0.0})
    monkeypatch.delenv("GOPLUS_APP_KEY", raising=False)
    monkeypatch.delenv("GOPLUS_SECRET", raising=False)
    monkeypatch.delenv("GOPLUS_APP_SECRET", raising=False)


def _with_credentials(monkeypatch):
    monkeypatch.setenv("GOPLUS_APP_KEY", KEY)
    monkeypatch.setenv("GOPLUS_SECRET", SECRET)


def test_sign_matches_the_worked_example_in_the_goplus_docs():
    assert goplus.sign("mBOMg20QW11BbtyH4Zh0", 1647847498, "V6aRfxlPJwN3ViJSIFSCdxPvneajuJsh") == \
        "7293d385b9225b3c3f232b76ba97255d0e21063e"


def test_without_credentials_calls_go_out_keyless_and_never_sign_in(monkeypatch):
    seen = {}
    monkeypatch.setattr(goplus.requests, "post", lambda *a, **k: pytest.fail("signed in without credentials"))
    monkeypatch.setattr(goplus.requests, "get",
                        lambda url, params=None, headers=None, timeout=None: seen.update(headers=headers) or _Resp({"code": 1, "result": {}}))
    assert goplus.call_goplus(EVM, "ethereum") == {"found": False}
    assert seen["headers"] == {}
    assert goplus.auth_status() == "keyless"


def test_with_credentials_every_call_carries_one_reused_bearer_token(monkeypatch):
    _with_credentials(monkeypatch)
    posts, headers_seen = [], []

    def fake_post(url, json=None, timeout=None):
        posts.append(json)
        return _Resp({"code": 1, "message": "OK", "result": {"access_token": "tok-abc", "expires_in": 7200}})

    monkeypatch.setattr(goplus.requests, "post", fake_post)
    monkeypatch.setattr(goplus.requests, "get",
                        lambda url, params=None, headers=None, timeout=None: headers_seen.append(headers) or _Resp({"code": 1, "result": {}}))
    goplus.call_goplus(EVM, "ethereum")
    goplus.call_goplus_solana("So11111111111111111111111111111111111111112")

    assert len(posts) == 1, "the token must be reused, not fetched per call"
    body = posts[0]
    assert body["app_key"] == KEY and body["sign"] == goplus.sign(KEY, body["time"], SECRET)
    assert headers_seen == [{"Authorization": "Bearer tok-abc"}] * 2
    assert goplus.auth_status() == "token"


def test_a_failed_sign_in_falls_back_to_keyless_and_waits_before_trying_again(monkeypatch, caplog):
    _with_credentials(monkeypatch)
    posts = []
    monkeypatch.setattr(goplus.requests, "post",
                        lambda *a, **k: posts.append(1) or _Resp({"code": 4012, "message": "bad sign", "result": None}))
    monkeypatch.setattr(goplus.requests, "get", lambda url, params=None, headers=None, timeout=None: _Resp({"code": 1, "result": {}}))
    with caplog.at_level(logging.WARNING, logger="sentinel.goplus"):
        assert goplus.call_goplus(EVM, "ethereum") == {"found": False}
        goplus.call_goplus(EVM, "ethereum")
    assert len(posts) == 1, "one failure must not add a sign-in attempt to every check"
    assert goplus.auth_status() == "keyless-fallback"
    assert "keyless" in caplog.text and SECRET not in caplog.text


def test_a_401_drops_the_token_so_the_next_call_signs_in_again(monkeypatch):
    _with_credentials(monkeypatch)
    tokens = iter(["old", "new"])
    monkeypatch.setattr(goplus.requests, "post",
                        lambda *a, **k: _Resp({"code": 1, "result": {"access_token": next(tokens), "expires_in": 7200}}))
    sent = []

    def fake_get(url, params=None, headers=None, timeout=None):
        sent.append(headers["Authorization"])
        return _Resp({}, status=401) if len(sent) == 1 else _Resp({"code": 1, "result": {}})

    monkeypatch.setattr(goplus.requests, "get", fake_get)
    with pytest.raises(RuntimeError):
        goplus.call_goplus(EVM, "ethereum")
    goplus.call_goplus(EVM, "ethereum")
    assert sent == ["Bearer old", "Bearer new"]


@pytest.mark.parametrize("expires_in, expected", [(7200, 1_000 + 7200), (2_000_000_000, 2_000_000_000),
                                                    (2_000_000_000_000, 2_000_000_000), (None, 1_000 + 3600)])
def test_expiry_reads_a_lifetime_or_an_absolute_time(expires_in, expected):
    assert goplus._expiry_from(expires_in, 1_000) == expected


def test_goplus_credentials_are_redacted_from_logs(monkeypatch):
    _with_credentials(monkeypatch)
    assert SECRET not in safety.redact(f"failed with {SECRET} and {KEY}")
