"""
Step 3 -- Scoring

Deterministic, no LLM call. Takes the output of orchestrate_candidate()
(a candidate enriched with tool_results) and produces a risk_score (0-100,
higher = riskier) plus human-readable reasons.

Scale: 0 = no risk signals detected, 100 = maximum risk signals detected.
This is NOT a calibrated probability of rug/scam -- it's a transparent sum
of weighted, capped factors. Reasons are always returned so the number is
never a black box.

Missing/unavailable tool data is scored as neutral (contributes 0 to the
score) and surfaced explicitly in reasons as unknown, per spec -- we do not
guess, and we do not punish a candidate for a tool outage.

IMPORTANT: neutral scoring means a genuinely clean token (score 0, every
tool returned good data) and a token we simply couldn't verify (score 0,
every tool was unavailable) can otherwise look identical. ScoreResult.
data_completeness exists for exactly this: "complete" (every EXPECTED tool
returned ok), "partial" (some ok, some not), or "none" (no tool was ever
called, or every called tool was unavailable). Step 4 (synthesis) MUST
check this before describing a candidate as "safe" or "clean."

--------------------------------------------------------------------------
PATCHED (this pass):

  REMOVED -- Birdeye /defi/token_security weights (WEIGHT_HIGH_CREATOR_
  HOLDING, WEIGHT_HIGH_HOLDER_CONCENTRATION, WEIGHT_MUTABLE_METADATA,
  WEIGHT_TRANSFER_FEE). That endpoint is 401/tier-gated on the current
  Birdeye account (confirmed live, see orchestrate.py) and was already
  removed from orchestrate.py's dispatch entirely -- so tool_results
  never contains a "birdeye" key, and these four weights (up to 70
  points of theoretical signal) were dead code that could never fire.
  Worse: because _expected_tools_for_contract_address() never listed
  "birdeye" as expected, completeness couldn't reflect the gap either --
  a candidate could read data_completeness: "complete" while roughly
  half its intended risk surface (creator-holding %, holder concentration,
  mutable metadata, transfer-fee honeypot) was silently never evaluated.
  Deliberate decision (not a bug fix, a product call): strip these
  weights out now rather than leave them half-wired. Re-add them --
  weights, completeness, reasons -- in one pass if/when the Birdeye tier
  is upgraded and token_security re-enters orchestrate.py's dispatch.
  See WEIGHT_HIGH_CREATOR_HOLDING etc. comment block below for the
  original values if restoring this.

  NEW -- WEIGHT_DEAD_PAIRS: orchestrate.py's call_dexscreener() computes
  dead_pair_count (how many of a token's OTHER pairs, beyond the best
  one selected, have liquidity under $50) and has done so for a while --
  score.py never read it. Confirmed live: a real candidate had 15 of 30
  total pairs dead and scored 1/100, because nothing in this file looked
  at dead_pair_count at all. A token launched across many abandoned pairs
  alongside one healthy one is a materially different risk shape than a
  single clean pair and is now scored as such, scaled by the dead-pair
  ratio (dead_pair_count / pair_count), not the raw count -- a token with
  2 pairs total and 1 dead is a much louder signal than one with 30 pairs
  and 15 dead, so ratio is the honest measure, not absolute count.

  NEW -- WEIGHT_ACCELERATING_SELLOFF: dexscreener data now carries m5/h1/
  h6/h24 volume and price-change windows (orchestrate.py patch, this
  session's predecessor). Previously only h1 buy/sell counts were used
  for sell-pressure, and h24 price_change was never read at all. This
  file now also checks price_change_h1 vs price_change_h6: a token
  dropping hard in the last hour after a flatter/positive prior six hours
  is a different (worse) shape than one that's been declining steadily,
  and neither the old file nor the new dead-pair check would have caught
  that pattern. Modest weight, linear, neutral when windows are missing
  (DexScreener's own docstring confirms m5/h1/h6 keys can be absent
  entirely on inactive pairs, not just null).

  NEW -- WEIGHT_NO_SOCIAL_PRESENCE: dexscreener data carries
  profile_claimed/socials/websites, unused until now. A token with zero
  claimed profile, zero socials, zero website is weak corroborating
  evidence of a low-effort/anonymous launch -- deliberately a SMALL
  weight (this is the softest signal in the file, easiest to fake by
  adding one throwaway link) and explicitly does not downgrade a token
  that HAS socials, since a fake Twitter costs nothing to make either --
  presence is weak positive evidence at best, absence is weak negative
  evidence at best. Framed and weighted accordingly.

  FIX -- ticker/symbol impersonation check added: compares the
  candidate's claimed ticker (from the original Telegram claim, via
  extract.py) against dexscreener's on-chain base_token_symbol. A
  mismatch is a real impersonation signal (flagged as a gap in
  orchestrate.py's docstring but never acted on in scoring) -- e.g. a
  caller message claims "$DCTY" but the on-chain symbol is actually
  something else. Only fires when the candidate carries a claimed ticker
  AND dexscreener found a listing; silent/neutral otherwise.

  All new weights follow the existing neutral-when-unavailable pattern:
  missing data never contributes score, only a "neutral"/"unknown"
  reason string.
--------------------------------------------------------------------------
claim_type handling:
  contract_address -> on-chain (mint/freeze authority) + liquidity depth
                       + pair age + dead-pair ratio + sell pressure +
                       selloff acceleration + social presence + ticker
                       match + creator-history, weighted with per-factor
                       caps
  news_claim (has ticker)    -> corroboration-based (CryptoPanic post count)
  news_claim (no ticker)     -> NOT a token-risk question; informational
  ambiguous                  -> no tool data by design -> unscored
"""

from __future__ import annotations

import math
import time as _time
from dataclasses import dataclass, field
from typing import Any

from chains import EVM_CHAINS, normalize_chain
from known_assets import imitates_stablecoin, known_incident, known_stablecoin
from market_fallback import PROVIDER_LABELS


def label_for_provider(name: str | None) -> str:
    """Provider or tool name -> display name ("birdeye_market" -> "Birdeye")."""
    key = str(name or "").removesuffix("_market")
    return PROVIDER_LABELS.get(key, key or "unknown")


def _usd(value: float | None) -> str:
    if value is None:
        return "unknown"
    if value >= 1e6:
        return f"${value / 1e6:,.2f}M"
    return f"${value:,.2f}" if value < 10 else f"${value:,.0f}"      # "$0.11", not "$0", for a drained pool


def _price(value: float | None) -> str:
    """A token price with enough digits to read: "$0.000042", "$0.00000000625" (a plain "$0" hid a 6,700x disagreement)."""
    if value is None:
        return "unknown"
    if value >= 1 or value <= 0:
        return f"${value:,.2f}"
    digits = min(12, max(4, 2 - math.floor(math.log10(value))))
    return f"${value:.{digits}f}".rstrip("0")

# ---- Tunable weights / thresholds --------------------------------------------

WEIGHT_MINT_NOT_RENOUNCED = 30
WEIGHT_FREEZE_NOT_RENOUNCED = 15
WEIGHT_HONEYPOT = 40
WEIGHT_NO_SELL_ROUTE = 10          # Solana: the token is listed, but the main router has nowhere to sell it
WEIGHT_HONEYPOT_DISPUTED = 15      # GoPlus flags it, but ordinary holders can demonstrably sell (live: SAND)
WEIGHT_LOW_LIQUIDITY = 25
WEIGHT_YOUNG_PAIR = 20
WEIGHT_IMITATES_STABLECOIN = 50
# --- Staged markets ---
# A pool can claim any dollar value when its other side is a made-up token. Live: a one-day-old "World" with $2.0 BILLION of
# liquidity, a "DOG" with $126M and 32 holders, a "USDC" with $5.6B and $60 of trading. Measured on 55 tokens with over $1M of
# liquidity (14 of them fakes): two markers together are treated as proof.
WEIGHT_STAGED_MARKET_ONE, WEIGHT_STAGED_MARKET_TWO = 30, 60
STAGED_MIN_LIQUIDITY_USD = 1_000_000
STAGED_MAX_TURNOVER = 0.0001                  # 24h volume / liquidity. Real deep tokens: 0.003 and up
STAGED_MCAP_TO_LIQUIDITY = (0.9, 2.05)        # the whole supply sits in the pool. All 14 fakes; 31 of 36 real tokens were above 10
FEW_HOLDERS, FEW_HOLDERS_MIN_LIQUIDITY_USD = 100, 100_000
STAGED_NEW_AGE_SECONDS, STAGED_NEW_LIQUIDITY_USD = 30 * 24 * 60 * 60, 20_000_000
WEIGHT_NO_DEXSCREENER_LISTING = 10

LIQUIDITY_FLOOR_USD = 5_000
LIQUIDITY_SAFE_USD = 50_000
PAIR_AGE_YOUNG_SECONDS = 60 * 60
PAIR_AGE_SAFE_SECONDS = 24 * 60 * 60

WEIGHT_NO_CORROBORATION = 60
WEIGHT_WEAK_CORROBORATION = 25
CORROBORATION_SAFE_COUNT = 3
WEIGHT_NEAR_ZERO_LIQUIDITY = 15
LIQUIDITY_NEAR_ZERO_USD = 50

# --- Hardly anyone trades it ---
# A market where nobody trades is one a holder cannot count on (live: a Pepe copy with $0.03 of trading a day read "Nothing
# unusual found").
WEIGHT_NO_TRADING = 10
VOLUME_NEAR_ZERO_USD, VOLUME_NORMAL_USD = 100, 1_000       # 24h; full weight at or below the first, none from the second

WEIGHT_SELL_PRESSURE = 20
SELL_RATIO_DUMP_THRESHOLD = 0.75
SELL_RATIO_SAFE_THRESHOLD = 0.55
SELL_PRESSURE_MIN_PRICE_DROP = -2.0   # % in the same hour: many sells with a steady price is ordinary two-way trading
MIN_TXNS_FOR_RATIO = 20   # across all sampled pairs; 8 sells out of 10 trades is noise, not a dump

# --- Dead-pair ratio (new this pass) ---
# dead_pair_count / pair_count, scaled -- see module docstring. Ratio, not
# raw count: a 2-pair token with 1 dead pair is a louder signal than a
# 30-pair token with 15 dead, even though the raw counts could look
# similar in casual reading.
WEIGHT_DEAD_PAIRS = 10         # was 20: anyone can open junk pools, and small bridged versions of big tokens collect them
DEAD_PAIR_RATIO_RISKY = 0.40   # >= 40% of a token's pairs dead -> full weight
DEAD_PAIR_RATIO_SAFE = 0.05    # <= 5% dead -> 0 contribution
MIN_PAIR_COUNT_FOR_DEAD_RATIO = 2  # need at least 2 pairs for "ratio" to mean anything

# --- Accelerating selloff (new this pass) ---
WEIGHT_ACCELERATING_SELLOFF = 15
ACCELERATION_DROP_THRESHOLD_PERCENT = -15.0   # h1 change this bad or worse -> consider it
ACCELERATION_PRIOR_FLAT_OR_UP_PERCENT = 0.0   # h6 change at or above this = "wasn't already crashing"

# --- Social presence (new this pass) ---
# Deliberately small -- the softest, easiest-to-fake signal in this file.
WEIGHT_NO_SOCIAL_PRESENCE = 5

# --- Ticker/symbol impersonation check (new this pass) ---
WEIGHT_TICKER_MISMATCH = 15

# --- REMOVED this pass: Birdeye token_security-derived weights ---
# WEIGHT_HIGH_CREATOR_HOLDING = 25, CREATOR_HOLDING_RISKY_PERCENT = 20.0,
# CREATOR_HOLDING_SAFE_PERCENT = 2.0, WEIGHT_HIGH_HOLDER_CONCENTRATION = 20,
# HOLDER_CONCENTRATION_RISKY_PERCENT = 50.0, HOLDER_CONCENTRATION_SAFE_PERCENT
# = 20.0, WEIGHT_MUTABLE_METADATA = 10, WEIGHT_TRANSFER_FEE = 15.
# Removed because /defi/token_security is tier-gated 401 and not in
# orchestrate.py's dispatch -- see PATCHED note above. Restore verbatim
# (weights + the scoring block that used them + re-adding "birdeye" to
# _expected_tools_for_contract_address) once that endpoint is live.

# --- Solscan creator-history weight ---
# Deliberately modest -- this is a heuristic (current liquidity snapshot
# of OTHER tokens the same wallet created), not a verified outcome label.
# See orchestrate.py's call_solscan_creator_history docstring for exactly
# what "abandoned_looking" means and why it's not a certainty.
WEIGHT_SERIAL_ABANDONER = 30           # full weight if ALL checked siblings look abandoned
SERIAL_ABANDONER_MIN_SIBLINGS = 2      # need at least this many siblings checked
                                        # before this signal contributes anything --
                                        # one other token proves nothing either way

# --- Contract risk: taxes, sell blocks, owner powers (GoPlus) ---
# A token you cannot sell is the worst outcome there is, whatever its liquidity looks like, so these facts set a FLOOR
# instead of adding a few points (a confirmed honeypot with deep liquidity used to score 40, a 99% sell tax 0).
UNSELLABLE_FLOOR = 90
INCIDENT_FLOOR = 90                # a documented rug pull or fraud case (known_assets.py), whatever the contract looks like today
NO_MARKET_MAX_SCORE = 35           # an unlisted token is either flagged by its contract (above this) or not scored at all
SELL_TAX_UNSELLABLE_PERCENT = 50.0
WEIGHT_SELL_TAX = 30
SELL_TAX_RISKY_PERCENT, SELL_TAX_NORMAL_PERCENT = 30.0, 5.0
WEIGHT_BUY_TAX = 15
BUY_TAX_RISKY_PERCENT, BUY_TAX_NORMAL_PERCENT = 50.0, 10.0
WEIGHT_CANNOT_SELL_ALL = 20
WEIGHT_CLOSED_SOURCE = 15
WEIGHT_CREATOR_HONEYPOTS = 5       # supporting evidence only: shared factories deploy real tokens (JPYC) and honeypots alike
WEIGHT_CREATOR_FLAGGED = 30
WEIGHT_PERMANENT_DELEGATE = 25
# Owner powers are added up and capped together: they overlap heavily.
WEIGHT_OWNER_CHANGE_BALANCE = 20
WEIGHT_HIDDEN_OWNER = 10
WEIGHT_TAKE_BACK_OWNERSHIP = 10
WEIGHT_TRANSFER_PAUSABLE = 5
WEIGHT_UPGRADEABLE = 5             # a proxy: whoever controls it can swap the contract's code for another
MAX_OWNER_POWERS = 25

# --- Who holds the token and who can pull the pool (GoPlus) ---
WEIGHT_HOLDER_CONCENTRATION = 20     # above the lowest band on its own: ten wallets with 87% of the supply are never "low risk"
TOP10_RISKY_PERCENT, TOP10_NORMAL_PERCENT = 60.0, 25.0
# ONE wallet that nobody has identified and that holds a large part of the supply: whoever owns it can crash the price alone.
# It counts from a fifth of the supply and in full from half of it, for every token on every chain (live: TRUMP, 63% and 0 points).
WEIGHT_MAJORITY_WALLET = 15
MAJORITY_WALLET_PERCENT, MAJORITY_WALLET_NORMAL_PERCENT = 50.0, 20.0
# Contracts with this much together may be locks, bridges, or something their owner can empty. Nobody can tell from here, so it adds no
# points, but the question who holds the token stays open (verdict.py) and a low score is not called low.
CONTRACTS_HOLD_MOST_PERCENT = 50.0
WEIGHT_LP_WITHDRAWABLE = 15
LP_WITHDRAWABLE_RISKY_PERCENT, LP_WITHDRAWABLE_NORMAL_PERCENT = 80.0, 20.0
# Issuers of regulated stablecoins, staking receipts and tokenised funds keep mint, freeze and pause powers on purpose, and a
# long public track record is evidence about how they are used. Those powers are still shown, at a third of the weight. Live
# before this rule: USDG 85, sUSDe 75, wstETH 65.
ESTABLISHED_POWER_FACTOR = 1 / 3
# The same discount applies to a token with a long history and many holders whose DEX trading is thin because it mostly trades on
# exchanges (live: MANA, 272,000 holders). It affects issuer powers only; every market check still applies in full.
LONG_HELD_MIN_HOLDERS, LONG_HELD_MIN_AGE_SECONDS = 20_000, 365 * 24 * 60 * 60
# "Established": long-lived, widely held and deep. Age, depth, real trading AND holders must all hold: each one alone can be
# faked. It earns the discount above, also for a pool one wallet could empty, but no waiver: this used to drop the points for
# concentrated holders altogether, on the guess that the big wallets were exchanges. Now only a published label counts as one.
ESTABLISHED_MIN_HOLDERS = 20_000
ESTABLISHED_MIN_HOLDERS_IF_DEEP = 5_000       # enough when liquidity is at least ESTABLISHED_DEEP_LIQUIDITY_USD
ESTABLISHED_DEEP_LIQUIDITY_USD = 5_000_000
ESTABLISHED_MIN_VOLUME_USD = 10_000           # 24h; a $49M "pool" with $0.43 of trading was seen live
ESTABLISHED_MIN_AGE_SECONDS = 180 * 24 * 60 * 60
ESTABLISHED_MIN_LIQUIDITY_USD = 100_000

# Anyone can open junk pools for someone else's token, so dead pairs fade out as real liquidity grows.
DEAD_PAIRS_FULL_WEIGHT_LIQUIDITY_USD = 50_000
DEAD_PAIRS_NO_WEIGHT_LIQUIDITY_USD = 500_000

MAX_SCORE = 100

# Raised whenever weights or rules change, so that a watchlist does not mistake new rules for a token that got worse (watch.py).
RULES_VERSION = "2026-12-29.3"


VERIFICATION_LABELS = {
    "complete": "verified",
    "partial": "partially_verified",
    "none": "unverified",
}


@dataclass
class ScoreResult:
    risk_score: int | None   # None when unscored (ambiguous, no-ticker news)
    bucket: str              # "risk_scored" | "informational" | "unscored"
    reasons: list[str] = field(default_factory=list)
    data_completeness: str = "none"  # "complete" | "partial" | "none"
    extra: dict[str, Any] = field(default_factory=dict)   # additive annotations (e.g. recognised_asset)

    def to_dict(self) -> dict[str, Any]:
        return {
            **self.extra,
            "risk_score": self.risk_score,
            "bucket": self.bucket,
            "reasons": self.reasons,
            "data_completeness": self.data_completeness,
            # ADDITIVE (backend hardening pass): the product vocabulary is
            # "verified / unverified", never "safe". "verified" means every
            # expected check returned data -- NOT that the token is safe.
            "verification": VERIFICATION_LABELS.get(self.data_completeness, "unverified"),
        }


# Tools whose "ok but found:false" answer means we got NO usable data about
# the token (as opposed to news corroboration, where found:false/0 posts is a
# real, scoreable answer).
_FOUND_REQUIRED_TOOLS = {"dexscreener", "helius", "goplus"}
_AUTHORITY_TOOLS = {"helius", "goplus"}


def market_result(tool_results: dict[str, Any]) -> dict[str, Any]:
    """
    The market record to score: DexScreener's, or -- when DexScreener failed and orchestrate.py fell back -- the merged
    GeckoTerminal/Birdeye record under "market" (its data carries ``source`` and ``fallback``). Every reader of market data
    goes through here so a fallback answer is used everywhere and labelled everywhere.
    """
    fallback = tool_results.get("market")
    if fallback and fallback.get("status") == "ok":
        return fallback
    return tool_results.get("dexscreener") or {}


def market_label(result: dict[str, Any] | None) -> str:
    """Human name of whoever supplied a market record ("DexScreener", "GeckoTerminal and Birdeye")."""
    from market_fallback import label_for
    data = (result or {}).get("data") or {}
    return label_for(data.get("source")) if data.get("fallback") else "DexScreener"


def _tool_counts_as_ok(tool: str, result: dict[str, Any] | None) -> bool:
    if not result or result.get("status") != "ok":
        return False
    if tool in _FOUND_REQUIRED_TOOLS:
        data = result.get("data") or {}
        if not data.get("found"):
            return False
        if tool in _AUTHORITY_TOOLS:
            # QA FIX: GoPlus can answer "found" with every flag null (it knows the
            # contract but has not analysed it). Both authority statuses unknown =
            # the authority check did not actually verify anything.
            return (data.get("mint_authority_renounced") is not None
                    or data.get("freeze_authority_renounced") is not None)
        return True
    return True


def _completeness(tool_results: dict[str, Any], tools_expected: list[str]) -> str:
    """
    "complete"  -> every expected tool came back ok WITH usable data
    "partial"   -> some did, some did not
    "none"      -> no expected tool produced usable data

    tools_expected must be computed INDEPENDENTLY of tool_results (see
    _expected_tools_for_contract_address below) -- deriving it from
    tool_results.keys() was a bug fixed in a prior pass: a tool
    orchestrate.py never even attempted (no key, wrong chain) would
    silently not count against completeness at all, rather than
    correctly counting as missing.

    PATCHED (backend hardening pass): status "ok" with ``found: false`` used
    to count as ok, so a Helius getAsset JSON-RPC error body (HTTP 200,
    found:false) or a token with no DexScreener pairs still produced
    data_completeness "complete" -- partial data presented as clean.
    """
    view = {**tool_results, "dexscreener": market_result(tool_results)}      # the fallback stands in for DexScreener
    ok_count = sum(1 for tool in tools_expected if _tool_counts_as_ok(tool, view.get(tool)))
    if ok_count == 0:
        return "none"
    if ok_count == len(tools_expected):
        return "complete"
    return "partial"


def _knows_something(security: dict[str, Any], sell_test: dict[str, Any] | None) -> bool:
    """Holder figures, or a sale that was tried: facts about the token itself, whatever the expected sources said."""
    sale = (sell_test or {}).get("data") if (sell_test or {}).get("status") == "ok" else None
    return bool(security.get("found") and (security.get("top10_holder_percent") is not None or security.get("holder_count"))
                or (sale or {}).get("found"))


def _expected_tools_for_contract_address(candidate: dict[str, Any], tool_results: dict[str, Any]) -> list[str]:
    """
    What SHOULD have run for this candidate's chain, so completeness reflects
    "what a full verification needs" rather than "what happened to be
    attempted".

    PATCHED (backend hardening pass): the old version dropped Helius from the
    expected list whenever orchestrate.py skipped it for a missing API key,
    and expected only DexScreener for a candidate with no/unknown chain. Both
    paths could report data_completeness "complete" while mint/freeze
    authority was never checked at all -- exactly the "0 risk vs. unverified"
    confusion this field exists to prevent. An authority source is now always
    expected; for a chain we cannot vet it is a placeholder that can never be
    satisfied, so such a candidate is at best "partial".

    "birdeye" (token_security) is deliberately NOT listed (tier-gated 401),
    and "birdeye_meme_info" / "solscan_creator_history" are best-effort
    enrichments, not core checks -- a creator's first-ever token legitimately
    has nothing to say there.
    """
    chain = normalize_chain(candidate.get("chain"))
    expected = ["dexscreener"]

    if chain == "solana":
        expected.append("helius")
    elif chain in EVM_CHAINS:
        expected.append("goplus")
    else:
        expected.append("authority_check_unsupported_chain")

    return expected


def _linear_scale(value: float, risky_at: float, safe_at: float, weight: float) -> float:
    """
    Returns a contribution between 0 and `weight`, linearly interpolated
    between risky_at (full weight) and safe_at (0 contribution).

    Direction-agnostic: works whether risk increases as value goes DOWN
    (e.g. liquidity: low = risky, so risky_at < safe_at is reversed --
    callers pass risky_at > safe_at there) or UP (e.g. dead-pair ratio:
    high = risky, so risky_at > safe_at). Whichever of risky_at/safe_at
    is numerically larger, this treats crossing toward risky_at as
    increasing risk and clamps correctly in both directions -- a caller
    passing thresholds the wrong way around for their metric's direction
    silently returns 0 everywhere instead of raising, so get the
    direction right when adding a new factor (see WEIGHT_DEAD_PAIRS for
    the "higher is riskier" case vs WEIGHT_LOW_LIQUIDITY for "lower is
    riskier").
    """
    if risky_at <= safe_at:
        # risk increases as value decreases (e.g. liquidity, pair age)
        if value <= risky_at:
            return weight
        if value >= safe_at:
            return 0.0
        span = safe_at - risky_at
        frac_safe = (value - risky_at) / span
        return weight * (1 - frac_safe)
    else:
        # risk increases as value increases (e.g. dead-pair ratio)
        if value >= risky_at:
            return weight
        if value <= safe_at:
            return 0.0
        span = risky_at - safe_at
        frac_safe = (risky_at - value) / span
        return weight * (1 - frac_safe)


ESTABLISHED_NOTE = "; counted at a third because this token has a long history and many holders"


def _percent_from_fraction(value: Any) -> float | None:
    """GoPlus taxes are fractions in strings ("0.05"); "" means unknown."""
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f * 100 if 0 <= f < float("inf") else None


def market_since(dex: dict[str, Any]) -> float | None:
    """When the token started trading (ms). Its deepest pool may be much younger than its first one."""
    return dex.get("oldest_pair_created_at") or dex.get("pair_created_at")


def _is_established(dex: dict[str, Any], security: dict[str, Any]) -> bool:
    created, holders, liquidity = market_since(dex), security.get("holder_count"), dex.get("liquidity_usd")
    volume = dex.get("volume_h24")
    if not (created and holders and liquidity and volume):
        return False
    widely_held = holders >= ESTABLISHED_MIN_HOLDERS or (
        holders >= ESTABLISHED_MIN_HOLDERS_IF_DEEP and liquidity >= ESTABLISHED_DEEP_LIQUIDITY_USD)
    return (widely_held and liquidity >= ESTABLISHED_MIN_LIQUIDITY_USD and volume >= ESTABLISHED_MIN_VOLUME_USD
            and _time.time() - created / 1000 >= ESTABLISHED_MIN_AGE_SECONDS)


def _long_held(dex: dict[str, Any], security: dict[str, Any]) -> bool:
    created, holders = market_since(dex), security.get("holder_count")
    return bool(created and holders and holders >= LONG_HELD_MIN_HOLDERS and _time.time() - created / 1000 >= LONG_HELD_MIN_AGE_SECONDS)


def _staged_market_markers(dex: dict[str, Any], security: dict[str, Any]) -> list[str]:
    """Reasons to believe the reported market is a stage set rather than a place where people trade."""
    liquidity = dex.get("liquidity_usd") or 0
    out: list[str] = []
    holders = security.get("holder_count")
    if holders and holders < FEW_HOLDERS and liquidity >= FEW_HOLDERS_MIN_LIQUIDITY_USD:
        out.append(f"only {holders} wallets hold the token")
    if liquidity < STAGED_MIN_LIQUIDITY_USD:
        return out
    volume, mcap, created = dex.get("volume_h24"), dex.get("market_cap") or dex.get("fdv"), market_since(dex)
    if volume is not None and volume < liquidity * STAGED_MAX_TURNOVER:
        out.append(f"only ${volume:,.0f} was traded against it in 24h")
    if mcap and STAGED_MCAP_TO_LIQUIDITY[0] <= mcap / liquidity <= STAGED_MCAP_TO_LIQUIDITY[1]:
        out.append("practically the whole supply sits in the pool")
    if created and liquidity >= STAGED_NEW_LIQUIDITY_USD and _time.time() - created / 1000 < STAGED_NEW_AGE_SECONDS:
        out.append(f"the token is only {max(1, round((_time.time() - created / 1000) / 86400))} days old")
    return out


def is_established(scored: dict[str, Any]) -> bool:
    """Long-lived, widely held and deep (see ESTABLISHED_*), judged from a scored candidate."""
    tools = scored.get("tool_results") or {}

    def data(name: str) -> dict[str, Any]:
        res = tools.get(name) or {}
        return (res.get("data") or {}) if res.get("status") == "ok" else {}
    market = market_result(tools)
    return _is_established((market.get("data") or {}) if market.get("status") == "ok" else {}, data("goplus_solana") or data("goplus"))


def _score_contract_risk(security: dict[str, Any], *, established: bool, discounted: bool = False) -> tuple[float, list[str], list[str]]:
    """
    Taxes, sell blocks, owner powers, holder concentration and LP lock from GoPlus (EVM or Solana).
    -> (points, reasons, unsellable) where ``unsellable`` lists facts that mean the token cannot really be sold.
    Unknown values contribute nothing and, being enrichments, are not narrated one by one.
    """
    points, reasons, unsellable = 0.0, [], []

    def add(amount: float, text: str) -> None:
        nonlocal points
        if round(amount) > 0:
            points += amount
            reasons.append(f"{text} (+{amount:.0f})")

    sell_tax = _percent_from_fraction(security.get("sell_tax"))
    buy_tax = _percent_from_fraction(security.get("buy_tax"))
    if security.get("transfer_fee_percent") is not None:          # Token-2022 fee is charged on every transfer
        sell_tax = max(sell_tax or 0.0, security["transfer_fee_percent"])
    if sell_tax is not None:
        if sell_tax >= SELL_TAX_UNSELLABLE_PERCENT:
            unsellable.append(f"sell tax is {sell_tax:.0f}%")
        add(_linear_scale(sell_tax, SELL_TAX_RISKY_PERCENT, SELL_TAX_NORMAL_PERCENT, WEIGHT_SELL_TAX), f"high sell tax ({sell_tax:.0f}%)")
    if buy_tax is not None:
        add(_linear_scale(buy_tax, BUY_TAX_RISKY_PERCENT, BUY_TAX_NORMAL_PERCENT, WEIGHT_BUY_TAX), f"high buy tax ({buy_tax:.0f}%)")
    if security.get("non_transferable") is True:
        unsellable.append("the token is marked non-transferable")
    if security.get("default_account_frozen") is True:
        unsellable.append("new holder accounts start frozen")
    if security.get("cannot_sell_all") is True:
        add(WEIGHT_CANNOT_SELL_ALL, "holders cannot sell their whole balance at once")
    if security.get("is_open_source") is False:
        add(WEIGHT_CLOSED_SOURCE, "contract source code is not published, so hidden behaviour cannot be ruled out")
    if security.get("creator_made_honeypots") is True and not established:
        add(WEIGHT_CREATOR_HONEYPOTS, "the deploying address has also deployed honeypot tokens; it may be a shared factory or bridge")
    if security.get("creator_flagged") is True:
        add(WEIGHT_CREATOR_FLAGGED, "GoPlus lists the creator address as malicious")
    if security.get("permanent_delegate") is True:
        add(WEIGHT_PERMANENT_DELEGATE * (ESTABLISHED_POWER_FACTOR if discounted else 1),
            "an authority can move or burn tokens in any holder's wallet" + (ESTABLISHED_NOTE if discounted else ""))

    powers, total = [], 0
    if security.get("hidden_owner") is True:
        powers.append("a hidden owner"); total += WEIGHT_HIDDEN_OWNER
    if security.get("can_take_back_ownership") is True:
        powers.append("ownership can be taken back"); total += WEIGHT_TAKE_BACK_OWNERSHIP
    if security.get("owner_renounced") is not True or powers:      # with nobody in control the rest cannot be used
        if security.get("owner_change_balance") is True:
            powers.append("the owner can change balances"); total += WEIGHT_OWNER_CHANGE_BALANCE
        if security.get("transfer_pausable") is True:
            powers.append("transfers can be paused"); total += WEIGHT_TRANSFER_PAUSABLE
    if security.get("is_proxy") is True:          # the proxy has its own controller, whatever happened to the token's owner
        powers.append("the contract's code can be replaced"); total += WEIGHT_UPGRADEABLE
    if powers:
        add(min(total, MAX_OWNER_POWERS) * (ESTABLISHED_POWER_FACTOR if discounted else 1),
            "owner powers: " + ", ".join(powers) + (ESTABLISHED_NOTE if discounted else ""))
    if security.get("metadata_mutable") is True:
        reasons.append("the project can still change the token's name and picture -- context only")

    top10 = security.get("top10_holder_percent")
    if top10 is not None:
        exchange = security.get("exchange_holder_percent") or 0.0
        counted = max(0.0, top10 - exchange)
        text = f"top wallets hold {counted:.0f}% of supply (burned, locked, pool, contract and labelled exchange balances excluded)"
        contrib = _linear_scale(counted, TOP10_RISKY_PERCENT, TOP10_NORMAL_PERCENT, WEIGHT_HOLDER_CONCENTRATION)
        if round(contrib) > 0:
            add(contrib, text)
        else:
            reasons.append(text + " -- context only")
        if exchange >= 1:
            names = sorted({w["label"] for w in security.get("top_holders") or [] if w.get("label")})
            reasons.append(f"another {exchange:.0f}% of supply is in exchange wallets"
                           + (f" ({', '.join(names)})" if names else "") + " -- context only")
        largest = security.get("largest_unlabelled_percent")
        if largest is not None:
            add(_linear_scale(largest, MAJORITY_WALLET_PERCENT, MAJORITY_WALLET_NORMAL_PERCENT, WEIGHT_MAJORITY_WALLET), f"one wallet holds {largest:.0f}% of supply, and nobody has published whose it is")

    in_contracts = security.get("contract_holder_percent") or 0.0
    if in_contracts >= CONTRACTS_HOLD_MOST_PERCENT:
        reasons.append(f"contracts hold {in_contracts:.0f}% of supply; they may be locks or bridges, but Seethru cannot see who controls them "
                       f"-- context only")

    withdrawable, locked = security.get("lp_top_unlocked_percent"), security.get("lp_locked_percent")
    lp_factor, lp_note = (ESTABLISHED_POWER_FACTOR, ESTABLISHED_NOTE) if established else (1, "")
    if withdrawable is not None:
        add(_linear_scale(withdrawable, LP_WITHDRAWABLE_RISKY_PERCENT, LP_WITHDRAWABLE_NORMAL_PERCENT, WEIGHT_LP_WITHDRAWABLE) * lp_factor,
            f"one wallet can withdraw {withdrawable:.0f}% of the pool's liquidity (not locked or burned){lp_note}")
    elif locked is not None and round(locked) == 0:
        # Who provides the liquidity is unknown, but it is certain that none of it is locked away.
        add(WEIGHT_LP_WITHDRAWABLE * lp_factor, f"none of the pool's liquidity is locked or burned, so it can be withdrawn{lp_note}")
    if locked is not None and locked >= 50:
        reasons.append(f"{locked:.0f}% of the pool's LP tokens are burned or locked -- context only")
    return points, reasons, unsellable


def _score_contract_address(candidate: dict[str, Any], tool_results: dict[str, Any]) -> ScoreResult:
    reasons: list[str] = []
    score = 0.0

    dex = market_result(tool_results)
    provider = market_label(dex)
    authority_source = tool_results.get("helius") or tool_results.get("goplus") or {}
    solscan_history = tool_results.get("solscan_creator_history", {})
    stable = known_stablecoin(candidate.get("chain"), candidate.get("contract_address"))
    extra: dict[str, Any] = {}
    if stable:
        extra["recognised_asset"] = stable
        reasons.append(
            f"recognised {stable['symbol']} stablecoin ({stable['issuer']}): the issuer holds mint/freeze authority "
            f"by design, so that is not counted as a rug signal; issuer, reserve and de-peg risk are not assessed by Seethru"
        )

    security_result = tool_results.get("goplus_solana") or tool_results.get("goplus") or {}
    security = (security_result.get("data") or {}) if security_result.get("status") == "ok" else {}
    established = _is_established((dex.get("data") or {}) if dex.get("status") == "ok" else {}, security)

    # --- Market (DexScreener, or the GeckoTerminal/Birdeye fallback): liquidity + pair age + dead pairs + sell pressure +
    #     selloff acceleration + social presence + ticker match ---
    if dex.get("status") == "ok":
        data = dex.get("data") or {}
        if data.get("fallback"):
            dex_error = (tool_results.get("dexscreener") or {}).get("error") or "unavailable"
            reasons.append(f"DexScreener could not be reached ({dex_error}); market data below is from {provider} instead (neutral)")
            for key, values in (data.get("disagreements") or {}).items():
                fmt = _price if key == "price_usd" else _usd
                shown = ", ".join(f"{label_for_provider(n)} {fmt(v)}" for n, v in values.items() if v is not None)
                used = label_for_provider((data.get("field_sources") or {}).get(key))
                reasons.append(f"the providers disagree on {key.replace('_usd', '').replace('_', ' ')} ({shown}); the score uses {used}'s figure (neutral)")
        if not data.get("found"):
            score += WEIGHT_NO_DEXSCREENER_LISTING
            if data.get("inactive"):
                reasons.append(f"no trades in the last 24 hours on {provider}; only idle pools are listed (+{WEIGHT_NO_DEXSCREENER_LISTING})")
            else:
                reasons.append(f"not found on {provider} (+{WEIGHT_NO_DEXSCREENER_LISTING})")
        else:
            liquidity = data.get("liquidity_usd")
            if liquidity is None:
                reasons.append("liquidity data missing (unknown, neutral)")
                extra["liquidity_unknown"] = True       # completeness is downgraded below: 'verified' needs a liquidity figure
            else:
                contrib = _linear_scale(
                    liquidity, LIQUIDITY_FLOOR_USD, LIQUIDITY_SAFE_USD, WEIGHT_LOW_LIQUIDITY
                )
                score += contrib
                if round(contrib) > 0:
                    reasons.append(f"low liquidity ({_usd(liquidity)}) (+{contrib:.0f})")

                if liquidity < LIQUIDITY_NEAR_ZERO_USD:
                    score += WEIGHT_NEAR_ZERO_LIQUIDITY
                    reasons.append(
                        f"liquidity near zero (${liquidity:,.2f}) -- "
                        f"functionally unsellable (+{WEIGHT_NEAR_ZERO_LIQUIDITY})"
                    )

            fake = imitates_stablecoin(candidate.get("chain"), candidate.get("contract_address"),
                                       data.get("base_token_symbol"), data.get("base_token_name"))
            if fake and established:
                reasons.append(f"a bridged or third-party version of {fake['symbol']}, not the contract {fake['issuer']} issues on this chain -- context only")
            elif fake:
                score += WEIGHT_IMITATES_STABLECOIN
                extra["imitates"] = fake
                reasons.append(f"presents itself as {fake['symbol']} but is not the contract {fake['issuer']} issues on this chain "
                               f"({fake['address'][:6]}...{fake['address'][-4:]}); it may be a fake or a third-party bridged version (+{WEIGHT_IMITATES_STABLECOIN})")

            pair_created_at = market_since(data)
            if pair_created_at is None:
                reasons.append("pair age unknown (neutral)")
            else:
                age_seconds = max(0.0, _time.time() - (pair_created_at / 1000))
                contrib = _linear_scale(
                    age_seconds, PAIR_AGE_YOUNG_SECONDS, PAIR_AGE_SAFE_SECONDS, WEIGHT_YOUNG_PAIR
                )
                score += contrib
                if round(contrib) > 0:
                    reasons.append(f"young pair ({age_seconds/60:.0f} min old) (+{contrib:.0f})")

            # --- Dead-pair ratio (new) ---
            pair_count = data.get("pair_count")
            dead_pair_count = data.get("dead_pair_count")
            if pair_count is None or dead_pair_count is None:
                reasons.append("pair-liquidity-distribution data missing (neutral)")
            elif pair_count < MIN_PAIR_COUNT_FOR_DEAD_RATIO:
                reasons.append("only one pair total -- dead-pair ratio not meaningful (neutral)")
            else:
                dead_ratio = dead_pair_count / pair_count
                contrib = _linear_scale(
                    dead_ratio, DEAD_PAIR_RATIO_RISKY, DEAD_PAIR_RATIO_SAFE, WEIGHT_DEAD_PAIRS
                )
                if liquidity is not None:
                    contrib *= _linear_scale(liquidity, DEAD_PAIRS_FULL_WEIGHT_LIQUIDITY_USD,
                                             DEAD_PAIRS_NO_WEIGHT_LIQUIDITY_USD, 1.0)
                score += contrib
                if round(contrib) > 0:
                    reasons.append(
                        f"{dead_pair_count}/{pair_count} pairs look dead/abandoned "
                        f"(near-zero liquidity) (+{contrib:.0f})"
                    )

            buys = data.get("buys_h1")
            sells = data.get("sells_h1")
            if stable:
                pass  # trade direction against SOL/ETH is not a "dump" for a stablecoin (see known_assets.py)
            elif buys is None or sells is None:
                reasons.append("buy/sell volume unknown (neutral)")
            elif (buys + sells) < MIN_TXNS_FOR_RATIO:
                reasons.append(f"too few trades in the last hour ({buys+sells}) to judge selling (neutral)")
            else:
                sell_ratio = sells / (buys + sells)
                if sell_ratio >= SELL_RATIO_DUMP_THRESHOLD:
                    contrib = WEIGHT_SELL_PRESSURE
                elif sell_ratio <= SELL_RATIO_SAFE_THRESHOLD:
                    contrib = 0.0
                else:
                    frac = (sell_ratio - SELL_RATIO_SAFE_THRESHOLD) / (SELL_RATIO_DUMP_THRESHOLD - SELL_RATIO_SAFE_THRESHOLD)
                    contrib = WEIGHT_SELL_PRESSURE * frac
                change = data.get("price_change_h1")
                if contrib and (change is None or change > SELL_PRESSURE_MIN_PRICE_DROP):
                    # Live: USD1 and PYUSD (+17) and BONK were charged for "selling" while their price did not move.
                    held = "the price change is unknown" if change is None else f"the price held ({change:+.1f}%)"
                    reasons.append(f"{sells}/{buys+sells} trades in 1h were sells ({sell_ratio:.0%}) but {held} -- context only")
                    contrib = 0.0
                score += contrib
                if round(contrib) > 0:
                    reasons.append(
                        f"sell pressure: {sells}/{buys+sells} sells in 1h "
                        f"({sell_ratio:.0%}) (+{contrib:.0f})"
                    )

            # --- Accelerating selloff (new) ---
            price_change_h1 = data.get("price_change_h1")
            price_change_h6 = data.get("price_change_h6")
            if price_change_h1 is None or price_change_h6 is None:
                reasons.append("the price change of the last hours is missing, so a sudden drop cannot be ruled out (neutral)")
            elif (
                price_change_h1 <= ACCELERATION_DROP_THRESHOLD_PERCENT
                and price_change_h6 >= ACCELERATION_PRIOR_FLAT_OR_UP_PERCENT
            ):
                score += WEIGHT_ACCELERATING_SELLOFF
                reasons.append(
                    f"accelerating selloff: {price_change_h1:.0f}% in the last hour after a "
                    f"flat/positive prior 6h ({price_change_h6:.0f}%) (+{WEIGHT_ACCELERATING_SELLOFF})"
                )

            # --- Social presence (new, deliberately soft) ---
            profile_claimed = data.get("profile_claimed")
            socials = data.get("socials") or []
            websites = data.get("websites") or []
            if profile_claimed is None:
                reasons.append("social/profile presence unknown (neutral)")
            elif not profile_claimed and not socials and not websites:
                score += WEIGHT_NO_SOCIAL_PRESENCE
                reasons.append(
                    f"no claimed profile, socials, or website found "
                    f"(weak signal, +{WEIGHT_NO_SOCIAL_PRESENCE})"
                )

            # --- Ticker/symbol impersonation check (new) ---
            claimed_ticker = candidate.get("ticker")
            onchain_symbol = data.get("base_token_symbol")
            if claimed_ticker and onchain_symbol:
                # "$WIF" and "WIF" are the same symbol (DexScreener lists both spellings)
                if claimed_ticker.strip().lstrip("$").upper() != onchain_symbol.strip().lstrip("$").upper():
                    score += WEIGHT_TICKER_MISMATCH
                    reasons.append(
                        f"claimed ticker '{claimed_ticker}' does not match on-chain symbol "
                        f"'{onchain_symbol}' -- possible impersonation (+{WEIGHT_TICKER_MISMATCH})"
                    )
    elif dex.get("status") == "unavailable":
        tried = [t for t in ("geckoterminal", "birdeye_market") if t in tool_results]
        reasons.append("DexScreener data unavailable (unknown, neutral)" if not tried else
                       f"market data unavailable from DexScreener and from {' and '.join(label_for_provider(t) for t in tried)} (unknown, neutral)")
    else:
        reasons.append("DexScreener not called")

    discounted = established or _long_held((dex.get("data") or {}) if dex.get("status") == "ok" else {}, security)
    power = ESTABLISHED_POWER_FACTOR if discounted else 1
    note = ESTABLISHED_NOTE if discounted else ""
    unsellable: list[str] = []
    # --- Seethru's own sell test (EVM): a read-only simulation with real holders, see sell_test.py ---
    sale_result = tool_results.get("sell_test") or {}
    sale = (sale_result.get("data") or {}) if sale_result.get("status") == "ok" and not stable else {}
    if sale.get("verdict") == "blocked":
        flagged = (authority_source.get("data") or {}).get("is_honeypot") is True
        points = 0 if flagged else WEIGHT_HONEYPOT
        score += points
        reasons.append(f"sell test: {sale['rejected']} of {sale['tested']} real holders were rejected when a sale was simulated"
                       + (f" (+{points})" if points else ""))
        unsellable.append("simulated sales by real holders fail")
    elif sale.get("verdict") == "sellable":
        # Only somebody who still controls the contract can change the rules, so say it only then.
        controlled = (security.get("owner_renounced") is False or security.get("hidden_owner") is True
                      or security.get("can_take_back_ownership") is True or security.get("is_proxy") is True)
        reasons.append(f"sell test: simulated sales by {sale['tested']} of {sale['tested']} sampled holders succeed today -- context only"
                       + ("; an owner can change the rules later" if controlled else ""))
    elif sale.get("verdict") == "mixed":
        reasons.append(f"sell test: {sale['rejected']} of {sale['tested']} sampled holders cannot sell (single wallets may be blocked) -- context only")
    elif sale.get("verdict") == "no_route" and dex.get("status") == "ok" and (dex.get("data") or {}).get("found"):
        score += WEIGHT_NO_SELL_ROUTE
        reasons.append(f"sell test: Jupiter, the main Solana exchange router, knows no way to sell this token today (+{WEIGHT_NO_SELL_ROUTE})")
    # --- Helius (Solana) / GoPlus (EVM, Base): mint / freeze authority ---
    if authority_source.get("status") == "ok":
        data = authority_source.get("data") or {}
        if data.get("found"):
            if stable and (data.get("mint_authority_renounced") is False or data.get("freeze_authority_renounced") is False):
                held = [n for n, k in (("mint", "mint_authority_renounced"), ("freeze", "freeze_authority_renounced"))
                        if data.get(k) is False]
                reasons.append(f"{' and '.join(held)} authority held by the issuer (expected for {stable['symbol']})")
            elif data.get("mint_authority_renounced") is False:
                score += WEIGHT_MINT_NOT_RENOUNCED * power
                reasons.append(f"mint authority NOT renounced{note} (+{WEIGHT_MINT_NOT_RENOUNCED * power:.0f})")
            elif data.get("mint_authority_renounced") is None:
                reasons.append("mint authority status unknown (neutral)")

            if stable:
                pass
            elif data.get("freeze_authority_renounced") is False:
                score += WEIGHT_FREEZE_NOT_RENOUNCED * power
                reasons.append(f"freeze authority NOT renounced{note} (+{WEIGHT_FREEZE_NOT_RENOUNCED * power:.0f})")
            elif data.get("freeze_authority_renounced") is None:
                reasons.append("freeze authority status unknown (neutral)")

            if data.get("is_honeypot") is True and sale.get("verdict") == "sellable":
                score += WEIGHT_HONEYPOT_DISPUTED
                reasons.append(f"GoPlus flags this as a likely honeypot, but {sale['tested']} of {sale['tested']} sampled holders can sell right now; "
                               f"the sources disagree (+{WEIGHT_HONEYPOT_DISPUTED})")
            elif data.get("is_honeypot") is True:
                score += WEIGHT_HONEYPOT
                reasons.append(f"GoPlus flags this as a likely honeypot (+{WEIGHT_HONEYPOT})")
                unsellable.append("GoPlus found that buyers cannot sell")
        else:
            reasons.append("mint/freeze authority source had no data for this token (unknown, neutral)")
    elif authority_source.get("status") == "unavailable":
        reasons.append("mint/freeze authority data unavailable (unknown, neutral)")
    else:
        reasons.append("mint/freeze authority source not called")

    # --- GoPlus: taxes, sell blocks, owner powers, holder concentration, LP lock ---
    markers = [] if stable or established or dex.get("status") != "ok" else _staged_market_markers(dex.get("data") or {}, security)
    if markers:
        points = WEIGHT_STAGED_MARKET_TWO if len(markers) >= 2 else WEIGHT_STAGED_MARKET_ONE
        score += points
        reasons.append(f"the reported liquidity (${dex['data']['liquidity_usd']:,.0f}) looks staged: {'; '.join(markers)} (+{points})")
    volume = (dex.get("data") or {}).get("volume_h24") if dex.get("status") == "ok" and (dex.get("data") or {}).get("found") else None
    if volume is not None and not stable and not any("was traded against it" in m for m in markers):     # not the same fact twice
        contrib = _linear_scale(volume, VOLUME_NEAR_ZERO_USD, VOLUME_NORMAL_USD, WEIGHT_NO_TRADING)
        score += contrib
        if round(contrib) > 0:
            reasons.append(f"almost nobody trades it: {_usd(volume)} of trading in 24 hours (+{contrib:.0f})")
    if security.get("found") and not stable:
        points, security_reasons, blocks = _score_contract_risk(security, established=established, discounted=discounted)
        score += points
        reasons.extend(security_reasons)
        unsellable.extend(blocks)
    elif security_result and security_result.get("status") != "ok":
        reasons.append("holder, LP-lock and contract-trap checks unavailable (unknown, neutral)")

    # --- Solscan/Helius creator-history: creator's other-token pattern (heuristic, modest weight) ---
    if solscan_history.get("status") == "ok":
        data = solscan_history.get("data") or {}
        if data.get("found") and data.get("sibling_tokens_checked", 0) >= SERIAL_ABANDONER_MIN_SIBLINGS:
            checked = data["sibling_tokens_checked"]
            abandoned = data.get("siblings_abandoned_looking", 0)
            ratio = abandoned / checked
            contrib = WEIGHT_SERIAL_ABANDONER * ratio
            score += contrib
            lookback = data.get("lookback_days")
            lookback_label = f"the last {lookback} days" if lookback else "recent history"
            if contrib > 0:
                reasons.append(
                    f"creator wallet: {abandoned}/{checked} other tokens from {lookback_label} "
                    f"look abandoned (near-zero liquidity) (+{contrib:.0f})"
                )
            else:
                reasons.append(
                    f"creator wallet: {checked} other tokens checked from {lookback_label}, "
                    f"none look abandoned"
                )
        elif data.get("found"):
            reasons.append("creator wallet: too few other tokens found to judge a pattern (neutral)")
        else:
            reasons.append(
                "creator wallet: no other token-creation events found in recent history "
                "(either a first launch, or outside the lookback window -- neutral)"
            )
    elif (
        normalize_chain(candidate.get("chain")) == "solana"
        and str(candidate.get("contract_address") or "").endswith("pump")
    ):
        # For a pump.fun launch the creator's history is THE rug signal. It stays out of "expected tools"
        # (a first launch legitimately has none), but when it could not run -- Birdeye 401, no Helius key,
        # timeout -- a "Fully verified" card must not read as if it had been checked.
        reasons.append(
            "creator-wallet history could not be checked (provider unavailable or no creator found); "
            "not counted either way"
        )
    # NOTE: for every other token there is deliberately no "else: not called" reason -- this check is
    # a best-effort enrichment (requires a Helius key AND a creator address
    # found via Birdeye meme-info), not a core expected tool, so its
    # absence is normal and not worth narrating in every single reasons
    # list the way a missing core tool is.

    tools_expected = _expected_tools_for_contract_address(candidate, tool_results)
    completeness = _completeness(tool_results, tools_expected) if tools_expected else "none"
    if completeness == "none" and _knows_something(security, tool_results.get("sell_test")):
        # Live: one wallet held 100% of ALFW, and the report said "No source knows this address", because the token has no
        # market on a DEX and GoPlus could not read its mint function. "none" is for tokens about which nothing is known.
        completeness = "partial"
    if completeness == "complete" and dex.get("status") == "ok" and (dex.get("data") or {}).get("fallback"):
        # The fallback providers lack some of DexScreener's fields (claimed profile; Birdeye: pool age, 6h windows) and
        # GeckoTerminal has misdated old pools, so a check that leaned on them is never "fully verified".
        completeness = "partial"
    if extra.pop("liquidity_unknown", False) and completeness == "complete":
        # Live: a 11-minute-old pump.fun launch with NO liquidity figure was shown "Fully verified, 20/100". Without the
        # one number that says whether the token can be sold, the picture is partial, not complete.
        completeness = "partial"
        reasons.append("no liquidity figure available from any pair -- treat this result as partial")

    incident = known_incident(candidate.get("chain"), candidate.get("contract_address"))
    if incident:
        extra["incident"] = incident
        gap = INCIDENT_FLOOR - round(score)
        reasons.append(f"known incident: {incident['name']}, {incident['date']}: {incident['what']} -- score is at least {INCIDENT_FLOOR}"
                       + (f" (+{gap})" if gap > 0 else ""))
        score = max(score, INCIDENT_FLOOR)

    if unsellable:
        extra["unsellable"] = True
        gap = UNSELLABLE_FLOOR - round(score)
        reasons.append(f"critical: holders may be unable to sell ({'; '.join(unsellable)}) -- score is at least {UNSELLABLE_FLOOR}"
                       + (f" (+{gap})" if gap > 0 else ""))
        score = max(score, UNSELLABLE_FLOOR)

    final_score: int | None = min(round(score), MAX_SCORE)
    if dex.get("status") == "ok" and not (dex.get("data") or {}).get("found") and completeness != "none" and final_score <= NO_MARKET_MAX_SCORE:
        # Live: 9 of 20 drained Solana tokens scored 10, "low risk", because their contracts are unremarkable. With no market
        # left there is nothing to sell into, and a low number would be the one thing a reader remembers.
        extra["no_market"] = True
        final_score = None
        reasons.append("no live market found on any exchange Seethru tracks, so there is no score: contract checks alone cannot show whether it can be sold")
    return ScoreResult(
        risk_score=final_score,
        bucket="risk_scored",
        reasons=reasons,
        data_completeness=completeness,
        extra=extra,
    )


def _score_news_claim(candidate: dict[str, Any], tool_results: dict[str, Any]) -> ScoreResult:
    ticker = candidate.get("ticker")
    if not ticker:
        return ScoreResult(
            risk_score=None,
            bucket="informational",
            reasons=["macro/market news with no associated ticker -- not a token-risk question"],
        )

    cryptopanic = tool_results.get("cryptopanic", {})
    reasons: list[str] = []
    score = 0.0

    if cryptopanic.get("status") == "ok":
        data = cryptopanic.get("data") or {}
        count = data.get("corroborating_post_count", 0)
        if count == 0:
            score += WEIGHT_NO_CORROBORATION
            reasons.append(f"single-source claim, 0 corroborating posts (+{WEIGHT_NO_CORROBORATION})")
        elif count == 1:
            score += WEIGHT_WEAK_CORROBORATION
            reasons.append(f"weak corroboration, 1 post (+{WEIGHT_WEAK_CORROBORATION})")
        else:
            contrib = _linear_scale(count, 1, CORROBORATION_SAFE_COUNT, WEIGHT_WEAK_CORROBORATION)
            score += contrib
            reasons.append(f"corroborated by {count} posts" + (f" (+{contrib:.0f})" if contrib > 0 else " (sufficient)"))
    elif cryptopanic.get("status") == "unavailable":
        reasons.append("CryptoPanic data unavailable (unknown, neutral)")
    else:
        reasons.append("CryptoPanic not called")

    completeness = _completeness(tool_results, ["cryptopanic"])

    final_score = min(round(score), MAX_SCORE)
    return ScoreResult(
        risk_score=final_score,
        bucket="risk_scored",
        reasons=reasons,
        data_completeness=completeness,
    )


def score_candidate(orchestration_result: dict[str, Any]) -> ScoreResult:
    """
    Takes the dict form of an OrchestrationResult (i.e. orchestration_result.to_dict()
    from orchestrate.py) and returns a ScoreResult.
    """
    candidate = orchestration_result
    claim_type = candidate.get("claim_type")
    tool_results = candidate.get("tool_results", {})

    if claim_type == "contract_address":
        return _score_contract_address(candidate, tool_results)
    elif claim_type == "news_claim":
        return _score_news_claim(candidate, tool_results)
    elif claim_type == "ambiguous":
        return ScoreResult(
            risk_score=None,
            bucket="unscored",
            reasons=["ambiguous claim, no tool data by design -- unscored"],
        )
    else:
        return ScoreResult(
            risk_score=None,
            bucket="unscored",
            reasons=[f"unhandled claim_type: {claim_type}"],
        )


def score_batch(orchestration_results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Returns each input dict enriched with a 'score' key."""
    out = []
    for r in orchestration_results:
        result = score_candidate(r)
        out.append({**r, "score": result.to_dict()})
    return out
