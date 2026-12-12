

from __future__ import annotations
from dotenv import load_dotenv
load_dotenv()
import json
import logging
import os
from dataclasses import dataclass
from typing import Literal

from groq import Groq

log = logging.getLogger("sentinel.intent")

Chain = Literal["solana", "base", "ethereum", "other"]

MODEL = os.environ.get("GROQ_INTENT_MODEL", "openai/gpt-oss-120b")

SYSTEM_PROMPT = """You parse a user's freeform request to a crypto-monitoring agent
into a structured intent object.

Return exactly this JSON shape:
{
  "wants_memecoins": <bool>,
  "wants_news": <bool>,
  "filters": {
    "chain": "solana" | "base" | "ethereum" | "other" | null,
    "min_confidence": <float 0.0-1.0, or null if not specified>,
    "time_window_hours": <int, or null if not specified>
  },
  "free_text_intent": <string, one plain-language sentence paraphrasing the request>
}

Rules:
- If the request is ambiguous or ONLY vaguely asks for "updates" / "what's going on" /
  similar with no clear signal toward one or the other, set BOTH wants_memecoins and
  wants_news to true rather than guessing narrow.
- Only set a filter field if the user actually specified it. Leave unspecified filters as null.
- "new launches", "gems", "plays", "potential" lean wants_memecoins=true.
- "news", "updates", "what's happening", "headlines" lean wants_news=true.
- Both can be true at once -- these are not mutually exclusive.
"""


@dataclass
class Intent:
    wants_memecoins: bool
    wants_news: bool
    chain: str | None
    min_confidence: float | None
    time_window_hours: int | None
    free_text_intent: str
    parse_failed: bool = False


def _fallback_intent(raw_text: str) -> Intent:
    """
    Used if the model call fails outright or returns unparseable JSON.
    Defaults to both-true per the ambiguity rule, so the pipeline still
    does something visible instead of stalling.
    """
    return Intent(
        wants_memecoins=True,
        wants_news=True,
        chain=None,
        min_confidence=None,
        time_window_hours=None,
        free_text_intent=raw_text.strip(),
        parse_failed=True,
    )


_VALID_CHAINS = {"solana", "base", "ethereum", "other"}


def _parse_and_validate(raw_content: str) -> Intent | None:
    """
    PATCHED (backend hardening pass): ``parsed.get("filters", {})`` returns
    None when the model emits ``"filters": null`` (a legal reading of "no
    filters"), and ``None.get(...)`` raised AttributeError -- which is not in
    the except list, so the whole /query request 500'd. Filters are now read
    defensively and every field is type-checked rather than trusted.
    """
    try:
        parsed = json.loads(raw_content)
        if not isinstance(parsed, dict):
            return None
        filters = parsed.get("filters")
        if not isinstance(filters, dict):
            filters = {}

        chain = filters.get("chain")
        chain = chain.strip().lower() if isinstance(chain, str) else None
        if chain not in _VALID_CHAINS:
            chain = None

        min_conf = filters.get("min_confidence")
        if isinstance(min_conf, bool) or not isinstance(min_conf, (int, float)):
            min_conf = None
        else:
            min_conf = max(0.0, min(1.0, float(min_conf)))

        window = filters.get("time_window_hours")
        if isinstance(window, bool) or not isinstance(window, (int, float)) or window <= 0:
            window = None
        else:
            window = int(window)

        free_text = parsed.get("free_text_intent", "")
        return Intent(
            wants_memecoins=bool(parsed["wants_memecoins"]),
            wants_news=bool(parsed["wants_news"]),
            chain=chain,
            min_confidence=min_conf,
            time_window_hours=window,
            free_text_intent=free_text if isinstance(free_text, str) else "",
        )
    except (json.JSONDecodeError, KeyError, TypeError, ValueError, AttributeError):
        return None


def parse_intent(user_message: str, client: Groq | None = None) -> Intent:
    """
    Main entry point. Always returns an Intent -- falls back to a
    both-true default on any failure rather than raising, since this
    sits directly in the user-facing path and should never hard-stop
    the pipeline over a parsing hiccup.

    PATCHED: client construction (which raises when GROQ_API_KEY is unset)
    used to sit outside the try block; every failure now degrades to the
    both-true fallback. Without an injected client the shared llm_client
    (timeouts + model fallback) is used.
    """
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user_message},
    ]
    try:
        if client is not None:
            response = client.chat.completions.create(
                model=MODEL,
                response_format={"type": "json_object"},
                temperature=0,
                messages=messages,
            )
            raw_content = response.choices[0].message.content
        else:
            from llm_client import chat
            raw_content, _model = chat(
                messages, models=[MODEL, "openai/gpt-oss-20b"],
                json_mode=True, temperature=0, max_tokens=600, timeout=12.0,
            )
    except Exception as e:
        log.warning("intent API call failed (%s), falling back to both-true default", type(e).__name__)
        return _fallback_intent(user_message)

    parsed = _parse_and_validate(raw_content)
    if parsed is None:
        log.warning("intent: malformed response, falling back to both-true default")
        return _fallback_intent(user_message)

    return parsed
