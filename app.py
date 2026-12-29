"""
app.py -- FastAPI backend for Seethru's UI.

Exposes the retrieve -> orchestrate -> score -> (cluster bump) -> synthesize
pipeline as HTTP endpoints, plus a raw feed over sentinel.db for the
"automatic scanning" browse view.

WHAT THIS BUILDS ON (confirmed working):
  - retrieve.py's real retrieve_candidates(intent, store) -> RetrievalResult
    and handle_user_query(user_message, store) -> RetrievalResult
  - orchestrate.py / score.py / synthesize.py's real call shapes
  - intent.py's real Intent dataclass, including the required
    free_text_intent field

IMPERSONATION / CLONE-TICKER CLUSTERING:
  Multiple distinct contract addresses circulating under the same base
  ticker in one retrieval window (e.g. CYBERTIGER43, CYBERTIGER28,
  CYBERTIGER42) is a strong impersonation/clone-rug signal that
  score_candidate() structurally cannot see on its own, since it only
  ever receives one candidate at a time.

  Clustering is computed as a cheap PRE-PASS, before any orchestration/
  scoring happens. The bump is folded into each candidate's score the
  first and only time it's built, via _apply_cluster_bump(), used
  identically by _run_pipeline() (non-streaming) and _stream_pipeline()
  (SSE).

  PATCHED (this pass): the cluster-size check now ALSO compares social
  handles across same-ticker siblings (via DexScreener's info.socials,
  newly surfaced by orchestrate.py's call_dexscreener -- see that
  function's patch notes). Two addresses sharing a normalized ticker is
  a real signal on its own (numeric-suffix spam); two addresses sharing
  a normalized ticker AND the exact same Twitter/Telegram handle is a
  much stronger one -- that's not "similar branding," that's the same
  social account being used to promote multiple distinct contracts,
  which is close to a smoking gun for a clone/rug cycle. This gets a
  separate, higher bump weight (WEIGHT_IMPERSONATION_CONFIRMED_SOCIAL)
  than the ticker-only match.

  Ticker normalization is a heuristic (strip trailing digits) -- known,
  accepted limitation, not fixed here (see prior notes). Social-handle
  matching is exact-string, case-normalized -- no fuzzy matching
  attempted this pass.

  NOTE: run_query.py's own flag_impersonation_clusters() is a separate,
  intentionally different post-hoc implementation for the CLI's
  non-streaming delivery model. If you extend the social-handle check
  here, extend it there too, or they'll drift -- not done in this pass,
  flagged as a follow-up since run_query.py wasn't in scope this
  session.

WHAT THIS STILL DOES NOT HAVE DIRECT CONFIRMATION OF:
  - warm_store.py's actual file was never pasted into this conversation.
    WarmStore(DB_PATH) is the only confirmed call shape.

KNOWN OPEN ITEM, NOT FIXED HERE:
  - News-claim candidates with a ticker route through
    call_news_corroboration(); candidates WITHOUT a ticker are
    deliberately skipped by orchestrate.py.

PATCHED 2026-10-22: scan_news() and scan_news_stream() pass
time_window_hours=None so retrieve.py's NEWS_TIME_WINDOW_HOURS (30 days)
applies instead of being silently overridden by a hardcoded 24.
scan_token() / scan_token_stream() are unchanged -- token-call freshness
still matters on its own 24h clock.

PATCHED this pass: SOLSCAN_API_KEY is now read from the environment and
threaded through to orchestrate_candidate()/orchestrate_batch() alongside
helius_api_key/birdeye_api_key, in every call site (_run_pipeline_from_
candidates and _stream_pipeline). Also fixes the pre-existing bug where
orchestrate_candidate() was called with birdeye_api_key as a kwarg before
that parameter existed on the function -- see orchestrate.py's patch
notes for the full story (TypeError -> NameError double-bug, now both
fixed).

Run with:
    uvicorn app:app --reload --port 8000
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, is_dataclass
from typing import Any, AsyncIterator, Literal

from dotenv import load_dotenv
load_dotenv()

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field, field_validator

from safety import (
    MAX_QUERY_CHARS, clean_text, install_log_redaction, public_error, safe_error_message,
)

install_log_redaction()
log = logging.getLogger("sentinel.api")

from warm_store import WarmStore
from retrieve import Intent, retrieve_candidates, handle_user_query
from orchestrate import (
    credible_activity, forget_token, orchestrate_candidate, resolve_evm_chain, resolve_pair_address, search_dexscreener_by_ticker,
    search_ticker_fallback,
)
from score import market_result, market_since, score_candidate
from synthesize import count, synthesize
from run_query import stored_message_to_candidate, groq_llm_call_fn
from address_detect import almost_an_address, detect_contract_address
from briefing import generate_briefing
from cache import TTLCache
from chains import EVM_CHAINS, normalize_chain
from known_assets import known_stablecoin, stablecoin_contracts
from routing import Route, classify_query, extract_news_topic
import deployments
import news_service
import verdict
from news_service import CATEGORIES, news_context_for_term

DB_PATH = os.environ.get("WARM_STORE_DB", "sentinel.db")
HELIUS_API_KEY = os.environ.get("HELIUS_API_KEY")
BIRDEYE_API_KEY = os.environ.get("BIRDEYE_API_KEY")
# NEW this pass. Free-tier Solscan key (zero cost, signup at
# solscan.io/user/profile#api_management) -- NOT the same as needing a
# paid plan. See orchestrate.py's call_solscan_creator_history docstring
# for why a key is required at all (the fully keyless public-api.solscan.io
# surface can't do DeFi-activity-type filtering). If unset, Solscan
# creator-history is cleanly skipped per-candidate, same pattern as
# Helius/Birdeye with no key configured -- nothing else breaks.
SOLSCAN_API_KEY = os.environ.get("SOLSCAN_API_KEY")

# Weight for the impersonation/clone-cluster bump (ticker-match only).
WEIGHT_IMPERSONATION = 35
# NEW this pass: stronger bump when siblings in the same ticker cluster
# also share an identical social handle -- see module docstring. This is
# ADDITIVE on top of WEIGHT_IMPERSONATION, not a replacement for it, since
# a social-handle match without a ticker match isn't computed at all
# (clustering is still ticker-keyed first) and a ticker match without a
# social match should still get the base bump.
WEIGHT_IMPERSONATION_CONFIRMED_SOCIAL = 25
# The ticker is shared with a far bigger token, but this one carries another name, or is the older of the two. That is not what
# a copy looks like, yet somebody searching for the ticker can still end up with the wrong token.
WEIGHT_SHARED_TICKER = 15

# ---- Runtime knobs --------------------------------------------------------
KEEPALIVE_SECONDS = 10.0            # SSE comment frame cadence while work is in flight
CANDIDATE_CONCURRENCY = 4           # candidates verified in parallel (bounded semaphore)
CANDIDATE_TIMEOUT_SECONDS = 45.0    # hard ceiling for ONE candidate's verify+score
NEWS_WARM_EVERY_SECONDS = 300.0     # the aggregator's own cache lives this long
NEWS_CONTEXT_WAIT_SECONDS = 2.5     # max extra wait for news_context after scoring (Ask, which quotes it, and the sync path)
NEWS_CONTEXT_GRACE_SECONDS = 0.3    # token stream: long enough for a cached lookup only; a fresh one takes 2.6-8 s
NEWS_CONTEXT_LATE_SECONDS = 20.0    # GET /news/context: how long the page may wait for the headlines it was promised
FEED_STALE_AFTER_HOURS = 24.0       # newest Telegram row older than this => feed "offline"
NEWS_FETCH_TIMEOUT_SECONDS = 70.0     # a cold wave on 0.1 CPU: 40 s of waiting at most, plus grouping the stories
BRIEFING_TIMEOUT_SECONDS = 45.0
MAX_TICKER_SEARCH_RESULTS_STREAM = 5

CategoryName = Literal["markets", "regulation", "defi", "nft", "security", "tech", "uae", "macro", "other"]

SSE_HEADERS = {
    "Cache-Control": "no-cache",
    "Connection": "keep-alive",
    "X-Accel-Buffering": "no",   # keep proxies (nginx) from buffering the stream
}

import prod  # production guard rails (rate limits, CORS lockdown, /ready); permissive in dev

app = FastAPI(title="Seethru API", **prod.docs_kwargs())


_news_warmed_at: float | None = None


@app.on_event("startup")
def _prewarm_news() -> None:
    """Warm the news pool in a daemon thread so the first user's News/Ask request is a cache hit, not a ~6 s cold wave.
    Runs at start-up and when a page is opened (GET /market), at most once per NEWS_WARM_EVERY_SECONDS for all visitors together.
    Never blocks or fails its caller; SENTINEL_NEWS_PREWARM=0 turns it off (the test-suite does, to stay offline)."""
    global _news_warmed_at
    if os.environ.get("SENTINEL_NEWS_PREWARM", "1") == "0":
        return
    now = time.monotonic()
    if _news_warmed_at is not None and now - _news_warmed_at < NEWS_WARM_EVERY_SECONDS:
        return
    _news_warmed_at = now
    try:
        import news_aggregator
        news_aggregator.prewarm()
    except Exception as exc:  # noqa: BLE001
        log.warning("news prewarm not started: %s", type(exc).__name__)

# prod.install() BEFORE CORS so CORS stays the outermost layer (429/503 keep their CORS headers).
prod.install(app)
app.add_middleware(CORSMiddleware, **prod.cors_kwargs())

from sentinel_agent.api import router as _agent_router  # noqa: E402 - /agent/* (404 unless SENTINEL_AGENT=1)
app.include_router(_agent_router)

import watch  # noqa: E402 - saved tokens + alerts: /watch/* (SENTINEL_WATCH=0 turns it off)
app.include_router(watch.router)


@app.on_event("startup")
def _start_watch() -> None:
    watch.start()


@app.on_event("shutdown")
def _stop_watch() -> None:
    watch.stop()

_store: WarmStore | None = None


def get_store() -> WarmStore:
    global _store
    if _store is None:
        _store = WarmStore(DB_PATH)
    return _store


class QueryRequest(BaseModel):
    """Body for the POST endpoints. Validated: 1..500 chars, control/zero-width characters removed."""
    query: str = Field(..., min_length=1, max_length=MAX_QUERY_CHARS)

    @field_validator("query")
    @classmethod
    def _clean(cls, v: str) -> str:
        cleaned = clean_text(v)
        if not cleaned:
            raise ValueError("query must contain text")
        return cleaned


def _validated_query(raw: str) -> str:
    """Same validation for the GET stream endpoints; 422 with a clear message."""
    cleaned = clean_text(raw)
    if not cleaned:
        raise HTTPException(status_code=422, detail="query must contain text")
    return cleaned


def _row_to_dict(row) -> dict:
    base = stored_message_to_candidate(row)
    base["id"] = getattr(row, "id", None)
    base["ingested_at"] = getattr(row, "ingested_at", None)
    base["raw_text"] = getattr(row, "raw_text", None)
    return base


# ---- Impersonation / clone-ticker clustering (shared by both pipelines) ------

def _normalize_ticker(ticker: str | None) -> str | None:
    """Strip a trailing numeric suffix and normalize case, so
    "CYBERTIGER43" / "CYBERTIGER28" / "CYBERTIGER42" all collapse to the
    same grouping key "CYBERTIGER"."""
    if not ticker:
        return None
    normalized = re.sub(r"\d+$", "", str(ticker).strip().lstrip("$")).strip().upper()
    return normalized or None


_GENERIC_SOCIAL_HOSTS = {"x.com", "twitter.com", "t.me", "telegram.me", "discord.gg", "discord.com", "instagram.com", "tiktok.com", "youtube.com"}


def _normalize_social_handle(handle: str | None) -> str | None:
    """
    Canonical form of a social handle/URL for exact-match comparison:
    "https://twitter.com/Foo/" , "x.com/foo" and "@Foo" all become the same
    key. A bare platform homepage (no account path) yields None -- two tokens
    both linking to "https://x.com" share nothing.

    PATCHED: DexScreener's info.socials entries are {"type": "twitter",
    "url": "https://twitter.com/..."} -- there is NO "handle" key (checked
    live). The old code read only ``handle``, so shared_social could never be
    True and the +25 confirmed-clone bump was dead code.
    """
    if not handle or not isinstance(handle, str):
        return None
    h = handle.strip().lower()
    if not h:
        return None
    h = re.sub(r"^https?://", "", h)
    h = re.sub(r"^www\.", "", h)
    h = h.split("?")[0].split("#")[0].rstrip("/")
    h = h.lstrip("@")
    h = re.sub(r"^twitter\.com/", "x.com/", h)
    if h in _GENERIC_SOCIAL_HOSTS or not h:
        return None
    return h


def _social_handles(c: dict) -> set[str]:
    """Normalised social handles known for a candidate (search hint and/or post-orchestration data)."""
    raw: list[Any] = list(c.get("socials_hint") or [])
    dex = market_result(c.get("tool_results") or {}).get("data") or {}
    raw += list(dex.get("socials") or [])
    out: set[str] = set()
    for item in raw:
        if isinstance(item, dict):
            h = _normalize_social_handle(item.get("handle") or item.get("url"))
        else:
            h = _normalize_social_handle(item if isinstance(item, str) else None)
        if h:
            out.add(h)
    return out


def _cluster_sizes_by_ticker(candidates: list[dict]) -> dict[str, dict[str, Any]]:
    """
    Pre-scoring pass over plain candidate dicts. Groups contract_address
    candidates by normalized ticker and returns, for every address that
    belongs to a ticker group with more than one distinct address:
        {contract_address: {"cluster_size": int, "shared_social": bool}}

    PATCHED this pass: also checks whether 2+ distinct addresses in the
    same ticker cluster share an identical normalized social handle
    (pulled from each candidate's dexscreener tool data, if present at
    this pre-scoring stage -- note this pre-pass runs BEFORE
    orchestration, so social data is only available here if the caller
    already has dexscreener data attached to the candidate dict, e.g. on
    a second pass; for the common case where this runs before any
    orchestration has happened, shared_social will be False for
    everyone, which is fine -- it degrades to the prior ticker-only
    behavior, it does not error.
    """
    by_ticker: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    # by_ticker[normalized_ticker]["addresses"] = {addr, ...}
    # by_ticker[normalized_ticker]["socials"][addr] = {handle, ...}
    addr_sockets: dict[str, set[str]] = defaultdict(set)
    addr_stats: dict[str, dict[str, Any] | None] = {}      # trading stats from our own ticker search, if any

    for c in candidates:
        if c.get("claim_type") != "contract_address":
            continue
        base_key = _normalize_ticker(c.get("ticker"))
        addr = c.get("contract_address")
        if not (base_key and addr) or known_stablecoin(c.get("chain"), addr):
            continue
        # Keyed per chain: the same ticker on Ethereum AND Solana is usually one
        # project's bridged/multichain deployment, not a clone cluster (and the
        # ticker search is now multi-chain, which would make that a constant
        # false positive).
        key = f"{base_key}@{normalize_chain(c.get('chain')) or '?'}"
        by_ticker[key]["addresses"].add(addr)
        addr_stats[addr] = c.get("search_stats") if isinstance(c.get("search_stats"), dict) else None

        # Socials may already be present if this candidate dict carries
        # dexscreener tool data (e.g. app.py re-clustering after a first
        # orchestration pass). Not present on a fresh pre-scoring pass --
        # that's fine, handled as "no social data yet" below.
        addr_sockets[addr] |= _social_handles(c)

    cluster_sizes: dict[str, dict[str, Any]] = {}
    for key, group in by_ticker.items():
        addresses = group["addresses"]
        if len(addresses) <= 1:
            continue

        # shared_social is true if ANY handle appears under 2+ distinct
        # addresses within this same ticker cluster.
        handle_to_addrs: dict[str, set[str]] = defaultdict(set)
        for addr in addresses:
            for handle in addr_sockets.get(addr, set()):
                handle_to_addrs[handle].add(addr)
        shared_social = any(len(addrs) > 1 for addrs in handle_to_addrs.values())

        # Known gap #1 (QA): the real, dominant token used to be penalised as
        # a "clone" exactly like the impersonators sharing its ticker. If our own
        # search saw trading stats for every sibling, the one with overwhelmingly
        # more trading is the established token: it gets an annotation, not points.
        group_stats = {a: addr_stats.get(a) for a in addresses}
        leader = _pick_dominant(group_stats)
        senior = None if leader else _pick_senior(group_stats)
        leader = leader or senior
        for addr in addresses:
            info: dict[str, Any] = {"cluster_size": len(addresses), "shared_social": shared_social}
            if leader:
                info["leader"] = leader
                info["leader_stats"] = addr_stats[leader]
                info["runner_up_stats"] = _runner_up_stats({a: addr_stats[a] for a in addresses}, leader)
                if senior:
                    info["senior"] = True
                if addr == leader:
                    info["dominant"] = True
                    info["shared_social"] = False   # a clone copying the real project's handle must not penalise the real one
            cluster_sizes[addr] = info

    return cluster_sizes


# A token is "dominant" for its ticker only when the evidence is lopsided: real
# trading volume that dwarfs every same-ticker sibling. Liquidity is NOT used to
# rank (scam pools fake it: a $49M pool with $0.43 of 24h volume was seen live).
DOMINANT_MIN_VOLUME_USD = 25_000
DOMINANT_VOLUME_RATIO = 10.0
DOMINANT_MIN_LIQUIDITY_USD = 5_000
# Second route to dominance, for an established token on a quiet day: it must lead on BOTH volume and liquidity, the
# latter by a wide margin. (Live: the real WIF, $3.2M liquidity and $113M market cap, traded 7.9x the next clone instead
# of 10x and was itself labelled "likely a clone", +35.) Neither number is enough alone, since pools can be faked.
DOMINANT_COMBINED_VOLUME_RATIO = 3.0
DOMINANT_COMBINED_LIQUIDITY_RATIO = 20.0
DOMINANT_COMBINED_MIN_LIQUIDITY_USD = 100_000
DOMINANT_COMBINED_MIN_TURNOVER = 0.001        # its liquidity must actually be traded against


def _vol(stats: dict[str, Any] | None) -> float:
    try:
        return float((stats or {}).get("volume_h24") or 0)
    except (TypeError, ValueError):
        return 0.0


def _pick_dominant(stats_by_addr: dict[str, dict[str, Any] | None]) -> str | None:
    """Address of the clearly-dominant token among same-ticker siblings, else None.
    Needs search stats for EVERY sibling (otherwise we cannot claim anything)."""
    if len(stats_by_addr) < 2 or any(v is None for v in stats_by_addr.values()):
        return None
    ranked = sorted(stats_by_addr.items(),
                    key=lambda kv: (credible_activity(kv[1]), _vol(kv[1])), reverse=True)
    (lead_addr, lead), (_, second) = ranked[0], ranked[1]
    if _vol(lead) < DOMINANT_MIN_VOLUME_USD or float((lead or {}).get("liquidity_usd") or 0) < DOMINANT_MIN_LIQUIDITY_USD:
        return None
    if credible_activity(lead) >= DOMINANT_VOLUME_RATIO * credible_activity(second):
        return lead_addr
    lead_liq = float((lead or {}).get("liquidity_usd") or 0)
    next_liq = max(float((v or {}).get("liquidity_usd") or 0) for _, v in ranked[1:])
    if (credible_activity(lead) >= DOMINANT_COMBINED_VOLUME_RATIO * credible_activity(second) and lead_liq >= DOMINANT_COMBINED_MIN_LIQUIDITY_USD
            and lead_liq >= DOMINANT_COMBINED_LIQUIDITY_RATIO * next_liq and _vol(lead) >= DOMINANT_COMBINED_MIN_TURNOVER * lead_liq):
        return lead_addr
    return None


# Third route, for a quiet market: the token was there first. A copy cannot be older than what it copies, so when one token is
# clearly the oldest AND leads on activity AND nobody has more liquidity, it is the original (live: MAGA, 3.4 years old with
# $317K of liquidity, was charged +60 like the later MAGA with $46K).
SENIOR_MIN_LEAD_MS = 90 * 86400 * 1000
SENIOR_ACTIVITY_RATIO = 3.0
SENIOR_MIN_LIQUIDITY_USD = 50_000


def _pick_senior(stats_by_addr: dict[str, dict[str, Any] | None]) -> str | None:
    """Address of the clearly older and larger token among same-ticker siblings, else None. Needs an age for every sibling."""
    if len(stats_by_addr) < 2 or any(not (v or {}).get("pair_created_at") for v in stats_by_addr.values()):
        return None
    ranked = sorted(stats_by_addr.items(), key=lambda kv: kv[1]["pair_created_at"])
    (addr, first), rest = ranked[0], [v for _, v in ranked[1:]]
    liquidity = float(first.get("liquidity_usd") or 0)
    if (rest[0]["pair_created_at"] - first["pair_created_at"] >= SENIOR_MIN_LEAD_MS and liquidity >= SENIOR_MIN_LIQUIDITY_USD
            and all(liquidity >= float(v.get("liquidity_usd") or 0) for v in rest)
            and credible_activity(first) >= SENIOR_ACTIVITY_RATIO * max(credible_activity(v) for v in rest) and credible_activity(first) > 0):
        return addr
    return None


def _runner_up_stats(stats_by_addr: dict[str, dict[str, Any] | None], leader: str) -> dict[str, Any] | None:
    rest = [(a, v) for a, v in stats_by_addr.items() if a != leader]
    return max(rest, key=lambda kv: _vol(kv[1]))[1] if rest else None


def _short(address: str) -> str:
    return f"{address[:6]}...{address[-4:]}"


def _activity(stats: dict[str, Any] | None) -> str:
    liquidity = float((stats or {}).get("liquidity_usd") or 0)
    return f"{_usd(_vol(stats))} traded in 24h on {_usd(liquidity)} liquidity"


def _usd(v: float) -> str:
    return f"${v / 1_000_000:,.1f}M" if v >= 1_000_000 else f"${v / 1_000:,.0f}K" if v >= 10_000 else f"${v:,.0f}"


def _apply_cluster_bump(
    score_dict: dict,
    candidate: dict,
    cluster_sizes: dict[str, dict[str, Any]],
) -> dict:
    """
    Mutates and returns score_dict in place. No-op if this candidate
    isn't in any cluster.

    PATCHED this pass: when shared_social is true for this candidate's
    cluster, an ADDITIONAL WEIGHT_IMPERSONATION_CONFIRMED_SOCIAL is
    applied on top of the base WEIGHT_IMPERSONATION bump, and the reason
    string calls this out explicitly -- a same-ticker cluster sharing a
    literal social handle is meaningfully more damning than ticker-name
    similarity alone, and synthesize.py / the user should be able to see
    that distinction, not just a bigger number with no explanation of why.
    """
    addr = candidate.get("contract_address")
    cluster_info = cluster_sizes.get(addr) if addr else None
    if not cluster_info:
        return score_dict

    def charge(points: int, text: str) -> None:
        if score_dict.get("risk_score") is not None and points:
            score_dict["risk_score"] = min((score_dict.get("risk_score") or 0) + points, 100)
            text += f" (+{points})"
        else:
            text += " -- context only"
        score_dict.setdefault("reasons", []).append(text)

    original = cluster_info.get("version_of")
    if original:
        score_dict["version_of"] = {"address": original["address"], "chain": original.get("chain")}
        charge(0, f"a listed version of the same coin that trades on {original['chain']} ({_short(original['address'])}): CoinGecko names both "
                  f"contracts, so this one is not counted as a copy of the token with the same ticker")
        return score_dict

    namesake = cluster_info.get("namesake")
    if namesake and not cluster_info.get("leader"):
        a = namesake["address"]
        score_dict["namesake"] = {"address": a, "chain": namesake.get("chain")}     # structured, for Claim Check
        where = f"a far more active token with the same ticker trades on {namesake['chain']} ({_short(a)}"
        if namesake.get("stats"):
            where += f", {_activity(namesake['stats'])}"
        where += ")"
        if namesake.get("older"):
            charge(0, f"{where}, but this one is older, so it is not a copy of it")
        elif namesake.get("same_name") is False:
            charge(WEIGHT_SHARED_TICKER, f"{where}. The names differ, so it may be an unrelated token; make sure this is the one you mean")
        elif namesake.get("same_coin") is None:
            charge(0, f"{where}; this may be a bridged version or an unrelated copy, and Seethru could not find out which")
        else:
            score_dict["copy_of"] = score_dict["impersonates"] = {"address": a, "chain": namesake.get("chain")}
            charge(WEIGHT_IMPERSONATION, f"{where}, and this contract is not a listed version of it: likely a copy")
        if (cluster_info.get("cluster_size") or 0) > 1:
            score_dict["impersonation_cluster_size"] = cluster_info["cluster_size"]
        return score_dict

    cluster_size = cluster_info["cluster_size"]
    shared_social = cluster_info["shared_social"]

    score_dict["impersonation_cluster_size"] = cluster_size
    score_dict["impersonation_shared_social"] = shared_social

    if cluster_info.get("dominant"):
        # The established token for this ticker: annotate, never penalise.
        lead_v = _vol(cluster_info.get("leader_stats"))
        run_v = _vol(cluster_info.get("runner_up_stats"))
        score_dict["ticker_dominant"] = True
        why = ("this one is the oldest and the most active" if cluster_info.get("senior") else
               f"this one has by far the most trading (24h volume {_usd(lead_v)} vs {_usd(run_v)})")
        score_dict.setdefault("reasons", []).append(
            f"{cluster_size - 1} other {'tokens share' if cluster_size > 2 else 'token shares'} this ticker on this chain; {why}. "
            f"Confirm the contract address before trusting a ticker -- context only"
        )
        return score_dict

    if cluster_info.get("undecided"):
        # Somebody gave this exact address, and no token stands out as the original: say how many there are, charge nothing.
        score_dict["ticker_undecided"] = True
        score_dict.setdefault("reasons", []).append(
            f"{cluster_size - 1} other {'tokens share' if cluster_size > 2 else 'token shares'} this ticker on this chain and none stands out as "
            f"the original; compare the full address with the one the project publishes -- context only")
        return score_dict

    if score_dict.get("risk_score") is None:
        return score_dict   # unscored candidate: nothing to bump
    current = score_dict.get("risk_score") or 0
    bump = WEIGHT_IMPERSONATION
    reason = (
        f"{cluster_size} different contracts circulating under this ticker "
        f"in this window -- likely clone/impersonation (+{WEIGHT_IMPERSONATION})"
    )
    if candidate.get("source") == "dexscreener_search":
        # Siblings found by our own ticker search, not seen "circulating": say what is
        # actually known -- the ticker is ambiguous, so the contract address must be confirmed.
        reason = (
            f"{cluster_size} different contracts share this ticker on this chain -- clones and "
            f"impersonators are common; confirm the exact contract address (+{WEIGHT_IMPERSONATION})"
        )
        if cluster_info.get("leader"):
            lead = str(cluster_info["leader"])
            score_dict["impersonates"] = {"address": lead, "chain": candidate.get("chain")}     # structured, for Claim Check
            reason = (
                f"{cluster_size} different contracts share this ticker on this chain and another one ({lead[:4]}...{lead[-4:]}) "
                f"has far more real activity ({_activity(cluster_info.get('leader_stats'))} vs this one's "
                f"{_activity(candidate.get('search_stats'))}) -- likely a clone or impersonator (+{WEIGHT_IMPERSONATION})"
            )
            if cluster_info.get("older_than_leader"):
                # A copy cannot be older than the token it copies: an unrelated or replaced token, then.
                bump, shared_social = WEIGHT_SHARED_TICKER, False
                score_dict.pop("impersonates", None)
                reason = (f"another token with this ticker on this chain ({lead[:4]}...{lead[-4:]}) has far more real activity "
                          f"({_activity(cluster_info.get('leader_stats'))}). This one is older, so it may be an unrelated or a replaced "
                          f"token (+{WEIGHT_SHARED_TICKER})")
    if shared_social:
        bump += WEIGHT_IMPERSONATION_CONFIRMED_SOCIAL
        reason = (
            f"{cluster_size} different contracts share this ticker, "
            f"AND two or more share the exact same social handle -- strong "
            f"clone/impersonation signal (+{WEIGHT_IMPERSONATION}+{WEIGHT_IMPERSONATION_CONFIRMED_SOCIAL})"
        )

    score_dict["risk_score"] = min(current + bump, 100)
    score_dict.setdefault("reasons", []).append(reason)
    return score_dict




# ---- Candidate helpers (shared by streaming + non-streaming) ----------------

MAX_TICKER_SEARCH_RESULTS = MAX_TICKER_SEARCH_RESULTS_STREAM  # kept for old imports

_CHAIN_RESOLVE_CACHE = TTLCache(600, max_entries=256)
_TICKER_SEARCH_CACHE = TTLCache(90, max_entries=128)


def _row_candidates(rows: list) -> list[dict]:
    return [stored_message_to_candidate(r) for r in rows]


def _candidate_label(candidate: dict, i: int = 0) -> str:
    base = (candidate.get("ticker") or candidate.get("contract_address")
            or (candidate.get("summary") or "")[:40] or f"candidate {i + 1}")
    # ticker search returns several same-symbol tokens: tell them apart by chain
    if candidate.get("ticker") and candidate.get("chain") and candidate.get("source") == "dexscreener_search":
        return f"{base} ({candidate['chain']})"
    return base


def _address_to_candidate(detected) -> dict:
    hint = getattr(detected, "chain_hint", None)
    chain = "solana" if detected.chain_guess == "solana" else (hint or "ethereum")
    return {
        "claim_type": "contract_address",
        "ticker": None,
        "contract_address": detected.address,
        "chain": chain,
        "confidence": None,
        "summary": f"Contract address detected directly in query: {detected.address}",
        "source": "regex_detected",
        "message_timestamp": None,
        "chain_guess": detected.chain_guess,
        "chain_from_link": bool(hint),
    }


def _merge_detected_address(candidates: list[dict], user_query: str) -> list[dict]:
    detected = detect_contract_address(user_query)
    if not detected:
        return candidates

    synthetic = _address_to_candidate(detected)
    already_present = any(
        c.get("contract_address") == synthetic["contract_address"]
        for c in candidates
    )
    if already_present:
        return candidates

    return candidates + [synthetic]


def _resolve_chain_for_pasted_evm(candidate: dict) -> dict:
    """
    A pasted 0x address does not say which EVM chain it is on; "ethereum" was a
    blind default, so a Base/BSC token came back "not found". One DexScreener
    call (cached) picks the chain where the token actually trades.
    """
    if candidate.get("chain_guess") != "evm" or not candidate.get("contract_address") or candidate.get("chain_from_link"):
        return candidate
    addr = candidate["contract_address"]
    try:
        chain = _CHAIN_RESOLVE_CACHE.get_or_compute(addr.lower(), lambda: resolve_evm_chain(addr) or "")
    except Exception as exc:  # noqa: BLE001
        log.info("evm chain resolution failed: %s", type(exc).__name__)
        chain = ""
    if chain:
        candidate = {**candidate, "chain": chain, "chain_resolved": True}
    return candidate


def _search_with_fallback(term: str) -> dict:
    """DexScreener's ticker search; when it fails, GeckoTerminal and Birdeye. Raises only when all of them failed."""
    try:
        return search_dexscreener_by_ticker(term)
    except Exception as exc:  # noqa: BLE001 - any DexScreener failure falls through to the fallback
        log.info("dexscreener search failed (%s); trying GeckoTerminal and Birdeye", safe_error_message(exc))
        merged = search_ticker_fallback(term, BIRDEYE_API_KEY)
        if merged is None:
            raise
        return merged


def _search_cached(term: str) -> dict:
    return _TICKER_SEARCH_CACHE.get_or_compute(term.strip().lstrip("$").lower(), lambda: _search_with_fallback(term))


def search_provider_label(term: str) -> str:
    """Who answered the last ticker search for ``term`` ("DexScreener", or the fallback providers). Cache only, no request."""
    from market_fallback import label_for
    hit = _TICKER_SEARCH_CACHE.get(str(term or "").strip().lstrip("$").lower())
    return label_for(hit.get("source")) if isinstance(hit, dict) and hit.get("fallback") else "DexScreener"


MAX_SUGGESTIONS = 4


def _ticker_search(user_query: str) -> tuple[list[dict], list[dict]]:
    """Candidates and suggestions only; see _ticker_search_ex."""
    return _ticker_search_ex(user_query)[:2]


def _ticker_search_ex(user_query: str) -> tuple[list[dict], list[dict], bool]:
    """
    Returns (candidates, suggestions, provider_down). ``provider_down`` separates "DexScreener could not be reached"
    from "DexScreener has no such token": the drill that blocked the provider told the user
    'No token matching "WIF" was found', a false statement about the market.

    Discovery: search DexScreener by ticker/name. Returns (candidates, suggestions).

    ``candidates`` are ONLY exact symbol/name matches, up to MAX_TICKER_SEARCH_RESULTS
    synthetic contract_address candidates in the same shape _address_to_candidate()
    produces, so downstream orchestrate/score don't care where a candidate came from.
    QA FIX: fuzzy-only hits used to be scanned and scored as if the user had asked
    for them -- garbage like "'; DROP TABLE tokens; --" or "moon" produced five
    confident scorecards of unrelated tokens. They are now only offered as
    ``suggestions`` ("did you mean"), never verified without the user's say-so.

    Never raises (a provider outage is "no results", not a 500).
    """
    try:
        result = _search_cached(user_query)
    except Exception as exc:  # noqa: BLE001
        log.info("ticker search failed: %s", type(exc).__name__)
        return [], [], True
    out, suggestions = [], []
    # DexScreener's search does not return the issuers' own USDC / USDT contracts, only look-alikes: put the real ones first.
    real = [(c, a) for c, a in stablecoin_contracts(user_query) if c in ("ethereum", "solana", "base")][:3]
    for chain, address in real:
        out.append({"claim_type": "contract_address", "ticker": user_query.strip().lstrip("$").upper(), "contract_address": address, "chain": chain,
                    "confidence": None, "summary": "Recognised issuer contract", "source": "known_asset", "message_timestamp": None,
                    "socials_hint": [], "search_stats": None})
    if not result.get("found"):
        return out, [], False
    seen = {a.lower() for _, a in real}
    for c in result["candidates"]:
        if c.get("exact_match", True):
            if len(out) >= MAX_TICKER_SEARCH_RESULTS or str(c.get("contract_address")).lower() in seen:
                continue
            out.append({
                "claim_type": "contract_address",
                "ticker": c.get("ticker"),
                "contract_address": c.get("contract_address"),
                "chain": c.get("chain"),
                "confidence": None,
                "summary": f"Found via ticker search for \"{user_query}\": {c.get('name') or c.get('ticker')}",
                "source": "dexscreener_search",
                "message_timestamp": None,
                "socials_hint": c.get("socials") or [],
                "search_stats": _search_stats(c),
                **({"search_provider": c["source"]} if result.get("fallback") and c.get("source") else {}),
            })
        elif len(suggestions) < MAX_SUGGESTIONS:
            suggestions.append({"ticker": c.get("ticker"), "name": c.get("name"), "chain": c.get("chain"),
                                "contract_address": c.get("contract_address")})
    return out, suggestions, False


def _ticker_search_candidates(user_query: str) -> list[dict]:
    """Candidates only (see _ticker_search); kept for older callers."""
    return _ticker_search(user_query)[0]


def _resolve_address_less(candidates: list[dict]) -> list[dict]:
    """
    Telegram token calls often carry only a ticker (extract.py leaves
    contract_address null). Without an address there is nothing to verify, so
    look the ticker up; the match is labelled as a ticker-search resolution
    (it is NOT a confirmed identity). Candidates that stay unresolved are left
    alone and reported as unverified by orchestrate/score.
    """
    out = []
    for c in candidates:
        if c.get("claim_type") == "contract_address" and not c.get("contract_address") and c.get("ticker"):
            try:
                res = _search_cached(str(c["ticker"]))
                best = next((x for x in res.get("candidates", []) if x.get("exact_match")), None)
            except Exception:  # noqa: BLE001
                best = None
            if best:
                c = {**c, "contract_address": best["contract_address"], "chain": best.get("chain") or c.get("chain"),
                     "socials_hint": best.get("socials") or [],
                     "summary": f"{c.get('summary') or ''} [contract resolved by ticker search; match not confirmed]".strip()}
        out.append(c)
    return out


def _failed_candidate(candidate: dict, reason: str) -> dict:
    """A candidate whose verification crashed or timed out: shown honestly as unverified."""
    return {
        **candidate,
        "tool_results": {},
        "events": [],
        "score": {
            "risk_score": None,
            "bucket": "unscored",
            "reasons": [f"verification could not be completed ({reason}) -- unverified"],
            "data_completeness": "none",
            "verification": "unverified",
        },
    }


_PAIR_RESOLVE_CACHE = TTLCache(600, max_entries=256)


def _dex_found(orch_dict: dict) -> bool:
    dex = market_result(orch_dict.get("tool_results") or {})
    return dex.get("status") == "ok" and bool((dex.get("data") or {}).get("found"))


COPY_SOURCES = ("regex_detected", "watchlist", "dexscreener_search")      # candidates that name one exact contract
# A token on another chain is "the original" when it is far more active, or clearly more active and worth many times more.
# Volume alone is not enough: live, copies of Pepe on Solana traded $110K a day against the original's $369K.
ELSEWHERE_ACTIVITY_RATIO = 2.0
ELSEWHERE_MARKET_CAP_RATIO = 20.0
AGE_MARGIN_MS = 30 * 86400 * 1000


def _search_stats(c: dict) -> dict[str, Any]:
    return {k: c.get(k) for k in ("volume_h24", "liquidity_usd", "market_cap", "price_usd", "pair_created_at")}


def _dex_stats(dex: dict) -> dict[str, Any]:
    price = dex.get("price_usd")
    try:
        price = float(price) if price is not None else None
    except (TypeError, ValueError):
        price = None
    return {"volume_h24": dex.get("volume_h24"), "liquidity_usd": dex.get("liquidity_usd"),
            "market_cap": dex.get("market_cap") or dex.get("fdv"), "price_usd": price, "pair_created_at": market_since(dex)}


def _dwarfs(big: dict[str, Any], small: dict[str, Any]) -> bool:
    lead, mine = credible_activity(big), max(credible_activity(small), 1.0)
    if lead < DOMINANT_MIN_VOLUME_USD:
        return False
    if lead >= DOMINANT_VOLUME_RATIO * mine:
        return True
    liquidity, worth, my_worth = (float(x or 0) for x in (big.get("liquidity_usd"), big.get("market_cap"), small.get("market_cap")))
    return (lead >= ELSEWHERE_ACTIVITY_RATIO * mine and liquidity >= DOMINANT_COMBINED_MIN_LIQUIDITY_USD
            and _vol(big) >= DOMINANT_COMBINED_MIN_TURNOVER * liquidity and my_worth > 0 and worth >= ELSEWHERE_MARKET_CAP_RATIO * my_worth)


def _older(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """Did ``a`` start trading well before ``b``? False when either date is unknown."""
    first, second = a.get("pair_created_at"), b.get("pair_created_at")
    return bool(first and second and second - first >= AGE_MARGIN_MS)


def _plain_name(value: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value or "").lower())


MAX_OTHER_MATCHES = 24


def _same_ticker(candidate: dict, scored: dict) -> list[dict]:
    """The other tokens with exactly this ticker, on every chain, most active first: named, not checked."""
    symbol = (market_result(scored["tool_results"]).get("data") or {}).get("base_token_symbol")
    try:
        found = _search_cached(str(symbol)).get("candidates") or [] if symbol else []
    except Exception:  # noqa: BLE001 - a list of namesakes is an extra
        return []
    mine = str(candidate.get("contract_address") or "").lower()
    rest = [c for c in found if c.get("exact_match", True) and c.get("contract_address") and str(c["contract_address"]).lower() != mine]
    rest.sort(key=credible_activity, reverse=True)
    return [{k: c.get(k) for k in ("ticker", "name", "chain", "contract_address", "volume_h24", "liquidity_usd")} for c in rest[:MAX_OTHER_MATCHES]]


def _impersonation_of(candidate: dict, dex: dict) -> dict[str, dict[str, Any]] | None:
    """
    Is this exact contract a copy of a bigger token with the same ticker, on its own chain or on another one? The same lookup
    serves a pasted address, a ticker search, Ask and the watchlist, so all of them count the same tokens.

    Returns cluster info for _apply_cluster_bump, {} when nothing shares the ticker, None when the lookup failed. Never raises.
    """
    symbol, address, chain = dex.get("base_token_symbol"), candidate.get("contract_address"), normalize_chain(candidate.get("chain"))
    if not symbol or not address or known_stablecoin(chain, address):
        return {}
    try:
        found = _search_cached(str(symbol)).get("candidates") or []
    except Exception as exc:  # noqa: BLE001
        log.info("impersonation lookup failed: %s", type(exc).__name__)
        return None

    def same(a: str) -> bool:
        return a.lower() == address.lower() if address.startswith("0x") else a == address
    others = [c for c in found if c.get("contract_address") and c.get("exact_match", True) and not same(c["contract_address"])]
    itself = next((_search_stats(c) for c in found if same(str(c.get("contract_address") or ""))), {})
    mine = {k: v if v is not None else itself.get(k) for k, v in _dex_stats(dex).items()}
    here = [c for c in others if normalize_chain(c.get("chain")) == chain]
    group = [{"claim_type": "contract_address", "ticker": symbol, "chain": chain, "contract_address": address,
              "search_stats": mine, "socials_hint": dex.get("socials") or []}]
    group += [{"claim_type": "contract_address", "ticker": symbol, "chain": chain, "contract_address": c["contract_address"],
               "search_stats": _search_stats(c), "socials_hint": c.get("socials") or []} for c in here]
    info = dict(_cluster_sizes_by_ticker(group).get(address) or {})

    bigger = [c for c in others if normalize_chain(c.get("chain")) != chain and _dwarfs(_search_stats(c), mine)]
    original = max(bigger, key=credible_activity, default=None)
    leader = info.get("leader") if not info.get("dominant") else None
    if original:
        token = {"chain": chain, "address": address, "price_usd": mine["price_usd"]}
        same_coin = deployments.same_coin(token, {"chain": original.get("chain"), "address": original["contract_address"],
                                                  "price_usd": original.get("price_usd")})
        if same_coin:
            return {address: {"cluster_size": info.get("cluster_size", 0), "shared_social": False,
                              "version_of": {"chain": original.get("chain"), "address": original["contract_address"]}}}
        if not leader:
            names = _plain_name(dex.get("base_token_name")), _plain_name(original.get("name"))
            return {address: {"cluster_size": info.get("cluster_size", 0), "shared_social": False, "namesake": {
                "chain": original.get("chain"), "address": original["contract_address"], "stats": _search_stats(original),
                "older": _older(mine, _search_stats(original)), "same_coin": same_coin,
                "same_name": names[0] == names[1] if all(names) else None}}}
    if leader:
        info["older_than_leader"] = _older(mine, info.get("leader_stats") or {})
    elif info and not info.get("dominant") and candidate.get("source") != "dexscreener_search":
        info["undecided"] = True
    return {address: info} if info else {}


def _orchestrate_and_score(candidate: dict, cluster_sizes: dict) -> dict:
    """Blocking: orchestrate -> score -> cluster bump for ONE candidate."""
    def _run(c: dict):
        return orchestrate_candidate(
            c,
            helius_api_key=HELIUS_API_KEY,
            birdeye_api_key=BIRDEYE_API_KEY,
            solscan_api_key=SOLSCAN_API_KEY,
        )

    orch = _run(candidate)
    orch_dict = orch.to_dict()
    resolved_pair = None
    if candidate.get("source") == "regex_detected" and not _dex_found(orch_dict):
        # QA FIX: a pasted DexScreener PAIR url/address is not a token address. Scanning it
        # as one said "no listing" (Solana) or returned security data about the pool
        # contract itself (EVM). If DexScreener knows it as a pair, verify the base token.
        try:
            addr = candidate["contract_address"]
            resolved_pair = _PAIR_RESOLVE_CACHE.get_or_compute(
                addr.lower(), lambda: resolve_pair_address(addr, candidate.get("chain")) or {})
        except Exception as exc:  # noqa: BLE001
            log.info("pair resolution failed: %s", type(exc).__name__)
            resolved_pair = None
        if resolved_pair:
            pair_address = candidate["contract_address"]
            candidate = {**candidate, "contract_address": resolved_pair["contract_address"],
                         "chain": resolved_pair["chain"], "chain_from_link": True, "resolved_from_pair": pair_address,
                         "summary": f"Token resolved from DexScreener pair address {pair_address}"}
            orch_dict = _run(candidate).to_dict()
    score_result = score_candidate(orch_dict)
    copy_checked = False
    if candidate.get("source") in COPY_SOURCES and _dex_found(orch_dict):
        dex_data = market_result(orch_dict["tool_results"])["data"]
        found = _impersonation_of(candidate, dex_data)
        copy_checked = found is not None
        cluster_sizes = cluster_sizes if found is None else found
        candidate = {**candidate, "source": "dexscreener_search",      # selects the "share this ticker on this chain" wording below
                     "search_stats": {"volume_h24": dex_data.get("volume_h24"), "liquidity_usd": dex_data.get("liquidity_usd")}}
    score_dict = _apply_cluster_bump({**score_result.to_dict(), "copy_checked": copy_checked}, candidate, cluster_sizes)
    scored = {**orch_dict, "score": score_dict}
    others = _same_ticker(candidate, scored) if copy_checked else []
    if others:
        scored["other_matches"] = others
    if (candidate.get("chain_guess") == "evm" and not candidate.get("chain_from_link") and not candidate.get("chain_resolved")
            and score_dict.get("data_completeness") == "none"):
        # The address alone does not name a chain, and no source knew the token: "Ethereum" was only where Seethru looked.
        scored["chain"] = None
    # A pasted address has no ticker; once DexScreener answered, show the real
    # on-chain symbol/name (after scoring, so the ticker-mismatch check never
    # compares the on-chain symbol with itself).
    dex = market_result(scored.get("tool_results") or {}).get("data") or {}
    if not scored.get("ticker") and dex.get("base_token_symbol"):
        scored["ticker"] = str(dex["base_token_symbol"]).lstrip("$") or dex["base_token_symbol"]
        scored["ticker_source"] = "onchain_symbol"
    if dex.get("base_token_name"):
        scored.setdefault("token_name", dex["base_token_name"])
    fetched = [r["fetched_at"] for r in (scored.get("tool_results") or {}).values() if r.get("status") == "ok" and r.get("fetched_at")]
    scored["checked_at"] = time.time()
    scored["data_from"] = min(fetched, default=None)          # the oldest answer in the report: some come from a short-lived cache
    return verdict.finish(scored)


def _news_term_for(scored: dict) -> str | None:
    """Ticker (preferred) or on-chain symbol to look news up by; token calls only."""
    if scored.get("claim_type") != "contract_address":
        return None
    if scored.get("ticker"):
        return str(scored["ticker"])
    dex = market_result(scored.get("tool_results") or {}).get("data") or {}
    return dex.get("base_token_symbol") or None


def _news_primary_ids(candidates: list[dict]) -> set[int]:
    """id() of the first candidate per ticker. Candidates arrive ranked (volume, liquidity), so that is the likeliest real token."""
    seen: set[str] = set()
    out: set[int] = set()
    for c in candidates:
        key = _normalize_ticker(c.get("ticker")) or f"#{id(c)}"
        if key not in seen:
            seen.add(key)
            out.add(id(c))
    return out


def _news_belongs_to(scored: dict, primary: bool) -> bool:
    # News is looked up by TICKER, so it cannot be attributed to one contract when several contracts share that ticker:
    # the real token's headlines were shown on four clones (WIF) and on same-named tokens on other chains (BONK, POPCAT).
    # Only the clearly dominant token, or the first-ranked one when nothing shares its ticker, gets it.
    sc = scored.get("score") or {}
    # A suspected copy must not wear the original's headlines (live: every Pepe copy showed the news about Pepe).
    if any(sc.get(k) for k in ("impersonates", "copy_of", "imitates", "namesake")):
        return False
    dominant = bool(sc.get("ticker_dominant"))
    return dominant or (primary and (sc.get("impersonation_cluster_size") or 0) <= 1)


def _attach_news_context(scored: dict, ctx: dict | None, *, primary: bool = True) -> dict:
    if ctx and ctx.get("stories") and _news_belongs_to(scored, primary):
        scored["news_context"] = ctx
    return scored


_NEWS_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="sentinel-newsctx")


def _news_context_boxed(term: str | None) -> dict | None:
    """news_context lookup with a hard wait cap (sync path); the lookup keeps warming the cache past the cap."""
    if not term:
        return None
    try:
        return _NEWS_POOL.submit(news_context_for_term, term).result(timeout=NEWS_CONTEXT_WAIT_SECONDS + 2.0)
    except Exception:  # noqa: BLE001 - incl. TimeoutError
        return None


# ---- Non-streaming pipeline (kept: same names/signatures as before) ----------

def _run_pipeline_from_candidates(candidates: list[dict]) -> list[dict]:
    """
    Shared orchestrate -> score -> cluster-bump step over plain candidate dicts.
    Runs candidates concurrently (bounded) and isolates failures: a candidate
    that crashes is returned as an honest "unverified" entry, never an
    exception.
    """
    candidates = _resolve_address_less(candidates)
    cluster_sizes = _cluster_sizes_by_ticker(candidates)
    primary_ids = _news_primary_ids(candidates)

    def one(candidate: dict) -> dict:
        try:
            scored = _orchestrate_and_score(candidate, cluster_sizes)
        except Exception as exc:  # noqa: BLE001
            log.warning("candidate failed: %s", type(exc).__name__)
            return _failed_candidate(candidate, safe_error_message(exc))
        term = _news_term_for(scored)
        return _attach_news_context(scored, _news_context_boxed(term), primary=id(candidate) in primary_ids) if term else scored

    with ThreadPoolExecutor(max_workers=CANDIDATE_CONCURRENCY) as pool:
        return list(pool.map(one, candidates))


def _run_pipeline(stored_messages: list) -> list[dict]:
    """UNCHANGED call shape (still takes raw StoredMessage rows)."""
    return _run_pipeline_from_candidates(_row_candidates(stored_messages))


def _synthesize_or_none(user_query: str, scored_candidates: list[dict]) -> dict:
    if not scored_candidates:
        return {"answer": "No matching candidates found for that query.", "warnings": []}
    return synthesize(user_query, scored_candidates, llm_call_fn=groq_llm_call_fn)


# ---- Telegram feed health -----------------------------------------------------

def _feed_status() -> dict:
    """
    {"fresh": bool, "last_ingested_at": iso|None, "age_hours": float|None, "message": str}
    ``fresh`` is False when the DB is unreadable, empty, or its newest row is
    older than FEED_STALE_AFTER_HOURS -- the collector (tg_collector.py) is then
    effectively offline and "no results" must not be reported as "no news".
    """
    from datetime import datetime, timezone
    try:
        last = get_store().latest_ingested_at()
    except Exception as exc:  # noqa: BLE001
        log.warning("feed status failed: %s", type(exc).__name__)
        last = None
    if last is None:
        return {"fresh": False, "last_ingested_at": None, "age_hours": None,
                "message": "The Telegram channel feed is offline (no messages available)."}
    age_h = max(0.0, (datetime.now(timezone.utc) - last).total_seconds() / 3600)
    if age_h <= FEED_STALE_AFTER_HOURS:
        return {"fresh": True, "last_ingested_at": last.isoformat(), "age_hours": round(age_h, 1), "message": ""}
    days = age_h / 24
    ago = f"{days:.0f} days ago" if days >= 2 else f"{age_h:.0f} hours ago"
    return {"fresh": False, "last_ingested_at": last.isoformat(), "age_hours": round(age_h, 1),
            "message": f"The Telegram channel feed is offline (newest message was ingested {ago}, on "
                       f"{last.date().isoformat()}), so recent channel calls and claims are not available."}


# ---- Plain endpoints ------------------------------------------------------------

@app.get("/feed")
def get_feed(limit: int = Query(20, ge=1, le=100), hours: int = Query(24, ge=1, le=24 * 90)):
    store = get_store()
    intent = Intent(
        wants_memecoins=True,
        wants_news=True,
        chain=None,
        min_confidence=0.0,
        time_window_hours=hours,
        free_text_intent="browse recent activity",
    )
    try:
        result = retrieve_candidates(intent, store)
    except Exception as exc:  # noqa: BLE001
        log.warning("feed retrieval failed: %s", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Channel feed temporarily unavailable") from None
    rows = result.candidates[:limit]
    return {"count": len(rows), "items": [_row_to_dict(r) for r in rows]}


@app.get("/health")
def health():
    out: dict[str, Any] = {"status": "ok"}
    try:
        out["channel_feed"] = _feed_status()
    except Exception:  # noqa: BLE001
        pass
    return out


@app.exception_handler(Exception)
async def _unhandled(request: Request, exc: Exception):
    log.error("unhandled error on %s: %s", request.url.path, type(exc).__name__)
    return JSONResponse(status_code=500, content={"detail": "Internal server error"})


# ---- News endpoints (contract section 2) ---------------------------------------

def _query_param(raw: str | None) -> str | None:
    """Blank -> None (no filter). Non-blank text that cleans to nothing -> 422."""
    if raw is None or not raw.strip():
        return None
    cleaned = clean_text(raw, max_len=200)
    if not cleaned:
        raise HTTPException(status_code=422, detail="query contains no usable text")
    return cleaned


@app.get("/news/briefing")
async def news_briefing(
    query: str | None = Query(None, max_length=200, description="Optional topic/ticker filter"),
    hours: int = Query(72, ge=1, le=720),
    category: CategoryName | None = Query(None),
    limit: int = Query(30, ge=1, le=100),
    refresh: bool = Query(False),
):
    """aggregate_news payload + ``"briefing": null`` (fast, no LLM)."""
    q = _query_param(query)
    payload = await asyncio.to_thread(
        news_service.fetch_news, q, hours=hours, max_stories=limit, category=category, refresh=refresh)
    return {**payload, "briefing": None}


_market_lookup: "asyncio.Task | None" = None


async def _market_prices() -> dict:
    try:
        import news_aggregator
        return await asyncio.to_thread(news_aggregator.market_prices)
    except Exception as exc:  # noqa: BLE001
        log.warning("market prices failed: %s", type(exc).__name__)
        return {}


@app.get("/market")
async def market():
    """Prices for the page header. Every open page asks, so it is never counted as a check (prod._EXEMPT); in return all
    requests share one running lookup, so any number of them takes one thread and at most one call to the price source."""
    global _market_lookup
    _prewarm_news()
    if _market_lookup is None or _market_lookup.done():
        _market_lookup = asyncio.create_task(_market_prices())
    return {"prices": await asyncio.shield(_market_lookup)}


@app.get("/news/context")
async def news_context(term: str = Query(..., min_length=1, max_length=40, description="The candidate's news_pending")):
    """Headlines for a token whose report was sent without them. Joins the lookup that report started (single-flight cache)."""
    clean = _validated_query(term)
    try:
        ctx = await asyncio.wait_for(asyncio.to_thread(news_context_for_term, clean), NEWS_CONTEXT_LATE_SECONDS)
    except asyncio.TimeoutError:
        raise HTTPException(status_code=504, detail="The headlines took too long to load.") from None
    return {"term": clean, "news_context": ctx}


@app.get("/sources")
async def sources():
    try:
        items = await asyncio.to_thread(news_service.list_sources_safe)
    except Exception:  # noqa: BLE001
        return {"count": 0, "sources": [], "error": "source registry unavailable"}
    return {"count": len(items), "sources": items}


# ---- SSE plumbing ---------------------------------------------------------------

def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, default=str, ensure_ascii=False)}\n\n"


SSE_KEEPALIVE_FRAME = ": keepalive\n\n"
_KEEPALIVE = "__keepalive__"

Event = tuple[str, dict]


class ClientGone(Exception):
    """The HTTP client disconnected; stop working and let the generator end."""


async def _check_disconnected(request: Request | None) -> None:
    if request is not None:
        try:
            if await request.is_disconnected():
                raise ClientGone()
        except ClientGone:
            raise
        except Exception:  # noqa: BLE001 - is_disconnected is best-effort
            pass


async def _pump(awaitable, request: Request | None, *, timeout: float | None = None) -> AsyncIterator[tuple[str, Any]]:
    """
    Await ``awaitable`` while emitting ("hb", None) every KEEPALIVE_SECONDS so
    the caller can yield an SSE comment. Final item is ("res", value). Raises
    ClientGone if the client leaves, asyncio.TimeoutError past ``timeout``.
    """
    task = asyncio.ensure_future(awaitable)
    deadline = None if timeout is None else time.monotonic() + timeout
    try:
        while True:
            wait = KEEPALIVE_SECONDS
            if deadline is not None:
                wait = min(wait, max(0.0, deadline - time.monotonic()))
            done, _ = await asyncio.wait({task}, timeout=wait)
            if done:
                yield ("res", task.result())
                return
            if deadline is not None and time.monotonic() >= deadline:
                raise asyncio.TimeoutError()
            await _check_disconnected(request)
            yield ("hb", None)
    finally:
        if not task.done():
            task.cancel()


async def _run(awaitable, request: Request | None, *, timeout: float | None = None):
    """Helper-of-helper: async generator yielding Event(_KEEPALIVE) frames then ('__result__', value)."""
    async for kind, val in _pump(awaitable, request, timeout=timeout):
        if kind == "hb":
            yield (_KEEPALIVE, {})
        else:
            yield ("__result__", {"value": val})


async def _fetch_news_events(request: Request | None, query: str | None, *, hours: int, max_stories: int,
                             category: str | None = None, refresh: bool = False) -> AsyncIterator[Event]:
    """Yields keepalive events, then ("__result__", {"value": payload}). Timeout -> empty payload."""
    try:
        async for ev in _run(asyncio.to_thread(news_service.fetch_news, query, hours=hours, max_stories=max_stories,
                                               category=category, refresh=refresh, patient=True),
                             request, timeout=NEWS_FETCH_TIMEOUT_SECONDS):
            yield ev
    except asyncio.TimeoutError:
        yield ("__result__", {"value": news_service.empty_payload(query, hours, error="news fetch timed out")})


# ---- Briefing stream ------------------------------------------------------------

async def _briefing_events(query: str | None, hours: int, category: str | None, limit: int,
                           refresh: bool, request: Request | None) -> AsyncIterator[Event]:
    started = time.monotonic()
    ok = True
    degraded = False
    yield ("stage", {"step": "fetch", "status": "running", "label": "Fetching news from many outlets"})
    payload = None
    async for ev, data in _fetch_news_events(request, query, hours=hours, max_stories=limit,
                                             category=category, refresh=refresh):
        if ev == "__result__":
            payload = data["value"]
        else:
            yield (ev, data)
    stats = payload.get("stats") or {}
    sources_ok = stats.get("sources_ok", 0)
    yield ("stage", {"step": "fetch", "status": "done",
                     "label": f"Fetched {stats.get('articles_fetched', 0)} articles from {count(sources_ok, 'source')}"})
    yield ("stage", {"step": "cluster", "status": "running", "label": "Grouping articles into stories"})
    yield ("stage", {"step": "cluster", "status": "done",
                     "label": f"{len(payload.get('stories') or [])} stor{'y' if len(payload.get('stories') or []) == 1 else 'ies'}"})
    if not payload.get("stories") and not sources_ok:
        ok = False
        yield ("error", {"step": "fetch", "message": public_error("fetch")})
    yield ("stories", payload)

    await _check_disconnected(request)
    yield ("stage", {"step": "synthesize", "status": "running", "label": "Writing the briefing"})
    briefing = None
    try:
        async for ev, data in _run(asyncio.to_thread(generate_briefing, payload, query=query),
                                   request, timeout=BRIEFING_TIMEOUT_SECONDS):
            if ev == "__result__":
                briefing = data["value"]
            else:
                yield (ev, data)
    except ClientGone:
        raise
    except Exception:  # noqa: BLE001 - generate_briefing never raises; this covers timeouts
        from briefing import extractive_briefing
        briefing = extractive_briefing(payload, query=query, reason="AI summarizer timed out; showing an extractive summary")
    degraded = bool(briefing and briefing.get("degraded"))
    yield ("briefing", briefing)
    yield ("stage", {"step": "synthesize", "status": "done", "label": "Briefing ready"})
    yield ("done", {"ok": ok, "duration_ms": int((time.monotonic() - started) * 1000), "degraded": degraded})


async def _sse_from_events(events: AsyncIterator[Event], *, final_error_step: str = "stream",
                           fatal_done: dict | None = None) -> AsyncIterator[str]:
    """
    Serialise an Event iterator as SSE. Guarantees a terminal frame: if the
    inner generator dies unexpectedly we emit a sanitized `error` and a
    `done`. Disconnects end the stream quietly.
    """
    saw_done = False
    try:
        async for event, data in events:
            if event == _KEEPALIVE:
                yield SSE_KEEPALIVE_FRAME
                continue
            if event == "done":
                saw_done = True
            yield _sse(event, data)
    except ClientGone:
        log.info("client disconnected during %s stream; work stopped", final_error_step)
        return
    except Exception as exc:  # noqa: BLE001
        log.error("stream failed at %s: %s", final_error_step, type(exc).__name__, exc_info=True)
        yield _sse("error", {"step": final_error_step, "message": public_error(final_error_step)})
        if not saw_done:
            yield _sse("done", {"ok": False, **(fatal_done or {})})
    finally:
        aclose = getattr(events, "aclose", None)
        if aclose:
            try:
                await aclose()
            except Exception:  # noqa: BLE001
                pass


@app.get("/news/briefing/stream")
async def news_briefing_stream(
    request: Request,
    query: str | None = Query(None, max_length=200),
    hours: int = Query(72, ge=1, le=720),
    category: CategoryName | None = Query(None),
    limit: int = Query(30, ge=1, le=100),
    refresh: bool = Query(False),
):
    q = _query_param(query)
    gen = _briefing_events(q, hours, category, limit, refresh, request)
    return StreamingResponse(_sse_from_events(gen, final_error_step="briefing"),
                             media_type="text/event-stream", headers=SSE_HEADERS)


# ---- Query pipeline (token / news / ask) ------------------------------------------

def _compose_news_answer(briefing: dict, payload: dict, notes: list[str]) -> str:
    return news_service.render_answer_markdown(briefing, payload, notes=notes)


async def _news_flow(user_query: str, topic: str | None, notes: list[str], request: Request | None,
                     started: float, feed: dict) -> AsyncIterator[Event]:
    """Live news briefing, shaped as the legacy {answer, warnings, candidates} + additive stories/briefing."""
    warnings: list[str] = []
    yield ("stage", {"step": "retrieve", "status": "running", "label": "Fetching news from many outlets"})
    payload = None
    async for ev, data in _fetch_news_events(request, topic, hours=72, max_stories=20):
        if ev == "__result__":
            payload = data["value"]
        else:
            yield (ev, data)
    if topic and not payload.get("stories"):
        notes = notes + [f"No stories matched \"{topic}\" in the last {payload.get('window_hours', 72)} hours; "
                         f"showing the top general stories instead."]
        async for ev, data in _fetch_news_events(request, None, hours=72, max_stories=20):
            if ev == "__result__":
                payload = data["value"]
            else:
                yield (ev, data)
        topic = None
    n = len(payload.get("stories") or [])
    stats = payload.get("stats") or {}
    yield ("stage", {"step": "retrieve", "status": "done",
                     "label": f"Found {n} stor{'y' if n == 1 else 'ies'} from {count(stats.get('sources_ok', 0), 'source')}"})
    yield ("stories", payload)

    await _check_disconnected(request)
    yield ("stage", {"step": "synthesize", "status": "running", "label": "Writing the briefing"})
    briefing = None
    try:
        async for ev, data in _run(asyncio.to_thread(generate_briefing, payload, query=topic, question=user_query),
                                   request, timeout=BRIEFING_TIMEOUT_SECONDS):
            if ev == "__result__":
                briefing = data["value"]
            else:
                yield (ev, data)
    except ClientGone:
        raise
    except Exception:  # noqa: BLE001
        from briefing import extractive_briefing
        briefing = extractive_briefing(payload, query=topic, reason="AI summarizer timed out; showing an extractive summary")
    yield ("briefing", briefing)
    yield ("stage", {"step": "synthesize", "status": "done", "label": "Briefing ready"})

    if briefing.get("degraded") and briefing.get("degraded_reason"):
        warnings.append(briefing["degraded_reason"])
    fw = news_service.failed_sources_warning(payload)
    if fw:
        warnings.append(fw)
    if n == 0:
        warnings.append("No news sources returned stories right now.")
    answer = _compose_news_answer(briefing, payload, notes)
    yield ("done", {
        "answer": answer, "warnings": warnings, "candidates": [],
        "stories": payload.get("stories") or [], "briefing": briefing,
        "news_stats": payload.get("stats"), "market": payload.get("market"),
        "channel_feed": feed, "summary_source": briefing.get("source"),
        "ok": True, "duration_ms": int((time.monotonic() - started) * 1000),
    })


async def _score_stream(candidates: list[dict], request: Request | None,
                        out: list[dict | None]) -> AsyncIterator[Event]:
    """
    Verify candidates concurrently (bounded by a semaphore) and yield
    `stage`/`candidate` events AS THEY FINISH. ``out`` is filled by input
    index so callers keep deterministic ordering for synthesis.
    """
    total = len(candidates)
    cluster_sizes = _cluster_sizes_by_ticker(candidates)
    primary_ids = _news_primary_ids(candidates)
    queue: asyncio.Queue = asyncio.Queue()
    sem = asyncio.Semaphore(CANDIDATE_CONCURRENCY)

    async def score_one(candidate: dict) -> dict:
        term, term_task = None, None
        if candidate.get("claim_type") == "contract_address" and candidate.get("ticker"):
            # ticker already known: start the news lookup in parallel with verification
            term = str(candidate["ticker"])
            term_task = asyncio.ensure_future(asyncio.to_thread(news_context_for_term, term))
        scored = await asyncio.to_thread(_orchestrate_and_score, candidate, cluster_sizes)
        if term_task is None:
            term = _news_term_for(scored)
            if term:
                term_task = asyncio.ensure_future(asyncio.to_thread(news_context_for_term, term))
        if term_task is not None:
            primary = id(candidate) in primary_ids
            try:  # news context must never slow down or break a scan
                ctx = await asyncio.wait_for(asyncio.shield(term_task), NEWS_CONTEXT_GRACE_SECONDS)
                _attach_news_context(scored, ctx, primary=primary)
            except asyncio.TimeoutError:      # still running: the page asks GET /news/context, which joins this same lookup
                if _news_belongs_to(scored, primary):
                    scored["news_pending"] = term
            except Exception:  # noqa: BLE001
                pass
        return scored

    async def worker(i: int, candidate: dict) -> None:
        label = _candidate_label(candidate, i)
        async with sem:
            await queue.put(("start", i, label, None))
            try:
                scored = await asyncio.wait_for(score_one(candidate), CANDIDATE_TIMEOUT_SECONDS)
            except Exception as exc:  # noqa: BLE001 - isolate: one bad candidate must not kill the scan
                log.warning("candidate %s failed: %s", i, type(exc).__name__)
                scored = _failed_candidate(candidate, safe_error_message(exc))
        await queue.put(("done", i, label, scored))

    tasks = [asyncio.create_task(worker(i, c)) for i, c in enumerate(candidates)]
    finished = 0
    try:
        while finished < total:
            try:
                kind, i, label, scored = await asyncio.wait_for(queue.get(), KEEPALIVE_SECONDS)
            except asyncio.TimeoutError:
                await _check_disconnected(request)
                yield (_KEEPALIVE, {})
                continue
            await _check_disconnected(request)       # stop burning quota for a client that left
            if kind == "start":
                yield ("stage", {"step": "orchestrate", "status": "running", "label": f"Checking {label}",
                                 "index": i, "total": total})
            else:
                finished += 1
                out[i] = scored
                yield ("candidate", {"index": i, "total": total, "label": label, "candidate": scored})
        yield ("stage", {"step": "orchestrate", "status": "done", "label": f"Checked {count(total, 'token')}"})
    finally:
        for t in tasks:
            if not t.done():
                t.cancel()


GREETING_ANSWER = (
    "Hi, I'm Seethru. Paste a token contract address (Solana or an EVM chain) or type a ticker like $BONK and I will "
    "verify it against market and on-chain data, or ask me about a crypto story and I will cross-check it across news "
    "outlets. I report what was verified and what could not be checked; I never call a token \"safe\"."
)
TOKEN_HELP_ANSWER = (
    "That does not look like a token. Paste a contract address (Solana, or an EVM chain such as Ethereum, Base or BNB Chain), "
    "a link to a token, or a ticker like $BONK."
)


def _retrieve_rows(mode: str, user_query: str, store: WarmStore):
    if mode == "news":
        intent = Intent(wants_memecoins=False, wants_news=True, chain=None, min_confidence=0.0,
                        time_window_hours=None, free_text_intent=user_query)
        return retrieve_candidates(intent, store)
    if mode == "token":
        intent = Intent(wants_memecoins=True, wants_news=False, chain=None, min_confidence=0.0,
                        time_window_hours=24, free_text_intent=user_query)
        return retrieve_candidates(intent, store)
    return handle_user_query(user_query, store)


async def _events(user_query: str, mode: str, request: Request | None = None, *, fresh: bool = False, chain: str | None = None) -> AsyncIterator[Event]:
    """
    Core of every query endpoint. Yields (event, data) tuples:
    stage / candidate / error / done (+ additive stories / briefing for news).
    Always ends with exactly one `done`.
    """
    started = time.monotonic()
    store = get_store()
    feed = await asyncio.to_thread(_feed_status)
    notes: list[str] = []
    route = classify_query(user_query)

    def finish(payload: dict) -> Event:
        payload.setdefault("ok", True)
        payload.setdefault("duration_ms", int((time.monotonic() - started) * 1000))
        payload.setdefault("channel_feed", feed)
        return ("done", payload)

    yield ("stage", {"step": "retrieve", "status": "running", "label": "Reading your question"})

    # ------------------------------------------------------------------ routing
    # 1) token intent: explicit token mode, or the Ask box saw an address/ticker
    if mode == "token" and route.kind == "news" and route.topic and "$ticker" in route.reason:
        # "is $BONK a good buy today?" -- the news-wording heuristic ("today") outranked the cashtag, and Token
        # check answered "could not find a ticker" (seen live). In Token check a cashtag always means the token.
        route = Route("token_ticker", ticker=route.topic.upper().lstrip("$"), reason="$ticker in query")
    token_intent = mode == "token" or (mode == "general" and route.kind in ("token_address", "token_ticker"))
    # 2) news intent: explicit news mode (when the channel feed cannot answer) or an Ask news question
    news_intent = (mode == "general" and route.kind == "news")

    candidates: list[dict] = []
    suggestions: list[dict] = []
    search_down = False
    if mode == "general" and route.kind == "general" and route.reason in ("greeting / non-ticker word", "empty"):
        # "hello" must not turn into a news search for the word "hello" (seen live).
        yield finish({"answer": GREETING_ANSWER, "warnings": [], "candidates": []})
        return
    if token_intent:
        direct = route.kind in ("token_address", "token_ticker") or detect_contract_address(user_query) is not None
        try:
            if route.kind == "token_address" or detect_contract_address(user_query):
                detected = detect_contract_address(user_query)
                if chain and (chain == "solana") == (detected.chain_guess == "solana"):
                    detected.chain_hint = chain                       # a link to a report names the chain; no need to guess it
                synthetic = await asyncio.to_thread(_resolve_chain_for_pasted_evm, _address_to_candidate(detected))
                candidates = [synthetic]
            elif route.kind == "token_ticker":
                yield ("stage", {"step": "retrieve", "status": "running", "label": f"Searching for {route.ticker}"})
                candidates, suggestions, search_down = await asyncio.to_thread(_ticker_search_ex, route.ticker)
            else:
                rows = (await asyncio.to_thread(_retrieve_rows, "token", user_query, store)).candidates
                candidates = _row_candidates(rows)
                if not candidates and len(user_query) <= 40 and route.reason != "greeting / non-ticker word":
                    yield ("stage", {"step": "retrieve", "status": "running", "label": "Searching by name"})
                    candidates, _ = await asyncio.to_thread(_ticker_search, user_query)
        except Exception as exc:  # noqa: BLE001
            log.warning("token retrieval failed: %s", type(exc).__name__)
            yield ("error", {"step": "retrieve", "message": public_error("retrieve")})
            yield finish({"answer": public_error("retrieve"), "warnings": [], "candidates": [], "ok": False})
            return
        if candidates:
            candidates = await asyncio.to_thread(_resolve_address_less, candidates)
    elif news_intent:
        async for ev in _news_flow(user_query, route.topic, notes, request, started, feed):
            yield finish(ev[1]) if ev[0] == "done" else ev
        return
    else:
        # mode == "news" or an unrouted Ask. The Telegram DB can only answer if its feed is alive.
        if feed["fresh"]:
            try:
                result = await asyncio.to_thread(_retrieve_rows, mode, user_query, store)
                candidates = _row_candidates(result.candidates)
                if candidates:
                    candidates = await asyncio.to_thread(_resolve_address_less, candidates)
            except Exception as exc:  # noqa: BLE001
                log.warning("db retrieval failed: %s", type(exc).__name__)
                candidates = []
        if not candidates:
            if not feed["fresh"]:
                notes.append(feed["message"] + " Showing live news from many outlets instead.")
            topic = route.topic or extract_news_topic(user_query)
            if route.kind == "general" and "token wording" in route.reason and not feed["fresh"]:
                notes.append("To check a specific token, paste its contract address or type its ticker (e.g. $BONK).")
                topic = None
            async for ev in _news_flow(user_query, topic, notes, request, started, feed):
                yield finish(ev[1]) if ev[0] == "done" else ev
            return

    yield ("stage", {"step": "retrieve", "status": "done", "label": f"Found {count(len(candidates), 'token')}" if candidates else "Nothing found under that name"})

    if not candidates:
        if token_intent and route.kind == "token_ticker":
            where = search_provider_label(route.ticker)
            if search_down:
                msg = (f"DexScreener, GeckoTerminal and Birdeye could not be reached, so Seethru cannot look up \"{route.ticker}\" "
                       f"by ticker right now. That is an outage, not a finding about the token. Try again in a moment, or paste "
                       f"the contract address.")
            elif suggestions:
                near = "; ".join(
                    f"{x.get('ticker') or '?'} ({x.get('name') or 'unnamed'}, {x.get('chain')})" for x in suggestions)
                msg = (f"No token has exactly the ticker or name \"{route.ticker}\" on {where}. Closest matches: {near}. "
                       f"Seethru will not guess which one you meant -- pick one below, or paste the contract address.")
            else:
                msg = (f"No token matching \"{route.ticker}\" was found on {where} (searched Solana and the main EVM "
                       f"chains). Check the spelling, or paste the contract address to scan it directly.")
        elif token_intent and route.kind == "token_address":
            msg = "That contract address could not be resolved."
        elif token_intent and mode == "token":
            msg = almost_an_address(user_query) or TOKEN_HELP_ANSWER
        else:
            msg = almost_an_address(user_query) or ("No token was found for that question. Paste a contract address or type a ticker (e.g. $BONK) to check it.")
        if not feed["fresh"] and not (token_intent and (route.kind in ("token_ticker", "token_address") or mode == "token")):
            msg = feed["message"] + " " + msg
        yield finish({"answer": msg, "warnings": [], "candidates": [], "suggestions": suggestions})
        return

    # ------------------------------------------------------------- verify + score
    if fresh:                                   # "Re-check": ask the providers again instead of using the short-lived copies
        for c in candidates:
            forget_token(str(c.get("contract_address") or ""))
    scored_slots: list[dict | None] = [None] * len(candidates)
    async for ev in _score_stream(candidates, request, scored_slots):
        yield ev
    scored_candidates = [c for c in scored_slots if c is not None]

    # ------------------------------------------------------------------ synthesize
    await _check_disconnected(request)
    yield ("stage", {"step": "synthesize", "status": "running", "label": "Writing summary"})
    try:
        synthesis = None
        async for ev, data in _run(asyncio.to_thread(synthesize, user_query, scored_candidates,
                                                     llm_call_fn=groq_llm_call_fn),
                                   request, timeout=BRIEFING_TIMEOUT_SECONDS):
            if ev == "__result__":
                synthesis = data["value"]
            else:
                yield (ev, data)
    except ClientGone:
        raise
    except Exception as exc:  # noqa: BLE001 - timeout or any unexpected failure: never lose scored candidates
        log.warning("synthesis failed: %s", type(exc).__name__)
        from synthesize import deterministic_answer
        synthesis = {"answer": deterministic_answer(user_query, scored_candidates),
                     "warnings": ["The AI summary is unavailable. This one was written by code from the checks."],
                     "summary_source": "deterministic"}
    yield ("stage", {"step": "synthesize", "status": "done", "label": "Summary ready"})
    warnings = list(synthesis.get("warnings") or [])
    for c in scored_candidates:
        if c.get("resolved_from_pair"):
            warnings.append(f"The address you pasted ({c['resolved_from_pair'][:6]}...{c['resolved_from_pair'][-4:]}) is a "
                            f"DexScreener trading-pair address, not a token address; Seethru verified the pair's base token instead.")
    yield finish({**synthesis, "warnings": warnings, "candidates": scored_candidates})


async def _stream_pipeline(user_query: str, mode: str, request: Request | None = None, *, fresh: bool = False, chain: str | None = None):
    """SSE generator for /scan/news/stream, /scan/token/stream, /query/stream."""
    async for frame in _sse_from_events(
        _events(user_query, mode, request, fresh=fresh, chain=chain),
        final_error_step="stream",
        fatal_done={"answer": public_error("stream"), "warnings": [], "candidates": []},
    ):
        yield frame


async def _collect_done(user_query: str, mode: str):
    """Non-streaming endpoints: run the same pipeline, return the `done` payload."""
    done: dict | None = None
    async for event, data in _events(user_query, mode, None):
        if event == "done":
            done = data
    if done is None:
        done = {"answer": public_error("stream"), "warnings": [], "candidates": [], "ok": False}
    if done.get("ok") is False:
        return JSONResponse(status_code=503, content=done)
    return done


@app.post("/scan/news")
async def scan_news(req: QueryRequest):
    return await _collect_done(req.query, "news")


@app.post("/scan/token")
async def scan_token(req: QueryRequest):
    return await _collect_done(req.query, "token")


@app.post("/query")
async def query(req: QueryRequest):
    return await _collect_done(req.query, "general")


@app.get("/scan/news/stream")
async def scan_news_stream(request: Request, query: str = Query(..., min_length=1, max_length=MAX_QUERY_CHARS)):
    q = _validated_query(query)
    return StreamingResponse(_stream_pipeline(q, "news", request), media_type="text/event-stream", headers=SSE_HEADERS)


@app.get("/scan/token/stream")
async def scan_token_stream(request: Request, query: str = Query(..., min_length=1, max_length=MAX_QUERY_CHARS), fresh: bool = False,
                            chain: str | None = Query(None, max_length=20)):
    """``chain``: the chain a report link names. ``fresh``: "Re-check", which skips stored answers older than 20 seconds."""
    q = _validated_query(query)
    named = normalize_chain(chain) if chain else None
    named = named if named == "solana" or named in EVM_CHAINS else None
    return StreamingResponse(_stream_pipeline(q, "token", request, fresh=fresh, chain=named), media_type="text/event-stream", headers=SSE_HEADERS)


@app.get("/query/stream")
async def query_stream(request: Request, query: str = Query(..., min_length=1, max_length=MAX_QUERY_CHARS)):
    q = _validated_query(query)
    return StreamingResponse(_stream_pipeline(q, "general", request), media_type="text/event-stream", headers=SSE_HEADERS)
