"""
sell_test_solana.py -- the sell test for Solana: would a real holder's sale go through right now?

sell_test.py asks an EVM node to evaluate a transfer. Solana has no eth_call, but every node can SIMULATE a transaction that
nobody has signed. For a few of the largest holders this module asks Jupiter, the router most Solana wallets sell through, to
build the sale, and asks a Solana node what would happen. Nothing is signed or sent, and no wallet is involved.

  every simulated sale goes through        -> "sellable"
  the token program refuses every holder   -> "blocked": frozen accounts, or a token that cannot be transferred
  it refuses some                          -> "mixed"
  Jupiter knows no way to sell the token   -> "no_route": nobody can sell through it today
  anything else (outage, too few holders)  -> "unknown", which never counts against a token

A refusal only counts when the TOKEN refuses. A failed simulation can also mean that the price moved, that a pool is out of
date or that the holder has no SOL for fees; those say nothing about the token and are left out.
"""
from __future__ import annotations

import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import requests

from safety import SafeError

JUPITER = "https://lite-api.jup.ag/swap/v1"
PUBLIC_RPC = "https://api.mainnet-beta.solana.com"
WSOL = "So11111111111111111111111111111111111111112"
USDC = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
# Pays the simulated fees, so a holder without SOL is not mistaken for one who cannot sell. An exchange wallet that always
# holds SOL; it signs nothing, because nothing is ever sent.
FEE_PAYER = "9WzDXwBbmkg8ZTbNMqUxvQRAyrZzDsGYdLVL9zYtAWWM"
_TIMEOUT_SECONDS = 6
MAX_HOLDERS_TESTED = 3
MIN_HOLDERS_FOR_VERDICT = 2
_BASE58 = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")
# What the token programs themselves log when they refuse a transfer.
_REFUSED = re.compile(r"account is frozen|non-?transferable|transfer is disabled for this mint|token is paused|transferring.{0,40}paused", re.I)
_NO_ROUTE = {"NO_ROUTES_FOUND", "COULD_NOT_FIND_ANY_ROUTE", "TOKEN_NOT_TRADABLE"}


def rpc_url(helius_api_key: str | None) -> str:
    return (os.environ.get("SOLANA_RPC", "").strip()
            or (f"https://mainnet.helius-rpc.com/?api-key={helius_api_key}" if helius_api_key else PUBLIC_RPC))


# Jupiter's free API refuses bursts (seen live when two tokens were compared): few requests at a time, and one more try.
_JUPITER_SLOTS = threading.Semaphore(2)
_JUPITER_RETRY_SECONDS = 1.5


def _jupiter(send, *args: Any, **kwargs: Any) -> requests.Response:
    with _JUPITER_SLOTS:
        resp = send(*args, timeout=_TIMEOUT_SECONDS, **kwargs)
    if resp.status_code == 429:
        time.sleep(_JUPITER_RETRY_SECONDS)
        with _JUPITER_SLOTS:
            resp = send(*args, timeout=_TIMEOUT_SECONDS, **kwargs)
    return resp


def _rpc(url: str, method: str, params: list) -> dict[str, Any]:
    resp = requests.post(url, json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params}, timeout=_TIMEOUT_SECONDS)
    resp.raise_for_status()
    payload = resp.json()
    if not isinstance(payload, dict) or payload.get("error"):
        raise SafeError("the Solana node did not answer the question")
    return payload.get("result") or {}


def _balances(url: str, holders: list[dict[str, str]]) -> list[tuple[str, int, bool]]:
    """[(owner, raw amount, frozen)] for the holders' token accounts, read from the chain in one call."""
    accounts = [h["token_account"] for h in holders]
    rows = _rpc(url, "getMultipleAccounts", [accounts, {"encoding": "jsonParsed"}]).get("value") or []
    out = []
    for holder, row in zip(holders, rows):
        info = (((row or {}).get("data") or {}).get("parsed") or {}).get("info") if isinstance((row or {}).get("data"), dict) else None
        if not isinstance(info, dict):
            continue
        try:
            amount = int((info.get("tokenAmount") or {}).get("amount"))
        except (TypeError, ValueError):
            continue
        if amount > 0:
            out.append((holder["owner"], amount, info.get("state") == "frozen"))
    return out


def _quote(mint: str, amount: int) -> dict[str, Any] | None:
    """A sale of ``amount`` for SOL. None when Jupiter knows no route; raises when it did not answer."""
    resp = _jupiter(requests.get, f"{JUPITER}/quote",
                    params={"inputMint": mint, "outputMint": USDC if mint == WSOL else WSOL, "amount": amount, "slippageBps": 5000})
    if resp.status_code == 400:
        try:
            code = resp.json().get("errorCode")
        except ValueError:
            code = None
        if code in _NO_ROUTE:
            return None
        raise SafeError("Jupiter could not price a sale")
    resp.raise_for_status()
    return resp.json()


def _simulate(url: str, quote: dict[str, Any], owner: str) -> bool | None:
    """True = the sale goes through, False = the token refuses it, None = the simulation says nothing about the token."""
    try:
        built = _jupiter(requests.post, f"{JUPITER}/swap",
                         json={"quoteResponse": quote, "userPublicKey": owner, "payer": FEE_PAYER, "wrapAndUnwrapSol": True})
        built.raise_for_status()
        result = _rpc(url, "simulateTransaction", [built.json()["swapTransaction"], {
            "encoding": "base64", "sigVerify": False, "replaceRecentBlockhash": True, "commitment": "processed"}]).get("value") or {}
    except Exception:  # noqa: BLE001 - one holder that could not be tested is not a finding
        return None
    if not isinstance(result, dict) or "err" not in result:
        return None
    if result["err"] is None:
        return True
    return False if _REFUSED.search("\n".join(str(line) for line in result.get("logs") or [])) else None


def simulate_sales_solana(mint: str, holders: list[dict[str, str]], helius_api_key: str | None = None) -> dict[str, Any]:
    """
    ``holders``: [{"owner", "token_account"}], largest first. Same result shape as sell_test.simulate_sales, plus the
    "no_route" verdict (found False, because no sale could be simulated). Raises only on transport failure.
    """
    unknown = {"found": False, "verdict": "unknown", "tested": 0, "rejected": 0}
    people = [h for h in holders if _BASE58.match(h.get("owner") or "") and _BASE58.match(h.get("token_account") or "")][:MAX_HOLDERS_TESTED]
    if len(people) < MIN_HOLDERS_FOR_VERDICT or not _BASE58.match(mint or ""):
        return unknown
    url = rpc_url(helius_api_key)
    sellers = _balances(url, people)
    if len(sellers) < MIN_HOLDERS_FOR_VERDICT:
        return unknown
    # A thousandth of the smallest balance: every holder can sell that much, and it stays small next to the pool.
    quote = _quote(mint, max(1, min(amount for _, amount, _ in sellers) // 1000))
    if quote is None:
        frozen = sum(1 for *_, f in sellers if f)
        if frozen == len(sellers):
            return {"found": True, "verdict": "blocked", "tested": frozen, "rejected": frozen,
                    "sales": [{"holder": owner, "ok": False} for owner, *_ in sellers]}
        return {**unknown, "verdict": "no_route"}
    with ThreadPoolExecutor(max_workers=len(sellers), thread_name_prefix="sentinel-sell") as pool:
        outcomes = list(pool.map(lambda s: False if s[2] else _simulate(url, quote, s[0]), sellers))
    sales = [{"holder": owner, "ok": ok} for (owner, *_), ok in zip(sellers, outcomes)]
    results = [r for r in outcomes if r is not None]
    if len(results) < MIN_HOLDERS_FOR_VERDICT:
        return unknown
    rejected = results.count(False)
    verdict = "blocked" if rejected == len(results) else "sellable" if rejected == 0 else "mixed"
    return {"found": True, "verdict": verdict, "tested": len(results), "rejected": rejected, "sales": sales}
