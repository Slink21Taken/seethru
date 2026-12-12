"""
sentinel_agent/api.py -- HTTP surface of the agent (API_CONTRACT.md section 5).

  GET  /agent/tools   -> {"tools": [{name, description, args_schema}], "limits": {...}}
  POST /agent/stream  -> SSE over POST (read with fetch + a stream reader). Body: schemas.AgentRequest.

Both answer 404 unless SENTINEL_AGENT=1 (so the UI can detect the capability). At most SENTINEL_AGENT_CONCURRENCY
(default 1) runs execute at once, because concurrent runs share the free tier's 8,000 tokens/minute; a second request
waits up to 15 s and is then answered 503 + Retry-After. Identical queries are served from a 5-minute cache.
"""
from __future__ import annotations

import logging

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from starlette.background import BackgroundTask

from safety import public_error

from . import adapters, loop, runtime, tools
from .schemas import AgentRequest

log = logging.getLogger("sentinel.agent.api")
router = APIRouter()


def _not_found() -> JSONResponse:
    return JSONResponse(status_code=404, content={"detail": "Not Found"})


@router.get("/agent/tools", include_in_schema=False)
async def agent_tools():
    if not runtime.agent_enabled():
        return _not_found()
    b = loop.make_budget()
    return {
        "tools": tools.describe(),
        "limits": {"max_steps": b.max_steps, "max_tool_calls": b.max_tool_calls, "max_seconds": b.max_seconds,
                   "max_tokens": b.max_tokens},
        "models": {"planner": loop.planner_models(), "writer": loop.writer_models()},
        "concurrency": runtime.AgentGate.limit(),
        "cache_ttl_s": loop.CACHE_TTL_SECONDS,
    }


def _fatal_done() -> dict:
    msg = public_error("stream")
    return {"answer": msg, "warnings": [], "candidates": [], "agent": {
        "mode": "fallback", "answer_md": msg, "claims": [], "suggestions": [], "steps": 0, "tools_used": [], "evidence": [],
        "confidence": None, "entities": [], "budget": {}, "partial": True, "fallback": "internal_error"}}


@router.post("/agent/stream", include_in_schema=False)
async def agent_stream(req: AgentRequest, request: Request):
    if not runtime.agent_enabled():
        return _not_found()

    cached = loop.cache_lookup(req)
    if cached is not None:
        return StreamingResponse(
            adapters.sse_from_events(loop.replay_cached(cached, req, request), final_error_step="agent", fatal_done=_fatal_done()),
            media_type="text/event-stream", headers=adapters.sse_headers())

    try:
        permit = await runtime.GATE.acquire(runtime.QUEUE_WAIT_SECONDS, is_gone=lambda: adapters.check_disconnected(request))
    except adapters.client_gone_exception():
        return Response(status_code=204)               # the caller left while queued: nothing to run
    if permit is None:
        retry = runtime.RETRY_AFTER_SECONDS
        return JSONResponse(status_code=503, content={"detail": "The agent is busy with another run. Please retry shortly.",
                                                      "retry_after": retry}, headers={"Retry-After": str(retry)})

    async def stream():
        try:
            async for frame in adapters.sse_from_events(loop.run_agent(req, request), final_error_step="agent",
                                                        fatal_done=_fatal_done()):
                yield frame
        finally:
            permit.release()

    # The background task releases the slot even if the response generator is never iterated (client gone early).
    return StreamingResponse(stream(), media_type="text/event-stream", headers=adapters.sse_headers(),
                             background=BackgroundTask(permit.release))
