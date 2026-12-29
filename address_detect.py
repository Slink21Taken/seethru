"""
address_detect.py -- regex-only contract-address detector.

Used by run_query.py to decide whether a user query contains a
contract address, so the safety loop (orchestrate_candidate on a
synthetic contract_address candidate) can run even when sentinel.db
has nothing for it. See news-data-collection-planning.md §2 for the
bug this fixes: a pasted mint address returning "Retrieved 0
candidates" because retrieval was the ONLY path to orchestration.

Deliberately regex-only, no LLM call -- cheap, deterministic, and this
only needs to catch "does this string contain something address-
shaped," not interpret intent (parse_intent/intent.py already owns
intent interpretation; this is a narrower, syntactic check that runs
independently of it).

Chain detection here is a best-effort GUESS based on which pattern
matched, not a confirmed chain -- EVM-style addresses are valid on
base, ethereum, and other EVM chains, and this can't tell them apart
from shape alone. orchestrate.py's existing chain dispatch logic
(contract_address candidate -> chain field) is the one place that
already has to make this same kind of guess (see AI-AGENTS-SUMMAERY.md
§ orchestrate.py patch notes on chain-dependent dispatch) -- keeping
the guess simple and obvious here is deliberate, not a corner cut.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# Solana: base58 (no 0, O, I, l), 32-44 chars is the real-world range for
# mint addresses. Not a cryptographic validation (no base58 checksum check,
# no on-curve check) -- just shape. A false positive here just means
# orchestrate_candidate() gets called and DexScreener/Helius both come back
# found=False, which already renders correctly (see score.py's existing
# "not found on DexScreener" / "no data" neutral-reasons handling) -- so a
# false positive is cheap, not a correctness risk.
SOLANA_PATTERN = re.compile(r"\b[1-9A-HJ-NP-Za-km-z]{32,44}\b")

# EVM (base, ethereum, and other EVM chains look identical here --
# see chain-guess caveat above): 0x + 40 hex chars.
EVM_PATTERN = re.compile(r"\b0x[a-fA-F0-9]{40}\b")


@dataclass
class DetectedAddress:
    address: str
    chain_guess: str  # "solana" | "evm" -- NOT a confirmed chain, see module docstring
    chain_hint: str | None = None  # explicit chain named by a pasted explorer / DexScreener URL, if any
    from_url: bool = False


# Pasted links name the chain: dexscreener.com/<chain>/<pair-or-token>, etherscan.io/token/0x...,
# pump.fun/coin/..., so a Base token pasted as a basescan link is not guessed to be Ethereum.
_DEXSCREENER_URL = re.compile(
    r"dexscreener\.com/(solana|ethereum|bsc|base|polygon|arbitrum|optimism|avalanche)/", re.IGNORECASE)
_EXPLORER_HOSTS = [
    ("optimistic.etherscan.io", "optimism"), ("basescan.org", "base"), ("bscscan.com", "bsc"),
    ("polygonscan.com", "polygon"), ("arbiscan.io", "arbitrum"), ("snowtrace.io", "avalanche"),
    ("etherscan.io", "ethereum"), ("solscan.io", "solana"), ("pump.fun", "solana"), ("birdeye.so", None),
]


def detect_chain_hint(text: str) -> str | None:
    """Chain named by a recognised URL in ``text`` (DexScreener path segment / explorer host), else None."""
    if not text:
        return None
    m = _DEXSCREENER_URL.search(text)
    if m:
        return m.group(1).lower()
    low = text.lower()
    for host, chain in _EXPLORER_HOSTS:
        if host in low and chain:
            return chain
    if "birdeye.so" in low:
        cm = re.search(r"chain=(solana|ethereum|bsc|base|polygon|arbitrum|optimism|avalanche)", low)
        return cm.group(1) if cm else None
    return None


_EVM_LIKE = re.compile(r"(?<![\w])0x([a-fA-F0-9]{6,})(?![\w])")
_EVM_TYPO = re.compile(r"(?<![\w])0x(?=\w*[g-zG-Z])[A-Za-z0-9]{38,42}(?![\w])")


def almost_an_address(text: str | None) -> str | None:
    """What is wrong with something that was meant as an EVM address (cut off, too long, a wrong character); None otherwise."""
    if not text or EVM_PATTERN.search(text):
        return None
    m = _EVM_LIKE.search(text)
    if m:
        n = len(m.group(1))
        if n == 64:
            return "That is a transaction hash (64 characters after 0x). A contract address has 40."
        return f"That has {n} characters after 0x; a contract address needs 40. Copy it again."
    if _EVM_TYPO.search(text):
        return "That has a character no contract address can have: after 0x only the digits 0-9 and the letters a-f are used. Copy it again."
    return None


def detect_contract_address(text: str) -> DetectedAddress | None:
    """
    Returns the FIRST address-shaped match found, preferring an EVM match
    if both patterns somehow hit (0x-prefixed strings won't match the
    Solana pattern anyway since '0x' itself isn't valid base58, but
    checking EVM first keeps the precedence explicit rather than
    accidental). Returns None if nothing matches.

    Only returns one address even if multiple appear in the text --
    matches the existing one-candidate-at-a-time shape orchestrate.py
    and score.py already assume (score_candidate takes a single
    orchestration_result, not a batch of addresses from one query).
    If you need multi-address detection later, this is the function to
    extend into a list-returning version -- not a reason to block this.
    """
    hint = detect_chain_hint(text)
    from_url = bool(re.search(r"https?://|\w+\.\w{2,}/", text or ""))
    evm_match = EVM_PATTERN.search(text)
    if evm_match:
        return DetectedAddress(address=evm_match.group(0), chain_guess="evm",
                               chain_hint=hint if hint and hint != "solana" else None, from_url=from_url)

    solana_match = SOLANA_PATTERN.search(text)
    if solana_match:
        return DetectedAddress(address=solana_match.group(0), chain_guess="solana",
                               chain_hint="solana" if hint in (None, "solana") else None, from_url=from_url)

    return None
