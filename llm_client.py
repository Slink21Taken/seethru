"""
llm_client.py -- the single place Sentinel talks to Groq.

Verified against the project's free-tier key on 2026-12-06 (models.list +
one tiny JSON-mode call each): ``openai/gpt-oss-120b``, ``openai/gpt-oss-20b``
and ``qwen/qwen3.8-27b`` are all callable; the older ``llama-3.3-70b``
family is no longer served. The default chain therefore tries the strongest
model first and degrades to the smaller ones on a 429 / 5xx / timeout /
empty answer. Override with ``GROQ_MODELS`` (comma separated) if the
catalogue changes -- no code edit needed.

Every call has a timeout, never retries inside the SDK (we own the fallback
policy), and raises ``LLMUnavailable`` with a key-free message when every
model fails, so callers can fall back to a deterministic answer.

Two entry points:
  * ``chat``        -- plain / JSON-mode text completion (briefing, synthesis...).
  * ``chat_tools``  -- one turn of native tool calling for the agent loop. It
                       returns an ``LLMTurn`` and NEVER executes anything.

Token accounting: every successful call adds ``resp.usage`` to (a) the active
``track_usage()`` context, so the agent loop can enforce a per-run token
budget, and (b) a process-wide daily counter. If ``LLM_DAILY_TOKEN_BUDGET`` is
set (>0) and the day's total reaches it, further calls raise ``LLMUnavailable``
-- callers then run their deterministic fallback. That is the production
kill-switch that keeps a public demo inside the free-tier quota.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Iterator

from dotenv import load_dotenv

load_dotenv()

log = logging.getLogger("sentinel.llm")

DEFAULT_MODELS = ["openai/gpt-oss-120b", "openai/gpt-oss-20b", "qwen/qwen3.8-27b"]
DEFAULT_TIMEOUT_SECONDS = 25.0


class LLMUnavailable(RuntimeError):
    """Every configured model failed (rate limit, outage, bad key, empty output, budget spent)."""


def configured_models(env_var: str = "GROQ_MODELS", default: list[str] | None = None) -> list[str]:
    raw = os.environ.get(env_var, "")
    models = [m.strip() for m in raw.split(",") if m.strip()]
    return models or list(default or DEFAULT_MODELS)


_client = None
_client_lock = threading.Lock()


def _get_client():
    global _client
    with _client_lock:
        if _client is None:
            from groq import Groq  # imported lazily so tests / no-key envs import cleanly
            _client = Groq(max_retries=0, timeout=DEFAULT_TIMEOUT_SECONDS)
        return _client


# --------------------------------------------------------------- token accounting
@dataclass
class RunUsage:
    """Tokens and calls spent inside one ``track_usage()`` block."""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    calls: int = 0


_USAGE: ContextVar[RunUsage | None] = ContextVar("sentinel_llm_usage", default=None)
_DAILY_LOCK = threading.Lock()
_DAILY: dict[str, Any] = {"day": None, "tokens": 0, "calls": 0}


@contextmanager
def track_usage() -> Iterator[RunUsage]:
    """Collect token usage of every LLM call made in this context.

    ContextVars follow ``asyncio.to_thread`` automatically; for a bare
    ``ThreadPoolExecutor`` run the work through ``contextvars.copy_context().run``.
    """
    usage = RunUsage()
    token = _USAGE.set(usage)
    try:
        yield usage
    finally:
        _USAGE.reset(token)


def _today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def daily_budget() -> int:
    try:
        return max(0, int(os.environ.get("LLM_DAILY_TOKEN_BUDGET", "") or 0))
    except ValueError:
        return 0


def budget_status() -> dict:
    """Snapshot for /ready and the agent UI: tokens used today vs the configured budget (0 = unlimited)."""
    with _DAILY_LOCK:
        if _DAILY["day"] != _today():
            return {"day": _today(), "tokens_used": 0, "calls": 0, "budget": daily_budget(), "exhausted": False}
        used, calls = int(_DAILY["tokens"]), int(_DAILY["calls"])
    budget = daily_budget()
    return {"day": _DAILY["day"], "tokens_used": used, "calls": calls, "budget": budget,
            "exhausted": bool(budget and used >= budget)}


def reset_daily_usage() -> None:
    """Test helper."""
    with _DAILY_LOCK:
        _DAILY.update({"day": None, "tokens": 0, "calls": 0})


def _check_budget() -> None:
    if budget_status()["exhausted"]:
        raise LLMUnavailable("daily LLM token budget exhausted")


def _record_usage(resp: Any) -> None:
    usage = getattr(resp, "usage", None)
    prompt = int(getattr(usage, "prompt_tokens", 0) or 0)
    completion = int(getattr(usage, "completion_tokens", 0) or 0)
    total = int(getattr(usage, "total_tokens", 0) or (prompt + completion))
    run = _USAGE.get()
    if run is not None:
        run.prompt_tokens += prompt
        run.completion_tokens += completion
        run.total_tokens += total
        run.calls += 1
    with _DAILY_LOCK:
        if _DAILY["day"] != _today():
            _DAILY.update({"day": _today(), "tokens": 0, "calls": 0})
        _DAILY["tokens"] += total
        _DAILY["calls"] += 1


# ------------------------------------------------------------------- plain chat
def chat(
    messages: list[dict],
    *,
    models: list[str] | None = None,
    json_mode: bool = False,
    max_tokens: int = 1500,
    temperature: float = 0.2,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> tuple[str, str]:
    """
    Returns (text, model_used). Tries each model in order; raises
    LLMUnavailable if none produced non-empty output.
    """
    models = models or configured_models()
    failures: list[str] = []
    _check_budget()
    try:
        client = _get_client()
    except Exception as exc:  # missing/invalid key at construction time
        log.warning("groq client unavailable: %s", type(exc).__name__)
        raise LLMUnavailable("LLM client not configured") from None

    for model in models:
        started = time.monotonic()
        kwargs: dict = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_completion_tokens": max_tokens,
        }
        if json_mode:
            kwargs["response_format"] = {"type": "json_object"}
        if "gpt-oss" in model:
            # Reasoning tokens count against both latency and the free-tier
            # tokens-per-minute budget; the summaries here do not need them.
            kwargs["reasoning_effort"] = "low"
        try:
            resp = client.with_options(timeout=timeout).chat.completions.create(**kwargs)
            _record_usage(resp)
            text = (resp.choices[0].message.content or "").strip()
            if not text:
                failures.append(f"{model}: empty output")
                continue
            log.info("llm ok model=%s %.2fs", model, time.monotonic() - started)
            return text, model
        except Exception as exc:  # noqa: BLE001
            status = getattr(exc, "status_code", None)
            failures.append(f"{model}: {type(exc).__name__}{f' {status}' if status else ''}")
            log.warning("llm model=%s failed: %s%s", model, type(exc).__name__, f" {status}" if status else "")
            continue

    raise LLMUnavailable("all models failed: " + "; ".join(failures))


# ------------------------------------------------------------- native tool calling
@dataclass
class ToolCall:
    id: str
    name: str                                  # cleaned (Harmony / "functions." residue removed)
    arguments: dict = field(default_factory=dict)
    raw_arguments: str = "{}"                  # exactly what the model sent, echoed back in the transcript
    args_error: str | None = None              # set when the arguments were not a JSON object


@dataclass
class LLMTurn:
    """One assistant turn. ``tool_calls`` empty => the model answered in plain text."""
    content: str
    tool_calls: list[ToolCall]
    model: str
    finish_reason: str | None = None
    prompt_tokens: int = 0
    completion_tokens: int = 0


_NAME_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_\-]*")


def clean_tool_name(raw: str | None) -> str:
    """gpt-oss sometimes emits ``functions.check_token`` or ``check_token<|channel|>commentary``.
    Strip exactly those residues. Other dotted names (``browser.search``, ``python``) are left
    unmapped so the caller's allowlist rejects them instead of us guessing."""
    name = (raw or "").strip().split("<|")[0].strip()
    name = re.sub(r"^functions\.", "", name)
    m = _NAME_RE.fullmatch(name)
    return m.group(0) if m else name


def _parse_arguments(raw: Any) -> tuple[dict, str, str | None]:
    """-> (parsed dict, raw string, error). Arguments arrive as a JSON *string* from Groq."""
    if isinstance(raw, dict):
        return raw, json.dumps(raw), None
    text = raw if isinstance(raw, str) else ("{}" if raw is None else str(raw))
    if not text.strip():
        return {}, "{}", None
    try:
        parsed = json.loads(text)
    except (ValueError, TypeError):
        return {}, text, "arguments are not valid JSON"
    if not isinstance(parsed, dict):
        return {}, text, "arguments must be a JSON object"
    return parsed, text, None


def chat_tools(
    messages: list[dict],
    tools: list[dict],
    *,
    models: list[str] | None = None,
    tool_choice: str = "auto",
    max_tokens: int = 700,
    temperature: float = 0.0,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    parallel_tool_calls: bool | None = None,
) -> LLMTurn:
    """One turn of tool calling. Tries each model in order; a model that raises
    (429, 5xx, timeout, Groq's 400 ``tool_use_failed``) or returns neither text nor a
    tool call is skipped. Raises LLMUnavailable if none produced a usable turn.

    JSON mode cannot be combined with tools on Groq, so none is offered here.
    ``tools`` uses the OpenAI function schema:
    ``[{"type": "function", "function": {"name", "description", "parameters"}}]``.
    """
    models = models or configured_models()
    failures: list[str] = []
    _check_budget()
    try:
        client = _get_client()
    except Exception as exc:  # noqa: BLE001
        log.warning("groq client unavailable: %s", type(exc).__name__)
        raise LLMUnavailable("LLM client not configured") from None

    for model in models:
        started = time.monotonic()
        kwargs: dict = {
            "model": model,
            "messages": messages,
            "tools": tools,
            "tool_choice": tool_choice,
            "temperature": temperature,
            "max_completion_tokens": max_tokens,
        }
        if parallel_tool_calls is not None:
            kwargs["parallel_tool_calls"] = parallel_tool_calls
        if "gpt-oss" in model:
            kwargs["reasoning_effort"] = "low"
        try:
            resp = client.with_options(timeout=timeout).chat.completions.create(**kwargs)
            _record_usage(resp)
            choice = resp.choices[0]
            msg = choice.message
            finish = getattr(choice, "finish_reason", None)
            calls: list[ToolCall] = []
            for i, tc in enumerate(getattr(msg, "tool_calls", None) or []):
                fn = getattr(tc, "function", None)
                args, raw_args, err = _parse_arguments(getattr(fn, "arguments", None))
                calls.append(ToolCall(
                    id=str(getattr(tc, "id", None) or f"call_{i}"),
                    name=clean_tool_name(getattr(fn, "name", "")),
                    arguments=args, raw_arguments=raw_args, args_error=err,
                ))
            text = (getattr(msg, "content", None) or "").strip()
            if finish == "length" and calls:
                failures.append(f"{model}: truncated tool call")
                continue
            if not text and not calls:
                failures.append(f"{model}: empty turn")
                continue
            usage = getattr(resp, "usage", None)
            log.info("llm tools ok model=%s calls=%d %.2fs", model, len(calls), time.monotonic() - started)
            return LLMTurn(
                content=text, tool_calls=calls, model=model, finish_reason=finish,
                prompt_tokens=int(getattr(usage, "prompt_tokens", 0) or 0),
                completion_tokens=int(getattr(usage, "completion_tokens", 0) or 0),
            )
        except Exception as exc:  # noqa: BLE001
            status = getattr(exc, "status_code", None)
            code = "tool_use_failed" if "tool_use_failed" in str(exc) else ""
            failures.append(f"{model}: {type(exc).__name__}{f' {status}' if status else ''}{f' {code}' if code else ''}")
            log.warning("llm tools model=%s failed: %s%s %s", model, type(exc).__name__,
                        f" {status}" if status else "", code)
            continue

    raise LLMUnavailable("all models failed: " + "; ".join(failures))


def assistant_message(turn: LLMTurn) -> dict:
    """The assistant message to append to the transcript before sending tool results.
    Echoes tool_calls with their ids (required by the API); never echoes model reasoning."""
    msg: dict = {"role": "assistant", "content": turn.content or None}
    if turn.tool_calls:
        msg["tool_calls"] = [
            {"id": tc.id, "type": "function", "function": {"name": tc.name, "arguments": tc.raw_arguments or "{}"}}
            for tc in turn.tool_calls
        ]
    return msg


def tool_message(call_id: str, content: str) -> dict:
    """A tool result for ``call_id``. Callers must wrap untrusted text before passing it in."""
    return {"role": "tool", "tool_call_id": call_id, "content": content}
