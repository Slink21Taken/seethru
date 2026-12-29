"""
known_assets.py -- canonical addresses of the big issuer-backed stablecoins.

Why this exists (QA finding): scanning USDC scored 65/100 "High risk" -- "mint
authority NOT renounced (+30)", "freeze authority NOT renounced (+15)" and
"87% sell pressure (+20)". For a rug-pull detector those are correct signals,
but for Circle's / Tether's regulated stablecoins the issuer holding mint and
freeze authority is the design, and "selling" a stablecoin against SOL/ETH is
not a dump. Treating them as red flags made the most-used asset look like a
scam in front of anyone who tried it.

This is a deliberately tiny, auditable allow-list keyed by (chain, address);
it only changes how three signals are *interpreted* (authority held by issuer,
trade-direction pressure, young-pair noise) and always says so in the reasons.
It is NOT a safety certificate: issuer, reserve and de-peg risk are outside
what Seethru checks, and the reasons say that too.
"""

from __future__ import annotations

import re
import unicodedata

from chains import normalize_chain

# (symbol, issuer)
_STABLES: dict[tuple[str, str], tuple[str, str]] = {}


def _add(chain: str, address: str, symbol: str, issuer: str) -> None:
    key = address if chain == "solana" else address.lower()
    _STABLES[(chain, key)] = (symbol, issuer)


_add("solana", "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v", "USDC", "Circle")
_add("solana", "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB", "USDT", "Tether")
_add("ethereum", "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48", "USDC", "Circle")
_add("ethereum", "0xdAC17F958D2ee523a2206206994597C13D831ec7", "USDT", "Tether")
_add("base", "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913", "USDC", "Circle")
_add("bsc", "0x55d398326f99059fF775485246999027B3197955", "USDT", "Tether (bridged)")
_add("bsc", "0x8AC76a51cc950d9822D68b83fE1Ad97B32Cd580d", "USDC", "Circle (bridged)")
_add("polygon", "0x3c499c542cEF5E3811e1192ce70d8cC03d5c3359", "USDC", "Circle")
_add("polygon", "0xc2132D05D31c914a87C6611C10748AEb04B58e8F", "USDT", "Tether")
_add("arbitrum", "0xaf88d065e77c8cC2239327C5EDb3A432268e5831", "USDC", "Circle")
_add("arbitrum", "0xFd086bC7CD5C481DCC9C85ebE478A1C0b69FCbb9", "USDT", "Tether")
_add("optimism", "0x0b2C639c533813f4Aa9D7837CAf62653d097Ff85", "USDC", "Circle")
_add("optimism", "0x94b008aA00579c1307B0EF2c499aD98a8ce58e58", "USDT", "Tether")
_add("avalanche", "0xB97EF9Ef8734C71904D8002F8b6Bc66Dd9c48a6E", "USDC", "Circle")
_add("avalanche", "0x9702230A8Ea53601f5cD2dc00fDBc13d4dF4A8c7", "USDT", "Tether")


def known_stablecoin(chain: str | None, address: str | None) -> dict[str, str] | None:
    """{"symbol","issuer","kind"} for a recognised issuer-backed stablecoin, else None."""
    c = normalize_chain(chain)
    if not c or not isinstance(address, str) or not address:
        return None
    hit = _STABLES.get((c, address if c == "solana" else address.lower()))
    return {"symbol": hit[0], "issuer": hit[1], "kind": "stablecoin"} if hit else None


def _symbol(value: object) -> str:
    """"$usdc " -> "USDC": compatibility characters folded, everything but letters and digits dropped."""
    return re.sub(r"[^A-Z0-9]", "", unicodedata.normalize("NFKC", str(value or "")).upper())


def stablecoin_contracts(symbol: str | None) -> list[tuple[str, str]]:
    """[(chain, address)] the issuer uses for a recognised stablecoin symbol, or []."""
    wanted = _symbol(symbol)
    return [key for key, (sym, _) in _STABLES.items() if sym == wanted] if wanted else []


_OFFICIAL_NAMES = {"USDCOIN": "USDC", "TETHERUSD": "USDT", "TETHER": "USDT", "TETHERUSDT": "USDT"}


def _claimed_symbols(symbol: object, name: object) -> list[str]:
    """Stablecoin symbols a token presents itself as: "USDC", "ERC20-USDC", "USDC.e", or the NAME "USD Coin" / "USDC"."""
    parts = re.split(r"[^A-Z0-9]+", unicodedata.normalize("NFKC", str(symbol or "")).upper())
    whole_name = _symbol(name)
    return [*parts, _symbol(symbol), whole_name, _OFFICIAL_NAMES.get(whole_name, "")]


def imitates_stablecoin(chain: str | None, address: str | None, symbol: str | None, name: str | None = None) -> dict[str, str] | None:
    """{"symbol", "issuer", "address"} when a token presents itself as a recognised stablecoin on a chain where the issuer has a
    different contract. It may be a fake or a third-party bridged version; either way it is not the issuer's token."""
    c = normalize_chain(chain)
    if not c or not address or known_stablecoin(c, address):
        return None
    for claimed in _claimed_symbols(symbol, name):
        for chain_id, real in stablecoin_contracts(claimed):
            if chain_id == c:
                sym, issuer = _STABLES[(chain_id, real)]
                return {"symbol": sym, "issuer": issuer, "address": real}
    return None


# ---- Documented incidents ----------------------------------------------------------------------------------------------
# Contract checks look at a token as it is today. A rug pull from 2021 can look unremarkable now (live: the Squid Game token
# scored 5/100), so tokens whose collapse is a matter of public record are listed here, each with a source a reader can open.
# Facts only: what happened and when. Add an entry only when the exact address has been confirmed.
_INCIDENTS: dict[tuple[str, str], dict[str, str]] = {
    ("bsc", "0x87230146e138d3f296a9a77e497a2a83012e9bc5"): {
        "name": "Squid Game", "date": "November 2021",
        "what": "buyers could not sell, the developers cashed out and the price fell to almost nothing",
        "url": "https://www.coindesk.com/markets/2021/11/01/squid-game-token-crashes-developers-say-theyve-left-the-project/"},
    ("bsc", "0x8076c74c5e3f5852037f31ff0093eeb8c8add8d3"): {
        "name": "SafeMoon", "date": "May 2025",
        "what": "its former chief executive was convicted of fraud for taking money out of the liquidity pool",
        "url": "https://www.justice.gov/usao-edny/pr/chief-executive-officer-digital-asset-company-found-guilty-multi-million-dollar-crypto"},
    ("bsc", "0x42981d0bfbaf196529376ee702f2a9eb9092fcb5"): {
        "name": "SafeMoon", "date": "May 2025",
        "what": "its former chief executive was convicted of fraud for taking money out of the liquidity pool",
        "url": "https://www.justice.gov/usao-edny/pr/chief-executive-officer-digital-asset-company-found-guilty-multi-million-dollar-crypto"},
    ("solana", "Bo9jh3wsmcC2AjakLWzNmKJ3SgtZmXEcSaW7L2FAvUsU"): {
        "name": "LIBRA", "date": "February 2025",
        "what": "insiders cashed out about $107 million and the price collapsed within hours of the launch",
        "url": "https://www.theblock.co/post/341206/argentinian-president-javier-milei-retracts-libra-endorsement-after-insiders-cash-out-107-million"},
    ("solana", "HAWKThXRcNL9ZGZKqgUXLm4W8tnRZ7U6MVdEepSutj34"): {
        "name": "HAWK", "date": "December 2024",
        "what": "the price fell by more than 90% within hours of the launch, and buyers sued the companies behind it",
        "url": "https://www.nbcnews.com/tech/tech-news/hawk-tuah-girl-says-s-cooperating-lawyers-suit-related-crash-meme-cryp-rcna185049"},
}


def known_incident(chain: str | None, address: str | None) -> dict[str, str] | None:
    """{"name", "date", "what", "url"} when this exact contract is behind a documented collapse or fraud case, else None."""
    c = normalize_chain(chain)
    if not c or not isinstance(address, str):
        return None
    hit = _INCIDENTS.get((c, address if c == "solana" else address.lower()))
    return dict(hit) if hit else None
