"""
exchanges.py -- is a token trading on a big centralised exchange? Read from the exchanges' OWN public market lists.

Used by Claim Check (``sentinel_agent/claims.py``) for claims like "listed on Binance". Every exchange publishes its
spot markets through a keyless public API meant for programmatic use; that list is the primary source for "is it
trading there now". Nothing here scrapes a web page.

  binance   data-api.binance.vision exchangeInfo (Binance's public market-data mirror), TRADING spot symbols only
  okx       /api/v5/public/instruments?instType=SPOT, state == live
  bybit     /v5/market/instruments-info?category=spot, status == Trading
  coinbase  /products (status online, trading enabled) + /currencies/{id}, which also names the CONTRACT per network
  kraken    /0/public/AssetPairs, status online (Kraken writes XBT for BTC and XDG for DOGE)

Limits, said plainly in every result:
  * Only Coinbase publishes contract addresses. On the others a match is by TICKER: "Binance trades PEPE" says nothing about
    which PEPE contract. Claim Check combines this with Seethru's own copycat detection.
  * "Not trading" means no live spot pair under that ticker right now. A token can be listed under another ticker
    (1000SATS), be suspended, or be announced but not open yet.

Each list is cached for 10 minutes; a failed read is cached for 1 minute and reported as "unavailable", never as "not listed".
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable

import requests

from cache import TTLCache

log = logging.getLogger("sentinel.exchanges")

LIST_TTL_SECONDS = 600
FAIL_TTL_SECONDS = 60
TIMEOUT_SECONDS = 10.0
_HEADERS = {"User-Agent": "Seethru/1.0 (token verification)", "Accept": "application/json"}

_LISTS = TTLCache(LIST_TTL_SECONDS, max_entries=16)
_CONTRACTS = TTLCache(LIST_TTL_SECONDS, max_entries=256)

# Kraken's own asset codes -> the ticker everyone else uses.
_KRAKEN_ALIASES = {"XBT": "BTC", "XDG": "DOGE"}
# Prefixes exchanges use for tokens with a tiny unit price (Binance "1000SATS", Bybit "1000PEPE").
_UNIT_PREFIXES = ("1000000", "1000", "1M")


@dataclass(frozen=True)
class Exchange:
    id: str
    name: str
    api_url: str
    markets_url: str                     # a page a person can open to check by hand
    pair_url: Callable[[str, str], str] | None = None


def _binance(data: Any) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for s in (data or {}).get("symbols") or []:
        if isinstance(s, dict) and s.get("status") == "TRADING" and s.get("baseAsset") and s.get("quoteAsset"):
            out.setdefault(str(s["baseAsset"]).upper(), []).append(str(s["quoteAsset"]).upper())
    return out


def _okx(data: Any) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for s in (data or {}).get("data") or []:
        if isinstance(s, dict) and s.get("state") == "live" and s.get("baseCcy") and s.get("quoteCcy"):
            out.setdefault(str(s["baseCcy"]).upper(), []).append(str(s["quoteCcy"]).upper())
    return out


def _bybit(data: Any) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for s in ((data or {}).get("result") or {}).get("list") or []:
        if isinstance(s, dict) and s.get("status") == "Trading" and s.get("baseCoin") and s.get("quoteCoin"):
            out.setdefault(str(s["baseCoin"]).upper(), []).append(str(s["quoteCoin"]).upper())
    return out


def _coinbase(data: Any) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for s in data if isinstance(data, list) else []:
        if (isinstance(s, dict) and s.get("status") == "online" and not s.get("trading_disabled")
                and s.get("base_currency") and s.get("quote_currency")):
            out.setdefault(str(s["base_currency"]).upper(), []).append(str(s["quote_currency"]).upper())
    return out


def _kraken(data: Any) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for s in ((data or {}).get("result") or {}).values() if isinstance((data or {}).get("result"), dict) else []:
        ws = str((s or {}).get("wsname") or "")
        if (s or {}).get("status") != "online" or "/" not in ws:
            continue
        base, quote = (part.upper() for part in ws.split("/", 1))
        out.setdefault(_KRAKEN_ALIASES.get(base, base), []).append(_KRAKEN_ALIASES.get(quote, quote))
    return out


EXCHANGES: dict[str, Exchange] = {
    "binance": Exchange("binance", "Binance",
                        "https://data-api.binance.vision/api/v3/exchangeInfo?permissions=SPOT&showPermissionSets=false&symbolStatus=TRADING",
                        "https://www.binance.com/en/markets/overview",
                        lambda b, q: f"https://www.binance.com/en/trade/{b}_{q}"),
    "okx": Exchange("okx", "OKX", "https://www.okx.com/api/v5/public/instruments?instType=SPOT",
                    "https://www.okx.com/markets/prices",
                    lambda b, q: f"https://www.okx.com/trade-spot/{b.lower()}-{q.lower()}"),
    "bybit": Exchange("bybit", "Bybit", "https://api.bybit.com/v5/market/instruments-info?category=spot&limit=1000",
                      "https://www.bybit.com/en/markets/overview",
                      lambda b, q: f"https://www.bybit.com/en/trade/spot/{b}/{q}"),
    "coinbase": Exchange("coinbase", "Coinbase", "https://api.exchange.coinbase.com/products",
                         "https://www.coinbase.com/explore",
                         lambda b, q: f"https://www.coinbase.com/advanced-trade/spot/{b}-{q}"),
    "kraken": Exchange("kraken", "Kraken", "https://api.kraken.com/0/public/AssetPairs", "https://www.kraken.com/prices"),
}
_PARSERS: dict[str, Callable[[Any], dict[str, list[str]]]] = {
    "binance": _binance, "okx": _okx, "bybit": _bybit, "coinbase": _coinbase, "kraken": _kraken}

# Quote currencies to show first in a pair link: the deepest books.
_QUOTE_ORDER = ("USDT", "USD", "USDC", "FDUSD", "EUR", "BTC", "ETH")


def ids() -> list[str]:
    return list(EXCHANGES)


def name_of(exchange_id: str) -> str:
    ex = EXCHANGES.get(exchange_id)
    return ex.name if ex else exchange_id


def normalize_ticker(ticker: str | None) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(ticker or "").upper().lstrip("$"))


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


class Unavailable(Exception):
    """An exchange's market list could not be read (transport error, HTTP error, unexpected body)."""


def _get_json(url: str) -> Any:
    resp = requests.get(url, headers=_HEADERS, timeout=TIMEOUT_SECONDS)
    if resp.status_code != 200:
        raise Unavailable(f"HTTP {resp.status_code}")
    try:
        return resp.json()
    except ValueError as exc:
        raise Unavailable("not JSON") from exc


def _fetch_markets(exchange_id: str) -> dict[str, Any]:
    ex = EXCHANGES[exchange_id]
    try:
        markets = _PARSERS[exchange_id](_get_json(ex.api_url))
    except Unavailable:
        raise
    except Exception as exc:  # noqa: BLE001 - every transport problem is "unavailable", never "not listed"
        raise Unavailable(type(exc).__name__) from exc
    if not markets:
        raise Unavailable("empty market list")       # an empty list is a broken answer, not "nothing is listed"
    return {"markets": markets, "read_at": _now_iso()}


def markets(exchange_id: str) -> dict[str, Any]:
    """{"markets": {BASE: [QUOTE, ...]}, "read_at": str} or {"error": str}. Never raises."""
    if exchange_id not in EXCHANGES:
        return {"error": "unknown exchange"}
    key = ("markets", exchange_id)
    failed = _LISTS.get(("failed", exchange_id))
    if failed:
        return {"error": failed}
    try:
        return _LISTS.get_or_compute(key, lambda: _fetch_markets(exchange_id))
    except Exception as exc:  # noqa: BLE001
        msg = str(exc) if isinstance(exc, Unavailable) else type(exc).__name__
        log.info("exchange list %s unavailable: %s", exchange_id, msg)
        _LISTS.set(("failed", exchange_id), msg or "unavailable", ttl=FAIL_TTL_SECONDS)
        return {"error": msg or "unavailable"}


def _sorted_quotes(quotes: list[str]) -> list[str]:
    return sorted(dict.fromkeys(quotes), key=lambda q: (_QUOTE_ORDER.index(q) if q in _QUOTE_ORDER else len(_QUOTE_ORDER), q))


def listing(exchange_id: str, ticker: str) -> dict[str, Any]:
    """Is ``ticker`` trading on ``exchange_id`` right now?

    -> {"exchange", "name", "ticker", "status": "listed" | "not_listed" | "unavailable", "base", "quotes", "read_at",
        "url", "detail"}. ``base`` is the exchange's own code when it differs (e.g. 1000SATS). Never raises.
    """
    ex = EXCHANGES.get(exchange_id)
    t = normalize_ticker(ticker)
    out: dict[str, Any] = {"exchange": exchange_id, "name": ex.name if ex else exchange_id, "ticker": t,
                           "status": "unavailable", "base": None, "quotes": [], "read_at": None,
                           "url": ex.markets_url if ex else None, "detail": ""}
    if ex is None or not t:
        out["detail"] = "unknown exchange" if ex is None else "no ticker"
        return out
    res = markets(exchange_id)
    if "error" in res:
        out["detail"] = res["error"]
        return out
    out["read_at"] = res["read_at"]
    book: dict[str, list[str]] = res["markets"]
    base = t if t in book else next((p + t for p in _UNIT_PREFIXES if p + t in book), None)
    if base is None:
        out["status"] = "not_listed"
        return out
    quotes = _sorted_quotes(book[base])
    out.update(status="listed", base=base, quotes=quotes[:8])
    if ex.pair_url:
        out["url"] = ex.pair_url(base, quotes[0])
    return out


# ------------------------------------------------------------------ Coinbase contracts
def _fetch_coinbase_contracts(base: str) -> dict[str, Any]:
    data = _get_json(f"https://api.exchange.coinbase.com/currencies/{base}")
    if not isinstance(data, dict):
        raise Unavailable("unexpected body")
    nets = []
    for n in data.get("supported_networks") or []:
        if isinstance(n, dict) and n.get("contract_address"):
            nets.append({"network": str(n.get("id") or ""), "contract_address": str(n["contract_address"]),
                         "status": str(n.get("status") or "")})
    return {"contracts": nets}


def coinbase_contracts(ticker: str) -> list[dict[str, str]] | None:
    """[{"network", "contract_address", "status"}] Coinbase names for its ``ticker`` asset; [] for a native coin (no contract);
    None when it could not be read. Never raises."""
    t = normalize_ticker(ticker)
    if not t:
        return None
    try:
        return _CONTRACTS.get_or_compute(t, lambda: _fetch_coinbase_contracts(t))["contracts"]
    except Exception as exc:  # noqa: BLE001
        log.info("coinbase contracts for %s unavailable: %s", t, type(exc).__name__)
        return None


def same_address(a: str | None, b: str | None) -> bool:
    """EVM addresses compare case-insensitively; Solana (base58) addresses are case-sensitive."""
    if not a or not b:
        return False
    a, b = a.strip(), b.strip()
    return a.lower() == b.lower() if a.lower().startswith("0x") else a == b


def clear() -> None:
    _LISTS.clear()
    _CONTRACTS.clear()
