"""
verdict.py -- what a report may claim: which of its nine questions were answered, and the label that goes with the score.

Two rules live here, so that the page, the AI summary, the agent and the watchlist all say the same thing:

  1. A question counts as answered only when a source answered it. A check that was skipped, or came back empty, is missing.
  2. A low score is only called low when nobody can still mint, freeze, change, block or dump the token without the report
     saying so. If the mint, freeze, owner, sell or holder question is open, the label is "Incomplete", whatever the number.
     (Live: the Squid Game token scored 5/100 in green with three of those questions unanswered.)
"""
from __future__ import annotations

from typing import Any

from score import CONTRACTS_HOLD_MOST_PERCENT, market_result

QUESTIONS = {
    "sell": "can holders sell it",
    "mint": "can more be minted",
    "freeze": "can wallets be frozen",
    "owner": "what else can the owner do",
    "liquidity": "is there enough liquidity",
    "pool": "can someone pull the pool",
    "holders": "who holds it",
    "copy": "is it a copy",
    "trading": "how is it trading",
}
CRITICAL = ("sell", "mint", "freeze", "owner", "holders")

# Same limits as RISK_RANGES in frontend/src/components/riskBand.js (tests keep them in step).
BANDS = ((15, "low", "Low risk signals"), (35, "caution", "Some caution"), (60, "elevated", "Elevated risk"),
         (85, "high", "High risk"), (100, "severe", "Severe risk"))
_OWNER_FACTS = ("owner_renounced", "hidden_owner", "can_take_back_ownership", "owner_change_balance", "transfer_pausable")


def _data(result: dict[str, Any] | None) -> dict[str, Any]:
    data = (result or {}).get("data") if (result or {}).get("status") == "ok" else None
    return data if isinstance(data, dict) else {}


def answers(scored: dict[str, Any]) -> dict[str, str]:
    """{question: "answered" | "partial" | "unknown"} for one scored token. "partial": something is known, but not the answer."""
    tools, score = scored.get("tool_results") or {}, scored.get("score") or {}
    sale = _data(tools.get("sell_test"))
    evm, solana = _data(tools.get("goplus")), _data(tools.get("goplus_solana"))
    evm, solana = evm if evm.get("found") else {}, solana if solana.get("found") else {}
    helius = _data(tools.get("helius"))
    authority = (helius if helius.get("found") else {}) if "helius" in tools else evm
    security = solana or evm
    market = _data(market_result(tools))
    market = market if market.get("found") else {}

    def known(*values: Any) -> str:
        return "answered" if any(v is not None for v in values) else "unknown"

    if sale.get("found") or score.get("unsellable") or sale.get("verdict") == "no_route":
        sell = "answered"
    elif evm.get("is_honeypot") is not None or solana.get("non_transferable") is not None:
        sell = "partial"             # no trap was found in the contract, but no sale was tried
    else:
        sell = "unknown"
    # The number of holders alone does not say how much the largest ones have. Nor does a report in which contracts that Seethru
    # cannot look into hold most of the supply. A recognised stablecoin's holders are its users: there the count is enough.
    if score.get("recognised_asset"):
        holders = known(security.get("top10_holder_percent"), security.get("holder_count"))
    elif (security.get("contract_holder_percent") or 0) >= CONTRACTS_HOLD_MOST_PERCENT:
        holders = "answered" if (security.get("top10_holder_percent") or 0) >= 60 else "unknown"
    else:
        holders = known(security.get("top10_holder_percent"))
    return {
        "sell": sell,
        "mint": known(authority.get("mint_authority_renounced")),
        "freeze": known(authority.get("freeze_authority_renounced")),
        "owner": known(solana.get("permanent_delegate")) if solana else known(*(evm.get(k) for k in _OWNER_FACTS)),
        "liquidity": known(market.get("liquidity_usd")),
        "pool": known(security.get("lp_locked_percent"), security.get("lp_top_unlocked_percent")),
        "holders": holders,
        "copy": "answered" if score.get("recognised_asset") or score.get("imitates") or score.get("copy_checked") else "unknown",
        "trading": known(market.get("volume_h24")),
    }


def band_of(value: int) -> tuple[str, str]:
    return next(((band, label) for top, band, label in BANDS if value <= top), ("severe", "Severe risk"))


def finish(scored: dict[str, Any]) -> dict[str, Any]:
    """Add ``questions`` and ``verdict`` to a scored token's score (in place), and make ``verification`` agree. Returns it."""
    score = scored.get("score")
    if not isinstance(score, dict) or scored.get("claim_type") != "contract_address":
        return scored
    state = answers(scored)
    missing = [q for q, a in state.items() if a != "answered"]
    score["questions"] = {"answered": len(state) - len(missing), "total": len(state), "missing": missing,
                          "unknown": [q for q, a in state.items() if a == "unknown"]}
    if missing and score.get("verification") == "verified":
        score["verification"] = "partially_verified"
    value = score.get("risk_score")
    if value is None or score.get("no_market") or score.get("data_completeness") == "none" or score.get("bucket") != "risk_scored":
        score["verdict"] = {"band": "unscored", "label": "No score"}
        return scored
    band, label = band_of(value)
    open_questions = [q for q in CRITICAL if state[q] == "unknown"]
    if band == "low" and open_questions:
        band, label = "incomplete", "Incomplete"
    score["verdict"] = {"band": band, "label": label, **({"open": open_questions} if open_questions else {})}
    return scored


def questions_phrase(score: dict[str, Any]) -> str | None:
    """"7 of 9 questions answered; not answered: can holders sell it, ..." for text that quotes the state of a report."""
    q = score.get("questions")
    if not q:
        return None
    text = f"{q['answered']} of {q['total']} questions answered"
    return text + (f"; not answered: {', '.join(QUESTIONS[m] for m in q['missing'])}" if q["missing"] else "")
