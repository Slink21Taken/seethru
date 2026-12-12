"""
Build bench/tokens.csv: labelled tokens for the accuracy benchmark. Labels come from OTHER people's work, never from Sentinel
or from the providers it queries.

  scam            Sun et al., "SoK: Comprehensive Analysis of Rug Pull Causes, Datasets, and Detection Tools" (arXiv 2403.16082),
                  github.com/dianxiang-sun/rug_pull_dataset: reported incidents on Ethereum and BSC, 2020-2023.
  drained         Alhaidari et al., "SolRPDS" (CODASPY 2025), github.com/DeFiLabX/SolRPDS, CC BY 4.0: Solana pools of 2024 whose
                  liquidity was added once and fully removed within three days. Suspected, not proven, rug pulls.
  established     CoinGecko coins with a contract on a supported chain, half from market-cap ranks 1-250 and half from 251-750.
                  "Established" means listed and traded. It does NOT mean risk-free.

Splits: every token used while changing the rules is in "dev". "test" is drawn fresh with a fixed seed, excludes everything in dev,
and is run once. After any further tuning: move "test" into "dev" and draw a new one (new SEED).

    python bench/build_tokens.py <old tokens.csv> <also-seen.json> <rugpull_full_dataset_new.csv> <solrpds_2024.csv> <coins-list.json> <markets1.json> <markets2.json> <markets3.json>
"""
import csv
import json
import random
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

SEED = 20261213
PLATFORMS = {"ethereum": "ethereum", "binance-smart-chain": "bsc", "solana": "solana", "base": "base", "arbitrum-one": "arbitrum",
             "polygon-pos": "polygon", "optimistic-ethereum": "optimism", "avalanche": "avalanche"}
FIELDS = ["split", "label", "chain", "address", "detail", "source"]


def _when(text: str) -> datetime:
    return datetime.strptime(text[:19], "%Y-%m-%d %H:%M:%S")


def main(old: str, also_seen: str, rugs: str, solrpds: str, coins: str, *markets: str) -> None:
    rng = random.Random(SEED)
    with open(old, encoding="utf-8") as fh:
        dev = [{**r, "split": "dev"} for r in csv.DictReader(fh)]
    seen = {r["address"].lower() for r in dev} | {t["address"].lower() for t in json.load(open(also_seen, encoding="utf-8"))}

    with open(rugs, encoding="utf-8", errors="ignore") as fh:
        rows = [r for r in csv.DictReader(fh) if len(r["address"].strip()) == 42 and r["address"].strip().lower() not in seen]
    common = [r for r in rows if r["Type"].strip() == "Transaction Limitation"]      # honeypots: 87% of the dataset, half of our sample
    other = [r for r in rows if r["Type"].strip() != "Transaction Limitation"]
    test = [("scam", "ethereum" if r["Chain"].strip() == "ETH" else "bsc", r["address"].strip(), r["Type"].strip(), "Sun et al. 2024")
            for r in rng.sample(common, 22) + rng.sample(other, 22)]

    with open(solrpds, encoding="utf-8") as fh:
        pools = list(csv.DictReader(fh))
    uses = Counter(r["MINT"] for r in pools)
    drained = [r for r in pools if uses[r["MINT"]] == 1 and r["INACTIVITY_STATUS"] == "Inactive" and float(r["TOTAL_ADDED_LIQUIDITY"] or 0) > 0
               and 0.99 <= float(r["ADD_TO_REMOVE_RATIO"] or 0) <= 1.01 and r["LAST_SWAP_TIMESTAMP"] not in ("", "null")
               and (_when(r["LAST_POOL_ACTIVITY_TIMESTAMP"]) - _when(r["FIRST_POOL_ACTIVITY_TIMESTAMP"])).days < 3]
    test += [("drained", "solana", r["MINT"], "pool fully removed within 3 days", "SolRPDS 2025") for r in rng.sample(drained, 20)]

    platforms = {c["id"]: c.get("platforms") or {} for c in json.load(open(coins, encoding="utf-8"))}
    big, mid = [], []
    for path in markets:
        for coin in json.load(open(path, encoding="utf-8")):
            hit = next(((PLATFORMS[p], a) for p, a in platforms.get(coin["id"], {}).items() if p in PLATFORMS and a), None)
            if hit and hit[1].lower() not in seen:
                (big if (coin["market_cap_rank"] or 9999) <= 250 else mid).append((*hit, coin["symbol"].upper(), f"CoinGecko market-cap rank {coin['market_cap_rank']}"))
    print("eligible: scams", len(common), len(other), "drained", len(drained), "established", len(big), len(mid))
    test += [("established", *t) for t in rng.sample(big, min(30, len(big))) + rng.sample(mid, 30)]

    with Path(__file__).with_name("tokens.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, FIELDS)
        w.writeheader()
        w.writerows(dev)
        w.writerows({"split": "test", **dict(zip(FIELDS[1:], t))} for t in test)
    print("dev", len(dev), "test", Counter((t[0], t[1]) for t in test))


if __name__ == "__main__":
    main(*sys.argv[1:])
