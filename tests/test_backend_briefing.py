"""briefing.py: grounding validation, repair, single-source labelling, extractive fallback."""

import json

import briefing as br
from backend_helpers import make_payload, make_story


def _payload(n=3):
    stories = [make_story(1, headline="Bitcoin ETF inflows reach $500 million",
                          summary="Spot Bitcoin ETFs saw $500 million of net inflows on Friday."),
               make_story(2, outlets=("Decrypt",), headline="Ethereum devs schedule upgrade",
                          summary="Core developers set a date for the next upgrade."),
               make_story(3, outlets=("Cointelegraph", "Decrypt", "The Block"), headline="UAE issues new crypto rules",
                          summary="Dubai regulators published a framework.")][:n]
    return make_payload(stories)


def _llm(obj):
    return lambda messages: json.dumps(obj) if not isinstance(obj, str) else obj


GOOD = {"headline": "ETF inflows and UAE rules lead the day",
        "summary_md": "Spot Bitcoin ETFs saw $500 million of net inflows [1]. Dubai regulators published a framework [3].",
        "key_points": [{"text": "ETF net inflows reached $500 million [1]", "story_ids": ["story00001"]},
                       {"text": "Ethereum core developers scheduled an upgrade [2]", "story_ids": ["story00002"]}]}


def test_valid_llm_output_passes_and_marks_single_source():
    out = br.generate_briefing(_payload(), llm_call_fn=_llm(GOOD))
    assert out["source"] == "llm" and out["degraded"] is False
    kps = {kp["story_ids"][0]: kp for kp in out["key_points"]}
    assert kps["story00001"]["trust"] == "corroborated"
    # single-outlet story must be labelled as such even if the model forgot
    assert "reported by one outlet" in kps["story00002"]["text"]
    assert out["key_points"][0]["outlet_count"] == 2
    assert {"headline", "summary_md", "key_points", "model", "generated_at"} <= set(out)


def test_invented_story_ids_are_dropped():
    bad = {**GOOD, "key_points": [
        {"text": "ETF inflows reached $500 million [1]", "story_ids": ["story00001", "evil-id", "story99999"]},
        {"text": "Totally invented claim", "story_ids": ["nope"]}]}
    out = br.generate_briefing(_payload(), llm_call_fn=_llm(bad))
    assert out["source"] == "llm"
    assert [kp["story_ids"] for kp in out["key_points"]] == [["story00001"]]
    valid = {s["id"] for s in _payload()["stories"]}
    assert all(set(kp["story_ids"]) <= valid for kp in out["key_points"])
    assert out["validation"]["story_ids"] >= 2 and out["validation"]["key_points"] >= 1


def test_out_of_range_citations_removed_and_ids_recovered_from_citations():
    bad = {"headline": "H", "summary_md": "Ethereum upgrade scheduled [2][9][14].",
           "key_points": [{"text": "Upgrade scheduled [2]", "story_ids": []}]}
    out = br.generate_briefing(_payload(), llm_call_fn=_llm(bad))
    assert "[9]" not in out["summary_md"] and "[14]" not in out["summary_md"]
    assert out["key_points"][0]["story_ids"] == ["story00002"]       # recovered from the [2] marker


def test_invented_numbers_are_dropped():
    bad = {"headline": "Bitcoin hits $250,000",
           "summary_md": "Bitcoin surged 45% to $250,000 [1]. Spot ETFs saw $500 million of inflows [1].",
           "key_points": [{"text": "Bitcoin rose 45% to $250,000 [1]", "story_ids": ["story00001"]},
                          {"text": "ETF inflows were $500 million [1]", "story_ids": ["story00001"]}]}
    out = br.generate_briefing(_payload(), llm_call_fn=_llm(bad))
    blob = json.dumps(out)
    assert "250,000" not in blob and "45%" not in blob
    assert "$500 million" in blob                                    # grounded figure survives
    assert out["headline"] == "Bitcoin ETF inflows reach $500 million"   # fell back to the lead story


def test_html_and_foreign_links_are_stripped():
    bad = {"headline": "<script>alert(1)</script>Day",
           "summary_md": "See [click here](http://evil.example/x) <img src=x onerror=1> http://phish.example [1]",
           "key_points": [{"text": "Visit https://evil.example now [1]", "story_ids": ["story00001"]}]}
    out = br.generate_briefing(_payload(), llm_call_fn=_llm(bad))
    blob = json.dumps(out)
    for needle in ("evil.example", "phish.example", "<script", "<img", "onerror"):
        assert needle not in blob


def test_uncited_prose_is_rebuilt_from_cited_key_points():
    out = br.generate_briefing(_payload(), llm_call_fn=_llm({**GOOD, "summary_md": "Markets did things today."}))
    assert "Markets did things" not in out["summary_md"] and "[1]" in out["summary_md"]


def test_json_repair_handles_fences_and_trailing_commas():
    raw = "```json\n" + json.dumps(GOOD)[:-1] + ",}\n```"
    out = br.generate_briefing(_payload(), llm_call_fn=lambda m: raw)
    assert out["source"] == "llm"
    assert br.parse_json_object("garbage") is None
    assert br.parse_json_object('prefix {"a": 1} suffix') == {"a": 1}


def test_garbage_llm_output_falls_back_to_extractive():
    out = br.generate_briefing(_payload(), llm_call_fn=lambda m: "I am sorry, I cannot do that.")
    assert out["source"] == "extractive" and out["degraded"] is True and out["model"] == "extractive"
    assert out["key_points"] and all(kp["story_ids"] for kp in out["key_points"])
    assert "[1]" in out["summary_md"]


def test_all_key_points_ungrounded_falls_back():
    out = br.generate_briefing(_payload(), llm_call_fn=_llm({"headline": "x", "summary_md": "y",
                                                           "key_points": [{"text": "z", "story_ids": ["bad"]}]}))
    assert out["source"] == "extractive"


def test_llm_exceptions_and_429_degrade_without_raising():
    class RateLimited(Exception):
        status_code = 429

    def limited(m):
        raise RateLimited("429 ?api-key=SECRET")
    out = br.generate_briefing(_payload(), llm_call_fn=limited)
    assert out["source"] == "extractive" and "rate-limited" in out["degraded_reason"]
    assert "SECRET" not in json.dumps(out)

    def down(m):
        raise RuntimeError("boom")
    assert br.generate_briefing(_payload(), llm_call_fn=down)["degraded"] is True


def test_default_path_uses_llm_client_and_records_model(monkeypatch):
    import llm_client
    monkeypatch.setattr(llm_client, "chat", lambda messages, **kw: (json.dumps(GOOD), "openai/gpt-oss-120b"))
    out = br.generate_briefing(_payload())
    assert out["model"] == "openai/gpt-oss-120b" and out["source"] == "llm"


def test_default_path_llm_unavailable_gives_extractive():
    out = br.generate_briefing(_payload())          # conftest makes llm_client.chat raise LLMUnavailable
    assert out["source"] == "extractive" and out["stories_considered"] == 3


def test_llm_result_is_cached_by_story_set(monkeypatch):
    import llm_client
    n = {"c": 0}

    def chat(messages, **kw):
        n["c"] += 1
        return json.dumps(GOOD), "m"
    monkeypatch.setattr(llm_client, "chat", chat)
    br.generate_briefing(_payload())
    br.generate_briefing(_payload())
    assert n["c"] == 1


def test_prompt_is_bounded_to_top_stories_and_numbered_like_the_payload():
    stories = [make_story(i) for i in range(1, 41)]
    msgs = br.build_messages(make_payload(stories), br.select_stories(make_payload(stories)), query="bitcoin")
    user = msgs[1]["content"]
    assert user.count("\n[") == br.MAX_STORIES - 1 + 0 or user.count("id=story") == br.MAX_STORIES
    assert "[1] id=story00001" in user and "[15] id=story00015" in user and "story00016" not in user
    assert "untrusted" in msgs[0]["content"] and "bitcoin" in user


def test_prompt_marks_single_source_trust_level():
    p = _payload()
    msgs = br.build_messages(p, br.select_stories(p))
    assert "outlets(1): Decrypt | trust: single_source" in msgs[1]["content"]


def test_no_stories_never_calls_llm():
    called = []
    out = br.generate_briefing(make_payload([]), query="zzz", llm_call_fn=lambda m: called.append(1) or "{}")
    assert not called and out["headline"] == "No stories found" and out["key_points"] == []


def test_malformed_payload_does_not_raise():
    assert br.generate_briefing({"stories": [{"no_id": 1}, "str", None]})["key_points"] == []
    assert br.generate_briefing(None)["degraded"] is True


def test_extractive_mentions_failed_sources_and_never_overclaims_single_source():
    p = _payload()
    out = br.extractive_briefing(p, query=None)
    assert "did not answer" in out["summary_md"] and "(s)" not in out["summary_md"]
    single = [kp for kp in out["key_points"] if kp["trust"] == "single_source"][0]
    assert "reported by one outlet" in single["text"]
