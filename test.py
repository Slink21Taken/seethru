"""
verify_one.py -- pull ONE real row out of sentinel.db and run it through
orchestration + scoring. No LLM call in this script: extraction already
happened when run.py wrote the row (claim_type/ticker/contract_address/
chain are already filled in by Groq at ingest time). This script proves
the retrieval -> orchestration -> scoring loop works on real data, one
row at a time, before wiring the full multi-candidate pipeline.

Usage:
    python3 verify_one.py                  # most recent relevant row, any claim_type
    python3 verify_one.py contract_address # most recent contract_address row
    python3 verify_one.py news_claim       # most recent news_claim row
"""

from __future__ import annotations

import json
import os
import sys

from dotenv import load_dotenv
load_dotenv()

from warm_store import WarmStore
from orchestrate import orchestrate_candidate
from score import score_candidate

DB_PATH = os.environ.get("WARM_STORE_DB", "sentinel.db")
HELIUS_API_KEY = os.environ.get("HELIUS_API_KEY")


def stored_message_to_candidate(row) -> dict:
    """
    orchestrate_candidate() expects a plain dict (.get()-style access);
    WarmStore.query_relevant() returns StoredMessage dataclass instances.
    This is the conversion step between the two.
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


def main():
    claim_type_filter = sys.argv[1] if len(sys.argv) > 1 else None

    store = WarmStore(DB_PATH)

    # Pull a wide window (30 days) so this works even if your channels
    # are low-volume -- query_relevant() already excludes noise
    # (is_relevant=0) and failed parses (extraction_failed=1) for you.
    rows = store.query_relevant(
        hours=24 * 30,
        claim_type=claim_type_filter,
        limit=1,
    )

    if not rows:
        print(
            f"No relevant rows found in {DB_PATH}"
            + (f" with claim_type={claim_type_filter!r}" if claim_type_filter else "")
            + ". Is run.py actually running / has it collected anything yet?"
        )
        sys.exit(1)

    row = rows[0]

    print("=" * 60)
    print("RAW ROW FROM sentinel.db")
    print("=" * 60)
    print(f"  id:                {row.id}")
    print(f"  source:            {row.source}")
    print(f"  message_timestamp: {row.message_timestamp}")
    print(f"  ingested_at:       {row.ingested_at}")
    print(f"  raw_text:          {row.raw_text[:120]!r}")
    print(f"  claim_type:        {row.claim_type}")
    print(f"  ticker:            {row.ticker}")
    print(f"  contract_address:  {row.contract_address}")
    print(f"  chain:             {row.chain}")
    print(f"  confidence:        {row.confidence}")
    print(f"  summary:           {row.summary}")

    candidate = stored_message_to_candidate(row)

    print("\n" + "=" * 60)
    print("ORCHESTRATION (live tool calls — DexScreener / Helius / RSS)")
    print("=" * 60)
    orchestration_result = orchestrate_candidate(
        candidate,
        helius_api_key=HELIUS_API_KEY,
    )
    print(json.dumps(orchestration_result.to_dict(), indent=2, default=str))

    print("\n" + "=" * 60)
    print("SCORE")
    print("=" * 60)
    score_result = score_candidate(orchestration_result.to_dict())
    print(json.dumps(score_result.to_dict(), indent=2, default=str))


if __name__ == "__main__":
    main()
