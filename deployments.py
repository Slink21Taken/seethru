"""
deployments.py -- which contracts are the same coin on different chains.

The same ticker on two chains is either one coin that was bridged, or a copy. Nothing in the contracts tells them apart, but
CoinGecko lists, for every coin it tracks, the contract the coin uses on each chain. Asking about the BIGGER token is enough:
if its listing names the other contract, that one is a listed version of the same coin and not a copy. (Live, December 2026:
Pepe's listing names its contracts on BNB Chain, Arbitrum, Avalanche and Solana. Other "Pepe" contracts are not on it.)
"""
from __future__ import annotations

import logging
from typing import Any

import requests

from cache import TTLCache
from chains import normalize_chain

log = logging.getLogger("sentinel.deployments")

_URL = "https://api.coingecko.com/api/v3/coins/{platform}/contract/{address}"
_TIMEOUT_SECONDS = 5
_PLATFORM = {"ethereum": "ethereum", "bsc": "binance-smart-chain", "base": "base", "arbitrum": "arbitrum-one", "polygon": "polygon-pos",
             "optimism": "optimistic-ethereum", "avalanche": "avalanche", "solana": "solana"}
_CHAIN = {v: k for k, v in _PLATFORM.items()}
# Listings hardly change; the keyless limit is a few calls a minute, shared with other users of the same address.
_CACHE = TTLCache(12 * 3600, max_entries=512)
PRICE_PEG = 0.05        # a bridged token cannot stay further from the original's price: anyone could trade the difference


def _key(address: str) -> str:
    return address.lower() if address.startswith("0x") else address


def _listing(chain: str, address: str) -> dict[str, str]:
    """{chain: address} of the coin this contract belongs to; {} when CoinGecko does not list it. Raises on an outage."""
    resp = requests.get(_URL.format(platform=_PLATFORM[chain], address=_key(address)), timeout=_TIMEOUT_SECONDS,
                        params={k: "false" for k in ("localization", "tickers", "market_data", "community_data", "developer_data")})
    if resp.status_code == 404:
        return {}
    resp.raise_for_status()
    platforms = (resp.json() or {}).get("platforms") or {}
    return {_CHAIN[p]: a for p, a in platforms.items() if p in _CHAIN and a}


def same_coin(token: dict[str, Any], original: dict[str, Any]) -> bool | None:
    """
    Is ``token`` a listed version of the coin ``original`` belongs to? Both are {"chain", "address", "price_usd"?}.
    True / False from CoinGecko's listing. During an outage the prices decide (see PRICE_PEG), and None means "cannot tell".
    Never raises.
    """
    chain, address = normalize_chain(token.get("chain")), str(token.get("address") or "")
    home, original_address = normalize_chain(original.get("chain")), str(original.get("address") or "")
    if not address or not original_address or chain not in _PLATFORM or home not in _PLATFORM:
        return None
    try:
        listed = _CACHE.get_or_compute((home, _key(original_address)), lambda: _listing(home, original_address))
        return _key(listed.get(chain) or "") == _key(address)
    except Exception as exc:  # noqa: BLE001 - an enrichment: an outage must not break a check
        log.info("deployment lookup failed: %s", type(exc).__name__)
    a, b = token.get("price_usd"), original.get("price_usd")
    try:
        return abs(float(a) / float(b) - 1) <= PRICE_PEG if float(a) > 0 and float(b) > 0 else None
    except (TypeError, ValueError):
        return None
