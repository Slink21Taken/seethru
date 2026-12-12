"""
Accuracy benchmark: run Sentinel's real verification pipeline (live providers, no LLM) over bench/tokens.csv.

    python bench/run_bench.py --split test          # ~15 minutes: GoPlus allows about 10 keyless calls a minute

A token is FLAGGED when it scores above 35, i.e. lands in the bands the UI calls "Elevated", "High" or "Severe".

Most of the scam tokens died years ago, so "its liquidity is gone" would catch them without any skill. The report therefore
also gives the CONTRACT-ONLY rate: every market signal is replaced by a healthy listing, as if the scam were still trading, and
only what the contract, its owner and its holders reveal is scored. That is the harder and more honest number.
"""
from __future__ import annotations

import argparse
import copy
import csv
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / ".env")
from chains import normalize_chain  # noqa: E402
from orchestrate import orchestrate_candidate  # noqa: E402
from score import score_candidate  # noqa: E402

FLAG_ABOVE = 35
SECONDS_PER_TOKEN = 7.0


def healthy_market() -> dict:
    return {"tool": "dexscreener", "status": "ok", "error": None, "attempts": 1, "data": {
        "found": True, "liquidity_usd": 90_000, "pair_created_at": (time.time() - 60 * 86400) * 1000, "pair_count": 2, "dead_pair_count": 0,
        "buys_h1": 100, "sells_h1": 90, "price_change_h1": 0.0, "price_change_h6": 0.0, "profile_claimed": True, "socials": ["x"], "websites": ["x"]}}


def evaluate(row: dict) -> dict:
    cand = {"claim_type": "contract_address", "ticker": None, "contract_address": row["address"], "chain": normalize_chain(row["chain"]),
            "summary": "benchmark", "source": "bench"}
    for _ in range(4):           # a rate-limited check says nothing about Sentinel's accuracy: wait and ask again
        result = orchestrate_candidate(cand, helius_api_key=os.environ.get("HELIUS_API_KEY")).to_dict()
        if all(t["status"] == "ok" for t in result["tool_results"].values()):
            break
        time.sleep(30)
    live = score_candidate(result)
    contract = copy.deepcopy(result)
    contract["tool_results"]["dexscreener"] = healthy_market()      # no symbol, so stablecoin imitation is not counted here
    alone = score_candidate(contract)       # 90K liquidity: high enough to be unremarkable, too low to trigger the staged-market rule
    security = result["tool_results"].get("goplus") or result["tool_results"].get("helius") or {}
    return {**row, "score": live.risk_score, "completeness": live.data_completeness, "contract_only": alone.risk_score,
            "unavailable": [n for n, t in result["tool_results"].items() if t["status"] != "ok"],
            "sell_test": ((result["tool_results"].get("sell_test") or {}).get("data") or {}).get("verdict"),
            "contract_data": security.get("status") == "ok" and bool((security.get("data") or {}).get("found")),
            "reasons": [r for r in live.reasons if "(+" in r]}


def rate(hits: int, total: int) -> str:
    """Share with a 95% Wilson interval: with samples this small the uncertainty belongs next to the number."""
    if not total:
        return "n/a"
    p, z = hits / total, 1.96
    d = 1 + z * z / total
    mid, half = (p + z * z / (2 * total)) / d, z * ((p * (1 - p) / total + z * z / (4 * total * total)) ** 0.5) / d
    return f"{hits}/{total} = {p:.0%} (95% CI {max(0, mid - half):.0%} to {min(1, mid + half):.0%})"


def report(rows: list[dict], split: str) -> str:
    by = {k: [r for r in rows if r["label"] == k] for k in ("scam", "drained", "established")}
    def scored(r): return r["completeness"] != "none" and r["score"] is not None
    def flagged(r): return scored(r) and r["score"] > FLAG_ABOVE
    def looks_fine(r): return scored(r) and r["score"] <= 15
    bad, good = by["scam"] + by["drained"], by["established"]
    readable = [r for r in by["scam"] if r["contract_data"]]
    tested = [r for r in by["scam"] if r["sell_test"] in ("blocked", "sellable", "mixed")]
    cleared = [r for r in good if r["sell_test"] in ("blocked", "sellable", "mixed")]
    big = [r for r in good if int(r["source"].split()[-1]) <= 250]
    lines = [
        f"# Sentinel accuracy benchmark ({split} split)", "",
        f"Run {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC with live data. Flagged = score above {FLAG_ABOVE} (\"Elevated\" and worse).", "",
        "| Question | Result |", "|---|---|",
        f"| Reported scams flagged (Ethereum, BSC) | {rate(sum(map(flagged, by['scam'])), len(by['scam']))} |",
        f"| ... from the contract alone, as if still trading normally | {rate(sum(r['contract_only'] > FLAG_ABOVE for r in readable), len(readable))} of those with contract data |",
        f"| ... where the sell test could run: holders found unable to sell | {rate(sum(r['sell_test'] == 'blocked' for r in tested), len(tested))} |",
        f"| Any scam or drained token shown as low risk (15 or less) | {rate(sum(map(looks_fine, bad)), len(bad))} |",
        f"| Drained Solana tokens: flagged / shown as unverified with no score | {sum(map(flagged, by['drained']))} / {sum(not scored(r) for r in by['drained'])} of {len(by['drained'])} |",
        f"| Established tokens wrongly flagged | {rate(sum(map(flagged, good)), len(good))} |",
        f"| ... among the 250 largest coins | {rate(sum(map(flagged, big)), len(big))} |",
        f"| Established tokens the sell test wrongly called unsellable | {rate(sum(r['sell_test'] == 'blocked' for r in cleared), len(cleared))} |", "",
        "## Established tokens that were flagged", ""]
    lines += [f"- {r['detail']} ({r['chain']}, {r['source'].replace('CoinGecko market-cap ', '')}): {r['score']}. " + "; ".join(r["reasons"]) for r in good if flagged(r)] or ["- none"]
    lines += ["", "## Scams that were missed", ""]
    lines += [f"- `{r['address']}` ({r['chain']}, {r['detail']}): {r['score']}, {r['completeness']}, sell test {r['sell_test']}. " + "; ".join(r["reasons"])
              for r in bad if scored(r) and not flagged(r)] or ["- none"]
    lines += ["", "## Limits", "",
              f"- Tokens with a provider still unavailable after four tries: {sum(bool(r['unavailable']) for r in rows)}.",
              "- Scam labels: Sun et al. (arXiv 2403.16082), Ethereum and BSC incidents from 2020 to 2023. Most of these tokens no longer trade.",
              "- Drained labels: SolRPDS (CC BY 4.0), Solana pools of 2024 that were emptied within three days. Suspected, not proven, rug pulls.",
              "- Established = listed on CoinGecko with a supported contract. It is not a claim that they carry no risk.",
              "- Scores are live, so a later run can differ. GoPlus may know some of these scams already; its flags are one of Sentinel's inputs."]
    return "\n".join(lines) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", choices=["dev", "test"], default="test")
    args = ap.parse_args()
    here = Path(__file__).parent
    with (here / "tokens.csv").open(encoding="utf-8") as fh:
        tokens = [r for r in csv.DictReader(fh) if r["split"] == args.split]
    rows = []
    for i, row in enumerate(tokens, 1):
        started = time.monotonic()
        rows.append(evaluate(row))
        r = rows[-1]
        print(f"{i}/{len(tokens)} {r['label']:<11} {r['chain']:<9} score={r['score']} contract={r['contract_only']} {r['completeness']} {r['detail']}", flush=True)
        time.sleep(max(0.0, SECONDS_PER_TOKEN - (time.monotonic() - started)))
    (here / f"results_{args.split}.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")
    text = report(rows, args.split)
    (here / f"RESULTS_{args.split}.md").write_text(text, encoding="utf-8")
    print("\n" + text)


if __name__ == "__main__":
    main()
