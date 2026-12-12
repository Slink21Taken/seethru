"""
Offline tests for intent.py (no Groq calls): parsing/validation of the model's
JSON and the always-returns-an-Intent fallback guarantee.

Run: venv/bin/python -m pytest test_intent.py
"""

import json

import intent as intent_mod
from intent import Intent, _parse_and_validate, parse_intent


def _raw(**over):
    base = {"wants_memecoins": True, "wants_news": False,
            "filters": {"chain": "solana", "min_confidence": 0.7, "time_window_hours": 6},
            "free_text_intent": "new solana memecoins"}
    base.update(over)
    return json.dumps(base)


def test_parses_well_formed_intent():
    i = _parse_and_validate(_raw())
    assert i.wants_memecoins is True and i.wants_news is False
    assert (i.chain, i.min_confidence, i.time_window_hours) == ("solana", 0.7, 6)


def test_null_filters_does_not_crash():
    # Regression: "filters": null raised AttributeError (uncaught) and 500'd /query.
    i = _parse_and_validate(_raw(filters=None))
    assert isinstance(i, Intent)
    assert i.chain is None and i.time_window_hours is None


def test_invalid_filter_values_are_dropped_not_trusted():
    i = _parse_and_validate(_raw(filters={"chain": "mars", "min_confidence": "high", "time_window_hours": -3}))
    assert i.chain is None and i.min_confidence is None and i.time_window_hours is None


def test_non_object_or_garbage_returns_none():
    assert _parse_and_validate("[1,2,3]") is None
    assert _parse_and_validate("not json") is None
    assert _parse_and_validate(json.dumps({"wants_news": True})) is None  # missing key


def test_parse_intent_falls_back_when_llm_unavailable(monkeypatch):
    class Boom:
        class chat:
            class completions:
                @staticmethod
                def create(**kw):
                    raise RuntimeError("down")

    i = parse_intent("anything new?", client=Boom())
    assert i.parse_failed and i.wants_memecoins and i.wants_news


def test_parse_intent_without_client_and_no_key_falls_back(monkeypatch):
    import llm_client

    def down(*a, **k):
        raise llm_client.LLMUnavailable("no key")

    monkeypatch.setattr(llm_client, "chat", down)
    i = parse_intent("what's happening")
    assert i.parse_failed and i.wants_news
