"""The writer's output is validated, never trusted: unit tests of validators.py, then the repair / deterministic-composition
flow through the real loop."""
import json

import pytest

from agent_helpers import (COMPOUND, GOOD_COMPOUND, agent_on, call, done_of, llm, plan_compound, steps, stream, world)  # noqa: F401
from sentinel_agent import validators as v
from sentinel_agent.ledger import Ledger
from sentinel_agent.types import Evidence, ToolOutcome


def make_ledger() -> Ledger:
    L = Ledger()
    L.add(Evidence("E1", "token_fact", "sentinel_score",
                   "$WIF (solana): risk score 38/100 (higher = riskier); partially verified (some checks returned no data).",
                   data={"ticker": "WIF", "address": "ADDR1", "risk_score": 38, "verification": "partially_verified",
                         "data_completeness": "partial"}))
    L.add(Evidence("E2", "market", "dexscreener", "$WIF market data: liquidity $1.20M; 24h volume $3.40M; pair age 400 days.",
                   data={"liquidity_usd": 1200000.0, "volume_h24": 3400000.0}))
    L.add(Evidence("E3", "news_story", "Decrypt", "ETF approved (reported by 3 outlets: A, B, C; widely reported)",
                   data={"story_id": "s1", "source_count": 3}))
    return L


CANDS = [{"claim_type": "contract_address", "ticker": "WIF", "contract_address": "ADDR1", "chain": "solana",
          "score": {"risk_score": 38, "data_completeness": "partial", "verification": "partially_verified"}, "tool_results": {}}]


def check(raw, ledger=None, cands=CANDS):
    return v.validate_writer_output(raw, ledger if ledger is not None else make_ledger(), cands)


def reply(answer, claims=None, **kw):
    return {"answer_md": answer, "claims": claims if claims is not None else [], **kw}


# ------------------------------------------------------------------ unit rules
def test_a_good_answer_passes_and_confidence_is_computed_in_code():
    out = check(reply("WIF has a risk score of 38/100 [E1] with liquidity of $1.2M [E2].",
                      [{"text": "WIF has a risk score of 38/100", "evidence_ids": ["E1"]},
                       {"text": "liquidity is $1.2M", "evidence_ids": ["E2"]}], confidence=0.99))
    assert out.ok and out.confidence == 1.0 and len(out.final.claims) == 2 and not out.problems


def test_unknown_evidence_ids_are_rejected_everywhere():
    for raw in (reply("WIF was checked [E9]."), reply("ok [E1]", [{"text": "t", "evidence_ids": ["E7"]}]),
                reply("ok [E1]", [{"text": "see E5 for more", "evidence_ids": ["E1"]}])):
        out = check(raw)
        assert not out.ok and "do not exist" in out.problems[0] and "E1, E2, E3" in out.problems[0]


def test_numbers_must_exist_in_the_ledger():
    bad = check(reply("WIF has $5M of liquidity [E2].", [{"text": "five million", "evidence_ids": ["E2"]}]))
    assert not bad.ok and "numbers that are not in the evidence" in bad.problems[0] and "5" in bad.problems[0]
    assert not check(reply("WIF has a risk score of 83/100 [E1].")).ok                      # 83 is in no row
    # formatting variants of a ledger number are the same number
    assert check(reply("Liquidity is $1.2M [E2], about 1,200,000 dollars [E2].")).ok
    assert check(reply("Pair age is 400 days [E2] and volume $3.4M [E2].")).ok
    # small counts are allowed, large invented ones are not
    assert check(reply("Two sources agree [E3].")).ok and not check(reply("Over 4,200 holders [E1].")).ok


def test_risk_scores_in_prose_must_match_a_card():
    assert not check(reply("The risk score is 12 [E1].")).ok            # 12 appears nowhere
    assert check(reply("The risk score is 38 out of 100 [E1].")).ok
    out = check(reply("WIF has a risk score of 38/100 [E1].", [{"text": "risk is 100/100", "evidence_ids": ["E1"]}]))
    assert not out.ok                                                   # 100/100 is not the card's score


@pytest.mark.parametrize("text", [
    "WIF is safe [E1].", "This token looks clean and low-risk [E1].", "WIF is completely fine [E1].", "Totally secure [E1].",
    "It is risk-free [E1].", "WIF looks good [E1].",
])
def test_safety_claims_are_rejected(text):
    out = check(reply(text))
    assert not out.ok and any(k in p for p in out.problems for k in ("safe", "safety", "completeness", "reassuring"))


def test_negated_and_attributed_safety_wording_is_not_an_assertion():
    assert check(reply("Seethru does not call WIF safe; its data is partially verified [E1].")).ok
    assert check(reply("WIF cannot be called safe because its data is incomplete [E1].")).ok


def test_verified_may_not_be_claimed_for_incomplete_data():
    assert not check(reply("WIF is verified [E1].")).ok
    assert check(reply("WIF is only partially verified [E1].")).ok
    assert check(reply("WIF is unverified in places [E1].")).ok
    done = [dict(CANDS[0], score={"risk_score": 3, "data_completeness": "complete"})]
    assert check(reply("WIF is verified [E1]."), cands=done).ok          # complete data may be called verified


def test_buy_sell_advice_is_rejected():
    assert not check(reply("You should buy WIF now [E1].")).ok


def test_html_links_and_urls_are_stripped_not_trusted():
    out = check(reply("<b>WIF</b> <script>alert(1)</script> data [E1] [see](http://evil.example/x) http://evil.example",
                      suggestions=["<i>More?</i> https://x.example"]))
    assert out.ok
    for text in [out.final.answer_md] + out.final.suggestions:
        assert "<" not in text and "http" not in text and "evil" not in text


def test_citations_are_required_when_there_is_evidence():
    assert not check(reply("WIF has partial data.")).ok
    assert check(reply("Nothing to cite.", []), ledger=Ledger()).ok       # empty ledger: nothing to cite


def test_claims_that_their_own_rows_do_not_support_lower_confidence_but_do_not_reject():
    out = check(reply("Liquidity is $1.2M [E2] and the ETF story is widely reported [E3].",
                      [{"text": "liquidity is $1.2M", "evidence_ids": ["E3"]},      # number lives in E2, not in the cited E3
                       {"text": "ETF story reported by 3 outlets", "evidence_ids": ["E3"]},
                       {"text": "no citation at all", "evidence_ids": []}]))
    assert out.ok and out.claims_total == 3 and out.claims_valid == 1 and out.confidence == 0.33
    assert [c["evidence_ids"] for c in out.final.claims] == [["E3"]] and any("dropped" in n for n in out.notes)


def test_claims_are_derived_from_citations_when_the_writer_sent_none():
    out = check(reply("WIF has a risk score of 38/100 [E1]. Liquidity is $1.2M [E2]."))
    assert out.ok and [c["evidence_ids"] for c in out.final.claims] == [["E1"], ["E2"]]


def test_non_object_and_empty_replies_are_rejected():
    assert not v.validate_writer_output(None, make_ledger(), CANDS).ok
    assert not check({"answer_md": "   ", "claims": []}).ok


def test_verification_block_copies_card_values_by_code():
    block = v.verification_block(CANDS, make_ledger())
    assert "**$WIF** (solana): risk score 38/100 (higher = riskier); some checks returned no data" in block and "[E1]" in block
    unscored = [dict(CANDS[0], score={"risk_score": None, "data_completeness": "none"})]
    assert "not scored; no source returned data" in v.verification_block(unscored, make_ledger())


def test_deterministic_composition_cannot_say_safe_and_cites_rows():
    final = v.compose_deterministic("check wif", make_ledger(), CANDS, reason="validation")
    assert "risk score 38/100" in final.answer_md and "some checks returned no data" in final.answer_md and final.fallback == "validation"
    assert not v.safety_problems(final.answer_md, CANDS) and final.claims and final.claims[0]["evidence_ids"] == ["E1"]
    empty = v.compose_deterministic("x", Ledger(), [], reason="validation")
    assert "could not collect any evidence" in empty.answer_md


def test_ledger_commit_assigns_ids_and_rewrites_placeholders():
    L = Ledger()
    out = ToolOutcome(ok=True, observation="<<@2>> second <<@1>> first <<@9>> unknown",
                      evidence=[Evidence("@1", "k", "s", "one"), Evidence("@2", "k", "s", "two")])
    assert L.commit(out) == ["E1", "E2"] and out.observation == "[E2] second [E1] first  unknown"
    out2 = ToolOutcome(ok=True, observation="<<@1>>", evidence=[Evidence("@1", "k", "s", "three")])
    assert L.commit(out2) == ["E3"] and L.get("E3").text == "three" and out2.observation == "[E3]"


# ---------------------------------------------------- repair flow through the loop
def run_with_writer(client, llm, *replies, query="check $WIF please and tell me what you think"):
    llm.plan(call("check_token", queries=["WIF"], why="user asked about WIF")).plan_text("READY")
    for r in replies:
        llm.write(r)
    return stream(client, query)


GOOD = {"answer_md": "WIF has a risk score of 0/100 [E1].", "claims": [{"text": "WIF has a risk score of 0/100", "evidence_ids": ["E1"]}]}


@pytest.mark.parametrize("bad, expect", [
    ({"answer_md": "WIF checked [E99].", "claims": [{"text": "WIF checked", "evidence_ids": ["E99"]}]}, "E99"),   # invented evidence id
    ({"answer_md": "WIF has a risk score of 83/100 [E1].", "claims": []}, "83"),                                    # number not in the ledger
    ({"answer_md": "WIF is completely safe [E1].", "claims": []}, "safe"),                                         # safety claim
    ("this is not JSON at all", "JSON object"),
])
def test_invalid_output_is_rejected_then_repaired_once(client, world, llm, agent_on, bad, expect):
    _, ev = run_with_writer(client, llm, bad, GOOD)
    done = done_of(ev)
    assert llm.writer_calls == 2 and done["agent"]["mode"] == "agent" and "fallback" not in done["agent"]
    assert done["summary_source"] == "llm" and "risk score of 0/100 [E1]" in done["answer"]
    rejected = [s for s in steps(ev) if s["phase"] == "reflect" and s["status"] == "error"]
    assert len(rejected) == 1 and rejected[0]["role"] == "verifier" and expect in rejected[0]["summary"]
    repair = llm.writer_messages[1]
    assert repair[-1]["role"] == "user" and expect in repair[-1]["content"] and "rejected" in repair[-1]["content"]
    assert [s["attempts"] for s in steps(ev) if s["phase"] == "answer" and s["status"] == "ok"] == [2]


def test_two_bad_outputs_fall_back_to_deterministic_composition(client, world, llm, agent_on):
    bad = {"answer_md": "WIF checked [E99].", "claims": []}
    _, ev = run_with_writer(client, llm, bad, bad)
    done = done_of(ev)
    a = done["agent"]
    assert llm.writer_calls == 2 and a["fallback"] == "validation" and a["confidence"] is None and a["mode"] == "agent"
    assert done["summary_source"] == "deterministic" and "E99" not in done["answer"]
    assert "risk score 0/100" in done["answer"] and "did not match the evidence" in " ".join(done["warnings"])
    assert not v.safety_problems(done["answer"], done["candidates"])


def test_writer_unavailable_is_reported_as_such(client, world, llm, agent_on):
    llm.plan(call("check_token", queries=["WIF"], why="x")).plan_text("READY").write_error()
    _, ev = stream(client, "check $WIF please and tell me what you think")
    done = done_of(ev)
    assert done["agent"]["fallback"] == "writer_unavailable" and done["agent"]["partial"] is False
    assert "risk score 0/100" in done["answer"] and done["summary_source"] == "deterministic"
    assert llm.writer_calls == 1


def test_the_final_answer_never_carries_html(client, world, llm, agent_on):
    html = {"answer_md": "<img src=x onerror=alert(1)>WIF risk 0/100 [E1] <a href='http://evil'>link</a>",
            "claims": [{"text": "WIF risk 0/100", "evidence_ids": ["E1"]}], "suggestions": ["<b>More</b> on WIF?"]}
    _, ev = run_with_writer(client, llm, html)
    done = done_of(ev)
    blob = json.dumps([done["answer"], done["agent"]["answer_md"], done["agent"]["suggestions"], done["agent"]["claims"]])
    assert "<" not in blob and "evil" not in blob and "onerror" not in blob


def test_fullwidth_citation_brackets_become_ordinary_citations():
    """Live: the writer sometimes cites as 【E4】, which the site cannot turn into a link."""
    assert v.sanitize_text("Prices fell【E4】 and rates rose 【E2、E3】.") == "Prices fell [E4] and rates rose [E2, E3]."
    # M16, live: "[ E1 ][ E6 ]" stayed plain text in 2 of 6 answers
    assert v.sanitize_text("VARA acted [ E1 ][ E6 ] and [ E2 ,E3 ].") == "VARA acted [E1][E6] and [E2, E3]."


def test_uae_search_falls_back_to_the_regional_desk(world):
    from sentinel_agent import tools
    default = world.stories_for
    world.stories_for = lambda query, category: default(None, "uae") if query is None and category == "uae" else []
    spec = tools.get("uae_regulatory_search")
    args, _ = tools.parse_args(spec, {"queries": ["WIF", "BONK"], "why": "t"})
    out = tools.execute(spec, args)
    assert out.ok and "Nothing was found on that exact point" in out.evidence[0].text and any(r.kind == "news_story" for r in out.evidence)
