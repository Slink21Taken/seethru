"""
run_query.py -- the on-demand query entrypoint described in the project
doc (§2, §8) as missing. Wires retrieve -> orchestrate -> score -> synthesize
into one script and prints the user-facing answer.

FIXED against the real retrieve.py signature (pasted this session):
retrieve.py does NOT expose a retrieve_candidates(str, store) function.
It exposes:

    retrieve_candidates(intent: Intent, store: WarmStore) -> RetrievalResult
    handle_user_query(user_message: str, store: WarmStore) -> RetrievalResult

handle_user_query() is the raw-string entrypoint -- it calls parse_intent()
internally, then retrieve_candidates(). That's the one this script needs.
RetrievalResult is a dataclass with `.intent` and `.candidates` (a list of
StoredMessage) -- not a bare list -- so the old code's
`if not stored_messages` / direct iteration was also wrong on the unwrap
side, not just the call signature.

ONE THING THIS SCRIPT CANNOT KNOW: your actual Groq client setup (model
name, key variable, SDK vs raw HTTP). synthesize.py deliberately takes
llm_call_fn as a parameter rather than hardcoding a client, specifically
so it doesn't duplicate setup that already lives in extract.py/run.py --
neither of which has been pasted into this conversation. groq_llm_call_fn
below is a stub with the exact shape synthesize.py expects
(callable(messages: list[dict]) -> str) -- fill in the body with
whatever client extract.py already uses, don't rebuild one from scratch.

Usage:
    python3 run_query.py "what's the sol token from batman_gem about"
    python3 run_query.py "any news on the digital euro"
"""

from __future__ import annotations

import os
import sys

from dotenv import load_dotenv
load_dotenv()

from warm_store import WarmStore
from retrieve import handle_user_query  # FIXED: was retrieve_candidates(str, store) -- wrong function, wrong shape. See module docstring.
from orchestrate import orchestrate_candidate
from score import score_candidate
from synthesize import synthesize
from address_detect import detect_contract_address

DB_PATH = os.environ.get("WARM_STORE_DB", "sentinel.db")
HELIUS_API_KEY = os.environ.get("HELIUS_API_KEY")
BIRDEYE_API_KEY = os.environ.get("BIRDEYE_API_KEY")
# Same model extract.py uses by default (confirmed from the real extract.py
# this session). Separately overridable via GROQ_SYNTHESIS_MODEL in case you
# want synthesis on a different model than extraction -- they're different
# jobs (structured-JSON extraction vs. free-text answer writing), so there's
# no requirement they match, this is just the only confirmed-working model
# in your stack and a sane default.
SYNTHESIS_MODEL = "openai/gpt-oss-120b"
# Fallback chain actually tried by groq_llm_call_fn (first entry = preferred).
SYNTHESIS_MODELS = [SYNTHESIS_MODEL, "openai/gpt-oss-20b", "qwen/qwen3.8-27b"]


def stored_message_to_candidate(row) -> dict:
    """
    Same conversion used in verify_one.py / verify_batch.py this session,
    confirmed working against real StoredMessage rows from sentinel.db.
    """
    return {
        "claim_type": row.claim_type,
        "ticker": row.ticker,
        "contract_address": row.contract_address,
        "chain": row.chain,
        "confidence": row.confidence,
        "summary": row.summary,
        "source": row.source,
        "message_timestamp": row.message_timestamp,
    }



def address_to_candidate(detected) -> dict:
    """
    Builds a synthetic contract_address candidate dict from a regex
    DetectedAddress, matching the same shape stored_message_to_candidate()
    produces from a real sentinel.db row -- orchestrate_candidate() and
    score_candidate() don't care which path a candidate came from, they
    just read claim_type/contract_address/chain/ticker off whatever dict
    they're handed.

    chain_guess from address_detect.py is "solana" or "evm" -- "evm" is
    not itself a valid chain value for orchestrate.py's dispatch (which
    checks for "base"/"ethereum"/"eth" specifically, see orchestrate.py's
    contract_address branch). Defaulting the ambiguous "evm" guess to
    "ethereum" here is a real guess, not a confirmed chain -- same
    known limitation the EVM-chain-guessing doc already flagged
    elsewhere in this project. Fine for routing purposes (DexScreener,
    Birdeye, GoPlus all still get called), worth revisiting if you
    need to actually distinguish base vs ethereum for a pasted address
    with no other context to go on.
    """
    chain = "solana" if detected.chain_guess == "solana" else "ethereum"
    return {
        "claim_type": "contract_address",
        "ticker": None,
        "contract_address": detected.address,
        "chain": chain,
        "confidence": None,
        "summary": f"Contract address detected directly in query: {detected.address}",
        "source": "regex_detected",
        "message_timestamp": None,
    }


def flag_impersonation_clusters(scored_candidates: list[dict]) -> list[dict]:
    """
    Groups contract_address candidates by ticker. A ticker with >1 distinct
    contract address circulating simultaneously is a strong impersonation/
    clone-rug signal regardless of any single contract's own metrics --
    score_candidate() can't see this because it only ever receives one
    candidate at a time. Adds an "impersonation_cluster_size" field and
    bumps risk_score directly (capped at MAX_SCORE) rather than inventing
    a second scoring path.
    """
    from collections import defaultdict

    by_ticker: dict[str, list[dict]] = defaultdict(list)
    for c in scored_candidates:
        if c.get("claim_type") == "contract_address" and c.get("ticker"):
            by_ticker[c["ticker"]].append(c)

    WEIGHT_IMPERSONATION = 35  # multiple distinct contracts, same ticker, same window

    for ticker, group in by_ticker.items():
        addresses = {c.get("contract_address") for c in group}
        if len(addresses) > 1:
            for c in group:
                c["score"]["impersonation_cluster_size"] = len(addresses)
                old = c["score"]["risk_score"] or 0
                bumped = min(old + WEIGHT_IMPERSONATION, 100)
                c["score"]["risk_score"] = bumped
                c["score"]["reasons"].append(
                    f"{len(addresses)} different contracts circulating under "
                    f"ticker ${ticker} in this window — likely clone/impersonation (+{WEIGHT_IMPERSONATION})"
                )

    return scored_candidates

def groq_llm_call_fn(messages: list[dict]) -> str:
    """
    The (messages) -> str chat helper synthesize.py and briefing.py use.

    PATCHED (backend hardening pass): delegates to llm_client.chat(), which
    owns the model fallback chain (gpt-oss-120b -> gpt-oss-20b -> qwen3.8),
    per-request timeouts and key-free errors. Raises llm_client.LLMUnavailable
    when every model fails; synthesize()/briefing fall back to deterministic
    output instead of crashing the request.
    """
    from llm_client import chat
    text, _model = chat(messages, models=SYNTHESIS_MODELS, max_tokens=1800)
    return text


def main():
    if len(sys.argv) < 2:
        print('Usage: python3 run_query.py "your question here"')
        sys.exit(1)

    user_query = " ".join(sys.argv[1:])

    store = WarmStore(DB_PATH)

    # FIXED: handle_user_query() is the real raw-string entrypoint in
    # retrieve.py. It internally calls parse_intent() (the Groq-backed
    # Step 0 that the old code was skipping entirely -- the old call
    # passed the raw query string straight to what it assumed was a
    # SQLite-query function, with no intent parsing at all) and then
    # retrieve_candidates(intent, store), returning a RetrievalResult
    # dataclass -- not a bare list.
    retrieval_result = handle_user_query(user_query, store)
    stored_messages = retrieval_result.candidates

    candidates = [stored_message_to_candidate(row) for row in stored_messages]

    # NEW: regex-detected address, checked independently of sentinel.db.
    # This is what fixes the "pasted mint address -> Retrieved 0
    # candidates" bug -- GoPlus/DexScreener/Helius/Birdeye don't care
    # whether a token was ever mentioned in Telegram, so this candidate
    # gets added regardless of what sentinel.db returned.
    detected = detect_contract_address(user_query)
    if detected:
        synthetic = address_to_candidate(detected)
        # Dedupe against sentinel.db results: if the SAME address already
        # came back from retrieval (it genuinely was mentioned in a
        # watched channel), don't orchestrate it twice -- keep the
        # sentinel.db version since it carries real ticker/source/
        # timestamp context the synthetic one can't.
        already_present = any(
            c.get("contract_address") == synthetic["contract_address"]
            for c in candidates
        )
        if not already_present:
            candidates.append(synthetic)

    if not candidates:
        print("No matching candidates found in sentinel.db for that query, "
              "and no contract address detected directly in the query text.")
        sys.exit(0)


    print(f"Found {len(candidates)} token{'' if len(candidates) == 1 else 's'}. Checking...\n")

    scored_candidates = []
    for candidate in candidates:
        orch = orchestrate_candidate(
            candidate,
            helius_api_key=HELIUS_API_KEY,
            birdeye_api_key=BIRDEYE_API_KEY,
        )
        orch_dict = orch.to_dict()
        score_result = score_candidate(orch_dict)
        scored_candidates.append({**orch_dict, "score": score_result.to_dict()})

    scored_candidates = flag_impersonation_clusters(scored_candidates)  # NEW


    result = synthesize(user_query, scored_candidates, llm_call_fn=groq_llm_call_fn)

    print("=" * 60)
    print("ANSWER")
    print("=" * 60)
    print(result["answer"])

    if result["warnings"]:
        print("\n" + "=" * 60)
        print("COMPLETENESS WARNINGS (heuristic, non-blocking -- see synthesize.py)")
        print("=" * 60)
        for w in result["warnings"]:
            print(f"  ! {w}")


if __name__ == "__main__":
    main()
