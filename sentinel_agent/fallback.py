"""
sentinel_agent/fallback.py -- the deterministic safety net.

When the LLM is unavailable (rate limit, outage, daily kill-switch -> llm_client.LLMUnavailable) before the agent has
collected anything, the run is delegated to the EXISTING deterministic pipeline (``app._events(q, "general")``): the same
candidate cards, stories, briefing and guarded summary the Ask box shows. The agent adds a ``fallback`` step in front and
``agent.mode = "fallback"`` on ``done`` (plus evidence rows built from the cards, so the UI still has citable chips).
"""
from __future__ import annotations

import time
from typing import Any, AsyncIterator

from . import adapters
from .adapters import RowSink
from .types import FinalAnswer, ToolOutcome

Event = tuple[str, dict]


async def run_fallback(run: Any, reason: str, code: str) -> AsyncIterator[Event]:
    """``run`` is the loop's AgentRun (used for the step counter, request, ledger and the final ``agent`` block)."""
    run.mode = "fallback"
    run.summary_source = "deterministic"
    yield run.step("router", "fallback", "ok",
                   summary=f"{reason} — used the deterministic pipeline", budget=run.snap())
    done: dict | None = None
    async for ev, data in adapters.legacy_events(run.req.query, run.request):
        if ev == "done":
            done = dict(data)
        else:
            yield (ev, data)
    if done is None:
        done = {"answer": "The request could not be completed.", "warnings": [], "candidates": [], "ok": False}

    candidates = [c for c in (done.get("candidates") or []) if isinstance(c, dict)]
    stories = done.get("stories") or []
    run.candidates = candidates
    sink = RowSink()
    for c in candidates:
        adapters.evidence_from_candidate(sink, c)
    window = (done.get("news_stats") or {}).get("window_hours") if isinstance(done.get("news_stats"), dict) else None
    for s in stories[:5]:
        if isinstance(s, dict):
            adapters.evidence_from_story(sink, s, window_hours=window)
    run.ledger.commit(ToolOutcome(ok=True, observation="", evidence=sink.rows))

    final = FinalAnswer(answer_md=str(done.get("answer") or ""), fallback=code)
    done["duration_ms"] = int((time.monotonic() - run.started) * 1000)
    done.setdefault("summary_source", "deterministic")
    done["agent"] = run.agent_block(mode="fallback", final=final, confidence=None, fallback_code=code)
    yield ("done", done)
