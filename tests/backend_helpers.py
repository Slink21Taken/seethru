"""Plain helpers shared by the backend tests (kept out of conftest so tests can import them)."""

from __future__ import annotations

import json


def parse_sse(text: str) -> list[tuple[str, object]]:
    """[(event, data)] in order; SSE comments appear as ("comment", text)."""
    out: list[tuple[str, object]] = []
    for block in text.split("\n\n"):
        block = block.strip("\n")
        if not block:
            continue
        if block.startswith(":"):
            out.append(("comment", block))
            continue
        event, data = "message", None
        for line in block.split("\n"):
            if line.startswith("event: "):
                event = line[7:]
            elif line.startswith("data: "):
                data = json.loads(line[6:])
        out.append((event, data))
    return out


def make_story(i: int, *, outlets=("Cointelegraph", "Decrypt"), headline=None, summary=None, **extra) -> dict:
    n = len(outlets)
    story = {
        "id": f"story{i:05d}",
        "headline": headline or f"Headline number {i}",
        "summary": summary or f"Summary of story {i}.",
        "url": f"https://example.com/{i}",
        "published_at": "2026-12-06T08:00:00Z",
        "category": "markets",
        "tickers": ["BTC"],
        "sentiment": {"label": "neutral", "score": 0.0},
        "source_count": n,
        "trust": {"level": "single_source" if n == 1 else "corroborated" if n == 2 else "widely_reported",
                  "note": f"{n} outlets"},
        "articles": [{"source": o, "source_id": o.lower(), "region": "global", "title": f"{o}: headline {i}",
                      "url": f"https://example.com/{i}/{o}", "published_at": "2026-12-06T08:00:00Z",
                      "snippet": "snippet"} for o in outlets],
    }
    story.update(extra)
    return story


def make_payload(stories=None, **over) -> dict:
    stories = stories if stories is not None else [make_story(1), make_story(2, outlets=("Decrypt",))]
    payload = {
        "query": None, "generated_at": "2026-12-06T09:00:00Z", "window_hours": 72,
        "stats": {"sources_checked": 5, "sources_ok": 4, "sources_failed": [{"source": "x", "error": "HTTP 429"}],
                  "articles_fetched": 20, "stories": len(stories), "duration_ms": 10, "cached": False},
        "market": None, "topics": [], "stories": stories,
    }
    payload.update(over)
    return payload
