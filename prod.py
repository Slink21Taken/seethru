"""
prod.py -- production guard rails for the public deployment (Render).

Everything here is env-driven. With SENTINEL_ENV unset (dev, and the whole
offline test-suite) it is permissive and the rate limiter is OFF, so nothing
changes locally. With SENTINEL_ENV=prod it:

  * locks CORS to ALLOWED_ORIGINS (+ optional ALLOWED_ORIGIN_REGEX for Vercel
    preview URLs) instead of "*";
  * rate-limits per client IP on the expensive routes (they fan out to Groq,
    Birdeye, Helius, ~76 news feeds ... on free-tier quotas an anonymous caller
    could otherwise exhaust);
  * caps concurrent expensive requests globally and per IP;
  * hides /feed (it republishes third-party Telegram text) and ignores the
    public `refresh=true` cache-bypass unless X-Admin-Token matches ADMIN_TOKEN;
  * gives every request an X-Request-ID and logs ONE json line per request
    WITHOUT the query string (queries can contain wallet addresses);
  * adds GET /ready (readiness + memory) next to the plain /health liveness.

Client IP: run uvicorn with `--proxy-headers --forwarded-allow-ips='*'` so
scope["client"] is already the real client behind the host's proxy. We never
parse X-Forwarded-For ourselves (spoofable).

Rate-limited SSE endpoints (GET .../stream, used by EventSource, which cannot
read an HTTP status) answer 200 with `event: error` + `event: done` frames so
the UI can show a friendly message; every other route answers 429/503.
"""
from __future__ import annotations

import asyncio
import hmac
import json
import logging
import os
import threading
import time
import uuid
from urllib.parse import parse_qsl, urlencode

log = logging.getLogger("sentinel.prod")
access_log = logging.getLogger("sentinel.access")

_STARTED = time.time()

# Paths that never cost third-party quota.
_EXEMPT = {"/health", "/ready", "/sources", "/market", "/"}
# A turned-away page tries again by itself after this long (frontend/src/api.js).
BUSY_RETRY_SECONDS = 3
# Hidden entirely in prod.
_DISABLED_IN_PROD = {"/feed"}


def is_prod() -> bool:
    return os.environ.get("SENTINEL_ENV", "dev").strip().lower() == "prod"


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, "") or default)
    except ValueError:
        return default


def _env_flag(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def rate_limit_enabled() -> bool:
    return _env_flag("RATE_LIMIT_ENABLED", is_prod())


# --------------------------------------------------------------------- CORS
def cors_kwargs() -> dict:
    """Keyword args for CORSMiddleware. Wide open in dev, locked down in prod."""
    if not is_prod():
        return {"allow_origins": ["*"], "allow_methods": ["*"], "allow_headers": ["*"]}
    origins = [o.strip().rstrip("/") for o in os.environ.get("ALLOWED_ORIGINS", "").split(",") if o.strip()]
    regex = os.environ.get("ALLOWED_ORIGIN_REGEX", "").strip() or None
    if not origins and not regex:
        log.warning("SENTINEL_ENV=prod but ALLOWED_ORIGINS is empty: browsers on other origins will be blocked")
    return {
        "allow_origins": origins,
        "allow_origin_regex": regex,
        "allow_methods": ["GET", "POST", "OPTIONS"],
        "allow_headers": ["Content-Type", "Accept", "X-Admin-Token", "X-Watch-Key"],
        "allow_credentials": False,
    }


def docs_kwargs() -> dict:
    """Swagger/ReDoc/OpenAPI are an unnecessary public surface in prod."""
    if is_prod():
        return {"docs_url": None, "redoc_url": None, "openapi_url": None}
    return {}


# ----------------------------------------------------------- classification
def classify(path: str, method: str = "GET") -> str | None:
    """'agent' (strictest), 'expensive', or None (not limited)."""
    if path == "/watch" or path.startswith("/watch/"):
        return "expensive" if method == "POST" else None      # reading a list is one local query; adding a token runs a scan
    if path in _EXEMPT:
        return None
    if path.startswith(("/agent/", "/claims/")):
        return "agent"
    if path.startswith(("/scan/", "/query", "/news/briefing", "/news/context")):
        return "expensive"
    return None


def _sse(event: str, data: dict) -> bytes:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n".encode()


async def _respond_json(send, status: int, body: dict, extra: list | None = None) -> None:
    raw = json.dumps(body).encode()
    headers = [(b"content-type", b"application/json"), (b"content-length", str(len(raw)).encode())]
    headers += extra or []
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": raw})


async def _respond_sse_error(send, step: str, message: str, retry_after: int, extra: list | None = None) -> None:
    raw = _sse("error", {"step": step, "message": message, "retry_after": retry_after}) + _sse(
        "done", {"ok": False, "answer": message, "warnings": [message], "candidates": []})
    headers = [(b"content-type", b"text/event-stream"), (b"cache-control", b"no-cache"),
               (b"retry-after", str(retry_after).encode()), (b"content-length", str(len(raw)).encode())]
    headers += extra or []
    await send({"type": "http.response.start", "status": 200, "headers": headers})
    await send({"type": "http.response.body", "body": raw})


# ---------------------------------------------------------------- middleware
class GuardMiddleware:
    """Pure-ASGI (BaseHTTPMiddleware can interfere with streaming/disconnects)."""

    def __init__(self, app) -> None:
        self.app = app
        self._buckets: dict[tuple[str, str], tuple[float, float]] = {}
        self._inflight_total = 0
        self._inflight_ip: dict[str, int] = {}
        self._lock = threading.Lock()

    # token bucket: returns 0.0 if allowed, else seconds until a token is free
    def _take(self, key: tuple[str, str], per_min: int) -> float:
        now = time.monotonic()
        cap = max(3.0, per_min / 2.0)
        rate = max(per_min, 1) / 60.0
        with self._lock:
            tokens, last = self._buckets.get(key, (cap, now))
            tokens = min(cap, tokens + (now - last) * rate)
            if tokens >= 1.0:
                self._buckets[key] = (tokens - 1.0, now)
                allowed = 0.0
            else:
                self._buckets[key] = (tokens, now)
                allowed = (1.0 - tokens) / rate
            if len(self._buckets) > 5000:  # prune idle buckets
                cutoff = now - 600
                self._buckets = {k: v for k, v in self._buckets.items() if v[1] > cutoff}
            return allowed

    def _give_back(self, key: tuple[str, str]) -> None:
        """Undo one _take: a request refused as "busy" did no work, and the page will ask again."""
        with self._lock:
            if key in self._buckets:
                tokens, last = self._buckets[key]
                self._buckets[key] = (tokens + 1.0, last)     # _take caps it

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        started = time.monotonic()
        rid = uuid.uuid4().hex[:12]
        path = scope.get("path", "")
        method = scope.get("method", "GET")
        client = scope.get("client")
        ip = client[0] if client else "unknown"
        status_holder = {"status": 0}
        prod = is_prod()
        rid_header = [(b"x-request-id", rid.encode())]

        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                status_holder["status"] = message["status"]
                message = dict(message)
                message["headers"] = list(message.get("headers", [])) + rid_header
            await send(message)

        async def log_line(note: str = "") -> None:
            if prod or _env_flag("SENTINEL_ACCESS_LOG", False):
                access_log.info(json.dumps({
                    "rid": rid, "ip": ip, "method": method, "path": path,  # path only: never the query string
                    "status": status_holder["status"], "ms": int((time.monotonic() - started) * 1000),
                    **({"note": note} if note else {}),
                }))

        # --- routes hidden in prod
        if prod and path in _DISABLED_IN_PROD:
            await _respond_json(send_wrapper, 404, {"detail": "Not Found"})
            await log_line("disabled")
            return

        # --- ignore the public cache-bypass unless an admin token matches
        if prod and b"refresh" in scope.get("query_string", b""):
            token = os.environ.get("ADMIN_TOKEN", "")
            supplied = dict(scope.get("headers", [])).get(b"x-admin-token", b"").decode("latin-1")
            if not (token and hmac.compare_digest(token, supplied)):
                pairs = [(k, v) for k, v in parse_qsl(scope["query_string"].decode("latin-1"), keep_blank_values=True)
                         if k != "refresh"]
                scope = dict(scope)
                scope["query_string"] = urlencode(pairs).encode()

        cls = classify(path, method)
        if cls is None or not rate_limit_enabled():
            try:
                await self.app(scope, receive, send_wrapper)
            finally:
                await log_line()
            return

        is_sse = method == "GET" and path.endswith("/stream")
        per_min = _env_int("RATE_LIMIT_AGENT_PER_MIN", 8) if cls == "agent" else _env_int("RATE_LIMIT_EXPENSIVE_PER_MIN", 20)

        wait = self._take((ip, cls), per_min)
        if wait > 0:
            retry = max(1, int(wait + 0.999))
            msg = f"Too many requests. Please wait about {retry}s and try again."
            if is_sse:
                await _respond_sse_error(send_wrapper, "rate_limit", msg, retry)
            else:
                await _respond_json(send_wrapper, 429, {"detail": msg, "retry_after": retry},
                                    [(b"retry-after", str(retry).encode())])
            await log_line("rate_limited")
            return

        max_total = _env_int("MAX_CONCURRENT_EXPENSIVE", 12)
        max_ip = _env_int("MAX_CONCURRENT_PER_IP", 3)
        with self._lock:
            busy = self._inflight_total >= max_total or self._inflight_ip.get(ip, 0) >= max_ip
            if not busy:
                self._inflight_total += 1
                self._inflight_ip[ip] = self._inflight_ip.get(ip, 0) + 1
        if busy:
            self._give_back((ip, cls))
            msg = "The server is busy with other requests. Please retry in a few seconds."
            if is_sse:
                await _respond_sse_error(send_wrapper, "busy", msg, BUSY_RETRY_SECONDS)
            else:
                await _respond_json(send_wrapper, 503, {"detail": msg, "retry_after": BUSY_RETRY_SECONDS},
                                    [(b"retry-after", str(BUSY_RETRY_SECONDS).encode())])
            await log_line("busy")
            return

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            with self._lock:
                self._inflight_total = max(0, self._inflight_total - 1)
                left = self._inflight_ip.get(ip, 1) - 1
                if left <= 0:
                    self._inflight_ip.pop(ip, None)
                else:
                    self._inflight_ip[ip] = left
            await log_line()


# --------------------------------------------------------------------- /ready
def _rss_mb() -> float | None:
    try:
        with open("/proc/self/status") as fh:
            for line in fh:
                if line.startswith("VmRSS:"):
                    return round(int(line.split()[1]) / 1024.0, 1)
    except OSError:
        pass
    return None


async def ready() -> dict:
    """Readiness: the service is up and tells you what it is degraded on.
    Never fails just because a free-tier provider is missing -- Seethru is
    designed to degrade to its deterministic pipeline."""
    llm_keys = bool(os.environ.get("GROQ_API_KEYS") or os.environ.get("GROQ_API_KEY"))
    sources = None
    try:
        import news_aggregator
        rows = news_aggregator.list_sources()
        sources = sum(1 for r in rows if r.get("enabled"))
    except Exception:  # noqa: BLE001
        pass
    providers = {name: bool(os.environ.get(name)) for name in ("HELIUS_API_KEY", "BIRDEYE_API_KEY", "SOLSCAN_API_KEY")}
    try:
        import goplus
        goplus_auth = await asyncio.to_thread(goplus.auth_status)   # signs in at most once a minute when it fails
    except Exception:  # noqa: BLE001
        goplus_auth = "unknown"
    try:
        goplus_refused = goplus.refused_endpoints()
    except Exception:  # noqa: BLE001
        goplus_refused = {}
    degraded = [n for n, ok in {"llm": llm_keys, "news_sources": bool(sources), **{k.lower(): v for k, v in providers.items()},
                                "goplus": goplus_auth == "token", "goplus_token_refused": not goplus_refused}.items() if not ok]
    return {
        "status": "ok",
        "degraded": degraded,
        "goplus": goplus_auth,
        **({"goplus_refused": goplus_refused} if goplus_refused else {}),   # endpoint -> GoPlus's answer to the paid token
        "env": "prod" if is_prod() else "dev",
        "uptime_s": int(time.time() - _STARTED),
        "rss_mb": _rss_mb(),
        "news_sources_enabled": sources,
        "commit": (os.environ.get("RENDER_GIT_COMMIT") or os.environ.get("RAILWAY_GIT_COMMIT_SHA") or "")[:8] or None,
    }


def install(app) -> None:
    """Add the guard middleware and /ready. Call BEFORE adding CORSMiddleware so
    CORS stays outermost (otherwise 429 responses lose their CORS headers and
    browsers hide the error)."""
    app.add_middleware(GuardMiddleware)
    app.add_api_route("/ready", ready, methods=["GET"], include_in_schema=False)
