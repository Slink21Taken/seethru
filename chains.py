"""
chains.py -- one place that knows which chain names the pipeline supports.

Candidate dicts carry a free-form ``chain`` string (from the Telegram
extractor or from address guessing). DexScreener, GoPlus and score.py each
need a consistent view of it, so normalise here.
"""

from __future__ import annotations

# DexScreener chainId -> GoPlus numeric chain id (EVM chains GoPlus covers).
EVM_CHAIN_IDS = {
    "ethereum": "1",
    "bsc": "56",
    "polygon": "137",
    "arbitrum": "42161",
    "optimism": "10",
    "base": "8453",
    "avalanche": "43114",
}
EVM_CHAINS = frozenset(EVM_CHAIN_IDS)

_ALIASES = {
    "eth": "ethereum",
    "ether": "ethereum",
    "mainnet": "ethereum",
    "bnb": "bsc",
    "binance": "bsc",
    "bnb chain": "bsc",
    "matic": "polygon",
    "arb": "arbitrum",
    "op": "optimism",
    "avax": "avalanche",
    "sol": "solana",
}


def normalize_chain(chain: str | None) -> str | None:
    """Lower-case + alias-resolve a chain name; None stays None."""
    if not chain:
        return None
    c = str(chain).strip().lower()
    return _ALIASES.get(c, c) or None


def is_evm(chain: str | None) -> bool:
    return normalize_chain(chain) in EVM_CHAINS
