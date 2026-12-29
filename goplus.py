"""
GoPlus Security — Token Security API caller for EVM/Base chains.

New file. Fills the gap orchestrate.py currently has for non-Solana chains:
call_helius is Solana-only (DAS getAsset), so today any contract_address
candidate on an EVM chain gets dexscreener-only coverage and a logged
"tool_skipped" event for helius. This module is the EVM-side counterpart —
NOT a replacement for call_helius, a parallel path dispatched by chain.

Endpoint: GET /api/v1/token_security/{chain_id}?contract_addresses={address}
  - Works without a key, but keyless use allows only about 10 calls a minute for the whole server (measured Dec 2026),
    then code 4029 on HTTP 200 (see _result). With GOPLUS_APP_KEY and GOPLUS_SECRET set, every call carries an access
    token (see _access_token) and gets the plan's own quota. If the token cannot be had, calls go out keyless as before.
  - chain_id is numeric: Ethereum mainnet = 1, Base = 8453 (both confirmed
    present in GoPlus's current supported-chain enum).
  - Response is keyed by lowercased contract address:
      {"code": 1, "message": "OK", "result": {"0xabc...": {...fields...}}}
    an empty result means GoPlus does not know the token (found=False); any other code is an outage and raises.

Field mapping used here (see docs for full schema — only a subset is
surfaced; the rest can be added to the return dict later without touching
score.py as long as these three keys stay stable):
  - mint_authority_renounced  <- NOT is_mintable == "1"
      (GoPlus: "1" = contract CAN mint more supply = NOT renounced)
  - freeze_authority_renounced <- NOT (is_blacklisted == "1")
      (closest EVM analogue to Solana's freeze authority: a contract-level
      blacklist function lets the owner block specific addresses from
      trading, same practical effect as Solana's freeze authority)
  - is_honeypot / buy_tax / sell_tax  <- EVM-specific risk signals with NO
      Solana/Helius equivalent. Scored in score.py (contract-risk section).
  - holders / lp_holders / owner powers -> concentration, LP-lock and owner checks

GoPlus fields are strings ("1"/"0"), not booleans, and missing/null means
"unknown" exactly like Helius's three-state contract. The parsing below
mirrors call_helius's None-means-unknown convention so score.py's existing
reasons logic (which already branches on True / False / None) needs zero
changes to consume mint_authority_renounced / freeze_authority_renounced
from this module.
"""

from __future__ import annotations

import hashlib
import logging
import os
import threading
import time
from typing import Any

import requests

from safety import SafeError
from wallet_labels import label_for

GOPLUS_ROOT = "https://api.gopluslabs.io/api/v1/"
GOPLUS_BASE = "https://api.gopluslabs.io/api/v1/token_security"
GOPLUS_TOKEN_URL = "https://api.gopluslabs.io/api/v1/token"
REQUEST_TIMEOUT_SECONDS = 5

log = logging.getLogger("sentinel.goplus")

# ---- Access token (paid plan) -------------------------------------------------------------------------------------------
# POST /api/v1/token with {app_key, time (unix seconds), sign = sha1(app_key + time + app_secret)} returns access_token and
# expires_in; data calls then send "Authorization: Bearer <token>" (docs.gopluslabs.io, getAccessTokenUsingPOST and
# tokenSecurityUsingGET_1). The docs do not give the unit of expires_in, so _expiry_from reads it defensively.
TOKEN_REFRESH_MARGIN_SECONDS = 300      # renew five minutes before it runs out
TOKEN_DEFAULT_LIFETIME_SECONDS = 3600   # when expires_in is missing or unreadable
TOKEN_RETRY_AFTER_FAILURE_SECONDS = 60  # one failed sign-in must not add a slow request to every check
_token_lock = threading.Lock()
_token: dict[str, Any] = {"value": None, "expires_at": 0.0, "retry_at": 0.0}


def _credentials() -> tuple[str, str] | None:
    key = (os.environ.get("GOPLUS_APP_KEY") or "").strip()
    secret = (os.environ.get("GOPLUS_SECRET") or os.environ.get("GOPLUS_APP_SECRET") or "").strip()
    return (key, secret) if key and secret else None


def sign(app_key: str, timestamp: int, app_secret: str) -> str:
    return hashlib.sha1(f"{app_key}{timestamp}{app_secret}".encode()).hexdigest()


def _expiry_from(expires_in: Any, now: float) -> float:
    """expires_in as an absolute time when it looks like one (seconds or ms since 1970), else a lifetime in seconds."""
    value = _num(expires_in)
    if value is None or value <= 0:
        return now + TOKEN_DEFAULT_LIFETIME_SECONDS
    if value > 1e12:            # absolute, milliseconds
        return value / 1000
    if value > 1e9:             # absolute, seconds
        return value
    return now + value


def _access_token() -> str | None:
    """A valid access token, or None (no credentials, or sign-in failed recently): the caller then goes out keyless."""
    creds = _credentials()
    if creds is None:
        return None
    with _token_lock:
        now = time.time()
        if _token["value"] and now < _token["expires_at"] - TOKEN_REFRESH_MARGIN_SECONDS:
            return _token["value"]
        if now < _token["retry_at"]:
            return None
        key, secret = creds
        stamp = int(now)
        try:
            resp = requests.post(GOPLUS_TOKEN_URL, json={"app_key": key, "time": stamp, "sign": sign(key, stamp, secret)},
                                 timeout=REQUEST_TIMEOUT_SECONDS)
            resp.raise_for_status()
            payload = resp.json()
            result = payload.get("result") if isinstance(payload, dict) else None
            value = result.get("access_token") if isinstance(result, dict) else None
            if payload.get("code") != 1 or not value:
                raise SafeError(f"sign-in refused (code {payload.get('code')})")
        except Exception as exc:  # noqa: BLE001 -- never fail a check because the paid sign-in failed
            _token.update(value=None, expires_at=0.0, retry_at=now + TOKEN_RETRY_AFTER_FAILURE_SECONDS)
            log.warning("GoPlus access token unavailable (%s); calling keyless", type(exc).__name__ if not isinstance(exc, SafeError) else exc)
            return None
        _token.update(value=str(value), expires_at=_expiry_from(result.get("expires_in"), now), retry_at=0.0)
        return _token["value"]


def _forget_token() -> None:
    with _token_lock:
        _token.update(value=None, expires_at=0.0)


# Endpoints that refused the access token although sign-in worked. Seen live on Render, 14 Dec 2026: with the paid key the
# Solana endpoint answered every call with an error code, so every Solana card lost its holder and LP-lock data while
# /ready said "token". Such an endpoint is called keyless from then on (its own free limit applies).
_KEYLESS_ONLY: set[str] = set()
_REFUSED: dict[str, Any] = {}     # endpoint -> what GoPlus answered the signed call (HTTP status or code), shown on /ready
_ANSWERED = {1, 2, 4029}      # ok, partial data, rate limited: an answer, not a refusal of the token


def _code(resp: requests.Response) -> Any:
    try:
        payload = resp.json()
    except Exception:  # noqa: BLE001
        return None
    return payload.get("code") if isinstance(payload, dict) else None


def _get(url: str, params: dict[str, Any]) -> requests.Response:
    """GET with the access token when there is one. A 401 drops the token, so the next attempt signs in again. An endpoint that
    refuses a valid token is retried keyless once and, if that works, called keyless from then on."""
    token = None if url in _KEYLESS_ONLY else _access_token()
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    resp = requests.get(url, params=params, headers=headers, timeout=REQUEST_TIMEOUT_SECONDS)
    if not token:
        return resp
    if resp.status_code == 401:          # an expired token: sign in again next time, nothing more
        _forget_token()
        return resp
    refused = resp.status_code == 403 or (resp.status_code == 200 and _code(resp) not in _ANSWERED)
    if refused:
        _REFUSED[url.replace(GOPLUS_ROOT, "")] = _code(resp) if resp.status_code == 200 else f"HTTP {resp.status_code}"
        keyless = requests.get(url, params=params, headers={}, timeout=REQUEST_TIMEOUT_SECONDS)
        if keyless.status_code == 200 and _code(keyless) == 1:
            _KEYLESS_ONLY.add(url)
            log.warning("GoPlus refused the access token on %s (HTTP %s, code %s); calling it keyless from now on",
                        url, resp.status_code, _code(resp))
            return keyless
    return resp


def refused_endpoints() -> dict[str, Any]:
    """{endpoint: GoPlus's answer} for endpoints that refused the paid token (a quota or plan problem shows here)."""
    return dict(_REFUSED)


def auth_status() -> str:
    """For /ready: "token", "keyless" (no credentials) or "keyless-fallback" (credentials set, sign-in failing)."""
    if _credentials() is None:
        return "keyless"
    return "token" if _access_token() else "keyless-fallback"

# Chain name (as used elsewhere in this pipeline, e.g. candidate["chain"])
# -> GoPlus numeric chain_id. Extend as needed; unlisted chains raise a
# clear error rather than silently hitting a wrong/nonexistent chain_id.
# QA FIX: this table only knew base/ethereum, so every BSC / Polygon / Arbitrum /
# Optimism / Avalanche token raised "no GoPlus chain_id mapping" and was reported
# as "authority check unavailable" even though GoPlus supports all of them. It now
# derives from chains.EVM_CHAIN_IDS (the single source of truth for EVM chains).
from chains import EVM_CHAIN_IDS, normalize_chain  # noqa: E402

CHAIN_ID_MAP = dict(EVM_CHAIN_IDS)


def _flag(value: Any) -> bool | None:
    """
    GoPlus boolean-ish fields come back as "1" / "0" strings, or are simply
    absent (unknown). Mirrors call_helius's tri-state: True / False / None.
    """
    if value == "1":
        return True
    if value == "0":
        return False
    return None


ZERO_ADDRESS = "0x" + "0" * 40
# Nobody holds the keys to these, so a balance parked here can never be sold or withdrawn.
_BURN_ADDRESSES = {ZERO_ADDRESS, "0x000000000000000000000000000000000000dead",
                   "1nc1nerator11111111111111111111111111111111", "11111111111111111111111111111111"}
# Solana pool authorities: their balance is liquidity, not a whale.
_SOLANA_POOL_AUTHORITIES = {"5Q544fKrFoe6tsEbD7S8EmxGTJYAKtTVhAW5Q5pge4j1",    # Raydium AMM v4
                            "GpMZbSM2GgvTKHJirzeGfMFoaZ8UR2X7F4v8vHTvxFbL"}    # Raydium CPMM
MAX_TOP_HOLDERS_SHOWN = 5


def _num(value: Any) -> float | None:
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f if f == f and abs(f) != float("inf") else None


def _pct(value: Any) -> float | None:
    """GoPlus gives shares as fractions ("0.1192"); return percent, rounded."""
    f = _num(value)
    return None if f is None else round(f * 100, 2)


def _result(payload: Any) -> dict[str, Any]:
    """
    The ``result`` object, or an exception when GoPlus did not answer the question. It reports rate limiting as HTTP 200 with
    code 4029 ("too many requests", after about 10 keyless calls in a minute) and internal errors as code 5000. Reading those
    as "no record for this token" hid honeypots whenever the service was busy, and the wrong answer was then cached.
    A token GoPlus really does not know is code 1 with an empty result.
    """
    code = payload.get("code") if isinstance(payload, dict) else None
    if code == 4029:
        raise SafeError("rate limited")
    if code != 1:
        raise SafeError(f"provider error (code {code})")
    result = payload.get("result")
    return result if isinstance(result, dict) else {}


def _is_burn(address: Any) -> bool:
    return str(address or "").lower() in {a.lower() for a in _BURN_ADDRESSES}


def _holder_summary(rows: Any, pools: set[str]) -> dict[str, Any]:
    """
    Concentration among wallets that could actually sell: burn addresses, locked balances, liquidity pools and (on EVM)
    other contracts are left out, because counting a pool or a lock as a "whale" would be a false alarm.

    ``exchange_holder_percent`` is the part of the top-10 share that sits in wallets with a published exchange label
    (wallet_labels.py); ``largest_unlabelled_percent`` is the biggest wallet that nobody has identified, with all of its token
    accounts added up. ``contract_holder_percent`` is what sits in contracts that are no known pool, lock or burn: they are
    not counted as wallets, but they must not vanish either.
    """
    if not isinstance(rows, list) or not rows:
        return {"top10_holder_percent": None, "exchange_holder_percent": None, "largest_unlabelled_percent": None,
                "contract_holder_percent": None, "top_holders": [], "holder_sample": []}
    wallets: list[dict[str, Any]] = []
    contracts = 0.0
    pools = {p.lower() for p in pools}
    for r in rows[:10]:
        if not isinstance(r, dict):
            continue
        address = str(r.get("address") or r.get("account") or "")
        share = _pct(r.get("percent"))
        if not address or share is None or share < 0 or share > 100:
            continue
        if _is_burn(address) or str(r.get("is_locked")) == "1" or address.lower() in pools:
            continue
        label = label_for(address)
        if str(r.get("is_contract")) == "1":
            if not label:
                contracts += share
            continue
        same = next((w for w in wallets if w["address"] == address), None)
        if same:                                 # Solana lists token accounts: one owner can appear more than once
            same["percent"] = round(same["percent"] + share, 2)
            continue
        wallets.append({"address": address, "percent": share, **({"label": label["name"], "label_kind": label["kind"]} if label else {})})
    unlabelled = [w["percent"] for w in wallets if "label" not in w]
    return {"top10_holder_percent": round(min(100.0, sum(w["percent"] for w in wallets)), 2),
            "exchange_holder_percent": round(min(100.0, sum(w["percent"] for w in wallets if "label" in w)), 2),
            "largest_unlabelled_percent": max(unlabelled, default=0.0), "contract_holder_percent": round(min(100.0, contracts), 2),
            "top_holders": wallets[:MAX_TOP_HOLDERS_SHOWN], "holder_sample": [w["address"] for w in wallets]}


def _lp_summary(rows: Any, *, burned_percent: float | None = None) -> dict[str, Any]:
    """
    ``lp_locked_percent``: share of the pool's LP tokens that is burned or time-locked.
    ``lp_top_unlocked_percent``: the largest share ONE wallet could withdraw right now (the classic rug pull).
    Both None when unknown (concentrated-liquidity pools have no fungible LP token to inspect).
    """
    out: dict[str, Any] = {"lp_locked_percent": None, "lp_top_unlocked_percent": None}
    rows = [r for r in rows if isinstance(r, dict) and not r.get("NFT_list")] if isinstance(rows, list) else []
    locked, top = 0.0, 0.0
    for r in rows:
        share = _pct(r.get("percent"))
        if share is None or share < 0 or share > 100:
            continue
        if _is_burn(r.get("address") or r.get("account")) or str(r.get("is_locked")) == "1":
            locked += share
        elif str(r.get("is_contract")) != "1":
            top = max(top, share)
    if burned_percent is not None:               # Solana: burned LP is reported per pool; holders split what is left
        burned = max(0.0, min(100.0, burned_percent))
        out["lp_locked_percent"] = round(min(100.0, burned + locked * (1 - burned / 100)), 2)
        if rows:
            out["lp_top_unlocked_percent"] = round(top * (1 - burned / 100), 2)
    elif rows:
        out["lp_locked_percent"] = round(min(100.0, locked), 2)
        out["lp_top_unlocked_percent"] = round(top, 2)
    return out


GOPLUS_SOLANA_URL = "https://api.gopluslabs.io/api/v1/solana/token_security"


def _status_on(node: Any) -> bool | None:
    return _flag(str(node.get("status"))) if isinstance(node, dict) and node.get("status") is not None else None


def call_goplus_solana(contract_address: str) -> dict[str, Any]:
    """
    Holder concentration, LP burn/lock and Token-2022 traps (transfer fee, permanent delegate, non-transferable) for a
    Solana mint. Free and keyless. Complements Helius (which answers mint/freeze authority); it is an enrichment, not an
    "expected" check, so an outage here never downgrades a card. Raises on transport failure like every other caller.
    """
    resp = _get(GOPLUS_SOLANA_URL, {"contract_addresses": contract_address})
    resp.raise_for_status()
    token = _result(resp.json()).get(contract_address)
    if not isinstance(token, dict) or not token:
        return {"found": False}

    pools = [p for p in (token.get("dex") or []) if isinstance(p, dict)]
    main = max(pools, key=lambda p: _num(p.get("tvl")) or 0.0, default=None)
    burned = _num(main.get("burn_percent")) if main else None
    fee = (token.get("transfer_fee") or {}).get("current_fee_rate") if isinstance(token.get("transfer_fee"), dict) else None
    creators = [c for c in (token.get("creators") or []) if isinstance(c, dict)]
    return {
        "found": True,
        "holder_count": int(_num(token.get("holder_count")) or 0) or None,
        **_holder_summary(token.get("holders"), _SOLANA_POOL_AUTHORITIES | {str(p.get("id")) for p in pools}),
        # For the simulated sale (sell_test_solana.py), which reads balances from the token accounts.
        "holder_accounts": [{"owner": str(h.get("account")), "token_account": str(h.get("token_account"))}
                            for h in (token.get("holders") or [])[:10]
                            if isinstance(h, dict) and h.get("account") and h.get("token_account") and _num(h.get("percent"))],
        **(_lp_summary(token.get("lp_holders"), burned_percent=burned) if burned is not None
           else {"lp_locked_percent": None, "lp_top_unlocked_percent": None}),
        "transfer_fee_percent": _pct(fee.get("fee_rate")) if isinstance(fee, dict) else None,
        "non_transferable": _flag(token.get("non_transferable")),
        "default_account_frozen": (None if token.get("default_account_state") is None
                                   else str(token.get("default_account_state")) == "2"),
        "permanent_delegate": _status_on(token.get("balance_mutable_authority")),
        "metadata_mutable": _status_on(token.get("metadata_mutable")),
        "creator_flagged": any(str(c.get("malicious_address")) == "1" for c in creators) if creators else None,
    }


def call_goplus(contract_address: str, chain: str) -> dict[str, Any]:
    """
    GET /api/v1/token_security/{chain_id}?contract_addresses={address}

    Raises on transport failure / non-200 (caught and classified by
    orchestrate.py's _call_with_retry, same as every other tool caller in
    that file — this function's job is only to return a clean dict on
    success or raise on failure, never to swallow errors itself).
    """
    chain_id = CHAIN_ID_MAP.get(normalize_chain(chain) or "") if chain else None
    if chain_id is None:
        raise ValueError(f"call_goplus: no GoPlus chain_id mapping for chain={chain!r}")

    url = f"{GOPLUS_BASE}/{chain_id}"
    resp = _get(url, {"contract_addresses": contract_address})
    resp.raise_for_status()
    # Keyed by lowercased contract address.
    token = _result(resp.json()).get(contract_address.lower())
    if not token:
        return {"found": False}

    mintable = _flag(token.get("is_mintable"))
    blacklisted = _flag(token.get("is_blacklisted"))
    owner = token.get("owner_address")
    hidden_owner = _flag(token.get("hidden_owner"))
    take_back = _flag(token.get("can_take_back_ownership"))
    # An explicit zero address means ownership was given up; an empty/absent field means unknown.
    owner_renounced = (str(owner).lower() == ZERO_ADDRESS) if owner else None
    if blacklisted and owner_renounced and hidden_owner is False and take_back is False:
        # The blacklist code is still in the contract, but nobody is left who can call it (seen live: PEPE was charged +15).
        blacklisted = False
    same_creator = _num(token.get("honeypot_with_same_creator"))

    return {
        "found": True,
        "mint_authority_renounced": (None if mintable is None else not mintable),
        "freeze_authority_renounced": (None if blacklisted is None else not blacklisted),
        # Scored by score.py's contract-risk section.
        "is_honeypot": _flag(token.get("is_honeypot")),
        "buy_tax": token.get("buy_tax"),
        "sell_tax": token.get("sell_tax"),
        "is_open_source": _flag(token.get("is_open_source")),
        "cannot_buy": _flag(token.get("cannot_buy")),
        "cannot_sell_all": _flag(token.get("cannot_sell_all")),
        "owner_renounced": owner_renounced,
        "hidden_owner": hidden_owner,
        "can_take_back_ownership": take_back,
        "owner_change_balance": _flag(token.get("owner_change_balance")),
        "transfer_pausable": _flag(token.get("transfer_pausable")),
        "is_proxy": _flag(token.get("is_proxy")),
        "creator_made_honeypots": None if same_creator is None else same_creator > 0,
        "creator_percent": _pct(token.get("creator_percent")),
        "creator_address": token.get("creator_address") or None,
        "owner_address": owner or None,
        "pools": [str(p["pair"]) for p in (token.get("dex") or []) if isinstance(p, dict) and len(str(p.get("pair") or "")) == 42][:5],
        "holder_count": int(_num(token.get("holder_count")) or 0) or None,
        **_holder_summary(token.get("holders"), {str(p.get("pair")) for p in (token.get("dex") or []) if isinstance(p, dict)}),
        **_lp_summary(token.get("lp_holders")),
    }
