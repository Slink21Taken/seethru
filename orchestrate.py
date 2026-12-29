"""
Step 2 -- Orchestration (Agent Call #2)

Given one candidate (output of retrieve.py), decide which tools to call
and call them, producing enriched tool_results plus an event trace.

This is deliberately a pure function: no websocket, no SSE, no I/O beyond
the outbound tool HTTP calls themselves. The event trace it returns is
cheap to log today and cheap to stream later -- the delivery mechanism
(Step 5) is a decision for the frontend layer, not this one.

Hard caps (per candidate):
  - max 4 distinct tools consulted (was 3 -- raised to fit dexscreener +
    helius/goplus + birdeye + solscan)
  - each tool call gets 1 retry on failure (so up to 2 HTTP requests per
    tool, except solscan creator history, which fans out internally --
    see call_solscan_creator_history's docstring)
  - 5s timeout per individual HTTP request

Dispatch table:
  contract_address -> DexScreener + Helius/GoPlus + Birdeye + Solscan
  news_claim        -> news_corroboration.py (RSS-based)
  ambiguous         -> no tools called; candidate passes through untouched

--------------------------------------------------------------------------
PATCHED (this pass) -- Birdeye token_security + Solscan creator history:

  BIRDEYE FIX #1 (critical, pre-existing bug): orchestrate_candidate()'s
  dispatch block referenced a bare `birdeye_api_key` name with no matching
  parameter in the function signature -- a NameError waiting to fire the
  moment a contract_address candidate reached that branch. Fixed: the
  parameter now exists on both orchestrate_candidate() and
  orchestrate_batch().

  BIRDEYE FIX #2: call_birdeye() was pointed at /defi/token_security but
  parsing the WRONG field names -- data.get("mintable") instead of the
  real field data.get("isMintable"). Confirmed via live docs
  (docs.birdeye.so/docs/token-security) and a community rug-checker
  writeup independently using the same field names. Even once the 401
  below is resolved, the old parsing would have silently returned None
  for mint-authority state forever. Fixed, plus the parser now reads the
  FULL real field set (creatorPercentage, mutableMetadata, freezeable,
  transferFeeEnable, isToken2022, top10HolderPercent) instead of a
  five-field guess.

  BIRDEYE PERMISSIONS (not fixed here, can't be from code): confirmed
  live against a real key this session -- /defi/token_security returns
  HTTP 401 `{"success":false,"message":"Your API key lacks sufficient
  permissions to access this resource."}`. The key itself is valid
  (ratelimit headers present, request counted against quota) -- this is
  a TIER gate, not a bad key. Per a third-party rug-checker guide,
  token_security requires "Lite or Starter package and up, not
  Standard." call_birdeye() below is written against the correct,
  verified response shape and will work the moment the account is on a
  qualifying tier -- no code change needed then, just the upgrade.
  Until then, _call_with_retry() already catches the 401 and reports
  status="unavailable", which score.py treats as neutral (unknown), not
  a penalty -- this fails safe, not loud.

  SOLSCAN (new): call_solscan_creator_history() checks whether a
  candidate's creator wallet (surfaced by the Birdeye meme-detail
  endpoint tested live this session -- see that function's docstring)
  has deployed other pump.fun tokens recently, and what DexScreener
  currently shows for each of those tokens' liquidity (a cheap rug-
  aftermath proxy: a token that once traded and now shows ~$0 liquidity
  looks abandoned/rugged). This is NOT a single API field -- it fans out
  into up to SOLSCAN_MAX_SIBLING_TOKENS additional DexScreener calls
  internally, capped and budgeted separately from the normal
  MAX_TOOLS_PER_CANDIDATE counter (see that function's docstring for
  why). Requires a Solscan API key (SOLSCAN_API_KEY) -- note this is
  Solscan's FREE key tier (zero cost, ~2 minute signup at solscan.io),
  NOT the same thing as their fully keyless public-api.solscan.io
  surface, which cannot do DeFi-activity-type filtering at all and so
  cannot answer "what else has this wallet created." If no key is
  configured, this tool is cleanly skipped (same pattern as Helius/
  Birdeye with no key) -- the rest of the pipeline is unaffected.

  Solscan's DeFi Activities data only covers the last 6 months (a hard
  platform limit per their own FAQ, not a choice made here) -- a
  creator's older history is invisible to this check. That's a real
  ceiling, not a bug, and is surfaced in the returned data via
  "lookback_days" so score.py / synthesize.py can be honest about it.
--------------------------------------------------------------------------
PATCHED (prior session) -- token-data endpoints:
  - call_dexscreener now targets /token-pairs/v1/{chain}/{address}.
  - call_helius now calls the DAS getAsset RPC method, reading authority
    state from result.token_info.{mint,freeze}_authority.
  - call_cryptopanic REMOVED, replaced by call_news_corroboration.
--------------------------------------------------------------------------
"""

from __future__ import annotations

import copy
import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, wait as _futures_wait
from dataclasses import dataclass, field
from typing import Any, Callable
from urllib.parse import quote

import httpx
import requests

from cache import TTLCache
from chains import EVM_CHAINS, normalize_chain
from news_corroboration import call_news_corroboration
from goplus import call_goplus, call_goplus_solana
from market_fallback import (call_birdeye_age, call_birdeye_market, call_geckoterminal, merge_market, merge_search,
                             needs_birdeye_age, search_birdeye, search_geckoterminal, with_age)
from sell_test import simulate_sales
from sell_test_solana import simulate_sales_solana
from safety import MAX_RETRY_AFTER_SECONDS, SafeError, is_retryable, retry_after_seconds, safe_error_message

log = logging.getLogger("sentinel.orchestrate")

DEXSCREENER_BASE = "https://api.dexscreener.com/token-pairs/v1"
HELIUS_RPC_BASE = "https://mainnet.helius-rpc.com"  # requires HELIUS_API_KEY as ?api-key=
BIRDEYE_BASE = "https://public-api.birdeye.so"  # requires BIRDEYE_API_KEY as header X-API-KEY
SOLSCAN_PRO_BASE = "https://pro-api.solscan.io/v2.0"  # requires SOLSCAN_API_KEY as header "token"

REQUEST_TIMEOUT_SECONDS = 5
DEXSCREENER_PAIR_CAP = 30      # /token-pairs returns at most this many pairs (seen live)
MAX_RETRIES_PER_TOOL = 1
MAX_TOOLS_PER_CANDIDATE = 4  # dexscreener + helius/goplus + birdeye + solscan

# Wall-clock budget for the parallel tool phase of ONE candidate. Individual
# requests have their own 5s timeout (x2 with the retry); this caps the sum so
# one hung provider can never stall a whole scan.
CANDIDATE_TOOL_DEADLINE_SECONDS = 18.0
# Second phase (creator history: 1 Helius call + up to 5 DexScreener calls).
CREATOR_HISTORY_DEADLINE_SECONDS = 20.0
SELL_TEST_DEADLINE_SECONDS = 13.0
# Market fallback (GeckoTerminal + Birdeye) when DexScreener failed: both run in parallel; Birdeye waits its turn behind the
# shared one-request-a-second gate, so this leaves room for a few queued Birdeye calls.
MARKET_FALLBACK_DEADLINE_SECONDS = 8.0

# Short-TTL cache of successful tool calls, keyed (tool, chain, address).
# Re-scanning the same token within a couple of minutes (or the same address
# showing up in two candidates) costs zero third-party calls.
TOOL_CACHE_TTL_SECONDS = 90
_TOOL_CACHE = TTLCache(TOOL_CACHE_TTL_SECONDS, max_entries=1024)
# Contract code, owners and holders change slowly and GoPlus only allows ~10 keyless calls a minute, so keep those longer.
GOPLUS_CACHE_TTL_SECONDS = 600

# Addresses are interpolated into URL paths; refuse anything that is not
# plain base58 / 0x-hex before it gets near a request.
_ADDRESS_RE = re.compile(r"^(0x[0-9a-fA-F]{40}|[1-9A-HJ-NP-Za-km-z]{32,44})$")


def _validate_address(address: str | None) -> str:
    if not isinstance(address, str) or not _ADDRESS_RE.match(address.strip()):
        raise SafeError("invalid contract address")
    return address.strip()


def _cached_call(tool: str, chain: str | None, address: str, fn: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    """
    Run fn() through the tool cache. Exceptions are never cached. The answer carries the time it was fetched, so a report can
    say how old its data is; _call_with_retry moves it from the data to the ToolResult.
    """
    key = (tool, chain or "", address)
    ttl = GOPLUS_CACHE_TTL_SECONDS if tool.startswith("goplus") or tool == "sell_test" else None

    def fetch() -> dict[str, Any]:
        data = fn()
        return {**data, FETCHED_AT: time.time()} if isinstance(data, dict) else data
    return copy.deepcopy(_TOOL_CACHE.get_or_compute(key, fetch, ttl=ttl))


FETCHED_AT = "_fetched_at"
# "Re-check" asks the providers again, but not more often than this: the free limits are shared by every visitor.
RECHECK_AFTER_SECONDS = 20


def forget_token(address: str) -> int:
    """Drop stored answers about one token that are older than RECHECK_AFTER_SECONDS. Returns how many were dropped."""
    now, wanted = time.time(), str(address or "").lower()
    return _TOOL_CACHE.drop(lambda key, value: str(key[2]).lower() == wanted
                            and isinstance(value, dict) and now - (value.get(FETCHED_AT) or 0) > RECHECK_AFTER_SECONDS)

# Solscan creator-history fan-out: capped and budgeted SEPARATELY from
# MAX_TOOLS_PER_CANDIDATE, because this one "tool" makes 1 (Solscan) + up
# to N (DexScreener, re-checking each sibling token) requests internally.
# Keep this small -- it's a per-candidate cost multiplier, not a flat cost.
SOLSCAN_MAX_SIBLING_TOKENS = 5
SOLSCAN_DEFI_ACTIVITIES_LOOKBACK_DAYS = 180  # Solscan's own hard limit, not a choice made here


@dataclass
class ToolResult:
    tool: str
    status: str  # "ok" | "unavailable"
    data: dict[str, Any] | None = None
    error: str | None = None
    attempts: int = 0
    fetched_at: float | None = None     # when the provider answered (unix seconds); earlier than now when it came from the cache


@dataclass
class OrchestrationResult:
    candidate: dict[str, Any]
    tool_results: dict[str, ToolResult] = field(default_factory=dict)
    events: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            **self.candidate,
            "tool_results": {
                name: {
                    "tool": r.tool,
                    "status": r.status,
                    "data": r.data,
                    "error": r.error,
                    "attempts": r.attempts,
                    "fetched_at": r.fetched_at,
                }
                for name, r in self.tool_results.items()
            },
            "events": self.events,
        }


def _emit(events: list[dict[str, Any]], event_type: str, **payload: Any) -> None:
    events.append({"ts": time.time(), "type": event_type, **payload})


def _call_with_retry(
    tool_name: str,
    fn: Callable[[], dict[str, Any]],
    events: list[dict[str, Any]],
) -> ToolResult:
    """
    Calls fn() once, retries once on a *transient* failure (timeout,
    connection error, HTTP 408/425/5xx, or a 429 whose Retry-After is at most
    2 seconds, after waiting it out), and returns a ToolResult. Never
    raises -- failure is always encoded in the returned status, never
    propagated, so one bad tool can't take down the whole candidate.

    PATCHED (backend hardening pass):
      - ``error`` is now a sanitized, key-free description ("HTTP 401",
        "request timed out", ...). It used to be ``str(exc)``, which for
        ``requests``/``httpx`` embeds the full request URL -- including
        ``?api-key=...`` for Helius -- and that string is serialised straight
        into the API response (tool_results[].error and events[].error).
      - Non-transient failures (HTTP 4xx other than 408/429, bad payloads,
        ValueError) are no longer retried; the retry only burned quota.
      - ``attempts`` reports how many attempts were actually made (it used to
        always report 2 even after a first-try failure that had no retry).
    """
    last_error: str | None = None
    attempts_made = 0
    for attempt in range(1, MAX_RETRIES_PER_TOOL + 2):  # 1 try + 1 retry = 2 max
        attempts_made = attempt
        _emit(events, "tool_call_start", tool=tool_name, attempt=attempt)
        try:
            data = fn()
            _emit(events, "tool_call_ok", tool=tool_name, attempt=attempt)
            fetched_at = data.pop(FETCHED_AT, None) if isinstance(data, dict) else None
            return ToolResult(tool=tool_name, status="ok", data=data, attempts=attempt, fetched_at=fetched_at or time.time())
        except Exception as exc:  # noqa: BLE001 - deliberately broad, see docstring
            last_error = safe_error_message(exc)
            log.info("tool %s attempt %d failed: %s", tool_name, attempt, last_error)
            _emit(
                events,
                "tool_call_error",
                tool=tool_name,
                attempt=attempt,
                error=last_error,
            )
            if not is_retryable(exc):
                break
            wait = retry_after_seconds(exc)
            if wait:                        # capped: a 503 may ask for minutes, which a user's check cannot wait
                time.sleep(min(wait, MAX_RETRY_AFTER_SECONDS))

    _emit(events, "tool_call_unavailable", tool=tool_name, error=last_error)
    return ToolResult(
        tool=tool_name,
        status="unavailable",
        error=last_error,
        attempts=attempts_made,
    )


# ---- Individual tool callers -------------------------------------------------
# Each raises on failure (timeout, non-200, bad payload) and returns a plain
# dict on success. _call_with_retry() is what catches and classifies failure.

def call_dexscreener(contract_address: str, chain: str | None = None) -> dict[str, Any]:
    """
    PATCHED (this pass): expanded field set for finer-grained LLM context.

    CONFIRMED LIVE against a real multi-pair Solana token
    (AWaBBNoVuwQ22B8Y5nEtLne2uEfk8UaYEFws7vT7pump, 5 pairs ranging from
    $80,982 down to $1.87 liquidity) -- the live response surfaced two
    things not previously assumed:

      1. priceChange does NOT reliably carry m5/h1/h6 keys -- inactive
         pairs in the live sample had ONLY priceChange.h24, with m5/h1/h6
         absent entirely (not null -- the keys don't exist). All reads
         below go through nested .get() with None fallback, never direct
         indexing, for exactly this reason.
      2. liquidity can be missing from a pair ENTIRELY (the pumpfun-dex
         pair in the live sample had no "liquidity" key at all, only
         fdv/marketCap). Already defended via `best.get("liquidity") or {}`
         but worth noting this isn't a hypothetical edge case -- it's live
         and current.

    NEW FIELDS (all confirmed present in a live response):
      - txns.m5, volume.m5, price_change.m5 -- 5-minute window. DexScreener's
        finest granularity; there is no native 1-minute window, so "m1" is
        not obtainable from this source at all.
      - volume.h1, volume.h6 -- previously only h24 volume was kept; h1/h6
        let a consumer see acceleration/deceleration, not just a 24h total
        that a 6-day-old crash and a 6-minute-old crash both satisfy
        identically.
      - price_change.h6 -- same granularity gap as volume.
      - liquidity_base, liquidity_quote -- raw token-side/SOL-side liquidity
        pool amounts, not just the computed USD total. A lopsided base/quote
        ratio relative to what the current price implies can itself be a
        signal (thin-quote-side pools move price on small size).
      - base_token_name, base_token_symbol -- the ON-CHAIN name/symbol for
        this pair's base token, confirmed live to match what's displayed
        elsewhere ("Elysion"/"ELYSION"). This is what a caller message's
        claimed ticker should be checked AGAINST -- a mismatch here is a
        real impersonation signal that nothing currently checks for.
      - quote_token_symbol -- what the pair is actually denominated in
        (SOL, USD1, etc.) -- confirmed live that a single token can have
        pairs against multiple different quote assets simultaneously.
      - pair_url -- the DexScreener page for this specific pair, for
        synthesize.py to cite as a source link, not a scoring input.
      - dead_pair_count -- NEW derived field, not a raw DexScreener field.
        Counts how many OTHER pairs (beyond the best one already selected)
        have liquidity_usd < $50, same "abandoned" threshold already used
        elsewhere in this codebase (call_solscan_creator_history's sibling
        check). Confirmed live and directly relevant: the sample token had
        1 healthy pair ($80,982) and 4 near-zero pairs ($185, $21.60, $1.87,
        and one with no liquidity key at all) -- a token launched across
        several dead pairs alongside one active one is a materially
        different risk shape than one clean pair, and previously this was
        fully invisible since only the best pair was ever surfaced.
    """
    # PATCHED: chain aliases ("eth" -> "ethereum", "bnb" -> "bsc") are resolved
    # before building the URL -- "eth" is not a DexScreener chainId and 404'd.
    chain_id = normalize_chain(chain) or "solana"
    address = _validate_address(contract_address)
    url = f"{DEXSCREENER_BASE}/{quote(chain_id, safe='')}/{quote(address, safe='')}"
    resp = requests.get(url, timeout=REQUEST_TIMEOUT_SECONDS)
    resp.raise_for_status()
    pairs = resp.json()

    if not pairs or not isinstance(pairs, list):
        return {"found": False, "pairs": []}

    def _liq_usd(p: dict[str, Any]) -> float:
        return (p.get("liquidity") or {}).get("usd", 0) or 0

    # QA FIX: /token-pairs returns every pair the token appears in -- as BASE or
    # as QUOTE. Reading ``baseToken`` blindly described the *other* token whenever
    # the scanned one was the quote side of its deepest pool (scanning Tether's
    # USDT showed "USDS"; scanning a stablecoin or WETH could silently report a
    # different asset's name/symbol/price/market cap). Restrict to pairs that
    # contain the scanned address and read the right side.
    mine = [p for p in pairs if _pair_role(p, address) is not None] or pairs
    best = max(mine, key=_liq_usd)
    role = _pair_role(best, address) or "base"
    resp_pairs, pairs = pairs, mine

    price_change = best.get("priceChange") or {}
    liquidity = best.get("liquidity") or {}
    info = best.get("info") or {}
    base_token = best.get("baseToken") or {}
    quote_token = best.get("quoteToken") or {}

    price_usd = best.get("priceUsd")
    market_cap = best.get("marketCap")
    fdv = best.get("fdv")
    if role == "quote":
        # The pair's USD price / market cap / trade direction / % changes all
        # describe the BASE token. Derive what can be derived honestly; the rest
        # is "unknown" (None) rather than another token's number.
        identity_token, other_token = quote_token, base_token
        try:
            price_usd = str(float(best.get("priceUsd")) / float(best.get("priceNative")))
        except (TypeError, ValueError, ZeroDivisionError):
            price_usd = None
        market_cap = fdv = None
        price_change = {}
    else:
        identity_token, other_token = base_token, quote_token

    # Activity and depth belong to the TOKEN, not to its deepest pool. Reading them from one pool called BONK "94% sells"
    # (110 of 117 trades in one pool) when all of its pools together showed 56%. Only pairs where the token sits on the
    # same side as in the best pair are added up, so a pool priced by some other, possibly fake, token cannot inflate it.
    same_side = [p for p in pairs if (_pair_role(p, address) or "base") == role]

    def _total(*path: str) -> float | None:
        values = []
        for p in same_side:
            node: Any = p
            for key in path:
                node = node.get(key) if isinstance(node, dict) else None
            if isinstance(node, (int, float)) and not isinstance(node, bool):
                values.append(node)
        return sum(values) if values else None

    def _trades(window: str, side: str) -> int | None:
        if role == "quote":          # a "buy" of the base token is a sale of the quote token
            side = "sells" if side == "buys" else "buys"
        return _total("txns", window, side)

    # Dead-pair count: every OTHER pair (not the one selected as "best")
    # with liquidity under $50 -- same threshold already used for
    # abandoned-sibling detection elsewhere in this file, applied here to
    # siblings of the SAME token's own pair set, not a different token's.
    dead_pair_count = sum(
        1 for p in pairs if p is not best and _liq_usd(p) < 50
    )

    return {
        "found": True,
        "token_role": role,
        "pair_address": best.get("pairAddress"),
        "pair_url": best.get("url"),
        "dex_id": best.get("dexId"),
        "price_usd": price_usd,
        "liquidity_usd": _total("liquidity", "usd"),              # all sampled pairs
        "best_pair_liquidity_usd": liquidity.get("usd"),
        "pairs_truncated": len(resp_pairs) >= DEXSCREENER_PAIR_CAP,   # totals are then a lower bound
        "liquidity_base": liquidity.get("base") if role == "base" else liquidity.get("quote"),
        "liquidity_quote": liquidity.get("quote") if role == "base" else liquidity.get("base"),
        "pair_created_at": best.get("pairCreatedAt"),
        # The deepest pool can be much newer than the token (live: USDT's was 12 months old), so its age is kept separately.
        "oldest_pair_created_at": min((p["pairCreatedAt"] for p in pairs if isinstance(p.get("pairCreatedAt"), (int, float)) and p["pairCreatedAt"] > 0),
                                      default=None),
        "fdv": fdv,
        "market_cap": market_cap,
        "pair_count": len(pairs),
        "dead_pair_count": dead_pair_count,
        "base_token_name": identity_token.get("name"),
        "base_token_symbol": identity_token.get("symbol"),
        "quote_token_symbol": other_token.get("symbol"),
        "volume_m5": _total("volume", "m5"),
        "volume_h1": _total("volume", "h1"),
        "volume_h6": _total("volume", "h6"),
        "volume_h24": _total("volume", "h24"),
        "buys_m5": _trades("m5", "buys"),
        "sells_m5": _trades("m5", "sells"),
        "buys_h1": _trades("h1", "buys"),
        "sells_h1": _trades("h1", "sells"),
        "buys_h6": _trades("h6", "buys"),
        "sells_h6": _trades("h6", "sells"),
        "buys_h24": _trades("h24", "buys"),
        "sells_h24": _trades("h24", "sells"),
        "price_change_m5": price_change.get("m5"),
        "price_change_h1": price_change.get("h1"),
        "price_change_h6": price_change.get("h6"),
        "price_change_h24": price_change.get("h24"),
        "labels": best.get("labels") or [],
        "boosts_active": (best.get("boosts") or {}).get("active"),
        "profile_claimed": bool(info),
        "socials": info.get("socials") or [],
        "websites": [w.get("url") for w in (info.get("websites") or []) if w.get("url")],
    }


def _same_address(a: Any, b: Any) -> bool:
    """Case-insensitive for 0x addresses (checksum casing varies), exact for base58."""
    if not isinstance(a, str) or not isinstance(b, str) or not a or not b:
        return False
    return a.lower() == b.lower() if b.startswith("0x") else a == b


def _pair_role(pair: dict[str, Any], address: str) -> str | None:
    """"base" / "quote" if ``address`` is that side of the pair, else None."""
    if _same_address((pair.get("baseToken") or {}).get("address"), address):
        return "base"
    if _same_address((pair.get("quoteToken") or {}).get("address"), address):
        return "quote"
    return None


DEXSCREENER_SEARCH_BASE = "https://api.dexscreener.com/latest/dex/search"


# Chains a ticker search may return. Solana first (the pump.fun use case this
# project started with), plus every EVM chain GoPlus can vet.
SEARCH_CHAINS = frozenset({"solana"}) | EVM_CHAINS


def _search_pairs(q: str) -> list[dict[str, Any]]:
    resp = requests.get(DEXSCREENER_SEARCH_BASE, params={"q": q}, timeout=REQUEST_TIMEOUT_SECONDS)
    resp.raise_for_status()
    payload = resp.json()
    pairs = payload.get("pairs") if isinstance(payload, dict) else None
    return [p for p in (pairs or []) if isinstance(p, dict)]


def _sym_norm(value: Any) -> str:
    """Comparable symbol/name: DexScreener lists some tokens as "$WIF" and others as "WIF"."""
    return str(value or "").strip().lstrip("$").strip().upper()


_BARE_TICKER_RE = re.compile(r"^[A-Za-z0-9]{2,15}$")


def credible_activity(stats: dict[str, Any] | None) -> float:
    """
    How much of a token's activity is believable: the SMALLER of 24h volume and liquidity. Volume can be wash-traded and
    liquidity can be invented, but faking both at once costs real money. Live, ranking by volume alone put a fake TRUMP
    ($877K volume, $1,602 liquidity) above the real one ($293K volume, $3.1M liquidity).
    """
    def num(key: str) -> float:
        v = (stats or {}).get(key)
        return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0 else 0.0
    return min(num("volume_h24"), num("liquidity_usd"))


def search_dexscreener_by_ticker(query: str) -> dict[str, Any]:
    """
    PATCHED (backend hardening pass):
      - strips a leading "$" and surrounding whitespace ("$PEPE" never
        exact-matched a "PEPE" symbol before, so it silently fell to fuzzy).
      - no longer Solana-only: an exact-symbol match on any chain the
        pipeline can vet (see SEARCH_CHAINS) is a candidate. Searching "PEPE"
        used to return only Solana clones and never the Ethereum token people
        actually mean. Each candidate carries its own ``chain``.
      - each candidate carries ``socials`` (DexScreener info.socials) so the
        clone-cluster pre-pass in app.py can see shared handles up front.

    PATCHED (QA pass) -- three live-found bugs that made the headline demo
    query ("WIF", "dogwifhat") return only clones:
      - DexScreener lists the real dogwifhat as "$WIF" and treats the searches
        "WIF" and "$WIF" differently (the real token is absent from the first).
        A bare ticker is therefore searched both ways and the pairs merged.
      - symbols are compared with "$" stripped, and a token's NAME equal to the
        query counts as an exact match too ("dogwifhat" -> $WIF).
      - candidates were ranked by best-pair liquidity, which scam tokens fake
        trivially (a $49M "pool" with $0.43 of 24h volume outranked the real
        token). Candidates are now ranked by 24h volume (summed over the
        token's pairs in the result), liquidity as tie-break, and carry
        ``volume_h24`` / ``market_cap`` so app.py can tell the dominant token
        from clones.
    """
    query = (query or "").strip().lstrip("$").strip()
    if not query:
        return {"found": False, "candidates": []}

    queries = [query] + (["$" + query] if _BARE_TICKER_RE.match(query) else [])
    if len(queries) == 1:
        pairs = _search_pairs(query)
    else:
        with ThreadPoolExecutor(max_workers=len(queries), thread_name_prefix="sentinel-search") as pool:
            futs = [pool.submit(_search_pairs, q) for q in queries]
            pairs = futs[0].result()          # a failure of the primary search is a real failure
            try:
                pairs = pairs + futs[1].result()
            except Exception as exc:  # noqa: BLE001 - the "$TICKER" variant is best-effort
                log.info("secondary ticker search failed: %s", safe_error_message(exc))
    seen_pairs: set[tuple[str, str]] = set()
    unique: list[dict[str, Any]] = []
    for p in pairs:
        key = (str(p.get("chainId")), str(p.get("pairAddress")))
        if key not in seen_pairs:
            seen_pairs.add(key)
            unique.append(p)
    pairs = unique
    if not pairs:
        return {"found": False, "candidates": []}

    def _num(v: Any) -> float:
        return float(v) if isinstance(v, (int, float)) else 0.0

    def _price_or_none(v: Any) -> float | None:
        try:
            return float(v) or None
        except (TypeError, ValueError):
            return None

    def _liq_usd(p: dict[str, Any]) -> float:
        return _num((p.get("liquidity") or {}).get("usd"))

    query_norm = _sym_norm(query)

    # DexScreener's search is fuzzy/substring across multiple fields, not
    # an exact-symbol lookup -- confirmed live (searching "JENSEN" returned
    # MTFR, ETH, TRC20-USDT, FLR alongside the one real JENSEN match, none
    # of which have "JENSEN" as their actual symbol). Filtering for an
    # EXACT match first is required, or liquidity-sorting alone buries a
    # genuine small-cap match under unrelated billion-dollar tokens that
    # merely matched the fuzzy search some other way.
    exact_keys: set[tuple[str, str]] = set()
    by_token: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for p in pairs:
        base_token = p.get("baseToken") or {}
        address = base_token.get("address")
        chain_id = normalize_chain(p.get("chainId"))
        if not address or chain_id not in SEARCH_CHAINS:
            continue
        key = (chain_id or "", address)
        by_token.setdefault(key, []).append(p)
        if _sym_norm(base_token.get("symbol")) == query_norm or _sym_norm(base_token.get("name")) == query_norm:
            exact_keys.add(key)

    # Only use fuzzy matches if there are NO exact matches at all --
    # never mix them, so an exact match is never outranked by a bigger
    # but irrelevant fuzzy one.
    relevant = {k: v for k, v in by_token.items() if k in exact_keys} if exact_keys else by_token
    if not relevant:
        return {"found": False, "candidates": []}

    candidates = []
    for (chain_id, address), token_pairs in relevant.items():
        best = max(token_pairs, key=_liq_usd)
        base_token = best.get("baseToken") or {}
        candidates.append({
            "contract_address": address,
            "ticker": str(base_token.get("symbol") or "").strip().lstrip("$") or base_token.get("symbol"),
            "name": base_token.get("name"),
            "chain": chain_id,
            "liquidity_usd": (best.get("liquidity") or {}).get("usd"),
            "volume_h24": sum(_num((p.get("volume") or {}).get("h24")) for p in token_pairs),
            "market_cap": best.get("marketCap") or best.get("fdv"),
            "price_usd": _price_or_none(best.get("priceUsd")),
            "pair_created_at": min((p["pairCreatedAt"] for p in token_pairs if _num(p.get("pairCreatedAt")) > 0), default=None),
            "pair_url": best.get("url"),
            "exact_match": (chain_id, address) in exact_keys,
            "socials": (best.get("info") or {}).get("socials") or [],
        })

    candidates.sort(key=lambda c: (credible_activity(c), c.get("volume_h24") or 0), reverse=True)

    return {"found": True, "candidates": candidates}


def resolve_pair_address(address: str, chain_hint: str | None = None) -> dict[str, Any] | None:
    """
    People paste DexScreener *pair* URLs (dexscreener.com/<chain>/<pairAddress>);
    a pair address is not a token address, and scanning it as one reports "no
    listing" (Solana) or -- worse -- security data about the pool contract
    itself (EVM). Look the address up as a pair; if DexScreener knows it,
    return the BASE token ({"contract_address","chain","ticker","name"}).
    None when it is not a known pair. Raises on transport failure.
    """
    address = _validate_address(address)
    hint = normalize_chain(chain_hint)
    matches = []
    for p in _search_pairs(address):
        chain_id = normalize_chain(p.get("chainId"))
        if chain_id not in SEARCH_CHAINS or not _same_address(p.get("pairAddress"), address):
            continue
        if not (p.get("baseToken") or {}).get("address"):
            continue
        matches.append((chain_id, p))
    if not matches:
        return None
    matches.sort(key=lambda m: ((m[0] == hint), ((m[1].get("liquidity") or {}).get("usd") or 0)), reverse=True)
    chain_id, p = matches[0]
    base = p["baseToken"]
    return {"contract_address": base["address"], "chain": chain_id, "ticker": str(base.get("symbol") or "").lstrip("$") or None,
            "name": base.get("name"), "pair_address": p.get("pairAddress")}


def resolve_evm_chain(address: str) -> str | None:
    """
    A pasted 0x address does not say which EVM chain it lives on. Ask
    DexScreener (one call, any chain) and return the chain where the token
    has the deepest liquidity, restricted to chains GoPlus can vet. Returns
    None when DexScreener does not know the address (caller keeps its
    default). Raises on transport failure (callers treat that as "unknown").
    """
    address = _validate_address(address)
    resp = requests.get(
        f"https://api.dexscreener.com/latest/dex/tokens/{quote(address, safe='')}",
        timeout=REQUEST_TIMEOUT_SECONDS,
    )
    resp.raise_for_status()
    pairs = (resp.json() or {}).get("pairs") or []
    best_chain, best_liq = None, -1.0
    for p in pairs:
        chain_id = normalize_chain(p.get("chainId"))
        if chain_id not in EVM_CHAINS:
            continue
        if ((p.get("baseToken") or {}).get("address") or "").lower() != address.lower():
            continue
        liq = (p.get("liquidity") or {}).get("usd") or 0
        if liq > best_liq:
            best_chain, best_liq = chain_id, liq
    return best_chain


def call_birdeye(contract_address: str, api_key: str, chain: str | None = None) -> dict[str, Any]:
    """
    Birdeye /defi/token_security -- the actual security/rug-mechanics
    endpoint (holder concentration, authority state, honeypot-adjacent
    flags). NOT the market-data endpoint (token_overview) and NOT the
    pump.fun-specific meme-detail endpoint -- see call_birdeye_meme_info()
    below for that one; the two are different Birdeye products returning
    different data and were confirmed as such via live testing this
    session (token_overview returns price/volume/wallet-count fields,
    meme/detail/single returns creator/graduation fields -- NEITHER
    overlaps with token_security's holder-concentration/authority fields
    parsed here).

    PATCHED (this pass): field names corrected against Birdeye's actual
    documented response (docs.birdeye.so/docs/token-security) and cross-
    checked against an independent community rug-checker implementation
    using the same names. The previous version of this function read
    data.get("mintable") -- WRONG, not a real field on this endpoint.
    The real field is "isMintable". This would have silently returned
    None forever even once the permissions issue (see below) is
    resolved.

    CONFIRMED LIVE THIS SESSION: this endpoint returns HTTP 401
    `{"success":false,"message":"Your API key lacks sufficient
    permissions to access this resource."}` on the account's current
    tier. The key itself is valid and is being rate-limited/tracked
    normally (ratelimit headers present) -- this is a tier gate, not a
    broken key. Per a third-party integration guide, this endpoint
    requires "Lite or Starter package and up, not Standard." Until the
    account is upgraded, _call_with_retry() catches this as
    status="unavailable" and score.py treats it as neutral/unknown, not
    a penalty -- so this function is safe to ship now and will start
    returning real data the moment the tier changes, no code change
    needed.

    Full field set parsed (per Birdeye's documented response + two
    independent third-party confirmations of the same field names):
      creatorAddress, creatorPercentage  -- how much supply the deployer
          still holds; one guide flags >20% as a high-rug-risk threshold
      ownerAddress, ownerPercentage      -- contract owner (may differ
          from creator)
      top10HolderPercent                 -- concentration risk
      isMintable                         -- mint authority still active
      freezeable, freezeAuthority        -- freeze risk
      mutableMetadata                    -- can token metadata still be
          changed post-launch (a legitimacy signal independent of
          mint/freeze authority)
      transferFeeEnable                  -- Token-2022 transfer tax,
          functions like a soft honeypot even without a hard sell-block
      isToken2022                        -- whether Token-2022 extensions
          are in play at all (context for the transfer-fee flag above)
      creationTime                       -- on-chain deploy timestamp,
          independent corroboration of DexScreener's pair_created_at
    """
    chain_id = chain or "solana"
    url = f"{BIRDEYE_BASE}/defi/token_security"
    resp = requests.get(
        url,
        params={"address": contract_address},
        headers={"X-API-KEY": api_key, "x-chain": chain_id, "accept": "application/json"},
        timeout=REQUEST_TIMEOUT_SECONDS,
    )
    resp.raise_for_status()
    payload = resp.json()

    if not payload.get("success"):
        return {"found": False}

    data = payload.get("data") or {}
    if not data:
        return {"found": False}

    return {
        "found": True,
        "creator_address": data.get("creatorAddress"),
        "creator_percentage": data.get("creatorPercentage"),
        "owner_address": data.get("ownerAddress"),
        "owner_percentage": data.get("ownerPercentage"),
        "top10_holder_percent": data.get("top10HolderPercent"),
        "is_mintable": data.get("isMintable"),
        "is_freezeable": data.get("freezeable"),
        "freeze_authority": data.get("freezeAuthority"),
        "mutable_metadata": data.get("mutableMetadata"),
        "transfer_fee_enabled": data.get("transferFeeEnable"),
        "is_token_2022": data.get("isToken2022"),
        "creation_time": data.get("creationTime"),
    }


_BIRDEYE_LOCK = threading.Lock()
_BIRDEYE_LAST_CALL = [0.0]
BIRDEYE_MIN_INTERVAL_SECONDS = 1.1   # free tier allows ~1 request/second


def _birdeye_gate() -> None:
    """Space Birdeye calls across threads so concurrent candidates don't 429 the free tier."""
    with _BIRDEYE_LOCK:
        wait = BIRDEYE_MIN_INTERVAL_SECONDS - (time.monotonic() - _BIRDEYE_LAST_CALL[0])
        if wait > 0:
            time.sleep(wait)
        _BIRDEYE_LAST_CALL[0] = time.monotonic()


def call_birdeye_meme_info(contract_address: str, api_key: str, chain: str | None = None) -> dict[str, Any]:
    """
    Birdeye /defi/v3/token/meme/detail/single -- pump.fun-specific creator
    identity + bonding-curve/graduation status. CONFIRMED LIVE this
    session against a real pump.fun candidate (FdKdpz11GsTofLaNiddrhxrsE4
    APZYSSfLFqQ9YKpump) -- the returned "address" field matched the
    queried address exactly, name/symbol matched a real token. (An
    earlier test against USDC, a non-meme token, returned a DIFFERENT
    address than queried -- this endpoint is specifically for pump.fun-
    origin tokens and should not be trusted for non-meme addresses; the
    caller is responsible for only invoking this for claim_type ==
    "contract_address" candidates on the solana chain, which is already
    this codebase's only use case.)

    This is DISPLAY/CONTEXT data, not a scored security signal on its
    own -- see orchestrate.py module docstring and score.py's handling
    for why: "graduated" is near-redundant with DexScreener already
    finding a pair (pump.fun tokens only get a DEX pair after
    graduating), and graduation-timing anomalies have no validated
    baseline yet to score against. What IS new and useful here:
    "creator", the deployer wallet address -- this is the hook that
    feeds call_solscan_creator_history() below, turning a single-token
    security check into a check on the DEPLOYER's track record across
    multiple tokens.
    """
    contract_address = _validate_address(contract_address)
    _birdeye_gate()
    url = f"{BIRDEYE_BASE}/defi/v3/token/meme/detail/single"
    resp = requests.get(
        url,
        params={"address": contract_address},
        headers={"X-API-KEY": api_key, "x-chain": chain or "solana", "accept": "application/json"},
        timeout=REQUEST_TIMEOUT_SECONDS,
    )
    resp.raise_for_status()
    payload = resp.json()

    if not payload.get("success"):
        return {"found": False}

    data = payload.get("data") or {}
    meme_info = data.get("meme_info") or {}
    if not meme_info:
        return {"found": False}

    return {
        "found": True,
        "creator": meme_info.get("creator"),
        "graduated": meme_info.get("graduated"),
        "progress_percent": meme_info.get("progress_percent"),
        "creation_block_time": (meme_info.get("created_at") or {}).get("block_time"),
        "graduated_block_time": (meme_info.get("graduated_at") or {}).get("block_time"),
        "platform_name": meme_info.get("platform_name"),
    }


def call_helius(contract_address: str, api_key: str) -> dict[str, Any]:
    """
    DAS getAsset -- current Helius endpoint for on-chain authority state.
    Mint and freeze authority both live under token_info as direct
    address-or-null fields. Non-null = authority still held by someone =
    NOT renounced. Null = renounced.
    """
    contract_address = _validate_address(contract_address)
    resp = requests.post(
        f"{HELIUS_RPC_BASE}/",
        params={"api-key": api_key},
        json={
            "jsonrpc": "2.0",
            "id": "token-data",
            "method": "getAsset",
            "params": {"id": contract_address},
        },
        timeout=REQUEST_TIMEOUT_SECONDS,
    )
    resp.raise_for_status()
    payload = resp.json()

    if "error" in payload:
        return {"found": False}

    result = payload.get("result")
    if not result:
        return {"found": False}

    token_info = result.get("token_info")
    if not isinstance(token_info, dict) or not token_info:
        # QA FIX: an asset record WITHOUT token_info (not a fungible token / not
        # indexed yet) used to read as "mint authority None" == "renounced".
        # Absent data is unknown, not a clean bill of health.
        return {"found": True, "mint_authority_renounced": None, "freeze_authority_renounced": None}
    mint_authority = token_info.get("mint_authority")
    freeze_authority = token_info.get("freeze_authority")

    return {
        "found": True,
        "mint_authority_renounced": mint_authority is None,
        "freeze_authority_renounced": freeze_authority is None,
    }


HELIUS_PARSED_EVENTS_URL = "https://mainnet.helius-rpc.com/v1/parsed-events/transaction-history"
PUMPFUN_PROGRAM_ID = "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P"
PUMPFUN_CREATE_INSTRUCTIONS = {"create", "create_v2"}


def call_solscan_creator_history(
    creator_address: str,
    api_key: str,
    *,
    dexscreener_chain: str = "solana",
    exclude_mint: str | None = None,
) -> dict[str, Any]:
    """
    Replacement for the old Solscan-based creator-history lookup.
    Uses Helius's Parsed Events API instead of Solscan's gated
    account/defi/activities endpoint (401'd on Standard-tier keys).

    `api_key` here is the HELIUS_API_KEY, not a Solscan key — the
    param name is kept as-is so callers in orchestrate_candidate()
    don't need to change.
    """
    result: dict[str, Any] = {
        "found": False,
        "lookback_days": None,  # Helius paginates by count, not a day window
        "other_tokens_created": 0,
        "sibling_tokens_checked": 0,
        "siblings_abandoned_looking": 0,
        "sibling_addresses": [],
    }

    # PATCHED (backend hardening pass) -- two real bugs in this block:
    #  1. ``created_mints`` was declared empty and then ``if not created_mints:
    #     return result`` ran BEFORE the loop that fills it, so the function
    #     returned "nothing found" on every call and the whole creator-history
    #     signal (and the siblings DexScreener re-check) was dead code. The
    #     exclude_mint pop was also duplicated. Fixed: the loop runs first,
    #     then the requested mint is excluded.
    #  2. Transport/HTTP failures were swallowed and returned as an "ok, found:
    #     False" result, which score.py narrates as "no other token-creation
    #     events found (either a first launch...)". A Helius outage was being
    #     reported as evidence of a clean creator. It now raises so
    #     _call_with_retry marks the tool "unavailable" (neutral, honestly
    #     labelled unknown).
    creator_address = _validate_address(creator_address)
    resp = httpx.post(
        HELIUS_PARSED_EVENTS_URL,
        params={"api-key": api_key},
        json={
            "address": creator_address,
            "limit": 50,
            "sortOrder": "desc",
            "commitment": "confirmed",
        },
        timeout=8.0,
    )
    resp.raise_for_status()
    payload = resp.json()

    transactions = payload.get("data") or payload.get("transactions") or []
    if not isinstance(transactions, list):
        raise SafeError("unexpected response format")

    created_mints: dict[str, dict[str, Any]] = {}

    for tx in transactions:
        parsed = tx.get("parsed") or {}
        instructions = parsed.get("instructions") or []

        # top-level CreateEvent entries (pump.fun emits these alongside
        # the create/create_v2 instruction on the same tx)
        for instr in instructions:
            program_id = instr.get("programId")
            instruction_name = instr.get("instructionName")

            is_create_ix = (
                program_id == PUMPFUN_PROGRAM_ID
                and instruction_name in PUMPFUN_CREATE_INSTRUCTIONS
            )
            is_create_event = (
                instr.get("programName") == "pump"
                and instruction_name == "CreateEvent"
            )
            if not (is_create_ix or is_create_event):
                continue

            decoded = instr.get("decoded") or {}
            args = decoded.get("args") or {}
            accounts = decoded.get("accounts") or []

            mint_addr = None
            if is_create_ix:
                for acc in accounts:
                    if acc.get("name") == "mint":
                        mint_addr = acc.get("pubkey")
                        break
            else:
                # CreateEvent carries mint in args directly
                mint_addr = args.get("mint")

            if not mint_addr:
                continue

            created_mints[mint_addr] = {
                "mint": mint_addr,
                "name": args.get("name"),
                "symbol": args.get("symbol"),
            }

    if exclude_mint:
        created_mints.pop(exclude_mint, None)

    if not created_mints:
        return result

    result["found"] = True
    result["other_tokens_created"] = len(created_mints)

    # Re-check each sibling's current liquidity via the existing
    # DexScreener call, same abandoned-liquidity heuristic as before.
    sibling_addresses = []
    checked = 0
    abandoned = 0

    for mint_addr, meta in list(created_mints.items())[:SOLSCAN_MAX_SIBLING_TOKENS]:
        try:
            dex_data = _cached_call(
                "dexscreener", dexscreener_chain, mint_addr,
                lambda m=mint_addr: call_dexscreener(m, dexscreener_chain),
            )
            liquidity_usd = (
                dex_data.get("liquidity_usd")
                if isinstance(dex_data, dict)
                else None
            )
            checked += 1  # only siblings we could actually look at count as checked
        except Exception:
            liquidity_usd = None

        if liquidity_usd is not None and liquidity_usd < 50:
            abandoned += 1

        sibling_addresses.append(
            {
                "address": mint_addr,
                "name": meta.get("name"),
                "symbol": meta.get("symbol"),
                "liquidity_usd": liquidity_usd,
            }
        )

    result["sibling_tokens_checked"] = checked
    result["siblings_abandoned_looking"] = abandoned
    result["sibling_addresses"] = sibling_addresses

    return result


def _run_parallel(
    jobs: list[tuple[str, Callable[[], dict[str, Any]]]],
    deadline_seconds: float,
) -> list[tuple[str, ToolResult, list[dict[str, Any]]]]:
    """
    Runs each (tool_name, fn) through _call_with_retry on its own thread and
    returns [(tool_name, ToolResult, events)] in the ORIGINAL job order (so
    traces are deterministic). A job that has not finished by the deadline is
    reported as unavailable ("timed out"); its thread is left to finish on its
    own request timeouts -- it can no longer affect this candidate's result.
    """
    if not jobs:
        return []
    out: list[tuple[str, ToolResult, list[dict[str, Any]]]] = []
    pool = ThreadPoolExecutor(max_workers=len(jobs), thread_name_prefix="sentinel-tool")
    try:
        futures = []
        for name, fn in jobs:
            ev: list[dict[str, Any]] = []
            futures.append((name, ev, pool.submit(_call_with_retry, name, fn, ev)))
        _futures_wait([f for _, _, f in futures], timeout=deadline_seconds)
        for name, ev, fut in futures:
            if fut.done():
                out.append((name, fut.result(), ev))
            else:
                late_events: list[dict[str, Any]] = []
                _emit(late_events, "tool_call_unavailable", tool=name, error="request timed out")
                out.append((name, ToolResult(tool=name, status="unavailable",
                                             error="request timed out", attempts=1), late_events))
    finally:
        pool.shutdown(wait=False)
    return out


# ---- Market fallback ------------------------------------------------------------
FALLBACK_TOOLS = {"geckoterminal": "geckoterminal", "birdeye_market": "birdeye"}     # tool name -> provider name


def _run_market_fallback(tool_results: dict[str, ToolResult], events: list[dict[str, Any]],
                         contract_address: str, chain: str | None, birdeye_api_key: str | None) -> None:
    """
    DexScreener failed (on Render: HTTP 429, because its per-IP limit is shared with other tenants). Ask GeckoTerminal and
    Birdeye, both, in parallel. Each answer is kept under its own name for the evidence; ``market`` is the merged record that
    scoring and the summaries read, and it says which provider supplied each field. A DexScreener "not listed" answer is a
    real answer and does not come here.
    """
    _emit(events, "market_fallback", reason=tool_results["dexscreener"].error or "dexscreener unavailable")
    jobs: list[tuple[str, Callable[[], dict[str, Any]]]] = [
        ("geckoterminal", lambda: _cached_call("geckoterminal", chain, contract_address,
                                               lambda: call_geckoterminal(_validate_address(contract_address), chain))),
    ]
    if birdeye_api_key:
        jobs.append(("birdeye_market", lambda: _cached_call(
            "birdeye_market", chain, contract_address,
            lambda: call_birdeye_market(_validate_address(contract_address), birdeye_api_key, chain, gate=_birdeye_gate))))
    else:
        _emit(events, "tool_skipped", tool="birdeye_market", reason="no_api_key_configured")
    for name, res, tool_events in _run_parallel(jobs, MARKET_FALLBACK_DEADLINE_SECONDS):
        tool_results[name] = res
        events.extend(tool_events)

    def ok_data(name: str) -> dict[str, Any] | None:
        res = tool_results.get(name)
        return res.data if res is not None and res.status == "ok" else None

    be = ok_data("birdeye_market")
    if birdeye_api_key and be is not None and needs_birdeye_age(ok_data("geckoterminal"), be):
        # Without a pool date an old, widely held token cannot be told from a new one (see call_birdeye_age).
        for name, res, tool_events in _run_parallel(
            [("birdeye_age", lambda: _cached_call("birdeye_age", chain, contract_address, lambda: call_birdeye_age(
                _validate_address(contract_address), birdeye_api_key, chain, gate=_birdeye_gate)))],
            MARKET_FALLBACK_DEADLINE_SECONDS,
        ):
            events.extend(tool_events)
            if res.status == "ok":
                tool_results["birdeye_market"] = ToolResult(tool="birdeye_market", status="ok", data=with_age(be, res.data),
                                                            attempts=tool_results["birdeye_market"].attempts,
                                                            fetched_at=tool_results["birdeye_market"].fetched_at)
    merged = merge_market({FALLBACK_TOOLS[n]: tool_results[n].data for n in FALLBACK_TOOLS
                           if n in tool_results and tool_results[n].status == "ok"})
    if merged is not None:
        tool_results["market"] = ToolResult(tool="market", status="ok", data=merged, attempts=1,
                                            fetched_at=min((tool_results[n].fetched_at for n in FALLBACK_TOOLS
                                                            if n in tool_results and tool_results[n].fetched_at), default=None))


def search_ticker_fallback(query: str, birdeye_api_key: str | None = None) -> dict[str, Any] | None:
    """
    Ticker search on GeckoTerminal and Birdeye together, for when DexScreener's search failed. Same result shape as
    search_dexscreener_by_ticker plus ``source`` and ``fallback``. None when neither answered, so the caller can still tell
    an outage from "no such token".
    """
    q = (query or "").strip().lstrip("$").strip()
    if not q:
        return {"found": False, "candidates": []}
    jobs: list[tuple[str, Callable[[], Any]]] = [("geckoterminal", lambda: search_geckoterminal(q, SEARCH_CHAINS))]
    if birdeye_api_key:
        jobs.append(("birdeye", lambda: search_birdeye(q, birdeye_api_key, SEARCH_CHAINS, gate=_birdeye_gate)))
    results: dict[str, list[dict[str, Any]] | None] = {}
    pool = ThreadPoolExecutor(max_workers=len(jobs), thread_name_prefix="sentinel-search-fallback")
    try:
        futures = {name: pool.submit(fn) for name, fn in jobs}
        _futures_wait(list(futures.values()), timeout=MARKET_FALLBACK_DEADLINE_SECONDS)
        for name, fut in futures.items():
            try:
                results[name] = fut.result(timeout=0) if fut.done() else None
            except Exception as exc:  # noqa: BLE001
                log.info("%s search failed: %s", name, safe_error_message(exc))
                results[name] = None
    finally:
        pool.shutdown(wait=False)
    return merge_search(q, results, rank=lambda c: (credible_activity(c), c.get("volume_h24") or 0))



# ---- Orchestration entry point ------------------------------------------------


def orchestrate_candidate(
    candidate: dict[str, Any],
    *,
    helius_api_key: str | None = None,
    birdeye_api_key: str | None = None,
    solscan_api_key: str | None = None,
    cryptopanic_api_token: str | None = None,
) -> OrchestrationResult:
    """
    Dispatches tool calls for one candidate based on claim_type, respecting
    the hard cap of MAX_TOOLS_PER_CANDIDATE distinct tools (Solscan's
    internal fan-out is budgeted separately -- see
    call_solscan_creator_history's docstring). Never raises: all tool
    failure is captured as ToolResult(status="unavailable") so scoring
    always receives a result, even if partial.
    """
    events: list[dict[str, Any]] = []
    tool_results: dict[str, ToolResult] = {}

    claim_type = candidate.get("claim_type")
    _emit(events, "orchestration_start", claim_type=claim_type, candidate=candidate.get("summary"))

    if claim_type == "contract_address" and not candidate.get("contract_address"):
        # A caller-channel post can be a token call with only a ticker and no
        # address. Previously this fell through to DexScreener "/solana/None"
        # and scored as a clean "not found" -- now it is an explicit skip, and
        # score.py reports the data as missing instead of complete.
        _emit(events, "tool_skipped", tool="dexscreener", reason="no_contract_address")

    elif claim_type == "contract_address":
        contract_address = candidate.get("contract_address")
        chain = normalize_chain(candidate.get("chain"))

        # (tool name, callable) pairs for the phase-1 tools, which are
        # independent of each other and therefore run in parallel.
        tools_to_call: list[tuple[str, Callable[[], dict[str, Any]]]] = [
            ("dexscreener", lambda: _cached_call(
                "dexscreener", chain, contract_address,
                lambda: call_dexscreener(contract_address, chain))),
        ]
        if chain == "solana":
            if helius_api_key:
                tools_to_call.append(
                    ("helius", lambda: _cached_call(
                        "helius", chain, contract_address,
                        lambda: call_helius(contract_address, helius_api_key)))
                )
            else:
                _emit(events, "tool_skipped", tool="helius", reason="no_api_key_configured")
            tools_to_call.append(       # holders, LP burn, Token-2022 traps: free and keyless
                ("goplus_solana", lambda: _cached_call(
                    "goplus_solana", chain, contract_address,
                    lambda: call_goplus_solana(_validate_address(contract_address))))
            )
        elif chain in EVM_CHAINS:
            tools_to_call.append(
                ("goplus", lambda: _cached_call(
                    "goplus", chain, contract_address,
                    lambda: call_goplus(contract_address, chain)))
            )
        else:
            _emit(events, "tool_skipped", tool="helius", reason=f"non_solana_chain:{chain}")

        # Creator-history needs the creator wallet, which comes from the
        # Birdeye meme-info endpoint (token_security's creatorAddress is behind
        # a tier gate). meme-info is independent of dexscreener/helius, so it
        # joins phase 1 and only the history lookup itself waits on it.
        #
        # PATCHED: the meme-detail endpoint only describes pump.fun launches
        # (see call_birdeye_meme_info's docstring), and pump.fun mints always
        # end in "pump". Calling it for every Solana token wasted quota and,
        # with several candidates in flight, tripped Birdeye's free-tier rate
        # limit (HTTP 429 seen live) -- so it is now only asked about
        # pump.fun-style addresses, and calls are spaced (see _birdeye_gate).
        pumpfun_style = str(contract_address).endswith("pump")
        want_meme_info = chain == "solana" and bool(helius_api_key) and bool(birdeye_api_key) and pumpfun_style
        if want_meme_info:
            tools_to_call.append(
                ("birdeye_meme_info", lambda: _cached_call(
                    "birdeye_meme_info", chain, contract_address,
                    lambda: call_birdeye_meme_info(contract_address, birdeye_api_key, chain)))
            )

        # PATCHED: phase-1 tools run concurrently (was strictly sequential, so
        # a candidate paid the SUM of every provider's latency/timeouts). The
        # MAX_TOOLS_PER_CANDIDATE cap still applies to the "core" tools.
        core = [t for t in tools_to_call if t[0] != "birdeye_meme_info"][:MAX_TOOLS_PER_CANDIDATE]
        extra = [t for t in tools_to_call if t[0] == "birdeye_meme_info"]
        for name, res, tool_events in _run_parallel(core + extra, CANDIDATE_TOOL_DEADLINE_SECONDS):
            tool_results[name] = res
            events.extend(tool_events)

        if tool_results["dexscreener"].status != "ok":
            _run_market_fallback(tool_results, events, contract_address, chain, birdeye_api_key)

        security = tool_results.get("goplus")
        if chain in EVM_CHAINS and security and security.status == "ok" and (security.data or {}).get("found"):
            # Needs real holders and the pool address, which GoPlus and the market source have just returned.
            market = tool_results.get("market") or tool_results["dexscreener"]
            sec, dex = security.data, (market.data or {}) if market.status == "ok" else {}
            pools = [*(sec.get("pools") or []), *([dex["pair_address"]] if len(str(dex.get("pair_address") or "")) == 42 else [])]
            holders = sec.get("holder_sample") or []
            if pools and len(holders) >= 2:
                for name, res, tool_events in _run_parallel(
                    [("sell_test", lambda: _cached_call("sell_test", chain, contract_address, lambda: simulate_sales(
                        chain, contract_address, holders, pools, {a for a in (sec.get("creator_address"), sec.get("owner_address")) if a})))],
                    SELL_TEST_DEADLINE_SECONDS,
                ):
                    tool_results[name] = res
                    events.extend(tool_events)
            else:
                _emit(events, "tool_skipped", tool="sell_test", reason="no_pool_or_holders_to_test")
        elif chain == "solana":
            solana = tool_results.get("goplus_solana")
            accounts = (solana.data or {}).get("holder_accounts") if solana and solana.status == "ok" else None
            market = tool_results.get("market") or tool_results["dexscreener"]
            if accounts and len(accounts) >= 2 and market.status == "ok" and (market.data or {}).get("found"):
                for name, res, tool_events in _run_parallel(
                    [("sell_test", lambda: _cached_call("sell_test", chain, contract_address, lambda: simulate_sales_solana(
                        contract_address, accounts, helius_api_key)))],
                    SELL_TEST_DEADLINE_SECONDS,
                ):
                    tool_results[name] = res
                    events.extend(tool_events)
            else:
                _emit(events, "tool_skipped", tool="sell_test", reason="no_market_or_holders_to_test")

        if want_meme_info:
            meme_result = tool_results["birdeye_meme_info"]
            creator_address = None
            if meme_result.status == "ok" and meme_result.data:
                creator_address = meme_result.data.get("creator")

            if creator_address:
                hist_events: list[dict[str, Any]] = []
                for name, res, tool_events in _run_parallel(
                    [("solscan_creator_history", lambda: call_solscan_creator_history(
                        creator_address, helius_api_key,
                        dexscreener_chain=chain,
                        exclude_mint=contract_address,
                    ))],
                    CREATOR_HISTORY_DEADLINE_SECONDS,
                ):
                    tool_results[name] = res
                    hist_events.extend(tool_events)
                events.extend(hist_events)
            else:
                _emit(events, "tool_skipped", tool="solscan_creator_history", reason="no_creator_address_found")
        elif chain == "solana" and helius_api_key and birdeye_api_key and not pumpfun_style:
            _emit(events, "tool_skipped", tool="solscan_creator_history", reason="not_pumpfun_address")
        elif chain == "solana" and helius_api_key and not birdeye_api_key:
            _emit(events, "tool_skipped", tool="solscan_creator_history", reason="no_birdeye_key_to_find_creator")
        elif chain == "solana":
            _emit(events, "tool_skipped", tool="solscan_creator_history", reason="no_api_key_configured")
        else:
            _emit(events, "tool_skipped", tool="solscan_creator_history", reason=f"non_solana_chain:{chain}")
    elif claim_type == "news_claim":
        ticker = candidate.get("ticker")
        if ticker:
            tool_results["cryptopanic"] = _call_with_retry(
                "cryptopanic",
                lambda: call_news_corroboration(ticker),
                events,
            )
        else:
            _emit(events, "tool_skipped", tool="cryptopanic", reason="no_ticker_not_scored")

    elif claim_type == "ambiguous":
        _emit(events, "orchestration_skipped", reason="ambiguous_claim_passthrough")

    else:
        _emit(events, "orchestration_skipped", reason=f"unhandled_claim_type:{claim_type}")

    _emit(events, "orchestration_end", tools_called=list(tool_results.keys()))

    return OrchestrationResult(candidate=candidate, tool_results=tool_results, events=events)


def orchestrate_batch(
    candidates: list[dict[str, Any]],
    *,
    helius_api_key: str | None = None,
    birdeye_api_key: str | None = None,
    solscan_api_key: str | None = None,
    cryptopanic_api_token: str | None = None,
) -> list[OrchestrationResult]:
    """Sequential for now -- candidates list from retrieve.py is capped at 15,
    and parallelizing is a straightforward upgrade (asyncio/threads) once
    this is proven correct. Not worth the complexity yet."""
    return [
        orchestrate_candidate(
            c,
            helius_api_key=helius_api_key,
            birdeye_api_key=birdeye_api_key,
            solscan_api_key=solscan_api_key,
            cryptopanic_api_token=cryptopanic_api_token,
        )
        for c in candidates
    ]
