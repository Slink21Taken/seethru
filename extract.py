from __future__ import annotations
from dotenv import load_dotenv
load_dotenv()
import json
import os
from dataclasses import dataclass, field
from typing import Literal

from groq import Groq

ClaimType = Literal["contract_address", "news_claim", "ambiguous", "none"]

MODEL = os.environ.get("GROQ_EXTRACTION_MODEL", "openai/gpt-oss-20b")

# PATCHED 2026-10-22: added explicit classification rules + a contrastive
# example pair for contract_address vs news_claim. The prior prompt listed
# both as bare enum options with no guidance on what separates them, and
# gave only one worked example (for ticker normalization, not claim_type).
# Confirmed root cause of real misclassified rows in sentinel.db: messages
# like "$Zhang Xue has reached 5x, market cap rising from $7.44K to
# $39.2K, volume from $4K to $35.5K" (a pump/call report -- ticker +
# market cap + volume, no literal on-chain address string) were coming
# back claim_type="news_claim" instead of "contract_address". Most likely
# cause: the model was treating "contains a literal address string" as
# the dividing line, defaulting anything without one to news_claim. That
# conflates claim_type with the separate contract_address FIELD, which is
# already nullable and meant to stay null when no address is given in the
# text -- retrieve.py/orchestrate.py key off claim_type for query routing
# (contract_address vs news_claim -> different retrieval windows, different
# tool dispatch) and off the contract_address field separately for whether
# DexScreener/Helius lookups are even possible. A pump call with no address
# literally in the text is still a MEMECOIN CALL for retrieval/scoring
# purposes, not a news story -- it should route the same way a call WITH
# an address does, just with contract_address=null (orchestrate.py already
# handles that: no address means DexScreener/Helius are skipped for that
# candidate, same as before; this patch does not change that behavior).
SYSTEM_PROMPT = """You extract structured signals from crypto/memecoin chat messages.

For EACH message in the input array, produce exactly one JSON object with this shape:
{
  "message_index": <int, matches input index>,
  "is_relevant": <bool, false if this is noise/chatter/reactions with no real claim>,
  "claim_type": "contract_address" | "news_claim" | "ambiguous" | "none",
  "ticker": <string or null, the token's base ticker/symbol with any trailing
    numeric suffix or decorative characters stripped, e.g. "CYBERTIGER43" -> "CYBERTIGER">,
  "contract_address": <string or null, exact address if present>,
  "chain": "solana" | "base" | "ethereum" | "other" | null,
  "confidence": <float 0.0-1.0>,
  "summary": <string, one plain-language sentence, empty string if not relevant>
}

How to choose claim_type -- this is about WHAT KIND OF CLAIM the message is
making, not whether a literal address string appears in the text:

- "contract_address": the message is about a SPECIFIC MEMECOIN/TOKEN itself --
  a new launch, a call to buy/ape, a price/market-cap/volume/multiplier update
  ("5x", "reached 115k mc"), a trending/gem alert, or any claim that would need
  checking against on-chain/market data (liquidity, mint authority, honeypot
  risk) to verify. Use this claim_type WHETHER OR NOT the message contains a
  literal contract address -- most caller-channel posts only give a ticker and
  a buy link, never the raw address, and that still belongs here. Only put the
  literal address string in the separate "contract_address" field if one is
  actually present in the text; otherwise leave that field null. A token being
  the subject of the message is what matters, not whether an address string
  happens to be present.
- "news_claim": the message is reporting an EVENT, STATEMENT, or FACT about
  the broader market/industry/a company/a person -- something you'd verify
  against news coverage (RSS/press), not against a token's on-chain data.
  Macro commentary, institutional holdings, regulatory/legal news, a person's
  public statement, an industry statistic. A news_claim can still mention a
  ticker (e.g. "El Salvador's Bitcoin holdings exceeded 7,800 BTC" -> ticker
  "BTC") -- what makes it news_claim is that the claim itself is about an
  event/fact, not about that token's price/market action.
- "ambiguous": genuinely could be read either way and you cannot tell from
  the text alone.
- "none": no extractable claim at all (pure reaction/chatter/noise).

Worked contrast (same topic, different claim_type):
- "$Zhang Xue has reached 5x, market cap rising from $7.44K to $39.2K,
  volume from $4K to $35.5K" -> claim_type "contract_address" (a token's own
  price/market-cap/volume action is being reported -- this is a call/pump
  update, not news, even though no address string appears; ticker "Zhang Xue",
  contract_address null).
- "El Salvador's Bitcoin holdings have exceeded 7,800 BTC" -> claim_type
  "news_claim" (a fact about an institution's holdings, not about BTC's own
  price/market action right now; ticker "BTC", contract_address null).

Rules:
- Return a JSON object: {"extractions": [ ... ]} with exactly one entry per input message, in the same order.
- If a message is just hype/reactions/noise with no extractable claim, set is_relevant=false, claim_type="none", and leave ticker/contract_address/chain null.
- Never invent a contract address or ticker that is not present in the text.
- confidence reflects how clearly the message states the claim, not how credible the claim is.
"""


@dataclass
class RawMessage:
    source: str
    timestamp: str
    text: str


@dataclass
class Extraction:
    message_index: int
    is_relevant: bool
    claim_type: ClaimType
    ticker: str | None
    contract_address: str | None
    chain: str | None
    confidence: float
    summary: str
    extraction_failed: bool = False


def _placeholder_failed_batch(messages: list[RawMessage]) -> list[Extraction]:
    """Used when both the initial call and the retry fail to parse cleanly."""
    return [
        Extraction(
            message_index=i,
            is_relevant=False,
            claim_type="none",
            ticker=None,
            contract_address=None,
            chain=None,
            confidence=0.0,
            summary="",
            extraction_failed=True,
        )
        for i in range(len(messages))
    ]


def _build_user_payload(messages: list[RawMessage]) -> str:
    numbered = [
        {"message_index": i, "source": m.source, "text": m.text}
        for i, m in enumerate(messages)
    ]
    return json.dumps({"messages": numbered}, ensure_ascii=False)


def _parse_and_validate(raw_content: str, expected_count: int) -> list[Extraction] | None:
    """Returns None if the output is malformed in any way — caller decides what to do next."""
    try:
        parsed = json.loads(raw_content)
        items = parsed["extractions"]
    except (json.JSONDecodeError, KeyError, TypeError):
        return None

    if not isinstance(items, list) or len(items) != expected_count:
        return None

    results: list[Extraction] = [None] * expected_count  # type: ignore
    seen_indices = set()
    try:
        for item in items:
            idx = item["message_index"]
            if idx in seen_indices or not (0 <= idx < expected_count):
                return None
            seen_indices.add(idx)
            results[idx] = Extraction(
                message_index=idx,
                is_relevant=bool(item["is_relevant"]),
                claim_type=item["claim_type"],
                ticker=item.get("ticker"),
                contract_address=item.get("contract_address"),
                chain=item.get("chain"),
                confidence=float(item["confidence"]),
                summary=item.get("summary", ""),
            )
    except (KeyError, TypeError, ValueError):
        return None

    if len(seen_indices) != expected_count:
        return None

    return results


def _call_groq(client: Groq, messages: list[RawMessage]) -> str:
    response = client.chat.completions.create(
        model=MODEL,
        response_format={"type": "json_object"},
        temperature=0,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": _build_user_payload(messages)},
        ],
    )
    return response.choices[0].message.content


def extract_batch(messages: list[RawMessage], client: Groq | None = None) -> list[Extraction]:
    """
    Main entry point. Always returns len(messages) items, in order.
    Retries once on malformed output; falls back to failure placeholders.
    """
    if not messages:
        return []

    client = client or Groq()  # picks up GROQ_API_KEY from env

    for attempt in range(2):  # initial try + one retry
        try:
            raw_content = _call_groq(client, messages)
        except Exception as e:
            # Network/rate-limit/API errors are NOT retried here — that's the
            # queue worker's job (backoff + requeue). This function only
            # retries on malformed-but-successful responses.
            raise

        parsed = _parse_and_validate(raw_content, expected_count=len(messages))
        if parsed is not None:
            return parsed
        # malformed — loop again for the single retry

    return _placeholder_failed_batch(messages)
