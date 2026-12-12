"""
Retrieval step -- connects Step 0 (intent) to the warm store.

    user query -> parse_intent() -> THIS MODULE -> StoredMessage candidates
                                                     (ready for Step 2: orchestration)

No LLM call here. This is pure translation logic: given an Intent, decide
which claim_types to query for and with what filters, then merge/dedupe
the results into one bounded candidate list.
"""

from __future__ import annotations

from dataclasses import dataclass

from intent import Intent, parse_intent
from warm_store import WarmStore, StoredMessage

DEFAULT_TIME_WINDOW_HOURS = 24

# PATCHED 2026-10-22: news_claim retrieval no longer shares the 24h window
# used for contract_address (token-call) retrieval. A 24h cliff was
# dropping real news corroboration for anything that broke more than a
# day ago -- token calls are time-sensitive (a stale call is a different
# token's problem by day 2), but news claims aren't on the same clock.
# Capped at 30 days rather than left fully unbounded, so a years-old
# sentinel.db row can't match on a stale ticker/summary indefinitely.
# This only changes the sentinel.db query window in THIS file -- it does
# NOT touch news_corroboration.py's separate 48h RSS-entry lookback
# (LOOKBACK_SECONDS), which still governs which RSS articles count as
# corroboration once a news candidate reaches that step.
NEWS_TIME_WINDOW_HOURS = 30 * 24  # 720h / 30 days

MAX_CANDIDATES = 15  # hard cap passed to Step 2 -- matches the plan's bound


@dataclass
class RetrievalResult:
    intent: Intent
    candidates: list[StoredMessage]


def retrieve_candidates(intent: Intent, store: WarmStore) -> RetrievalResult:
    """
    Translates an Intent into one or more warm-store queries and merges
    the results into a single bounded, deduped candidate list.

    wants_memecoins -> query claim_type="contract_address", 24h window
                        (or intent.time_window_hours if the user/LLM gave
                        an explicit one -- that override still applies here)
    wants_news      -> query claim_type="news_claim", 30-day window
                        (see NEWS_TIME_WINDOW_HOURS note above -- an
                        explicit intent.time_window_hours still overrides
                        this too, same as the memecoin branch)
    both            -> both queries (each with its own window), merged,
                        most recent first, capped
    """
    token_hours = intent.time_window_hours or DEFAULT_TIME_WINDOW_HOURS
    news_hours = intent.time_window_hours or NEWS_TIME_WINDOW_HOURS

    results: list[StoredMessage] = []
    seen_ids: set[int] = set()

    def _extend(rows: list[StoredMessage]):
        for row in rows:
            if row.id not in seen_ids:
                seen_ids.add(row.id)
                results.append(row)

    if intent.wants_memecoins:
        rows = store.query_relevant(
            hours=token_hours,
            claim_type="contract_address",
            chain=intent.chain,
            min_confidence=intent.min_confidence,
            limit=MAX_CANDIDATES,
        )
        _extend(rows)

    if intent.wants_news:
        rows = store.query_relevant(
            hours=news_hours,
            claim_type="news_claim",
            chain=intent.chain,  # usually None for news, harmless if so
            min_confidence=intent.min_confidence,
            limit=MAX_CANDIDATES,
        )
        _extend(rows)

    # Neither flag set is not supposed to happen (intent.py defaults both
    # true on ambiguity), but guard anyway rather than silently returning
    # nothing with no explanation. Uses the token-call default window --
    # this fallback path doesn't know which kind of query it would have
    # been, so it keeps the more conservative (shorter) of the two.
    if not intent.wants_memecoins and not intent.wants_news:
        rows = store.query_relevant(hours=token_hours, limit=MAX_CANDIDATES)
        _extend(rows)

    # merge sort by ingested_at desc, then cap
    results.sort(key=lambda r: r.ingested_at, reverse=True)
    results = results[:MAX_CANDIDATES]

    deduped: list[StoredMessage] = []
    seen_keys: set[str] = set()
    for row in results:
        key = row.contract_address or f"{row.claim_type}:{row.ticker}:{row.summary}"
        if key not in seen_keys:
            seen_keys.add(key)
            deduped.append(row)

    results = deduped[:MAX_CANDIDATES]

    return RetrievalResult(intent=intent, candidates=results)


def handle_user_query(user_message: str, store: WarmStore) -> RetrievalResult:
    """
    Convenience entry point: raw user string in, retrieval result out.
    This is what the on-demand path (Step 0 + Step 1 together) will call.
    """
    intent = parse_intent(user_message)
    return retrieve_candidates(intent, store)
