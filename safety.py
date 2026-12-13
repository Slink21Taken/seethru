"""
safety.py -- error sanitization, secret redaction, and input cleaning.

Backend-wide rules this module enforces:
  * Raw exception strings never reach a client. ``requests``/``httpx``
    exception messages embed the full request URL, and several of our
    providers authenticate via the query string (Helius: ``?api-key=...``),
    so ``str(exc)`` is a key leak waiting to happen.
  * Logs are redacted too: ``install_log_redaction()`` attaches a filter that
    scrubs known secret values and ``api-key=...``-style fragments.
  * User query text is normalised (control / zero-width characters removed,
    length-capped) before it touches the pipeline.
"""

from __future__ import annotations

import logging
import os
import re
import unicodedata

MAX_QUERY_CHARS = 500

_SECRET_ENV_NAMES = (
    "GROQ_API_KEY", "HELIUS_API_KEY", "BIRDEYE_API_KEY", "SOLSCAN_API_KEY",
    "TELEGRAM_API_HASH", "COINGECKO_API_KEY", "TELEGRAM_BOT_TOKEN", "ADMIN_TOKEN",
    "GOPLUS_APP_KEY", "GOPLUS_SECRET", "GOPLUS_APP_SECRET",
)

_REDACT_PATTERNS = [
    re.compile(r"(?i)(api[-_]?key|apikey|token|secret|authorization|x-api-key)(=|:\s*)[^&\s\"',;]+"),
    re.compile(r"gsk_[A-Za-z0-9]{10,}"),
    re.compile(r"(?i)bearer\s+[A-Za-z0-9._\-]{10,}"),
]


def _secret_values() -> list[str]:
    vals = []
    for name in _SECRET_ENV_NAMES:
        v = os.environ.get(name)
        if v and len(v) >= 8:
            vals.append(v)
    return vals


def redact(text: object) -> str:
    """Scrub secrets out of arbitrary text (used on log records)."""
    s = str(text)
    for v in _secret_values():
        s = s.replace(v, "[redacted]")
    for pat in _REDACT_PATTERNS:
        s = pat.sub(lambda m: (m.group(1) + m.group(2) + "[redacted]") if m.lastindex and m.lastindex >= 2 else "[redacted]", s)
    return s


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:  # pragma: no cover - trivial
        try:
            record.msg = redact(record.getMessage())
            record.args = ()
            if record.exc_info and not record.exc_text:
                # Tracebacks quote request URLs (api-key=...) too.
                record.exc_text = redact(logging.Formatter().formatException(record.exc_info))
        except Exception:
            pass
        return True


_logging_ready = False


def install_log_redaction(level: int = logging.INFO) -> None:
    """Idempotent: configure root logging once, with secret redaction."""
    global _logging_ready
    if _logging_ready:
        return
    root = logging.getLogger()
    if not root.handlers:
        logging.basicConfig(level=level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    for h in root.handlers:
        h.addFilter(RedactingFilter())
    # httpx/urllib3 log full request URLs at INFO (includes ?api-key=...).
    for noisy in ("httpx", "httpcore", "urllib3", "groq._base_client"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    _logging_ready = True


class SafeError(ValueError):
    """An exception whose message is authored by us and safe to show clients."""


def safe_error_message(exc: BaseException | None) -> str:
    """
    Short, key-free description of an exception, suitable for the
    ``error`` field of a tool result or an SSE event. Never includes
    ``str(exc)`` (which may contain URLs with credentials).
    """
    if exc is None:
        return "unknown error"
    if isinstance(exc, SafeError):
        return str(exc)
    name = type(exc).__name__
    low = name.lower()

    status = getattr(getattr(exc, "response", None), "status_code", None)
    if status is None:
        status = getattr(exc, "status_code", None)
    if isinstance(status, int):
        if status == 429:
            return "rate limited (HTTP 429)"
        return f"HTTP {status}"
    if "timeout" in low or "timedout" in low:
        return "request timed out"
    if "ratelimit" in low:
        return "rate limited"
    if "connection" in low or "connecterror" in low or "ssl" in low or "dns" in low:
        return "connection failed"
    if "json" in low or isinstance(exc, (ValueError, KeyError, TypeError, AttributeError)):
        return "unexpected response format"
    return "provider error"


# A provider that says "wait N seconds" (Retry-After) is retried only when N is this short. Without that header a 429 is not
# retried at all: an immediate second request spends more of the same quota and gets the same 429 (seen live from Render,
# where DexScreener answered every attempt with 429). The caller moves on to its fallback instead.
MAX_RETRY_AFTER_SECONDS = 2.0


def retry_after_seconds(exc: BaseException) -> float | None:
    """The Retry-After delay (in seconds) a provider sent with its error, or None."""
    headers = getattr(getattr(exc, "response", None), "headers", None)
    try:
        value = headers.get("Retry-After") if headers is not None else None
        return max(0.0, float(value)) if value is not None else None
    except (TypeError, ValueError, AttributeError):
        return None         # an HTTP-date Retry-After is always longer than worth waiting for here


def is_retryable(exc: BaseException) -> bool:
    """Retry only transient failures: timeouts, connection errors, 408/425/5xx, and a 429 that asks for a short wait."""
    status = getattr(getattr(exc, "response", None), "status_code", None)
    if isinstance(status, int):
        if status == 429:
            wait = retry_after_seconds(exc)
            return wait is not None and wait <= MAX_RETRY_AFTER_SECONDS
        return status in (408, 425) or status >= 500
    low = type(exc).__name__.lower()
    if "timeout" in low or "connection" in low or "connecterror" in low:
        return True
    # Bad payloads / programming errors will not improve on retry.
    return not isinstance(exc, (ValueError, KeyError, TypeError, AttributeError))


def public_error(step: str) -> str:
    """Generic client-facing message for a failed pipeline step."""
    labels = {
        "retrieve": "Could not retrieve candidates right now.",
        "orchestrate": "A verification check failed for one candidate.",
        "synthesize": "Could not write the summary right now.",
        "fetch": "Could not fetch news sources right now.",
        "briefing": "Could not build the news briefing right now.",
        "stream": "The request could not be completed.",
    }
    return labels.get(step, "The request could not be completed.")


_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
_INVISIBLE = dict.fromkeys(
    [0x200B, 0x200C, 0x200D, 0x2060, 0xFEFF, 0x202A, 0x202B, 0x202C, 0x202D, 0x202E, 0x2066, 0x2067, 0x2068, 0x2069]
)


def clean_text(text: str | None, *, max_len: int = MAX_QUERY_CHARS) -> str:
    """
    Normalise user text: NFKC, drop control/zero-width/bidi-override chars,
    collapse whitespace, cap length. Returns "" for None/blank.
    """
    if not text:
        return ""
    s = unicodedata.normalize("NFKC", str(text))
    s = s.translate(_INVISIBLE)
    s = _CTRL_RE.sub(" ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s[:max_len].strip()
