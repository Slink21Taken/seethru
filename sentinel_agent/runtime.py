"""
sentinel_agent/runtime.py -- process-wide plumbing for agent runs.

  * env knobs (read at call time, so tests and operators can flip them live);
  * two dedicated thread pools, separate from asyncio's default executor so a burst of
    agent runs cannot starve the rest of the API: one runs tool calls / LLM calls, the other
    fans a tool's ``queries[]`` out concurrently (separate so a tool thread waiting on its
    own fan-out can never deadlock the pool it runs in);
  * ``run_blocking`` -- runs a function in the tool pool through ``contextvars.copy_context``
    so ``llm_client.track_usage()`` and friends follow the work into the worker thread;
  * ``AgentGate`` -- the global agent-run semaphore. Concurrent runs share the free tier's
    8,000 tokens/minute, so by default only ONE run executes at a time; others wait a bounded
    time and are then told to retry (HTTP 503 + Retry-After).
"""
from __future__ import annotations

import asyncio
import contextvars
import functools
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

TRUTHY = {"1", "true", "yes", "on"}


def env_int(name: str, default: int, lo: int = 1, hi: int = 1000) -> int:
    try:
        value = int(os.environ.get(name, "") or default)
    except ValueError:
        value = default
    return max(lo, min(hi, value))


def agent_enabled() -> bool:
    """SENTINEL_AGENT=1 turns the /agent/* endpoints on; otherwise they answer 404."""
    return os.environ.get("SENTINEL_AGENT", "").strip().lower() in TRUTHY


# ------------------------------------------------------------------- pools
_POOL_LOCK = threading.Lock()
_POOLS: dict[str, ThreadPoolExecutor] = {}


def _pool(name: str, workers: int) -> ThreadPoolExecutor:
    with _POOL_LOCK:
        pool = _POOLS.get(name)
        if pool is None:
            pool = _POOLS[name] = ThreadPoolExecutor(max_workers=workers, thread_name_prefix=f"sentinel-{name}")
        return pool


def tool_pool() -> ThreadPoolExecutor:
    return _pool("agent-tool", env_int("SENTINEL_AGENT_TOOL_WORKERS", 8, 2, 64))


def fan_pool() -> ThreadPoolExecutor:
    return _pool("agent-fan", env_int("SENTINEL_AGENT_FAN_WORKERS", 12, 2, 64))


async def run_blocking(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """Run ``fn`` in the dedicated tool pool, carrying the caller's contextvars along."""
    ctx = contextvars.copy_context()
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(tool_pool(), functools.partial(ctx.run, fn, *args, **kwargs))


def fan_out(fn: Callable[[Any], Any], items: list[Any]) -> list[tuple[bool, Any]]:
    """Blocking helper for use INSIDE a tool: run ``fn(item)`` for every item concurrently.
    Returns ``[(ok, value_or_exception)]`` in input order; never raises."""
    if not items:
        return []
    pool = fan_pool()
    futures = []
    for item in items:
        ctx = contextvars.copy_context()
        futures.append(pool.submit(ctx.run, fn, item))
    out: list[tuple[bool, Any]] = []
    for fut in futures:
        try:
            out.append((True, fut.result()))
        except Exception as exc:  # noqa: BLE001 - the caller turns this into an error outcome
            out.append((False, exc))
    return out


# --------------------------------------------------------------------- gate
class Permit:
    """One slot of the global agent-run limit. ``release`` is idempotent (called from both the
    stream generator's ``finally`` and a response background task, whichever runs first)."""

    def __init__(self, gate: "AgentGate") -> None:
        self._gate: AgentGate | None = gate

    def release(self) -> None:
        gate, self._gate = self._gate, None
        if gate is not None:
            gate._release()


class AgentGate:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._active = 0

    @staticmethod
    def limit() -> int:
        return env_int("SENTINEL_AGENT_CONCURRENCY", 1, 1, 4)

    @property
    def active(self) -> int:
        return self._active

    def try_acquire(self) -> Permit | None:
        with self._lock:
            if self._active >= self.limit():
                return None
            self._active += 1
            return Permit(self)

    def _release(self) -> None:
        with self._lock:
            self._active = max(0, self._active - 1)

    async def acquire(self, wait_seconds: float, is_gone: Callable[[], Any] | None = None) -> Permit | None:
        """Wait up to ``wait_seconds`` for a slot. ``is_gone`` (async) lets a caller whose client left stop waiting."""
        deadline = time.monotonic() + max(0.0, wait_seconds)
        while True:
            permit = self.try_acquire()
            if permit is not None:
                return permit
            if time.monotonic() >= deadline:
                return None
            if is_gone is not None:
                try:
                    await is_gone()
                except Exception:  # noqa: BLE001 - ClientGone: stop waiting, let the caller drop the request
                    raise
            await asyncio.sleep(0.05)


GATE = AgentGate()
QUEUE_WAIT_SECONDS = 15.0     # how long a second run waits for the first before answering "busy"
RETRY_AFTER_SECONDS = 8
