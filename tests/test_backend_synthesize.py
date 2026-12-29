"""synthesize.py: the 'never say safe' post-check really works; LLM failure degrades to a deterministic answer."""

import synthesize as syn


def _c(ticker="BONK", completeness="partial", **extra):
    c = {"claim_type": "contract_address", "ticker": ticker, "contract_address": "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263",
         "chain": "solana", "summary": "a call",
         "score": {"risk_score": 12, "bucket": "risk_scored", "reasons": ["sell pressure (+3)"],
                   "data_completeness": completeness},
         "tool_results": {}}
    c.update(extra)
    return c


def test_flags_safe_wording_near_incomplete_candidate():
    text = "BONK looks safe to hold, nothing to worry about."
    w = syn.check_for_completeness_violations(text, [_c()])
    assert w and "completeness violation" in w[0]


def test_case_insensitive_and_later_occurrences_are_checked():
    """Regression: only the FIRST case-sensitive occurrence was examined."""
    text = ("BONK has thin liquidity and an unrenounced authority.\n\n"
            "Elsewhere: the $bonk token looks clean to me.")
    assert syn.check_for_completeness_violations(text, [_c()])


def test_summary_none_does_not_crash_the_safety_net():
    """Regression: c.get('summary', '')[:30] raised TypeError when summary was present but None."""
    cand = _c(ticker=None, contract_address=None, summary=None)
    assert syn.check_for_completeness_violations("anything", [cand]) == []


def test_correct_disclaimers_are_not_flagged():
    for text in ("BONK is not safe to call safe: data is incomplete.",
                 "We cannot say BONK is safe.",
                 "BONK: no guarantee it is safe; unverified.",
                 "BONK isn't safe, the data is partial."):
        assert syn.check_for_completeness_violations(text, [_c()]) == [], text
        assert syn.check_for_safe_claims(text) == [], text


def test_complete_candidate_may_be_called_clean_but_never_safe():
    c = _c(completeness="complete")
    assert syn.check_for_completeness_violations("BONK looks clean.", [c]) == []
    assert syn.check_for_safe_claims("BONK is safe.")          # global rule: never "safe"
    assert syn.check_for_safe_claims("this token is risk-free and rug-proof")


def test_other_candidates_wording_does_not_bleed_across_paragraphs():
    text = "WIF is verified clean.\n\nBONK: thin liquidity, data incomplete."
    cands = [_c("WIF", "complete"), _c("BONK", "partial")]
    assert syn.check_for_completeness_violations(text, cands) == []


def test_scale_violation_still_detected():
    assert syn.check_for_scale_violations("risk is 7/10")
    assert not syn.check_for_scale_violations("risk is 7/100")


def test_llm_failure_degrades_to_deterministic_answer():
    """Regression: an LLM exception propagated and the SSE handler dropped every scored candidate."""
    def boom(messages):
        raise RuntimeError("429 rate limited ?api-key=SECRET")
    out = syn.synthesize("check BONK", [_c(completeness="partial")], llm_call_fn=boom)
    assert out["summary_source"] == "deterministic"
    assert "BONK" in out["answer"] and "SECRET" not in repr(out)
    assert any("unavailable" in w for w in out["warnings"])


def test_empty_llm_answer_also_falls_back():
    out = syn.synthesize("q", [_c()], llm_call_fn=lambda m: "   ")
    assert out["summary_source"] == "deterministic" and out["answer"].strip()


def test_deterministic_answer_uses_verified_vocabulary_and_no_safe_words():
    full = _c(completeness="complete")
    full["tool_results"] = {
        "dexscreener": {"status": "ok", "data": {"found": True, "liquidity_usd": 174000, "price_usd": "0.0000017",
                                                 "volume_h24": 291000, "pair_created_at": 1_650_000_000_000}},
        "helius": {"status": "ok", "data": {"found": True, "mint_authority_renounced": True,
                                            "freeze_authority_renounced": False}},
    }
    news = {"story_count": 2, "outlet_count": 3, "stories": [{"headline": "Bonk rallies", "source_count": 3}]}
    text = syn.deterministic_answer("q", [full, _c("WIF", "none", news_context=news)])
    assert "every check that ran returned data" in text and "no source returned data" in text
    assert "freeze authority NOT renounced" in text and "$174,000" in text.replace("$174,000", "$174,000")
    assert syn.check_for_safe_claims(text) == []
    assert syn.check_for_completeness_violations(text, [full, _c("WIF", "none")]) == []
    assert "Bonk rallies" not in text or "outlet" in text


def test_violating_model_output_gets_warning_and_note():
    out = syn.synthesize("q", [_c()], llm_call_fn=lambda m: "BONK is safe, go ahead.")
    assert out["warnings"] and "Seethru note" in out["answer"]


def test_prompt_is_bounded_and_drops_events():
    many = [_c(f"T{i}") for i in range(30)]
    for c in many:
        c["events"] = [{"error": "raw http error with url"}] * 5
        c["tool_results"] = {"dexscreener": {"status": "ok", "data": {"found": True, "x": None, "y": []}}}
    msgs = syn.build_messages("q", many)
    body = msgs[1]["content"]
    assert "raw http error" not in body and "left out for length" in body
    assert body.count('"ticker"') == syn.MAX_CANDIDATES_IN_PROMPT
    assert '"x"' not in body            # None/empty fields stripped to save tokens


def test_no_risk_factors_is_a_fact_not_a_safety_claim():
    """Live false positive: 'No risk triggers were reported' was flagged as a 'no risk' safety claim."""
    assert syn.check_for_safe_claims("No risk triggers were reported, giving a 0/100 score.") == []
    assert syn.check_for_safe_claims("No risk factors fired.") == []
    assert syn.check_for_safe_claims("This token has no risk.")


def test_prompt_stays_inside_the_free_tier_request_limit():
    # Live: a five-candidate $TRUMP check was refused by every model ("Request too large ... TPM: Limit 8000, Requested
    # 8566") and fell back to the data-only summary. The prompt is now held to a character budget: lower-ranked candidates
    # lose their raw tool data first, and every candidate keeps its score and reasons.
    import synthesize
    big = {"found": True, **{f"field_{i}": 123456.789 + i for i in range(120)}}
    cands = [{"claim_type": "contract_address", "ticker": f"T{i}", "contract_address": f"addr{i}", "chain": "solana",
              "score": {"risk_score": 10 + i, "data_completeness": "partial", "reasons": [f"reason {i} (+5)"]},
              "tool_results": {"dexscreener": {"status": "ok", "data": big}, "goplus_solana": {"status": "ok", "data": big}}}
             for i in range(6)]
    msgs = synthesize.build_messages("$T", cands)
    content = msgs[1]["content"]
    assert sum(len(m["content"]) for m in msgs) <= synthesize.PROMPT_CHAR_BUDGET + 200
    assert "field_119" in content.split('"ticker":"T1"')[0]           # the top candidate keeps its raw data
    for i in range(6):
        if f'"ticker":"T{i}"' in content:
            assert f"reason {i} (+5)" in content                         # nobody loses their reasons
    assert "left out for length" in content
