"""Saved tokens + alerts: the comparison rules, confirm-before-alert, key isolation, limits and the Telegram link."""
import time

import pytest

import watch

KEY, OTHER = "a" * 32, "b" * 32
SOL = "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263"
EVM = "0x6982508145454Ce325dDbE47a25d4ec3d2311933"


def card(address=SOL, chain="solana", *, risk=5, completeness="complete", liquidity=100_000, price="1.0", mint=True, lp=5.0, unsellable=False, **extra):
    score = {"risk_score": risk, "data_completeness": completeness, "verification": "verified"}
    if unsellable:
        score["unsellable"] = True
    return {"ticker": "BONK", "contract_address": address, "chain": chain, "score": score, "tool_results": {
        "dexscreener": {"status": "ok", "data": {"found": True, "liquidity_usd": liquidity, "price_usd": price}},
        "helius": {"status": "ok", "data": {"found": True, "mint_authority_renounced": mint, "freeze_authority_renounced": True}},
        "goplus_solana": {"status": "ok", "data": {"found": True, "lp_top_unlocked_percent": lp}}}, **extra}


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    monkeypatch.setenv("WATCH_DB", str(tmp_path / "watch.db"))
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_BOT_USERNAME", raising=False)


@pytest.fixture
def api(client, monkeypatch):
    state = {"card": card()}
    monkeypatch.setattr(watch, "check", lambda chain, address: state["card"])

    class Api:
        def get(self, key=KEY):
            return client.get("/watch", headers={"X-Watch-Key": key})

        def post(self, path="/watch", key=KEY, **body):
            return client.post(path, json=body or None, headers={"X-Watch-Key": key})

        def add(self, key=KEY, address=SOL, chain="solana"):
            return self.post(key=key, address=address, chain=chain)

        def tick(self, new_card, after):
            return watch.run_due(time.time() + after, checker=lambda c, a: new_card)
    a = Api()
    a.state = state
    return a


# ----------------------------------------------------------------- comparison rules
@pytest.mark.parametrize("change,kind,severity", [
    (dict(unsellable=True, risk=95), "unsellable", "critical"), (dict(mint=False, risk=35), "mint_renounced", "critical"),
    (dict(risk=25), "risk", "warning"), (dict(risk=80), "risk", "critical"), (dict(liquidity=55_000), "liquidity", "warning"),
    (dict(liquidity=10_000), "liquidity", "critical"), (dict(price="0.4"), "price", "warning"), (dict(lp=60.0), "lp", "critical"),
])
def test_changes_for_the_worse(change, kind, severity):
    found = watch.compare(watch.snapshot(card()), watch.snapshot(card(**change)))
    assert [(a["kind"], a["severity"]) for a in found] == [(kind, severity)], "one event is one alert"


def test_improvements_noise_and_missing_data_are_silent():
    base = watch.snapshot(card())
    for c in (card(), card(risk=0, liquidity=900_000, price="5"), card(risk=15), card(liquidity=70_000)):
        assert watch.compare(base, watch.snapshot(c)) == []
    gone = card(completeness="partial", risk=60)
    gone["tool_results"] = {"dexscreener": {"status": "unavailable", "data": None}}
    assert watch.compare(base, watch.snapshot(gone)) == []


def test_slow_declines_add_up_and_improvements_become_the_new_reference():
    base = watch.snapshot(card(liquidity=100_000))
    base = watch.roll_baseline(base, watch.snapshot(card(liquidity=80_000)), [])
    assert watch.compare(base, watch.snapshot(card(liquidity=59_000)))[0]["kind"] == "liquidity"
    base = watch.roll_baseline(base, watch.snapshot(card(liquidity=300_000)), [])
    assert base["liquidity_usd"] == 300_000


def test_news_only_counts_for_established_tokens_and_only_new_bearish_multi_outlet_stories():
    def with_news(stories, holders):
        c = card(news_context={"stories": stories})
        c["tool_results"]["dexscreener"]["data"].update(liquidity_usd=900_000, volume_h24=90_000, pair_created_at=(time.time() - 400 * 86400) * 1000)
        c["tool_results"]["goplus_solana"]["data"]["holder_count"] = holders
        return watch.snapshot(c)
    bad = {"id": "n1", "headline": "BONK bridge exploited", "source_count": 3, "sentiment": {"label": "bearish"}}
    single = {**bad, "id": "n2", "source_count": 1}
    base = with_news([], 50_000)
    assert [a["kind"] for a in watch.compare(base, with_news([bad, single], 50_000))] == ["news"]
    assert watch.compare(base, with_news([single], 50_000)) == []
    assert "news" not in with_news([bad], 10), "a clone must not inherit the real token's headlines"


# ----------------------------------------------------------------------- scheduler
def test_an_alert_needs_two_checks_fires_once_and_then_stays_quiet(api):
    assert api.add().json()["items"][0]["label"] == "BONK"
    bad = card(liquidity=10_000)
    assert api.tick(bad, 1) == 0, "not due yet"
    assert api.tick(bad, 16 * 60) == 1
    body = api.get().json()
    assert body["alerts"] == [] and body["items"][0]["confirming"] is True
    assert api.tick(bad, 16 * 60 + watch.CONFIRM_AFTER_SECONDS + 1) == 1
    body = api.get().json()
    assert [a["kind"] for a in body["alerts"]] == ["liquidity"] and body["unread"] == 1
    for i in range(2, 5):
        api.tick(bad, i * 3600)
    assert len(api.get().json()["alerts"]) == 1
    assert api.post("/watch/read").json()["unread"] == 0


def test_a_one_off_glitch_never_alerts(api):
    api.add()
    api.tick(card(unsellable=True, risk=95), 16 * 60)
    api.tick(card(), 30 * 60)
    api.tick(card(), 60 * 60)
    assert api.get().json()["alerts"] == []


def test_repeated_outages_are_reported_once_as_an_outage(api):
    api.add()
    for i in range(1, 9):
        api.tick(None, i * 3600)
    alerts = api.get().json()["alerts"]
    assert [a["kind"] for a in alerts] == ["unchecked"] and "not a finding about the token" in alerts[0]["message"]


def test_one_token_on_many_lists_is_checked_once_and_a_crash_is_contained(api):
    api.add()
    api.add(key=OTHER)
    seen = []
    assert watch.run_due(time.time() + 3600, checker=lambda c, a: seen.append(a) or card()) == 1 and seen == [SOL]

    def boom(c, a):
        raise RuntimeError("x")
    assert watch.run_due(time.time() + 9000, checker=boom) == 1


# ---------------------------------------------------------------------------- HTTP
def test_lists_are_private_to_their_key_and_the_key_is_not_stored(api, tmp_path):
    api.add()
    assert api.get(OTHER).json()["items"] == []
    api.post("/watch/remove", key=OTHER, address=SOL, chain="solana")
    assert len(api.get().json()["items"]) == 1
    assert KEY.encode() not in (tmp_path / "watch.db").read_bytes()


def test_bad_input_and_missing_key(client, api):
    assert client.get("/watch").json()["items"] == [] and api.get("short").status_code == 401
    assert client.post("/watch", json={"address": SOL, "chain": "solana"}).status_code == 401
    assert api.add(address="not-an-address").status_code == 422 and api.add(chain="tron").status_code == 422
    api.state["card"] = None
    assert api.add().status_code == 422, "no data means there is no baseline to compare with"


def test_adding_twice_is_harmless_and_the_list_is_capped(api, monkeypatch):
    api.add()
    assert len(api.add().json()["items"]) == 1
    monkeypatch.setattr(watch, "MAX_PER_LIST", 1)
    assert api.add(address=EVM, chain="ethereum").status_code == 409
    monkeypatch.setattr(watch, "MAX_TOKENS_TOTAL", 1)
    assert api.add(key=OTHER, address=EVM, chain="ethereum").status_code == 503
    assert api.add(key=OTHER).status_code == 200, "a token that is already being checked costs nothing more"


def test_switch_off(api, monkeypatch):
    monkeypatch.setenv("SENTINEL_WATCH", "0")
    assert api.get().status_code == 404


def test_adding_is_rate_limited_but_reading_is_not():
    import prod
    assert prod.classify("/watch", "POST") == "expensive" and prod.classify("/watch", "GET") is None


def test_idle_lists_are_deleted(api):
    api.add()
    watch.cleanup(time.time() + (watch.IDLE_DAYS - 1) * 86400)
    assert watch.run_due(time.time() + 3600, checker=lambda c, a: card()) == 1
    watch.cleanup(time.time() + (watch.IDLE_DAYS + 1) * 86400)
    assert watch.run_due(time.time() + 9e6, checker=lambda c, a: card()) == 0


# ------------------------------------------------------------------------ Telegram
@pytest.fixture
def bot(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:test-not-real")
    monkeypatch.setenv("TELEGRAM_BOT_USERNAME", "sentinel_test_bot")
    sent, updates = [], []

    def fake(method, body):
        if method == "getUpdates":
            return {"status": 200, "result": [u for u in updates if u["update_id"] >= body["offset"]]}
        sent.append((body["chat_id"], body["text"]))
        return {"status": 200, "ok": True}
    monkeypatch.setattr(watch, "_telegram", fake)
    return sent, updates


def _msg(uid, text, chat=77, kind="private"):
    return {"update_id": uid, "message": {"chat": {"id": chat, "type": kind}, "text": text}}


def test_telegram_is_off_without_a_bot(api):
    assert api.post("/watch/telegram").status_code == 404 and api.get().json()["telegram"]["available"] is False


def test_telegram_link_alert_and_stop(api, bot):
    sent, updates = bot
    api.add()
    code = api.post("/watch/telegram").json()["url"].split("start=")[1]
    updates.append(_msg(1, f"/start {code}"))
    watch.poll_telegram()
    assert api.get().json()["telegram"]["linked"] is True and "Linked" in sent[-1][1]
    for after in (16 * 60, 40 * 60):
        api.tick(card(liquidity=5_000), after)
    assert sent[-1][0] == "77" and "Liquidity fell 95%" in sent[-1][1] and SOL in sent[-1][1]
    updates.append(_msg(2, f"/start {code}", chat=99))          # a code works once
    updates.append(_msg(3, "/stop"))
    watch.poll_telegram()
    assert api.get().json()["telegram"]["linked"] is False and any("expired" in t for c, t in sent if c == "99")


def test_group_chats_and_expired_codes_cannot_link(api, bot):
    sent, updates = bot
    code = api.post("/watch/telegram").json()["url"].split("start=")[1]
    updates.append(_msg(1, f"/start {code}", kind="group"))
    watch.poll_telegram()
    assert api.get().json()["telegram"]["linked"] is False and sent == []
    updates.append(_msg(2, f"/start {code}"))
    watch.poll_telegram(time.time() + watch.LINK_CODE_SECONDS + 5)
    assert api.get().json()["telegram"]["linked"] is False


def test_telegram_errors_do_not_log_the_token(monkeypatch, caplog):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:super-secret-value")
    monkeypatch.setenv("TELEGRAM_BOT_USERNAME", "sentinel_test_bot")
    assert watch._telegram("getUpdates", {}) is None           # the test-suite blocks the network
    assert "super-secret-value" not in caplog.text
