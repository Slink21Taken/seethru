"""
sell_test.py -- can ordinary holders of this token sell it right now? Asked of the blockchain itself.

A honeypot lets everyone buy and stops everyone but its creator from selling. Scanners publish verdicts about that; this
module tests it. For a few real holders (never the creator or owner) it asks a public node to EVALUATE, not send, the
transfer that every sale on a DEX consists of: holder -> trading pool. ``eth_call`` is read-only: no transaction is created,
nothing is signed, no gas is paid, and no wallet is involved.

  every tested holder is rejected  -> "blocked": the token behaves like a honeypot
  nobody is rejected               -> "sellable": a scanner's honeypot flag is contradicted by the chain
  some are                         -> "mixed": individual wallets may be blacklisted
  too few holders, no pool, outage -> "unknown", which never counts against a token

Limits: it sees today's rules (an owner can still flip a switch tomorrow), it does not measure a sell tax, and it covers EVM
chains. On Solana the equivalent traps are properties of the mint and are read directly (goplus.call_goplus_solana).
"""
from __future__ import annotations

import os
import re
from typing import Any

import requests

from chains import normalize_chain
from safety import SafeError

# Free, keyless public nodes. EVM_RPC_<CHAIN> overrides one, e.g. EVM_RPC_ETHEREUM=https://...
_DEFAULT_RPC = {
    "ethereum": "https://ethereum-rpc.publicnode.com", "bsc": "https://bsc-rpc.publicnode.com", "base": "https://base-rpc.publicnode.com",
    "arbitrum": "https://arbitrum-one-rpc.publicnode.com", "polygon": "https://polygon-bor-rpc.publicnode.com",
    "optimism": "https://optimism-rpc.publicnode.com", "avalanche": "https://avalanche-c-chain-rpc.publicnode.com",
}
_TIMEOUT_SECONDS = 6
MAX_HOLDERS_TESTED = 6
MIN_HOLDERS_FOR_VERDICT = 2

_ADDRESS = re.compile(r"^0x[0-9a-fA-F]{40}$")
_BALANCE_OF, _TRANSFER = "0x70a08231", "0xa9059cbb"


def rpc_url(chain: str | None) -> str | None:
    c = normalize_chain(chain)
    if c not in _DEFAULT_RPC:
        return None
    return os.environ.get(f"EVM_RPC_{c.upper()}", "").strip() or _DEFAULT_RPC[c]


def _word(value: str | int) -> str:
    return (format(value, "x") if isinstance(value, int) else value[2:].lower()).rjust(64, "0")


def _calls(url: str, calls: list[dict[str, str]]) -> list[dict[str, Any]]:
    """Several read-only calls in one request -> their replies in order. Raises when the node did not answer properly."""
    body = [{"jsonrpc": "2.0", "id": i, "method": "eth_call", "params": [c, "latest"]} for i, c in enumerate(calls)]
    resp = requests.post(url, json=body, timeout=_TIMEOUT_SECONDS)
    resp.raise_for_status()
    payload = resp.json()
    if not isinstance(payload, list):
        raise SafeError("unexpected response format")
    by_id = {r.get("id"): r for r in payload if isinstance(r, dict)}
    return [by_id.get(i) or {} for i in range(len(calls))]


def _outcome(reply: dict[str, Any]) -> bool | None:
    """True = the transfer would go through, False = the token rejects it, None = the node could not say."""
    error = reply.get("error")
    if error:
        text = str(error.get("message") if isinstance(error, dict) else error).lower()
        code = error.get("code") if isinstance(error, dict) else None
        return False if code == 3 or "revert" in text or "invalid opcode" in text else None
    result = reply.get("result")
    if not isinstance(result, str):
        return None
    if result in ("0x", ""):
        return True                          # USDT-style tokens return nothing on success
    try:
        return int(result[:66], 16) != 0     # an explicit "false" is a refusal too
    except ValueError:
        return None


def simulate_sales(chain: str | None, token: str, holders: list[str], pools: list[str], exclude: set[str] | None = None) -> dict[str, Any]:
    """
    {"found", "verdict": "blocked|sellable|mixed|unknown", "tested", "rejected", "sales"}. ``sales`` has one entry per holder,
    {"holder", "ok": True | False | None}, None when the node could not say. Raises only on transport failure.
    """
    unknown = {"found": False, "verdict": "unknown", "tested": 0, "rejected": 0}
    url = rpc_url(chain)
    skip = {a.lower() for a in (exclude or set()) | set(pools) | {token} if a}
    people = [h for h in dict.fromkeys(holders) if _ADDRESS.match(h or "") and h.lower() not in skip][:MAX_HOLDERS_TESTED]
    pool = next((p for p in pools if _ADDRESS.match(p or "")), None)
    if not url or not pool or len(people) < MIN_HOLDERS_FOR_VERDICT or not _ADDRESS.match(token or ""):
        return unknown
    balances = []
    for reply in _calls(url, [{"to": token, "data": _BALANCE_OF + _word(h)} for h in people]):
        try:
            balances.append(int(str(reply.get("result"))[:66], 16))
        except ValueError:
            balances.append(0)
    sellers = [(h, b) for h, b in zip(people, balances) if b > 0]
    if len(sellers) < MIN_HOLDERS_FOR_VERDICT:
        return unknown
    # 1% of each balance: large enough to be a real sale, small enough to stay under ordinary max-transaction limits
    replies = _calls(url, [{"from": h, "to": token, "data": _TRANSFER + _word(pool) + _word(max(1, b // 100))} for h, b in sellers])
    sales = [{"holder": h, "ok": _outcome(reply)} for (h, _), reply in zip(sellers, replies)]
    results = [s["ok"] for s in sales if s["ok"] is not None]
    if len(results) < MIN_HOLDERS_FOR_VERDICT:
        return unknown
    rejected = results.count(False)
    verdict = "blocked" if rejected == len(results) else "sellable" if rejected == 0 else "mixed"
    return {"found": True, "verdict": verdict, "tested": len(results), "rejected": rejected, "sales": sales}
