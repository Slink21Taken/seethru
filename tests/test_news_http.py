"""HTTP layer: politeness, 429/Retry-After back-off, size cap, error classification (fake session, no network)."""
import time

import pytest
import requests

import news_fetch as nf
import news_sources as ns


class FakeResp:
    def __init__(self, status=200, body=b"", headers=None):
        self.status_code, self._body, self.headers = status, body, headers or {}

    def iter_content(self, n):
        for i in range(0, len(self._body), n):
            yield self._body[i:i + n]

    def close(self):
        pass


class FakeSession:
    def __init__(self, resp=None, exc=None):
        self.resp, self.exc, self.calls = resp, exc, []

    def get(self, url, **kw):
        self.calls.append((url, kw))
        if self.exc:
            raise self.exc
        return self.resp


@pytest.fixture(autouse=True)
def _clean():
    nf.reset_state()
    yield
    nf.reset_state()


def use(monkeypatch, sess):
    monkeypatch.setattr(nf, "_session", lambda: sess)
    return sess


def test_generic_user_agent_and_timeouts(monkeypatch):
    s = use(monkeypatch, FakeSession(FakeResp(200, b"ok")))
    assert nf.http_get("https://a.test/feed", timeout=6, max_bytes=1000) == b"ok"
    assert s.calls[0][1]["timeout"] == (3.05, 6) and s.calls[0][1]["stream"] is True
    assert nf.USER_AGENT == "Seethru/1.0 (news aggregator)"


def test_response_size_cap(monkeypatch):
    use(monkeypatch, FakeSession(FakeResp(200, b"x" * 500_000)))
    out = nf.http_get("https://a.test/big", timeout=6, max_bytes=100_000)
    assert 100_000 <= len(out) < 200_000


def test_429_sets_host_backoff_with_retry_after_and_skips_followups(monkeypatch):
    s = use(monkeypatch, FakeSession(FakeResp(429, headers={"Retry-After": "90"})))
    with pytest.raises(nf.FetchError, match="HTTP 429"):
        nf.http_get("https://rl.test/a", timeout=6, max_bytes=1000)
    assert 80 < nf._BACKOFF["rl.test"] - time.time() <= 90
    with pytest.raises(nf.FetchError, match="backing off"):
        nf.http_get("https://rl.test/b", timeout=6, max_bytes=1000)
    assert len(s.calls) == 1, "no second request while backing off"
    # other hosts are unaffected
    s.resp = FakeResp(200, b"fine")
    assert nf.http_get("https://other.test/a", timeout=6, max_bytes=1000) == b"fine"


def test_retry_after_is_capped_and_defaults(monkeypatch):
    use(monkeypatch, FakeSession(FakeResp(429, headers={"Retry-After": "999999"})))
    with pytest.raises(nf.FetchError):
        nf.http_get("https://cap.test/a", timeout=6, max_bytes=10)
    assert nf._BACKOFF["cap.test"] - time.time() <= 900
    use(monkeypatch, FakeSession(FakeResp(429)))
    with pytest.raises(nf.FetchError):
        nf.http_get("https://def.test/a", timeout=6, max_bytes=10)
    assert 100 < nf._BACKOFF["def.test"] - time.time() <= 120


@pytest.mark.parametrize("exc,msg", [
    (requests.exceptions.ConnectTimeout(), "connect timeout"),
    (requests.exceptions.ReadTimeout(), "read timeout"),
    (requests.exceptions.SSLError("secret-url?key=1"), "TLS error"),
    (requests.exceptions.ConnectionError("https://x/?apikey=SECRET"), "connection error"),
])
def test_errors_are_short_and_never_leak_urls(monkeypatch, exc, msg):
    use(monkeypatch, FakeSession(exc=exc))
    with pytest.raises(nf.FetchError) as ei:
        nf.http_get("https://e.test/a?apikey=SECRET", timeout=6, max_bytes=10)
    assert msg in str(ei.value) and "SECRET" not in str(ei.value) and "http" not in str(ei.value)


def test_non_200_is_an_error(monkeypatch):
    use(monkeypatch, FakeSession(FakeResp(403)))
    with pytest.raises(nf.FetchError, match="HTTP 403"):
        nf.http_get("https://e.test/a", timeout=6, max_bytes=10)


def test_gdelt_client_side_spacing(monkeypatch):
    use(monkeypatch, FakeSession(FakeResp(200, b"{}")))
    host = nf._host("api.gdeltproject.org")
    assert host.min_interval == 5.0
    nf.http_get("https://api.gdeltproject.org/api/v2/doc/doc?query=x", timeout=20, max_bytes=100)
    t0 = time.time()
    with pytest.raises(nf.FetchError, match="busy") as exc:    # second request cannot fit in a 1 s budget
        nf.http_get("https://api.gdeltproject.org/api/v2/doc/doc?query=y", timeout=1, max_bytes=100)
    assert exc.value.ours                                      # Seethru's own spacing, not the outlet's fault
    assert time.time() - t0 < 0.5


def test_fetch_source_health_and_cooldown(monkeypatch):
    src = ns.Source(id="t_src", name="T", kind="rss", region="global", url="https://t.test/feed")
    monkeypatch.setattr(nf, "http_get", lambda *a, **k: (_ for _ in ()).throw(nf.FetchError("HTTP 500")))
    r = nf.fetch_source(src)
    assert r.error == "HTTP 500"
    h = nf.health_snapshot()["t_src"]
    assert h["last_status"] == "error" and h["fails"] == 1 and nf.cooldown_remaining("t_src") > 0
    r2 = nf.fetch_source(src)
    assert r2.skipped and "cooling down" in r2.error
    r3 = nf.fetch_source(src, force=True)
    assert not r3.skipped and nf.health_snapshot()["t_src"]["fails"] == 2


def test_fetch_source_ok_resets_health(monkeypatch):
    src = ns.Source(id="t_ok", name="T", kind="rss", region="global", url="https://t.test/feed")
    body = b"<rss version='2.0'><channel><title>x</title><item><title>Bitcoin hits new record high today</title><link>https://t.test/a</link></item></channel></rss>"
    monkeypatch.setattr(nf, "http_get", lambda *a, **k: body)
    r = nf.fetch_source(src)
    assert r.error is None and len(r.articles) == 1
    h = nf.health_snapshot()["t_ok"]
    assert h["last_status"] == "ok" and h["last_article_count"] == 1 and h["fails"] == 0
    assert r.articles[0].published is None   # undated item is kept, flagged null


def test_running_out_of_the_waves_deadline_is_not_the_outlets_fault(monkeypatch):
    # Render's free plan, 14 Dec 2026: 47 of 83 sources "timed out" in every wave because sources queued late had almost none
    # of the shared 12 s deadline left; each such "failure" doubled the outlet's cool-down, so they stopped refreshing at all.
    src = ns.Source(id="t_late", name="T", kind="rss", region="global", url="https://t.test/feed")

    class SlowResp(FakeResp):
        def iter_content(self, n):
            time.sleep(0.15)
            yield b"<rss>"
            time.sleep(0.15)
            yield b"</rss>"
    use(monkeypatch, FakeSession(SlowResp(200, b"")))
    r = nf.fetch_source(src, deadline=time.time() + 0.1)
    assert r.error == nf.BUSY and not r.skipped
    assert "t_late" not in nf.health_snapshot() or nf.health_snapshot()["t_late"]["fails"] == 0
    assert nf.cooldown_remaining("t_late") == 0                  # tried again next wave


def test_an_outlets_own_slow_response_still_counts(monkeypatch):
    src = ns.Source(id="t_slow", name="T", kind="rss", region="global", url="https://t.test/feed", timeout=0.1)

    class SlowResp(FakeResp):
        def iter_content(self, n):
            time.sleep(0.15)
            yield b"<rss>"
            time.sleep(0.15)
            yield b"</rss>"
    use(monkeypatch, FakeSession(SlowResp(200, b"")))
    r = nf.fetch_source(src, deadline=time.time() + 30)
    assert r.error == "timeout (slow response)" and nf.cooldown_remaining("t_slow") > 0


def test_the_fetch_queue_rotates_least_recently_tried_first(monkeypatch):
    import news_aggregator as na
    srcs = [ns.Source(id=f"r{i}", name=f"R{i}", kind="rss", region="global", url=f"https://r{i}.test/feed") for i in range(3)]
    monkeypatch.setattr(ns, "SOURCES", srcs)
    monkeypatch.setattr(na, "_LAST_TRIED", {"r0": 300.0, "r1": 100.0, "r2": 200.0})
    spec = type("Spec", (), {"is_empty": True})()
    assert [s.id for s in na._select_sources(spec, "full")] == ["r1", "r2", "r0"]
