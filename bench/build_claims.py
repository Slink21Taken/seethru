"""
Build the Claim Check benchmark: bench/claims.csv, every label taken from a source Seethru's claim pipeline does NOT read.

    python bench/build_claims.py          # ~20 minutes: CoinGecko's keyless API allows only a few calls a minute

Label sources (written into each row's `label_source`):
  ownership_renounced  the chain itself: EVM `owner()` via a public RPC node (zero address = renounced; a contract without
                       owner() gets no label), Solana mint + freeze authority via the public Solana RPC (both empty = renounced).
                       Seethru reads GoPlus and Helius instead.
  sellable             Honeypot.is's own buy/sell simulation (EVM: Ethereum, BNB Chain, Base). Seethru uses GoPlus and its own
                       holder sell test. Labelled false for a honeypot or a sell tax of 10% or more, true for a clean simulation.
  liquidity_locked     RugCheck (Solana): the LP share locked or burned in the token's deepest market. Seethru reads GoPlus.
                       True at 95% or more, false at 50% or less, no label in between.
  exchange_listing     CoinGecko's exchange tickers for the exact contract (non-stale tickers only). A contract CoinGecko does
                       not know is labelled "not listed". Seethru reads the exchanges' own market lists by ticker.
  news_event           True events: the regulator's own press release (URL in the row). False events: invented for this test.

Tokens: the held-out TEST split of bench/tokens.csv (established, scam and drained tokens), plus look-alike contracts that share
a famous ticker, found by Seethru's own ticker search (only their addresses are taken from it; labels come from CoinGecko).
"""
from __future__ import annotations

import csv
import json
import sys
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / ".env")
from chains import normalize_chain  # noqa: E402
from known_assets import known_stablecoin  # noqa: E402
from sell_test import rpc_url  # noqa: E402

OUT = ROOT / "bench" / "claims.csv"
UA = {"User-Agent": "Mozilla/5.0 (Seethru benchmark)", "Accept": "application/json"}
SOLANA_RPC = "https://api.mainnet-beta.solana.com"
CG_PLATFORM = {"ethereum": "ethereum", "bsc": "binance-smart-chain", "base": "base", "solana": "solana",
               "arbitrum": "arbitrum-one", "polygon": "polygon-pos"}
CG_EXCHANGE = {"binance": "binance", "coinbase": "gdax", "okx": "okex", "bybit": "bybit_spot", "kraken": "kraken"}
HONEYPOT_CHAIN = {"ethereum": 1, "bsc": 56, "base": 8453}
ZERO = "0x" + "0" * 40
LOOKALIKE_TICKERS = ["PEPE", "SHIB", "WIF", "BONK", "TRUMP", "USDC", "USDT", "LINK", "UNI", "PENGU", "FLOKI", "ARB"]

NEWS = [
    # (subject, label, label_source)
    ("SEC proposes broker-dealer financial responsibility amendments for crypto assets", "true",
     "https://www.sec.gov/newsroom/press-releases/2026-126-sec-proposes-amendments-broker-dealer-financial-responsibility-requirements-crypto-assets"),
    ("SEC charges eight entities over fake crypto asset trading platforms", "true",
     "https://www.sec.gov/newsroom/press-releases/2026-115-sec-eight-entities-used-fake-crypto-asset-trading-platforms-steal-more-37-million-us-investors"),
    ("CFTC advisory on crypto assets for financial resources requirements", "true",
     "https://www.cftc.gov/PressRoom/PressReleases/9331-26"),
    ("Binance delists Bitcoin", "false", "invented for this test"),
    ("SEC approves spot PEPE ETF", "false", "invented for this test"),
    ("VARA bans Bitcoin trading in Dubai", "false", "invented for this test"),
    ("Coinbase acquires Kraken", "false", "invented for this test"),
    ("Tether freezes all USDT on Solana", "false", "invented for this test"),
]


def get(url: str, *, tries: int = 4, wait: float = 20.0, **kw):
    for i in range(tries):
        try:
            r = requests.get(url, headers=UA, timeout=25, **kw)
        except requests.RequestException:
            time.sleep(wait)
            continue
        if r.status_code == 429:
            time.sleep(wait * (i + 1))
            continue
        return r
    return None


# ------------------------------------------------------------------ label sources
def evm_owner(chain: str, address: str) -> tuple[str | None, str]:
    url = rpc_url(chain)
    if not url:
        return None, ""
    try:
        r = requests.post(url, json={"jsonrpc": "2.0", "id": 1, "method": "eth_call",
                                     "params": [{"to": address, "data": "0x8da5cb5b"}, "latest"]}, timeout=20)
        res = r.json().get("result")
    except Exception:  # noqa: BLE001
        return None, ""
    if not res or res == "0x" or len(res) < 66:
        return None, ""                 # no owner() function: no label
    owner = "0x" + res[-40:]
    return ("true" if owner.lower() == ZERO else "false"), f"owner() = {owner} (public RPC)"


def solana_authorities(mint: str) -> tuple[str | None, str]:
    try:
        r = requests.post(SOLANA_RPC, json={"jsonrpc": "2.0", "id": 1, "method": "getAccountInfo",
                                            "params": [mint, {"encoding": "jsonParsed"}]}, timeout=20)
        info = (((r.json().get("result") or {}).get("value") or {}).get("data") or {}).get("parsed", {}).get("info") or {}
    except Exception:  # noqa: BLE001
        return None, ""
    if "mintAuthority" not in info and "freezeAuthority" not in info:
        return None, ""
    both_empty = not info.get("mintAuthority") and not info.get("freezeAuthority")
    return ("true" if both_empty else "false"), \
        f"mintAuthority={info.get('mintAuthority')} freezeAuthority={info.get('freezeAuthority')} (Solana RPC)"


def honeypot(chain: str, address: str) -> tuple[str | None, str]:
    cid = HONEYPOT_CHAIN.get(chain)
    if not cid:
        return None, ""
    r = get(f"https://api.honeypot.is/v2/IsHoneypot?address={address}&chainID={cid}", tries=2, wait=5)
    if r is None or r.status_code != 200:
        return None, ""
    d = r.json()
    hp = (d.get("honeypotResult") or {}).get("isHoneypot")
    sell = (d.get("simulationResult") or {}).get("sellTax")
    if hp is True:
        return "false", "Honeypot.is: isHoneypot"
    if d.get("simulationSuccess") and sell is not None:
        return ("false" if float(sell) >= 10 else "true"), f"Honeypot.is simulation: sell tax {sell}%"
    return None, ""


def rugcheck_lock(mint: str) -> tuple[str | None, str]:
    r = get(f"https://api.rugcheck.xyz/v1/tokens/{mint}/report", tries=2, wait=5)
    if r is None or r.status_code != 200:
        return None, ""
    markets = [m for m in r.json().get("markets") or [] if isinstance(m.get("lp"), dict)]
    if not markets:
        return None, ""

    def depth(m):
        lp = m["lp"]
        return float(lp.get("quoteUSD") or 0) + float(lp.get("baseUSD") or 0)
    main = max(markets, key=depth)
    pct = main["lp"].get("lpLockedPct")
    if pct is None or depth(main) <= 0:
        return None, ""
    pct = float(pct)
    label = "true" if pct >= 95 else "false" if pct <= 50 else None
    return label, f"RugCheck: {pct:.1f}% of LP locked in the deepest market ({main.get('marketType')})"


_CG: dict[tuple[str, str], dict | None] = {}


def coingecko(chain: str, address: str) -> dict | None:
    """{"id", "exchanges": set} for the exact contract, {} when CoinGecko does not know it, None when it could not be read."""
    key = (chain, address.lower())
    if key in _CG:
        return _CG[key]
    platform = CG_PLATFORM.get(chain)
    if not platform:
        return None
    addr = address if chain == "solana" else address.lower()
    r = get(f"https://api.coingecko.com/api/v3/coins/{platform}/contract/{addr}?localization=false&tickers=true&market_data=false"
            f"&community_data=false&developer_data=false", wait=25)
    time.sleep(7)
    if r is None:
        out = None
    elif r.status_code == 404:
        out = {}
    elif r.status_code != 200:
        out = None
    else:
        d = r.json()
        tickers = d.get("tickers") or []
        out = {"id": d.get("id"), "exchanges": {t["market"]["identifier"] for t in tickers if not t.get("is_stale")},
               "full": len(tickers) < 100}
    _CG[key] = out
    return out


def cg_listed(info: dict, exchange: str) -> tuple[str | None, str]:
    if info == {}:
        return "false", "CoinGecko does not know this contract"
    ident = CG_EXCHANGE[exchange]
    if ident in info["exchanges"]:
        return "true", f"CoinGecko {info['id']}: live ticker on {ident}"
    if not info["full"]:
        r = get(f"https://api.coingecko.com/api/v3/coins/{info['id']}/tickers?exchange_ids={ident}", wait=25)
        time.sleep(7)
        if r is None or r.status_code != 200:
            return None, ""
        live = [t for t in r.json().get("tickers") or [] if not t.get("is_stale")]
        if live:
            return "true", f"CoinGecko {info['id']}: live ticker on {ident}"
    return "false", f"CoinGecko {info['id']}: no live ticker on {ident}"


# ------------------------------------------------------------------ token sets
def tokens() -> list[dict]:
    out = []
    with open(ROOT / "bench" / "tokens.csv") as f:
        for row in csv.DictReader(f):
            if row["split"] == "test":
                out.append({"group": row["label"], "chain": normalize_chain(row["chain"]), "address": row["address"],
                            "name": row["detail"]})
    return out


def lookalikes() -> list[dict]:
    import app
    out = []
    for t in LOOKALIKE_TICKERS:
        try:
            cands, _, _ = app._ticker_search_ex(t)
        except Exception:  # noqa: BLE001
            continue
        for c in cands[1:]:                     # the first is Seethru's own best guess for the real token: skip it
            chain, addr = normalize_chain(c.get("chain")), c.get("contract_address")
            if addr and chain in CG_PLATFORM and not known_stablecoin(chain, addr):
                out.append({"group": "lookalike", "chain": chain, "address": addr, "name": t})
                break
        time.sleep(2)
    return out


def main() -> None:
    rows: list[dict] = []

    def add(group, ctype, chain, address, subject, exchange, label, source):
        if label in ("true", "false"):
            rows.append({"group": group, "type": ctype, "chain": chain or "", "address": address or "", "subject": subject,
                         "exchange": exchange or "", "label": label, "label_source": source})

    toks = tokens() + lookalikes()
    print(f"{len(toks)} tokens", flush=True)
    for i, t in enumerate(toks, 1):
        chain, addr, name = t["chain"], t["address"], t["name"]
        if chain == "solana":
            add(t["group"], "ownership_renounced", chain, addr, name, "", *solana_authorities(addr))
            add(t["group"], "liquidity_locked", chain, addr, name, "", *rugcheck_lock(addr))
        else:
            add(t["group"], "ownership_renounced", chain, addr, name, "", *evm_owner(chain, addr))
            add(t["group"], "sellable", chain, addr, name, "", *honeypot(chain, addr))
        if t["group"] in ("established", "lookalike") or i % 3 == 0:      # every established/look-alike, a third of the rest
            info = coingecko(chain, addr)
            if info is not None:
                for ex in ("binance", "coinbase"):
                    add(t["group"], "exchange_listing", chain, addr, name, ex, *cg_listed(info, ex))
        print(f"  {i}/{len(toks)} {t['group']} {chain} {name}: {len(rows)} claims so far", flush=True)
    for subject, label, source in NEWS:
        add("news", "news_event", "", "", subject, "", label, source)
    with open(OUT, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["group", "type", "chain", "address", "subject", "exchange", "label", "label_source"])
        w.writeheader()
        w.writerows(rows)
    by = {}
    for r in rows:
        by.setdefault((r["type"], r["label"]), 0)
        by[(r["type"], r["label"])] += 1
    print(json.dumps({f"{k[0]}={k[1]}": v for k, v in sorted(by.items())}, indent=1))
    print(f"wrote {len(rows)} claims to {OUT}")


if __name__ == "__main__":
    main()
