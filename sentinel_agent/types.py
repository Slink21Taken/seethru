"""
sentinel_agent/types.py -- the FROZEN contract shared by the agent loop, tools,
validators, claim checker, Bench and the frontend trace.

Additive changes only (new optional fields / new enum values). Stdlib only so
every other module can import it without pulling in FastAPI or Groq.

Design rules this contract encodes:
  * "LLM orchestrates, rules decide": the model plans and writes; risk scores,
    verification labels and claim verdicts always come from deterministic code
    and travel in ``ToolOutcome.ui`` / ``Evidence.data``, never in model prose.
  * Everything the model may cite is an ``Evidence`` row with a run-local id
    (E1, E2, ...). A final answer that cites an id that does not exist, or
    states a number that is in no evidence row, is rejected by the validators.
  * Observations handed to the model are compact (<= MAX_OBSERVATION_CHARS) and
    are wrapped as untrusted data by the loop.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

ROLES = ("planner", "verifier", "skeptic", "writer", "router")
PHASES = ("plan", "tool_start", "tool_end", "reflect", "answer", "fallback", "budget")
STATUSES = ("running", "ok", "error", "skipped")

MAX_OBSERVATION_CHARS = 1500     # what the LLM sees per tool result
MAX_EVIDENCE_TEXT_CHARS = 300    # one citable fact / headline
MAX_WHY_CHARS = 140              # the model's stated reason for a tool call (shown in the trace)


def _clip(text: str | None, limit: int) -> str:
    text = (text or "").strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


@dataclass(frozen=True)
class Evidence:
    """One citable fact collected during a run."""
    id: str                      # run-local: "E1", "E2", ...
    kind: str                    # "token_fact" | "news_story" | "market" | "claim_evidence" | ...
    source: str                  # tool name or outlet, e.g. "dexscreener", "Cointelegraph"
    text: str                    # compact statement the model may cite
    url: str | None = None       # http(s) only; sanitised by the producing tool
    data: dict = field(default_factory=dict)   # small structured facts (numbers) for number-grounding checks

    def to_dict(self) -> dict:
        out: dict[str, Any] = {"id": self.id, "kind": self.kind, "source": self.source,
                               "text": _clip(self.text, MAX_EVIDENCE_TEXT_CHARS)}
        if self.url:
            out["url"] = self.url
        if self.data:
            out["data"] = self.data
        return out


@dataclass
class ToolOutcome:
    """What a tool returns to the loop. Tools never raise: failures are ``ok=False`` outcomes."""
    ok: bool
    observation: str                                   # shown to the LLM (clipped in __post_init__)
    evidence: list[Evidence] = field(default_factory=list)
    ui: dict[str, Any] = field(default_factory=dict)   # payloads for existing SSE events: {"candidate": ..} / {"stories": .., "briefing": ..}
    subcalls: list[dict] = field(default_factory=list)  # [{"tool","status","ms"}] derived from candidate.events
    error: str | None = None                           # key-free, already sanitised
    ms: int = 0
    # ---- additive (agent-core, Dec 2026) ----
    summary: str = ""                                  # CODE-generated one-liner for the trace ("WIF risk 38 · BONK risk 2")
    meta: dict[str, Any] = field(default_factory=dict)  # loop bookkeeping: {"checked": [...], "news": bool, ...}

    def __post_init__(self) -> None:
        self.observation = _clip(self.observation, MAX_OBSERVATION_CHARS)


@dataclass
class Budget:
    """Hard limits for ONE agent run, sized for the Groq FREE tier.

    Verified by a live probe on 2026-12-06: 8,000 tokens/minute and 1,000
    requests/day per key, and gpt-oss-20b/120b emit ONE tool call per turn even
    when told to batch -- so tools take lists of queries (run concurrently in
    code) and a run must stay well under one minute's token allowance."""
    max_steps: int = 6              # LLM turns
    max_tool_calls: int = 8
    max_seconds: float = 45.0
    finalize_at_seconds: float = 35.0   # after this, stop planning and write the answer
    max_tokens: int = 6000

    steps: int = 0
    tool_calls: int = 0
    tokens: int = 0
    started: float = field(default_factory=time.monotonic)

    def elapsed(self) -> float:
        return time.monotonic() - self.started

    def exhausted(self) -> str | None:
        """Hard stop reason, or None. Checked before every LLM turn and tool call."""
        if self.elapsed() >= self.max_seconds:
            return "time"
        if self.steps >= self.max_steps:
            return "steps"
        if self.tool_calls >= self.max_tool_calls:
            return "tool_calls"
        if self.tokens >= self.max_tokens:
            return "tokens"
        return None

    def finalize_due(self) -> str | None:
        """Soft stop: stop planning and write the answer now (leaves room for the writer turn)."""
        if self.elapsed() >= self.finalize_at_seconds:
            return "time"
        if self.steps >= self.max_steps - 1:
            return "steps"
        if self.tokens >= int(self.max_tokens * 0.8):
            return "tokens"
        return None

    def snapshot(self) -> dict:
        return {
            "steps": self.steps, "max_steps": self.max_steps,
            "tool_calls": self.tool_calls, "max_tool_calls": self.max_tool_calls,
            "tokens": self.tokens, "max_tokens": self.max_tokens,
            "elapsed_ms": int(self.elapsed() * 1000), "max_ms": int(self.max_seconds * 1000),
        }


@dataclass
class StepEvent:
    """Payload of the additive ``agent_step`` SSE event (see API_CONTRACT.md §5)."""
    run_id: str
    seq: int
    role: str                       # one of ROLES
    phase: str                      # one of PHASES
    status: str                     # one of STATUSES
    tool: str | None = None
    call_id: str | None = None
    args: dict | None = None
    why: str | None = None
    summary: str | None = None      # CODE-generated one-liner (never model prose) so the trace can't be spoofed
    evidence: list[str] = field(default_factory=list)   # evidence ids produced / used
    ms: int | None = None
    attempts: int | None = None
    model: str | None = None
    subcalls: list[dict] = field(default_factory=list)
    budget: dict | None = None

    def to_dict(self) -> dict:
        out: dict[str, Any] = {"run_id": self.run_id, "seq": self.seq, "role": self.role,
                               "phase": self.phase, "status": self.status}
        for key in ("tool", "call_id", "args", "why", "summary", "ms", "attempts", "model", "budget"):
            value = getattr(self, key)
            if value is not None:
                out[key] = value
        if self.evidence:
            out["evidence"] = list(self.evidence)
        if self.subcalls:
            out["subcalls"] = list(self.subcalls)
        return out


@dataclass
class FinalAnswer:
    """The writer's validated output. ``claims`` are what the validators check against the ledger."""
    answer_md: str
    claims: list[dict] = field(default_factory=list)    # [{"text": str, "evidence_ids": [str, ...]}]
    suggestions: list[str] = field(default_factory=list)  # follow-up prompts shown as chips
    partial: bool = False                                # budget ran out before every step finished
    fallback: str | None = None                          # reason the deterministic path wrote this, if so
