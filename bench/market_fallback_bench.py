"""
Market-fallback benchmark: does a score built on GeckoTerminal / Birdeye data mean the same as one built on DexScreener's?

    python bench/market_fallback_bench.py collect     # live, ~45 min (GoPlus allows ~10 keyless calls a minute)
    python bench/market_fallback_bench.py enrich      # live: Birdeye ages (and overviews past the first pass's cap)
    python bench/market_fallback_bench.py report      # offline: re-score the saved data with the current rules

collect: for every token in bench/tokens.csv plus a fresh live sample (new pools and trending pools from GeckoTerminal), run
the normal pipeline once (DexScreener path, with GoPlus / Helius / sell test), and separately fetch GeckoTerminal's and
Birdeye's records. Everything is saved to bench/market_fallback_raw.json.

report: score each token four ways from the SAME contract data, changing only the market source:
    dexscreener      what Sentinel does today (the reference)
    merged           GeckoTerminal + Birdeye, as orchestrate.py does when DexScreener fails
    geckoterminal    GeckoTerminal alone (Birdeye down or no key)
    birdeye          Birdeye alone (GeckoTerminal rate-limited)
and compare against the reference and against the labels. Writes bench/RESULTS_market_fallback.md.

Birdeye costs 18 compute units a call (30,000 a month on the free plan). It is called for every token with a market on
DexScreener or GeckoTerminal, plus a capped sample of the rest, so the run spends about 3,500 units.
"""
from __future__ import annotations

import argparse
import copy
import csv
import json
import os
import random
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / ".env")
import requests  # noqa: E402

import market_fallback as mf  # noqa: E402
from chains import normalize_chain  # noqa: E402
from orchestrate import orchestrate_candidate  # noqa: E402
from score import score_candidate  # noqa: E402

HERE = Path(__file__).parent
RAW = HERE / "market_fallback_raw.json"
FLAG_ABOVE = 35
SECONDS_PER_TOKEN = 7.0
BIRDEYE_DEAD_SAMPLE = 30          # tokens with no market anywhere that still get a Birdeye call (does Birdeye keep stale data?)
BIRDEYE_CAP = 230
FRESH_PER_CHAIN = 10
TRENDING = 20
VARIANTS = ("dexscreener", "merged", "geckoterminal", "birdeye")


# ----------------------------------------------------------------------------- collect
def fresh_sample() -> list[dict]:
    """Unlabelled live tokens: new pools (young launches, where the market rules matter most) and trending pools."""
    out, seen = [], set()

    def add(pools: list, label: str) -> None:
        for p in pools:
            tid = str((((p.get("relationships") or {}).get("base_token") or {}).get("data") or {}).get("id") or "")
            net, _, address = tid.partition("_")
            chain = mf.GT_NETWORK_TO_CHAIN.get(net)
            if chain and address and address.lower() not in seen:
                seen.add(address.lower())
                out.append({"split": "live", "label": label, "chain": chain, "address": address,
                            "detail": (p.get("attributes") or {}).get("name") or "", "source": "GeckoTerminal " + label})

    def get(path: str) -> list:
        for attempt in range(5):
            time.sleep(8)
            r = requests.get(f"{mf.GT_BASE}{path}", params={"page": 1}, timeout=10)
            if r.status_code != 429:
                r.raise_for_status()
                return r.json().get("data") or []
            time.sleep(20 * (attempt + 1))
        r.raise_for_status()
        return []

    for net in ("solana", "eth", "bsc", "base"):
        add(get(f"/networks/{net}/new_pools")[:FRESH_PER_CHAIN * 2], "new_launch")
    add(get("/networks/trending_pools")[:TRENDING * 2], "trending")
    by_label: dict[str, list[dict]] = {}
    for t in out:
        by_label.setdefault(t["label"], []).append(t)
    keep = [t for t in by_label.get("new_launch", []) if t["chain"]][: FRESH_PER_CHAIN * 4] + by_label.get("trending", [])[:TRENDING]
    return keep


def fetch_gt(address: str, chain: str) -> tuple[dict | None, str | None]:
    """GeckoTerminal with patience: the benchmark can wait out its ~10-a-minute keyless limit, a user's check cannot."""
    err = None
    for attempt in range(4):
        try:
            return mf.call_geckoterminal(address, chain), None
        except Exception as exc:  # noqa: BLE001
            err = type(exc).__name__ + ": " + str(exc)[:80]
            if "429" not in err and "rate limited" not in err:
                break
            time.sleep(20 * (attempt + 1))
    return None, err


def collect() -> None:
    key = os.environ.get("BIRDEYE_API_KEY")
    with (HERE / "tokens.csv").open(encoding="utf-8") as fh:
        tokens = list(csv.DictReader(fh))
    live = HERE / "market_fallback_live_tokens.json"     # drawn once, so a resumed run checks the same tokens
    if not live.exists():
        live.write_text(json.dumps(fresh_sample(), indent=1))
    tokens += json.loads(live.read_text())
    print(f"{len(tokens)} tokens", flush=True)
    rows = json.loads(RAW.read_text()) if RAW.exists() else []
    for r in rows:                      # an earlier run lost these to GeckoTerminal's rate limit: ask again
        if r.get("geckoterminal_error"):
            r["geckoterminal"], err = fetch_gt(r["address"], r["chain"])
            r.pop("geckoterminal_error", None)
            if err:
                r["geckoterminal_error"] = err
            time.sleep(7)
    done = {(r["chain"], r["address"]) for r in rows}
    rng = random.Random(20261213)
    birdeye_calls = sum(1 for r in rows if r.get("birdeye") is not None or r.get("birdeye_error"))
    dead_sampled = sum(1 for r in rows if r.get("birdeye_dead_sample"))
    for i, row in enumerate(tokens, 1):
        chain = normalize_chain(row["chain"])
        if (chain, row["address"]) in done:
            continue
        started = time.monotonic()
        cand = {"claim_type": "contract_address", "ticker": None, "contract_address": row["address"], "chain": chain,
                "summary": "benchmark", "source": "bench"}
        for _ in range(4):
            result = orchestrate_candidate(cand, helius_api_key=os.environ.get("HELIUS_API_KEY")).to_dict()
            if all(t["status"] == "ok" for t in result["tool_results"].values()):
                break
            time.sleep(30)
        result.pop("events", None)
        rec = {**row, "chain": chain, "result": result, "geckoterminal": None, "birdeye": None}
        rec["geckoterminal"], err = fetch_gt(row["address"], chain)
        if err:
            rec["geckoterminal_error"] = err
        has_market = bool(((result["tool_results"].get("dexscreener") or {}).get("data") or {}).get("found")) or \
            bool((rec["geckoterminal"] or {}).get("found"))
        sample_dead = not has_market and dead_sampled < BIRDEYE_DEAD_SAMPLE and rng.random() < 0.25
        if key and birdeye_calls < BIRDEYE_CAP and (has_market or sample_dead):
            birdeye_calls += 1
            dead_sampled += sample_dead
            rec["birdeye_dead_sample"] = sample_dead
            for attempt in range(3):
                try:
                    time.sleep(1.2)
                    rec["birdeye"] = mf.call_birdeye_market(row["address"], key, chain)
                    break
                except Exception as exc:  # noqa: BLE001
                    rec["birdeye_error"] = type(exc).__name__ + ": " + str(exc)[:80]
                    time.sleep(3)
        rows.append(rec)
        d = (result["tool_results"].get("dexscreener") or {}).get("data") or {}
        print(f"{i}/{len(tokens)} {row['label']:<11} {chain:<9} dex={d.get('liquidity_usd')!s:<14.14} "
              f"gt={(rec['geckoterminal'] or {}).get('liquidity_usd')!s:<14.14} be={(rec['birdeye'] or {}).get('liquidity_usd')!s:<14.14} "
              f"birdeye_calls={birdeye_calls}", flush=True)
        if i % 10 == 0:
            RAW.write_text(json.dumps(rows))
        time.sleep(max(0.0, SECONDS_PER_TOKEN - (time.monotonic() - started)))
    RAW.write_text(json.dumps(rows))
    print("saved", RAW)


def enrich() -> None:
    """Second pass: Birdeye overviews the first pass skipped (call cap), and Birdeye ages for every token Birdeye shows
    trading (used whenever GeckoTerminal gives no pool date, which is always the case in the Birdeye-only variant)."""
    key = os.environ["BIRDEYE_API_KEY"]
    rows = json.loads(RAW.read_text())
    calls = 0
    for i, r in enumerate(rows, 1):
        dex_found = bool(((r["result"]["tool_results"].get("dexscreener") or {}).get("data") or {}).get("found"))
        if r.get("birdeye") is None and (dex_found or mf.is_trading(r.get("geckoterminal"))):
            try:
                r["birdeye"] = mf.call_birdeye_market(r["address"], key, r["chain"], gate=lambda: time.sleep(1.2))
                r.pop("birdeye_error", None)
                calls += 1
            except Exception as exc:  # noqa: BLE001
                r["birdeye_error"] = type(exc).__name__ + ": " + str(exc)[:80]
        if mf.is_trading(r.get("birdeye")) and "birdeye_age" not in r:
            try:
                r["birdeye_age"] = mf.call_birdeye_age(r["address"], key, r["chain"], gate=lambda: time.sleep(1.2))
                calls += 1
            except Exception as exc:  # noqa: BLE001
                r["birdeye_age_error"] = type(exc).__name__ + ": " + str(exc)[:80]
        if i % 20 == 0:
            RAW.write_text(json.dumps(rows))
            print(f"{i}/{len(rows)} birdeye calls this pass: {calls}", flush=True)
    RAW.write_text(json.dumps(rows))
    print("enriched; birdeye calls:", calls)


# ----------------------------------------------------------------------------- re-score
def variant(result: dict, gt: dict | None, be: dict | None, which: str, age: dict | None = None) -> dict:
    """The saved pipeline result with only the market source swapped, as orchestrate.py would build it."""
    if which == "dexscreener":
        return result
    out = copy.deepcopy(result)
    tr = out["tool_results"]
    tr["dexscreener"] = {"tool": "dexscreener", "status": "unavailable", "data": None, "error": "rate limited (HTTP 429)", "attempts": 1}
    records = {}
    if which in ("merged", "geckoterminal"):
        tr["geckoterminal"] = {"tool": "geckoterminal", "status": "ok" if gt is not None else "unavailable", "data": gt, "error": None, "attempts": 1}
        if gt is not None:
            records["geckoterminal"] = gt
    if which in ("merged", "birdeye") and be is not None and mf.needs_birdeye_age(gt if which == "merged" else None, be):
        be = mf.with_age(be, age)            # exactly what orchestrate._run_market_fallback does
    if which in ("merged", "birdeye"):
        tr["birdeye_market"] = {"tool": "birdeye_market", "status": "ok" if be is not None else "unavailable", "data": be, "error": None, "attempts": 1}
        if be is not None:
            records["birdeye"] = be
    merged = mf.merge_market(records)
    if merged is not None:
        tr["market"] = {"tool": "market", "status": "ok", "data": merged, "error": None, "attempts": 1}
    return out


def current_rules(rec: dict) -> dict:
    """Saved provider records re-normalised with today's rules (the raw pool lists were not kept: a GeckoTerminal record whose
    deepest pool is a bonding curve is treated as all-curve, which holds for every such token in this sample, see report)."""
    out = dict(rec)
    g, b = rec.get("geckoterminal"), rec.get("birdeye")
    if g and g.get("found") and mf.is_curve_dex(g.get("dex_id")) and "bonding_curve" not in g:
        out["geckoterminal"] = {**g, "liquidity_usd": None, "best_pair_liquidity_usd": None, "bonding_curve": True,
                                "bonding_curve_reserve_usd": g.get("liquidity_usd")}
    if b and b.get("found") and mf.implausible_liquidity(b.get("liquidity_usd"), b.get("volume_h24")):
        out["birdeye"] = {**b, "liquidity_usd": None, "reported_liquidity_usd": b.get("liquidity_usd")}
    return out


def scored(rec: dict, which: str) -> dict:
    rec = current_rules(rec)
    s = score_candidate(variant(rec["result"], rec.get("geckoterminal"), rec.get("birdeye"), which, rec.get("birdeye_age")))
    return {"score": s.risk_score, "completeness": s.data_completeness,
            "flag": s.risk_score is not None and s.data_completeness != "none" and s.risk_score > FLAG_ABOVE,
            "market_reasons": [r for r in s.reasons if "(+" in r and any(w in r for w in (
                "liquidity", "pair", "sell", "selloff", "social", "not found", "staged", "ticker"))],
            "reasons": [r for r in s.reasons if "(+" in r]}


def _ratio(a, b):
    a, b = mf._f(a), mf._f(b)
    return a / b if a and b and a > 0 and b > 0 else None


def report() -> None:
    rows = json.loads(RAW.read_text())
    usable = [r for r in rows if r.get("birdeye") is not None or r.get("geckoterminal") is not None]
    for r in rows:
        r["scores"] = {v: scored(r, v) for v in VARIANTS}

    def dex(r):
        return ((r["result"]["tool_results"].get("dexscreener") or {}).get("data") or {})

    def comparable(r, v):
        """Both sides produced a score (unscored / no-market cases are counted separately)."""
        a, b = r["scores"]["dexscreener"], r["scores"][v]
        return a["score"] is not None and b["score"] is not None and a["completeness"] != "none" and b["completeness"] != "none"

    lines = [f"# Market fallback benchmark", "",
             f"Run {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC on {len(rows)} tokens ({sum(r['split'] == 'live' for r in rows)} pulled live "
             f"today). Each token is scored with the same contract, holder and sell-test data; only the market source changes. "
             f"Flagged = score above {FLAG_ABOVE}.", ""]

    lines += ["## Rules this benchmark changed", "",
              "Each was found here and checked against the labels before it was kept.", "",
              "1. **Idle pools are not a market.** All 45 tokens DexScreener did not list but a fallback did had zero 24h volume and trades "
              "(stale \"liquidity\" up to $477K). Counted as markets, they gave a reported scam the long-history discount (50 -> 19). A "
              "fallback record now needs 24h trading to count (market_fallback.is_trading).",
              "2. **Launchpad bonding curves have no quoted depth.** DexScreener leaves their liquidity blank; GeckoTerminal showed a "
              "template figure (every four.meme launch exactly $2,054.81) and Birdeye about $0.05. That added a low-liquidity flag to 20 "
              "launches. Curves are now left out of liquidity, and a Birdeye figure under $1,000 with 100x that in daily volume is "
              "treated as unknown (it matched 20 launches and no established, scam or drained token).",
              "3. **Birdeye alone needs an age.** Without pool dates, old tokens (GRT, MANA, POL, ENA) lost the long-history discount and "
              "were flagged. When GeckoTerminal gives no date, a lower bound comes from Birdeye's price history (its creation-date "
              "endpoint needs a paid plan).", "",
              "Re-scoring uses the saved provider records with today's rules. One record (a drained token with a curve and a normal "
              "pool) was re-fetched live, because the saved summary could not separate the two.", ""]
    lines += ["## Agreement with the DexScreener score", "",
              "| Market source | Tokens scored both ways | Same flag | Score within 10 | Median abs. difference | Flag added | Flag removed |",
              "|---|---|---|---|---|---|---|"]
    for v in VARIANTS[1:]:
        both = [r for r in rows if comparable(r, v)]
        if not both:
            continue
        same = sum(r["scores"][v]["flag"] == r["scores"]["dexscreener"]["flag"] for r in both)
        close = sum(abs(r["scores"][v]["score"] - r["scores"]["dexscreener"]["score"]) <= 10 for r in both)
        med = statistics.median(abs(r["scores"][v]["score"] - r["scores"]["dexscreener"]["score"]) for r in both)
        added = sum(r["scores"][v]["flag"] and not r["scores"]["dexscreener"]["flag"] for r in both)
        removed = sum(not r["scores"][v]["flag"] and r["scores"]["dexscreener"]["flag"] for r in both)
        lines.append(f"| {v} | {len(both)} | {same}/{len(both)} = {same / len(both):.0%} | {close / len(both):.0%} | {med:.0f} | {added} | {removed} |")

    lines += ["", "## Against the labels", "",
              "| Market source | Established flagged | Scams + drained flagged | Scams + drained shown as 15 or less | Scams + drained with no score |",
              "|---|---|---|---|---|"]
    for v in VARIANTS:
        est = [r for r in rows if r["label"] == "established"]
        bad = [r for r in rows if r["label"] in ("scam", "drained")]
        s = lambda r: r["scores"][v]  # noqa: E731
        lines.append(f"| {v} | {sum(s(r)['flag'] for r in est)}/{len(est)} | {sum(s(r)['flag'] for r in bad)}/{len(bad)} | "
                     f"{sum(s(r)['score'] is not None and s(r)['completeness'] != 'none' and s(r)['score'] <= 15 for r in bad)}/{len(bad)} | "
                     f"{sum(s(r)['score'] is None or s(r)['completeness'] == 'none' for r in bad)}/{len(bad)} |")

    lines += ["", "## How far the raw figures differ from DexScreener's", "",
              "Ratio provider / DexScreener for tokens all three list (median, and the share more than 3x apart either way).", "",
              "| Field | GeckoTerminal median | GT >3x off | Birdeye median | Birdeye >3x off |", "|---|---|---|---|---|"]
    listed = [r for r in rows if dex(r).get("found") and (r.get("geckoterminal") or {}).get("found") and (r.get("birdeye") or {}).get("found")]
    for field in ("liquidity_usd", "volume_h24", "market_cap", "price_usd"):
        cells = []
        for src in ("geckoterminal", "birdeye"):
            ratios = [x for x in (_ratio(r[src].get(field), dex(r).get(field)) for r in listed) if x]
            if ratios:
                off = sum(x > 3 or x < 1 / 3 for x in ratios)
                cells += [f"{statistics.median(ratios):.2f}", f"{off}/{len(ratios)}"]
            else:
                cells += ["n/a", "n/a"]
        lines.append(f"| {field} | " + " | ".join(cells) + " |")
    ages = [(r["geckoterminal"].get("pair_created_at") or 0) - (dex(r).get("pair_created_at") or 0) for r in listed
            if r["geckoterminal"].get("pair_created_at") and dex(r).get("pair_created_at")]
    if ages:
        later = sum(a > 30 * 86_400_000 for a in ages)
        lines.append(f"\nPool age: GeckoTerminal's oldest pool is more than 30 days younger than DexScreener's pair for {later}/{len(ages)} tokens.")

    lines += ["", "## Tokens whose flag changes with the merged fallback", ""]
    changed = [r for r in rows if comparable(r, "merged") and r["scores"]["merged"]["flag"] != r["scores"]["dexscreener"]["flag"]]
    for r in changed:
        a, b = r["scores"]["dexscreener"], r["scores"]["merged"]
        lines.append(f"- {r['label']} {r['chain']} `{r['address'][:10]}…` {r['detail'][:30]}: DexScreener {a['score']} -> fallback {b['score']}. "
                     f"Only in fallback: {'; '.join(set(b['reasons']) - set(a['reasons'])) or '-'}. "
                     f"Only in DexScreener: {'; '.join(set(a['reasons']) - set(b['reasons'])) or '-'}")
    if not changed:
        lines.append("- none")
    lines += ["", "## Limits", "",
              f"- Birdeye was called for {sum(r.get('birdeye') is not None for r in rows)} tokens (those with a market, plus a sample of dead ones).",
              f"- GeckoTerminal errors: {sum(bool(r.get('geckoterminal_error')) for r in rows)}; Birdeye errors: {sum(bool(r.get('birdeye_error')) and r.get('birdeye') is None for r in rows)}.",
              "- Live tokens have no labels: for them only agreement with DexScreener is measured, not accuracy.",
              "- DexScreener is the reference because the thresholds were tuned on it, not because it is right."]
    text = "\n".join(lines) + "\n"
    (HERE / "RESULTS_market_fallback.md").write_text(text, encoding="utf-8")
    print(text)
    print(f"(usable rows with a fallback record: {len(usable)})")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["collect", "enrich", "report"])
    args = ap.parse_args()
    {"collect": collect, "enrich": enrich, "report": report}[args.mode]()
