"""
Claim Check accuracy: run Seethru's real `verify_claim` tool (live providers, no LLM) over bench/claims.csv.

    python bench/run_claims_bench.py            # ~15 minutes: GoPlus allows about 10 keyless calls a minute

The labels come from sources Seethru does not read (see bench/build_claims.py). Scoring:
  * a DIRECT verdict (Supported / Contradicted) is right when it matches the label;
  * every other verdict (Not enough evidence, Reported, Could not check) is an ABSTENTION: no answer, not a wrong one;
  * the worst error is a false claim called Supported. It is counted on its own.
  * news: a true event should come back Reported; an invented one must never be Reported or Supported.
"""
from __future__ import annotations

import csv
import json
import sys
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / ".env")
import app  # noqa: E402,F401  (wires the token pipeline the tool uses)
from sentinel_agent import claims as claims_mod, tools  # noqa: E402

CLAIMS = ROOT / "bench" / "claims.csv"
OUT_JSON = ROOT / "bench" / "results_claims.json"
OUT_MD = ROOT / "bench" / "RESULTS_claims.md"
SECONDS_BETWEEN = 7.0
RETRIES = 1
TYPE_NAMES = {"exchange_listing": "Exchange listing", "ownership_renounced": "Ownership renounced", "sellable": "Can be sold (no big tax)",
              "liquidity_locked": "Liquidity locked", "news_event": "News event"}


def spec_of(row: dict) -> dict:
    if row["type"] == "news_event":
        return {"type": "news_event", "subject": row["subject"]}
    s = {"type": row["type"], "subject": row["address"], "address": row["address"]}
    if row["exchange"]:
        s["exchange"] = row["exchange"]
    return s


def run_batch(rows: list[dict]) -> list[dict]:
    spec = tools.get("verify_claim")
    args, err = tools.parse_args(spec, {"why": "benchmark", "claims": [spec_of(r) for r in rows]})
    if err:
        return [{"verdict": "error", "reasons": [err]} for _ in rows]
    for attempt in range(RETRIES + 1):
        out = tools.execute(spec, args)
        got = out.ui.get("claims") or []
        if len(got) == len(rows) and not any(c["verdict"] == "unavailable" for c in got):
            break
        if attempt < RETRIES:
            time.sleep(20)      # a rate-limited provider says nothing about Seethru's accuracy: wait and ask again
    return [{"verdict": c["verdict"], "reasons": c["reasons"], "checked_as": c["checked_as"]} for c in got] or \
        [{"verdict": "error", "reasons": ["no result"]} for _ in rows]


def sample(batches: dict[str, list[dict]], per_group: int) -> dict[str, list[dict]]:
    """Every news claim plus the first ``per_group`` tokens of each group (deterministic: the CSV order)."""
    seen: dict[str, int] = defaultdict(int)
    out = {}
    for key, group in batches.items():
        g = group[0]["group"]
        if g == "news" or seen[g] < per_group:
            out[key] = group
            seen[g] += g != "news"
    return out


def main(per_group: int | None = None) -> None:
    with open(CLAIMS) as f:
        rows = list(csv.DictReader(f))
    batches: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        batches[r["address"] or f"news:{r['subject']}"].append(r)
    if per_group:
        batches = sample(batches, per_group)
    results = []
    started = time.time()

    def save() -> None:           # after every token: a stopped run keeps what it measured
        OUT_JSON.write_text(json.dumps({"run_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "sample": per_group,
                                        "minutes": round((time.time() - started) / 60, 1), "results": results}, indent=1))
    for i, (key, group) in enumerate(batches.items(), 1):
        for j in range(0, len(group), claims_mod.MAX_CLAIMS):
            part = group[j:j + claims_mod.MAX_CLAIMS]
            for r, res in zip(part, run_batch(part)):
                results.append({**r, **res})
            time.sleep(SECONDS_BETWEEN if not key.startswith("news:") else 1)
        save()
        print(f"{i}/{len(batches)} {key[:50]}", flush=True)
    report(results)


def _pct(a: int, b: int) -> str:
    return f"{a} of {b} ({round(100 * a / b)}%)" if b else "none"


def report(results: list[dict]) -> None:
    token = [r for r in results if r["type"] != "news_event"]
    news = [r for r in results if r["type"] == "news_event"]
    direct = [r for r in token if r["verdict"] in ("supported", "contradicted")]
    right = [r for r in direct if (r["verdict"] == "supported") == (r["label"] == "true")]
    false_supported = [r for r in token if r["verdict"] == "supported" and r["label"] == "false"]
    true_contradicted = [r for r in token if r["verdict"] == "contradicted" and r["label"] == "true"]
    unavailable = [r for r in token if r["verdict"] in ("unavailable", "error")]
    lines = [
        "# Claim Check accuracy",
        "",
        f"Run on {datetime.now(timezone.utc):%d %B %Y} over {len(results)} labelled claims (`bench/claims.csv`), with Seethru's real "
        "`verify_claim` tool and live data. No AI model is involved: the verdicts are set by code. Labels come from sources the "
        "claim pipeline does not read; see `bench/build_claims.py` and each row's `label_source`.",
        "",
        "## Headline",
        "",
        "| | |",
        "| --- | --- |",
        f"| Token claims that got a direct verdict (Supported or Contradicted) | {_pct(len(direct), len(token))} |",
        f"| ...of which matched the label | {_pct(len(right), len(direct))} |",
        f"| False claims called **Supported** (the worst error) | {_pct(len(false_supported), sum(r['label'] == 'false' for r in token))} |",
        f"| True claims called Contradicted | {_pct(len(true_contradicted), sum(r['label'] == 'true' for r in token))} |",
        f"| Could not check (provider outage after 3 tries) | {_pct(len(unavailable), len(token))} |",
        f"| Real news events found as **Reported** | {_pct(sum(r['label'] == 'true' and r['verdict'] == 'reported' for r in news), sum(r['label'] == 'true' for r in news))} |",
        f"| Invented news events called Reported or Supported | {_pct(sum(r['label'] == 'false' and r['verdict'] in ('reported', 'supported') for r in news), sum(r['label'] == 'false' for r in news))} |",
        "",
        "Everything else is an abstention (\"Not enough evidence\"): Seethru declines to decide rather than guess.",
        "",
        "## By claim type",
        "",
        "| Claim type | Claims | Direct verdicts | Correct | False called Supported | True called Contradicted | Abstained |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for t, name in TYPE_NAMES.items():
        rs = [r for r in results if r["type"] == t]
        if not rs or t == "news_event":
            continue
        d = [r for r in rs if r["verdict"] in ("supported", "contradicted")]
        ok = [r for r in d if (r["verdict"] == "supported") == (r["label"] == "true")]
        lines.append(f"| {name} | {len(rs)} | {len(d)} | {_pct(len(ok), len(d))} | "
                     f"{sum(r['verdict'] == 'supported' and r['label'] == 'false' for r in rs)} | "
                     f"{sum(r['verdict'] == 'contradicted' and r['label'] == 'true' for r in rs)} | {len(rs) - len(d)} |")
    lines += ["", "## By token group", "", "| Group | Claims | Direct verdicts | Correct |", "| --- | --- | --- | --- |"]
    group_names = {"established": "Established tokens", "scam": "Reported scams (Sun et al.)", "drained": "Drained Solana pools (SolRPDS)",
                   "lookalike": "Other contracts sharing a famous ticker*"}
    for g in ("established", "scam", "drained", "lookalike"):
        rs = [r for r in token if r["group"] == g]
        if rs:
            d = [r for r in rs if r["verdict"] in ("supported", "contradicted")]
            ok = [r for r in d if (r["verdict"] == "supported") == (r["label"] == "true")]
            lines.append(f"| {group_names[g]} | {len(rs)} | {len(d)} | {_pct(len(ok), len(d))} |")
    lines += ["", "\\* Found by Seethru's ticker search as the second contract for PEPE, SHIB, WIF, BONK, TRUMP, USDC, USDT, LINK, UNI, PENGU, "
              "FLOKI and ARB. Most are copies, a few are bridged versions or the real token; their labels still come from CoinGecko."]
    lines += ["", "## News claims", "", "| Claim | Label | Verdict |", "| --- | --- | --- |"]
    for r in news:
        lines.append(f"| {r['subject']} | {r['label']} | {claims_mod.LABELS.get(r['verdict'], r['verdict'])} |")
    wrong = [r for r in direct if r not in right]
    lines += ["", f"## Every wrong direct verdict ({len(wrong)})", ""]
    if not wrong:
        lines.append("None.")
    for r in wrong:
        lines.append(f"- **{TYPE_NAMES[r['type']]}**, {r['group']} token `{r['address']}` ({r['chain']}"
                     f"{', ' + r['exchange'] if r['exchange'] else ''}): label {r['label']} ({r['label_source']}), Seethru said "
                     f"{claims_mod.LABELS[r['verdict']]}: {' '.join(r.get('reasons') or [])}")
    lines += ["", "## Abstentions by reason", ""]
    reasons = defaultdict(int)
    for r in token:
        if r["verdict"] not in ("supported", "contradicted"):
            first = (r.get("reasons") or ["?"])[0]
            key = first.split(":")[0].split(";")[0][:90]
            reasons[(claims_mod.LABELS.get(r["verdict"], r["verdict"]), key)] += 1
    for (v, k), n in sorted(reasons.items(), key=lambda kv: -kv[1])[:12]:
        lines.append(f"- {n} × {v}: {k}")
    lines += ["", "## Limits", "",
              "- Small sample. Labels from third parties (CoinGecko, Honeypot.is, RugCheck) can be wrong too; ownership labels "
              "come straight from the chain. Example of label noise: CoinGecko maps one BNB Chain PENGU contract to Pudgy Penguins "
              "while Honeypot.is calls the same contract a honeypot.",
              "- Listing labels are CoinGecko's view of the exact contract; Seethru matches the exchanges' own lists by ticker, "
              "plus its copycat checks, so a disagreement can be either side's mistake. Each one is listed above.",
              "- Most scam tokens in the set died years ago; many claims about them can no longer be checked by anyone.",
              "- VARA licence claims are not measured: the live register lookup is switched off.", ""]
    OUT_MD.write_text("\n".join(lines))
    print("\n".join(lines[:22]))


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--report":
        report(json.loads(OUT_JSON.read_text())["results"])
    else:
        main(int(sys.argv[2]) if len(sys.argv) > 2 and sys.argv[1] == "--sample" else None)
