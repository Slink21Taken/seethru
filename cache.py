"""
cache.py -- tiny thread-safe TTL cache with in-flight de-duplication.

Used for expensive third-party lookups (DexScreener / Helius / GoPlus per
token, news_context per ticker, LLM briefings per story-set) so repeated or
concurrent identical requests don't burn free-tier quota.

Only *successful* results are cached by ``get_or_compute`` -- a raised
exception is never stored, so a transient provider failure is retried on the
next call rather than being pinned for the TTL.
"""

from __future__ import annotations

import threading
import time
import weakref
from typing import Any, Callable, Hashable

# Every TTLCache registers itself here so tests (and an admin "flush") can clear
# ALL caches without each new module having to be added to a hand-kept list.
_REGISTRY: "weakref.WeakSet[TTLCache]" = weakref.WeakSet()


def clear_registered() -> int:
    """Clear every live TTLCache. Returns how many were cleared."""
    caches = list(_REGISTRY)
    for c in caches:
        c.clear()
    return len(caches)


class TTLCache:
    def __init__(self, ttl_seconds: float, max_entries: int = 512):
        self.ttl = ttl_seconds
        self.max_entries = max_entries
        self._data: dict[Hashable, tuple[float, Any]] = {}
        self._lock = threading.Lock()
        self._inflight: dict[Hashable, threading.Event] = {}
        _REGISTRY.add(self)

    def _prune(self, now: float) -> None:
        if len(self._data) < self.max_entries:
            return
        expired = [k for k, (exp, _) in self._data.items() if exp <= now]
        for k in expired:
            self._data.pop(k, None)
        while len(self._data) >= self.max_entries:
            oldest = min(self._data, key=lambda k: self._data[k][0])
            self._data.pop(oldest, None)

    def get(self, key: Hashable, default: Any = None) -> Any:
        now = time.monotonic()
        with self._lock:
            hit = self._data.get(key)
            if hit and hit[0] > now:
                return hit[1]
            if hit:
                self._data.pop(key, None)
        return default

    def set(self, key: Hashable, value: Any, ttl: float | None = None) -> None:
        now = time.monotonic()
        with self._lock:
            self._prune(now)
            self._data[key] = (now + (self.ttl if ttl is None else ttl), value)

    def clear(self) -> None:
        with self._lock:
            self._data.clear()

    def drop(self, wanted: Callable[[Hashable, Any], bool]) -> int:
        """Forget the entries ``wanted(key, value)`` picks. Returns how many."""
        with self._lock:
            keys = [k for k, (_, value) in self._data.items() if wanted(k, value)]
            for k in keys:
                self._data.pop(k, None)
        return len(keys)

    def get_or_compute(self, key: Hashable, fn: Callable[[], Any], *, ttl: float | None = None) -> Any:
        """
        Return the cached value, or compute it once even under concurrency
        (other threads asking for the same key wait for the first one).
        Exceptions propagate and are not cached.
        """
        sentinel = object()
        hit = self.get(key, sentinel)
        if hit is not sentinel:
            return hit

        while True:
            with self._lock:
                ev = self._inflight.get(key)
                if ev is None:
                    ev = threading.Event()
                    self._inflight[key] = ev
                    owner = True
                else:
                    owner = False
            if owner:
                break
            ev.wait(timeout=30)
            hit = self.get(key, sentinel)
            if hit is not sentinel:
                return hit
            # Owner failed (nothing cached): loop and try to become the owner.
            with self._lock:
                if self._inflight.get(key) is ev:
                    continue

        try:
            value = fn()
            self.set(key, value, ttl)
            return value
        finally:
            with self._lock:
                self._inflight.pop(key, None)
            ev.set()
