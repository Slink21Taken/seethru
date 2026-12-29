"""
watch.py -- saved tokens that Seethru re-checks by itself, with alerts when something gets worse.

This is the part of Seethru that acts without being asked: a background thread re-runs the normal verification pipeline
(no LLM, so it costs no model quota) for every saved token and compares the result with that token's baseline.

Alert rules (all computed in code, all in ``compare``): holders may no longer be able to sell, mint/freeze authority is
back, the risk score rose, liquidity or price dropped sharply, one wallet can now withdraw the pool, or several outlets
report bad news about an established token. Two principles:
  * CONFIRM BEFORE ALERTING. A change must still be there on a second check a few minutes later; one odd provider answer
    is not an event.
  * MISSING DATA IS NOT BAD NEWS. A field a provider did not return is skipped. If a token cannot be checked at all
    several times in a row, that is said once, as exactly that.

No accounts: the browser makes a random key, and the server stores only its SHA-256. Whoever has the key sees that list.
Delivery: in the app, plus an optional Telegram bot (TELEGRAM_BOT_TOKEN + TELEGRAM_BOT_USERNAME).

Storage is SQLite at WATCH_DB (default watch.db). On Render put it on a persistent disk (paid plans), or saved tokens vanish on every deploy.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import secrets
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Callable, Iterator

import requests
from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field, field_validator

from chains import EVM_CHAINS, normalize_chain
from safety import clean_text

log = logging.getLogger("sentinel.watch")
router = APIRouter()

MAX_PER_LIST = 10
MAX_TOKENS_TOTAL = 60               # distinct tokens; see SECONDS_BETWEEN_CHECKS
SECONDS_BETWEEN_CHECKS = 13         # at most ~4.6 checks a minute: leaves half of GoPlus's ~10 a minute to visitors
MAX_ALERTS_KEPT = 50
CONFIRM_AFTER_SECONDS = 660         # longer than orchestrate's 10-minute GoPlus cache, so the second look is a fresh one
FAILURES_BEFORE_NOTICE = 4
IDLE_DAYS = 30                      # lists nobody opens any more (and that have no Telegram chat) are deleted
LINK_CODE_SECONDS = 15 * 60

RISK_RISE_POINTS = 15
LIQUIDITY_DROP, LIQUIDITY_COLLAPSE = 0.40, 0.80
PRICE_DROP = 0.50
LP_WITHDRAWABLE_RISE = 30.0

_ADDRESS = re.compile(r"^(0x[0-9a-fA-F]{40}|[1-9A-HJ-NP-Za-km-z]{32,44})$")
_KEY = re.compile(r"^[A-Za-z0-9_-]{32,64}$")


def enabled() -> bool:
    return os.environ.get("SENTINEL_WATCH", "1").strip().lower() not in {"0", "false", "no", "off"}


def interval_seconds() -> int:
    try:
        minutes = int(os.environ.get("SENTINEL_WATCH_MINUTES", "") or 15)
    except ValueError:
        minutes = 15
    return max(5, min(24 * 60, minutes)) * 60


# ------------------------------------------------------------------- storage
_SCHEMA = """
CREATE TABLE IF NOT EXISTS lists (id TEXT PRIMARY KEY, seen_at REAL NOT NULL, chat_id TEXT);
CREATE TABLE IF NOT EXISTS watches (
    list_id TEXT NOT NULL, chain TEXT NOT NULL, address TEXT NOT NULL, label TEXT NOT NULL, added_at REAL NOT NULL,
    baseline TEXT NOT NULL, latest TEXT NOT NULL, pending TEXT NOT NULL DEFAULT '[]', failures INTEGER NOT NULL DEFAULT 0,
    checked_at REAL NOT NULL, due_at REAL NOT NULL, PRIMARY KEY (list_id, chain, address));
CREATE INDEX IF NOT EXISTS idx_watches_due ON watches (due_at);
CREATE TABLE IF NOT EXISTS alerts (
    id INTEGER PRIMARY KEY AUTOINCREMENT, list_id TEXT NOT NULL, chain TEXT NOT NULL, address TEXT NOT NULL, label TEXT NOT NULL,
    kind TEXT NOT NULL, severity TEXT NOT NULL, message TEXT NOT NULL, created_at REAL NOT NULL, is_read INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS idx_alerts_list ON alerts (list_id, id);
CREATE TABLE IF NOT EXISTS link_codes (code TEXT PRIMARY KEY, list_id TEXT NOT NULL, expires_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""
_ready_paths: set[str] = set()
_db_lock = threading.Lock()


def _db_path() -> str:
    return os.environ.get("WATCH_DB", "").strip() or "watch.db"


@contextmanager
def _db() -> Iterator[sqlite3.Connection]:
    path = _db_path()
    conn = sqlite3.connect(path, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        with _db_lock:
            if path not in _ready_paths:
                conn.executescript(_SCHEMA)
                _ready_paths.add(path)
        yield conn
        conn.commit()
    finally:
        conn.close()


def _iso(ts: float | None) -> str | None:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if ts else None


# ------------------------------------------------------- checking one token
def check(chain: str, address: str) -> dict | None:
    """Run the normal pipeline for one exact contract. None when it produced nothing usable."""
    import app as app_module   # lazy: app.py includes this router
    candidate = {"claim_type": "contract_address", "ticker": None, "contract_address": address, "chain": chain, "confidence": None,
                 "summary": f"Watched contract {address}", "source": "watchlist", "message_timestamp": None}
    from sentinel_agent import adapters
    scored = adapters.verify_candidate(candidate, {})
    return scored if (scored.get("score") or {}).get("data_completeness") in ("complete", "partial") else None


def _num(v: Any) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def snapshot(scored: dict) -> dict[str, Any]:
    """The few facts that are compared between checks. Absent = the provider did not say."""
    from score import RULES_VERSION, is_established, market_result
    tools, score = scored.get("tool_results") or {}, scored.get("score") or {}

    def data(*names: str) -> dict:
        for n in names:
            r = tools.get(n) or {}
            if r.get("status") == "ok" and (r.get("data") or {}).get("found"):
                return r["data"]
        return {}
    market = market_result(tools)
    dex = (market.get("data") or {}) if market.get("status") == "ok" and (market.get("data") or {}).get("found") else {}
    auth, sec = data("helius", "goplus"), data("goplus_solana", "goplus")
    # Liquidity is only comparable within one provider (BONK: DexScreener $603K, GeckoTerminal $1.26M, Birdeye $4.05M), so a
    # fallback check records none and the baseline keeps DexScreener's: a provider switch must not read as a liquidity move.
    # Prices agree across providers. A fallback check is never "complete", so its risk score is not recorded either.
    snap: dict[str, Any] = {
        "risk_score": score.get("risk_score") if score.get("data_completeness") == "complete" else None,
        "verification": score.get("verification"), "unsellable": bool(score.get("unsellable")) if sec or auth else None,
        "liquidity_usd": None if dex.get("fallback") else _num(dex.get("liquidity_usd")), "price_usd": _num(dex.get("price_usd")),
        "mint_renounced": auth.get("mint_authority_renounced"), "freeze_renounced": auth.get("freeze_authority_renounced"),
        "lp_withdrawable": sec.get("lp_top_unlocked_percent"), "rules": RULES_VERSION,
    }
    if is_established(scored):      # headlines are found by ticker, so a clone would otherwise inherit the real token's news
        snap["news"] = {str(s["id"]): clean_text(s.get("headline"), max_len=140) for s in (scored.get("news_context") or {}).get("stories") or []
                        if s.get("id") and int(s.get("source_count") or 1) >= 2
                        and (s.get("sentiment") or {}).get("label") == "bearish"}
    return {k: v for k, v in snap.items() if v is not None}


def _usd(v: float) -> str:
    return f"${v / 1e6:,.2f}M" if v >= 1e6 else f"${v:,.0f}" if v >= 1 else f"${v:.8f}".rstrip("0")


def compare(base: dict, now: dict) -> list[dict[str, str]]:
    """Changes for the worse between a baseline and a new snapshot. Only fields present in BOTH are compared."""
    out: list[dict[str, str]] = []

    def add(kind: str, severity: str, message: str, *fields: str) -> None:
        out.append({"kind": kind, "severity": severity, "message": message, "fields": list(fields)})

    both = {k for k in base if k in now}
    if base.get("rules") != now.get("rules"):
        # The score was computed with other rules. A higher number would say that Seethru changed, not the token.
        both.discard("risk_score")
    if "unsellable" in both and now["unsellable"] and not base["unsellable"]:
        add("unsellable", "critical", "Holders may no longer be able to sell this token.", "unsellable", "risk_score")
    for key, name in (("mint_renounced", "Mint"), ("freeze_renounced", "Freeze")):
        if key in both and base[key] is True and now[key] is False:
            add(key, "critical", f"{name} authority was renounced before and is active again.", key, "risk_score")
    if "risk_score" in both and now["risk_score"] - base["risk_score"] >= RISK_RISE_POINTS and not out:
        add("risk", "critical" if now["risk_score"] > 60 else "warning",
            f"Risk score rose from {base['risk_score']} to {now['risk_score']} out of 100.", "risk_score")
    if "liquidity_usd" in both and base["liquidity_usd"] > 0:
        drop = 1 - now["liquidity_usd"] / base["liquidity_usd"]
        if drop >= LIQUIDITY_DROP:
            add("liquidity", "critical" if drop >= LIQUIDITY_COLLAPSE else "warning",
                f"Liquidity fell {drop:.0%}, from {_usd(base['liquidity_usd'])} to {_usd(now['liquidity_usd'])}.", "liquidity_usd")
    if "price_usd" in both and base["price_usd"] > 0:
        drop = 1 - now["price_usd"] / base["price_usd"]
        if drop >= PRICE_DROP:
            add("price", "warning", f"Price fell {drop:.0%} since the last reference check.", "price_usd")
    if "lp_withdrawable" in both and now["lp_withdrawable"] - base["lp_withdrawable"] >= LP_WITHDRAWABLE_RISE:
        add("lp", "critical", f"One wallet can now withdraw {now['lp_withdrawable']:.0f}% of the pool (was {base['lp_withdrawable']:.0f}%).", "lp_withdrawable")
    if "news" in both:
        fresh = [h for sid, h in now["news"].items() if sid not in base["news"]]
        if fresh:
            add("news", "warning", f"Several outlets report: \"{fresh[0]}\"" + (f" (+{len(fresh) - 1} more)" if len(fresh) > 1 else ""), "news")
    return out


def roll_baseline(base: dict, now: dict, alerted: list[dict]) -> dict:
    """What the next check is compared with: alerted fields move to the new value (no repeats), improvements are locked in,
    slow declines keep the old reference so they still add up to an alert."""
    out = dict(base)
    moved = {f for a in alerted for f in a["fields"]}
    for key, value in now.items():
        if key not in base or key in moved or key == "rules" or (key == "risk_score" and base.get("rules") != now.get("rules")):
            out[key] = value
        elif key == "news":
            out[key] = {**base[key], **value}
        elif key in ("risk_score", "lp_withdrawable"):
            out[key] = min(base[key], value)
        elif key in ("liquidity_usd", "price_usd"):
            out[key] = max(base[key], value)
        elif key in ("mint_renounced", "freeze_renounced", "unsellable", "verification"):
            out[key] = value if (key == "verification" or value != base[key]) and not _worse(key, base[key], value) else base[key]
    if isinstance(out.get("news"), dict) and len(out["news"]) > 40:
        out["news"] = dict(list(out["news"].items())[-40:])
    return out


def _worse(key: str, before: Any, after: Any) -> bool:
    return (key == "unsellable" and after and not before) or (key.endswith("_renounced") and before is True and after is False)


# ----------------------------------------------------------------- the scheduler
def run_due(now: float | None = None, *, checker: Callable[[str, str], dict | None] | None = None, limit: int = 10) -> int:
    """Check every token that is due (each distinct contract once, however many lists hold it). -> tokens checked."""
    now = time.time() if now is None else now
    checker = checker or check
    with _db() as db:
        due = db.execute("SELECT chain, address FROM watches WHERE due_at <= ? GROUP BY chain, address ORDER BY MIN(due_at) LIMIT ?",
                         (now, limit)).fetchall()
    for token in due:
        try:
            scored = checker(token["chain"], token["address"])
        except Exception as exc:  # noqa: BLE001 - one token must never stop the others
            log.warning("watch check failed: %s", type(exc).__name__)
            scored = None
        _apply(token["chain"], token["address"], snapshot(scored) if scored else None, now)
    return len(due)


def _apply(chain: str, address: str, snap: dict | None, now: float) -> None:
    outbox: list[tuple[str, str]] = []
    with _db() as db:
        rows = db.execute("SELECT w.*, l.chat_id FROM watches w JOIN lists l ON l.id = w.list_id WHERE chain = ? AND address = ? AND due_at <= ?",
                          (chain, address, now)).fetchall()
        for row in rows:
            key = (row["list_id"], chain, address)
            if snap is None:
                failures = row["failures"] + 1
                db.execute("UPDATE watches SET failures = ?, due_at = ? WHERE list_id = ? AND chain = ? AND address = ?",
                           (failures, now + interval_seconds(), *key))
                found = ([{"kind": "unchecked", "severity": "info", "message": "Seethru could not get data for this token several times in a row. "
                           "That may be a provider outage; it is not a finding about the token."}] if failures == FAILURES_BEFORE_NOTICE else [])
            else:
                base = json.loads(row["baseline"])
                changes = compare(base, snap)
                pending = set(json.loads(row["pending"]))
                found = [c for c in changes if c["kind"] in pending]              # seen on two checks in a row
                waiting = [c["kind"] for c in changes if c["kind"] not in pending]
                # an unconfirmed change must not be rolled into the baseline yet
                held = {f for c in changes if c["kind"] in waiting for f in c["fields"]}
                rolled = roll_baseline(base, {k: v for k, v in snap.items() if k not in held}, found)
                db.execute("UPDATE watches SET baseline = ?, latest = ?, pending = ?, failures = 0, checked_at = ?, due_at = ? "
                           "WHERE list_id = ? AND chain = ? AND address = ?",
                           (json.dumps(rolled), json.dumps(snap), json.dumps(waiting), now,
                            now + (CONFIRM_AFTER_SECONDS if waiting else interval_seconds()), *key))
            for a in found:
                db.execute("INSERT INTO alerts (list_id, chain, address, label, kind, severity, message, created_at) VALUES (?,?,?,?,?,?,?,?)",
                           (row["list_id"], chain, address, row["label"], a["kind"], a["severity"], a["message"], now))
                if row["chat_id"]:
                    outbox.append((row["chat_id"], f"Seethru alert: {row['label']} ({chain})\n{a['message']}\n{address}\n\nNot financial advice. Send /stop to unlink."))
            if found:
                db.execute("DELETE FROM alerts WHERE list_id = ? AND id NOT IN (SELECT id FROM alerts WHERE list_id = ? ORDER BY id DESC LIMIT ?)",
                           (row["list_id"], row["list_id"], MAX_ALERTS_KEPT))
    for chat_id, text in outbox:         # after the commit: a slow Telegram must not hold the database
        _telegram_send(chat_id, text)


def cleanup(now: float | None = None) -> None:
    now = time.time() if now is None else now
    with _db() as db:
        db.execute("DELETE FROM link_codes WHERE expires_at < ?", (now,))
        old = [r["id"] for r in db.execute("SELECT id FROM lists WHERE seen_at < ? AND chat_id IS NULL", (now - IDLE_DAYS * 86400,))]
        for list_id in old:
            for table, col in (("watches", "list_id"), ("alerts", "list_id"), ("lists", "id")):
                db.execute(f"DELETE FROM {table} WHERE {col} = ?", (list_id,))     # noqa: S608 - constant names


# ------------------------------------------------------------------ Telegram bot
def _bot() -> tuple[str, str] | None:
    token, name = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip(), os.environ.get("TELEGRAM_BOT_USERNAME", "").strip().lstrip("@")
    return (token, name) if token and re.fullmatch(r"\w{4,40}", name) else None


def _telegram(method: str, body: dict) -> dict | None:
    """One Bot API call. The token is part of the URL, so errors are logged by type only and never re-raised."""
    bot = _bot()
    if not bot:
        return None
    try:
        resp = requests.post(f"https://api.telegram.org/bot{bot[0]}/{method}", json=body, timeout=10)
        return {"status": resp.status_code, **(resp.json() if resp.content else {})}
    except Exception as exc:  # noqa: BLE001
        log.warning("telegram %s failed: %s", method, type(exc).__name__)
        return None


def _telegram_send(chat_id: str, text: str) -> None:
    res = _telegram("sendMessage", {"chat_id": chat_id, "text": text[:3500], "link_preview_options": {"is_disabled": True}})   # plain text: no markup to inject
    if res and res.get("status") == 403:            # the user blocked the bot
        with _db() as db:
            db.execute("UPDATE lists SET chat_id = NULL WHERE chat_id = ?", (chat_id,))


def poll_telegram(now: float | None = None) -> None:
    """Handle "/start <code>" (link a list to a chat) and "/stop" (unlink)."""
    now = time.time() if now is None else now
    with _db() as db:
        row = db.execute("SELECT value FROM meta WHERE key = 'tg_offset'").fetchone()
    res = _telegram("getUpdates", {"offset": int(row["value"]) if row else 0, "timeout": 0, "allowed_updates": ["message"]})
    for upd in (res or {}).get("result") or []:
        msg = upd.get("message") or {}
        chat = msg.get("chat") or {}
        chat_id, text = str(chat.get("id") or ""), str(msg.get("text") or "").strip()
        reply = None
        with _db() as db:
            db.execute("INSERT INTO meta (key, value) VALUES ('tg_offset', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value", (str(int(upd["update_id"]) + 1),))
            if chat_id and chat.get("type") == "private":
                start = re.fullmatch(r"/start\s+([A-Za-z0-9_-]{16,64})", text)
                if start:
                    code = db.execute("SELECT list_id FROM link_codes WHERE code = ? AND expires_at >= ?", (start.group(1), now)).fetchone()
                    if code:
                        db.execute("UPDATE lists SET chat_id = ? WHERE id = ?", (chat_id, code["list_id"]))
                        db.execute("DELETE FROM link_codes WHERE code = ?", (start.group(1),))
                        reply = "Linked. Alerts for your Seethru watchlist will arrive here. Send /stop to unlink."
                    else:
                        reply = "That link has expired. Open your Seethru watchlist and choose Connect Telegram again."
                elif text == "/stop":
                    db.execute("UPDATE lists SET chat_id = NULL WHERE chat_id = ?", (chat_id,))
                    reply = "Unlinked. You will not get any more alerts here."
                elif text.startswith("/start"):
                    reply = "Open your Seethru watchlist and choose Connect Telegram to link this chat."
        if reply:
            _telegram_send(chat_id, reply)


_stop = threading.Event()
_thread: threading.Thread | None = None


def _loop() -> None:
    last_cleanup = last_poll = last_check = 0.0
    while not _stop.wait(3):
        try:
            now = time.time()
            if _bot():
                with _db() as db:
                    linking = db.execute("SELECT 1 FROM link_codes WHERE expires_at >= ? LIMIT 1", (now,)).fetchone()
                if now - last_poll >= (3 if linking else 30):
                    last_poll = now
                    poll_telegram(now)
            if now - last_check >= SECONDS_BETWEEN_CHECKS and run_due(now, limit=1):
                last_check = now
            if now - last_cleanup > 3600:
                last_cleanup = now
                cleanup(now)
        except Exception as exc:  # noqa: BLE001 - the thread must outlive any single failure
            log.warning("watch loop error: %s", type(exc).__name__)


def start() -> None:
    """Start the background thread once (startup hook). SENTINEL_WATCH_SCHEDULER=0 keeps it off, e.g. in tests."""
    global _thread
    if not enabled() or os.environ.get("SENTINEL_WATCH_SCHEDULER", "1") == "0" or (_thread and _thread.is_alive()):
        return
    _stop.clear()
    _thread = threading.Thread(target=_loop, name="sentinel-watch", daemon=True)
    _thread.start()


def stop() -> None:
    _stop.set()


# -------------------------------------------------------------------------- HTTP
class TokenRef(BaseModel):
    address: str = Field(..., max_length=64)
    chain: str = Field(..., max_length=20)

    @field_validator("address")
    @classmethod
    def _address(cls, v: str) -> str:
        v = v.strip()
        if not _ADDRESS.match(v):
            raise ValueError("invalid contract address")
        return v.lower() if v.startswith("0x") else v

    @field_validator("chain")
    @classmethod
    def _chain(cls, v: str) -> str:
        chain = normalize_chain(v)
        if chain != "solana" and chain not in EVM_CHAINS:
            raise ValueError("unsupported chain")
        return chain


def _list_id(key: str | None) -> str:
    if not enabled():
        raise HTTPException(status_code=404, detail="Not Found")
    if not key or not _KEY.match(key):
        raise HTTPException(status_code=401, detail="missing or invalid watchlist key")
    return hashlib.sha256(key.encode()).hexdigest()


def _state(list_id: str) -> dict:
    now = time.time()
    with _db() as db:
        db.execute("UPDATE lists SET seen_at = ? WHERE id = ?", (now, list_id))
        info = db.execute("SELECT chat_id FROM lists WHERE id = ?", (list_id,)).fetchone()
        items = db.execute("SELECT * FROM watches WHERE list_id = ? ORDER BY added_at DESC", (list_id,)).fetchall()
        alerts = db.execute("SELECT * FROM alerts WHERE list_id = ? ORDER BY id DESC LIMIT ?", (list_id, MAX_ALERTS_KEPT)).fetchall()
    return {
        "items": [{"chain": r["chain"], "address": r["address"], "label": r["label"], "added_at": _iso(r["added_at"]), "checked_at": _iso(r["checked_at"]),
                   "failures": r["failures"], "confirming": bool(json.loads(r["pending"])),
                   **{k: v for k, v in json.loads(r["latest"]).items() if k in ("risk_score", "verification", "liquidity_usd", "price_usd", "unsellable")}}
                  for r in items],
        "alerts": [{"id": r["id"], "chain": r["chain"], "address": r["address"], "label": r["label"], "kind": r["kind"], "severity": r["severity"],
                    "message": r["message"], "created_at": _iso(r["created_at"]), "read": bool(r["is_read"])} for r in alerts],
        "unread": sum(1 for r in alerts if not r["is_read"]),
        "limits": {"max_items": MAX_PER_LIST, "interval_minutes": interval_seconds() // 60},
        "telegram": {"available": _bot() is not None, "linked": bool(info and info["chat_id"])},
    }


@router.get("/watch")
def get_watch(x_watch_key: str | None = Header(None)):
    if enabled() and not x_watch_key:
        return _state("")               # a browser that has saved nothing yet: an empty list, and "this server has the feature"
    return _state(_list_id(x_watch_key))


@router.post("/watch")
def add_watch(ref: TokenRef, x_watch_key: str | None = Header(None)):
    list_id = _list_id(x_watch_key)
    with _db() as db:
        mine = db.execute("SELECT chain, address FROM watches WHERE list_id = ?", (list_id,)).fetchall()
        known = db.execute("SELECT 1 FROM watches WHERE chain = ? AND address = ? LIMIT 1", (ref.chain, ref.address)).fetchone()
        total = db.execute("SELECT COUNT(*) AS n FROM (SELECT DISTINCT chain, address FROM watches)").fetchone()["n"]
    if any(r["chain"] == ref.chain and r["address"] == ref.address for r in mine):
        return _state(list_id)
    if len(mine) >= MAX_PER_LIST:
        raise HTTPException(status_code=409, detail=f"A watchlist holds up to {MAX_PER_LIST} tokens. Remove one first.")
    if not known and total >= MAX_TOKENS_TOTAL:
        raise HTTPException(status_code=503, detail="Seethru is watching as many tokens as it can right now. Please try again later.")
    scored = check(ref.chain, ref.address)
    if scored is None:
        raise HTTPException(status_code=422, detail="Seethru got no data for that contract, so there is nothing to compare later checks with.")
    snap = json.dumps(snapshot(scored))
    label = clean_text(scored.get("ticker"), max_len=24).lstrip("$") or f"{ref.address[:6]}...{ref.address[-4:]}"
    now = time.time()
    with _db() as db:
        db.execute("INSERT OR IGNORE INTO lists (id, seen_at) VALUES (?, ?)", (list_id, now))
        db.execute("INSERT OR IGNORE INTO watches (list_id, chain, address, label, added_at, baseline, latest, checked_at, due_at) "
                   "SELECT ?,?,?,?,?,?,?,?,? WHERE (SELECT COUNT(*) FROM watches WHERE list_id = ?) < ?",
                   (list_id, ref.chain, ref.address, label, now, snap, snap, now, now + interval_seconds(), list_id, MAX_PER_LIST))
    return _state(list_id)


@router.post("/watch/remove")
def remove_watch(ref: TokenRef, x_watch_key: str | None = Header(None)):
    list_id = _list_id(x_watch_key)
    with _db() as db:
        db.execute("DELETE FROM watches WHERE list_id = ? AND chain = ? AND address = ?", (list_id, ref.chain, ref.address))
    return _state(list_id)


@router.post("/watch/read")
def mark_read(x_watch_key: str | None = Header(None)):
    list_id = _list_id(x_watch_key)
    with _db() as db:
        db.execute("UPDATE alerts SET is_read = 1 WHERE list_id = ?", (list_id,))
    return _state(list_id)


@router.post("/watch/telegram")
def link_telegram(x_watch_key: str | None = Header(None)):
    """A one-time link that opens the bot; the chat is linked when the user presses Start there."""
    list_id = _list_id(x_watch_key)
    bot = _bot()
    if not bot:
        raise HTTPException(status_code=404, detail="Telegram alerts are not set up on this server.")
    code, now = secrets.token_urlsafe(24), time.time()
    with _db() as db:
        db.execute("INSERT OR IGNORE INTO lists (id, seen_at) VALUES (?, ?)", (list_id, now))
        db.execute("DELETE FROM link_codes WHERE list_id = ?", (list_id,))
        db.execute("INSERT INTO link_codes (code, list_id, expires_at) VALUES (?, ?, ?)", (code, list_id, now + LINK_CODE_SECONDS))
    return {"url": f"https://t.me/{bot[1]}?start={code}", "expires_in": LINK_CODE_SECONDS}


@router.post("/watch/telegram/unlink")
def unlink_telegram(x_watch_key: str | None = Header(None)):
    list_id = _list_id(x_watch_key)
    with _db() as db:
        db.execute("UPDATE lists SET chat_id = NULL WHERE id = ?", (list_id,))
    return _state(list_id)
