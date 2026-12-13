"""
market_fallback.py -- market data from GeckoTerminal and Birdeye when DexScreener cannot answer.

Why: on Render, DexScreener answered every request with HTTP 429. Its limit is per IP address and Render's outbound
addresses are shared by every service in a region, so other tenants can use it up. Birdeye is keyed (its limit is per
account), GeckoTerminal is keyless (per IP, like DexScreener). Both run, so the evidence and the model see both, and a
failure of either still leaves the other.

Honesty rules this module follows:
  * Each provider's answer is normalised into the field names call_dexscreener() returns, and EVERY record says where it came
    from ("source"). Nothing here is ever reported as DexScreener data.
  * A field a provider does not have is None ("unknown"), never a guess. Birdeye has 4h and 8h windows but no 6h window, so
    its 6h fields stay None rather than borrowing a neighbouring window.
  * DexScreener's "claimed profile" has no equivalent anywhere else, so profile_claimed is None in every fallback record.
  * The merged record lists which provider supplied each field (field_sources) and flags figures the providers disagree on.

Measured on 2026-12-13 (BONK): liquidity DexScreener $603K (30 pairs), GeckoTerminal $1.26M (20 pools), Birdeye $4.05M (419
markets). The figures are not interchangeable, which is why bench/market_fallback_bench.py compares the scores they produce.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from datetime import datetime
from typing import Any, Callable
from urllib.parse import quote

import requests

from chains import normalize_chain
from safety import SafeError

GT_BASE = "https://api.geckoterminal.com/api/v2"
BIRDEYE_BASE = "https://public-api.birdeye.so"
REQUEST_TIMEOUT_SECONDS = 6

# Sentinel chain name -> the provider's own network id (both lists checked live 2026-12-13).
GT_NETWORK = {"solana": "solana", "ethereum": "eth", "bsc": "bsc", "base": "base", "arbitrum": "arbitrum",
              "polygon": "polygon_pos", "optimism": "optimism", "avalanche": "avax"}
GT_NETWORK_TO_CHAIN = {v: k for k, v in GT_NETWORK.items()}
BIRDEYE_CHAIN = {"solana": "solana", "ethereum": "ethereum", "bsc": "bsc", "base": "base", "arbitrum": "arbitrum",
                 "polygon": "polygon", "optimism": "optimism", "avalanche": "avalanche"}

# Launchpad bonding curves are not pools anyone sells into at a quoted depth. DexScreener leaves their liquidity blank;
# GeckoTerminal fills in a template figure (every four.meme launch in the benchmark showed exactly $2,054.81, many pump.fun
# launches about $1,287). They are left out of the liquidity figure, as DexScreener does, so the two mean the same thing.
BONDING_CURVE_DEXES = ("pump.fun", "four.meme", "meteora dbc", "moonshot", "launchlab", "bonk.fun", "letsbonk")
# Birdeye counts no liquidity for a curve (about $0.05) while the token trades on it. A pool under this size cannot carry this
# many times its size in a day; in the benchmark the rule matched 20 launchpad tokens and no established, scam or drained one.
IMPLAUSIBLE_LIQUIDITY_USD, IMPLAUSIBLE_TURNOVER = 1_000, 100
GT_POOL_PAGE_SIZE = 20          # /tokens/{address}/pools returns at most this many pools per page
DEAD_POOL_USD = 50              # same "abandoned" threshold call_dexscreener uses for dead pairs
DISAGREEMENT_RATIO = 3.0        # providers' figures this far apart are flagged for the reader

# GeckoTerminal's FAQ says 30 keyless calls a minute per IP, CoinGecko's keyless docs say about 10; live on 2026-12-13 it
# answered 429 at roughly 9 a minute. Past this local budget the call fails at once (Birdeye still answers) instead of
# spending requests that will be refused.
GT_CALLS_PER_MINUTE = 10
_GT_LOCK = threading.Lock()
_GT_CALLS: deque[float] = deque()


def _gt_budget() -> None:
    now = time.monotonic()
    with _GT_LOCK:
        while _GT_CALLS and now - _GT_CALLS[0] > 60:
            _GT_CALLS.popleft()
        if len(_GT_CALLS) >= GT_CALLS_PER_MINUTE:
            raise SafeError("rate limited (local GeckoTerminal budget)")
        _GT_CALLS.append(now)


def _f(value: Any) -> float | None:
    """Providers send numbers as numbers or numeric strings; anything else is unknown."""
    if isinstance(value, bool):
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if out == out else None      # NaN -> unknown


def _i(value: Any) -> int | None:
    v = _f(value)
    return int(v) if v is not None else None


def _same_address(a: Any, b: Any) -> bool:
    a, b = str(a or ""), str(b or "")
    return a.lower() == b.lower() if a.startswith("0x") else a == b


def _iso_ms(value: Any) -> int | None:
    try:
        return int(datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp() * 1000)
    except (TypeError, ValueError):
        return None


def _empty(source: str) -> dict[str, Any]:
    return {"found": False, "source": source}


# ----------------------------------------------------------------------------- GeckoTerminal: one token
def call_geckoterminal(contract_address: str, chain: str | None = None) -> dict[str, Any]:
    """
    GeckoTerminal /networks/{net}/tokens/{address}/pools (one call: pools + token names + dex names). Activity is summed over
    the pools where the token sits on the same side as in its deepest pool, exactly as call_dexscreener does, so a pool priced
    by some other token cannot inflate it.

    Pair age is the OLDEST of those pools: GeckoTerminal dated BONK's deepest pool to May 2026 while DexScreener had December
    2022, so the deepest pool's own date can be its indexing date, not the market's age.
    """
    chain_id = normalize_chain(chain) or "solana"
    net = GT_NETWORK.get(chain_id)
    if not net:
        raise SafeError(f"GeckoTerminal does not cover {chain_id}")
    _gt_budget()
    resp = requests.get(f"{GT_BASE}/networks/{net}/tokens/{quote(contract_address, safe='')}/pools",
                        params={"include": "base_token,quote_token,dex", "page": 1},
                        headers={"accept": "application/json"}, timeout=REQUEST_TIMEOUT_SECONDS)
    if resp.status_code == 404:
        return _empty("geckoterminal")
    resp.raise_for_status()
    body = resp.json()
    pools = [p for p in (body.get("data") or []) if isinstance(p, dict) and isinstance(p.get("attributes"), dict)]
    if not pools:
        return _empty("geckoterminal")
    included = body.get("included") or []
    tokens = {i.get("id"): i.get("attributes") or {} for i in included if isinstance(i, dict) and i.get("type") == "token"}
    dexes = {i.get("id"): i.get("attributes") or {} for i in included if isinstance(i, dict) and i.get("type") == "dex"}

    def rel(p: dict, key: str) -> str:
        return str((((p.get("relationships") or {}).get(key) or {}).get("data") or {}).get("id") or "")

    def side(p: dict) -> str | None:
        for key, name in (("base_token", "base"), ("quote_token", "quote")):
            tid = rel(p, key)
            if tid.startswith(net + "_") and _same_address(tid[len(net) + 1:], contract_address):
                return name
        return None

    def reserve(p: dict) -> float:
        return _f(p["attributes"].get("reserve_in_usd")) or 0.0

    def dex_name(p: dict) -> str:
        return str((dexes.get(rel(p, "dex")) or {}).get("name") or rel(p, "dex") or "")

    def is_curve(p: dict) -> bool:
        return is_curve_dex(dex_name(p))

    mine = [p for p in pools if side(p)] or pools
    best = max(mine, key=reserve)
    role = side(best) or "base"
    same = [p for p in mine if (side(p) or "base") == role]
    a = best["attributes"]

    def total(group: str, window: str, key: str | None = None) -> float | None:
        vals = []
        for p in same:
            node = (p["attributes"].get(group) or {}).get(window)
            v = _f(node.get(key)) if key and isinstance(node, dict) else _f(node)
            if v is not None:
                vals.append(v)
        return sum(vals) if vals else None

    def trades(window: str, kind: str) -> int | None:
        if role == "quote":         # buying the base token is selling the quote token
            kind = "sells" if kind == "buys" else "buys"
        v = total("transactions", window, kind)
        return int(v) if v is not None else None

    identity = tokens.get(rel(best, "base_token" if role == "base" else "quote_token")) or {}
    other = tokens.get(rel(best, "quote_token" if role == "base" else "base_token")) or {}
    changes = (a.get("price_change_percentage") or {}) if role == "base" else {}
    created = [ms for ms in (_iso_ms(p["attributes"].get("pool_created_at")) for p in same) if ms]
    amm = [p for p in same if not is_curve(p)]
    liquidity = [reserve(p) for p in amm if p["attributes"].get("reserve_in_usd") is not None]
    curve_reserve = sum(reserve(p) for p in same if is_curve(p)) or None
    return {
        "found": True,
        "source": "geckoterminal",
        "token_role": role,
        "pair_address": a.get("address"),
        "pair_url": f"https://www.geckoterminal.com/{net}/pools/{a.get('address')}" if a.get("address") else None,
        "dex_id": dex_name(best) or None,
        "price_usd": _f(a.get("base_token_price_usd") if role == "base" else a.get("quote_token_price_usd")),
        "liquidity_usd": sum(liquidity) if liquidity else None,          # bonding curves excluded (see BONDING_CURVE_DEXES)
        "best_pair_liquidity_usd": None if is_curve(best) else _f(a.get("reserve_in_usd")),
        "bonding_curve": not amm,
        "bonding_curve_reserve_usd": curve_reserve,          # context only: a launchpad's template figure, not sellable depth
        "pairs_truncated": len(pools) >= GT_POOL_PAGE_SIZE,
        "pair_created_at": min(created) if created else None,
        "fdv": _f(a.get("fdv_usd")) if role == "base" else None,
        "market_cap": _f(a.get("market_cap_usd")) if role == "base" else None,
        "pair_count": len(pools),
        "dead_pair_count": sum(1 for p in pools if p is not best and not is_curve(p) and reserve(p) < DEAD_POOL_USD),
        "base_token_name": identity.get("name"),
        "base_token_symbol": identity.get("symbol"),
        "quote_token_symbol": other.get("symbol"),
        "volume_m5": total("volume_usd", "m5"),
        "volume_h1": total("volume_usd", "h1"),
        "volume_h6": total("volume_usd", "h6"),
        "volume_h24": total("volume_usd", "h24"),
        "buys_m5": trades("m5", "buys"), "sells_m5": trades("m5", "sells"),
        "buys_h1": trades("h1", "buys"), "sells_h1": trades("h1", "sells"),
        "buys_h6": trades("h6", "buys"), "sells_h6": trades("h6", "sells"),
        "buys_h24": trades("h24", "buys"), "sells_h24": trades("h24", "sells"),
        "price_change_m5": _f(changes.get("m5")),
        "price_change_h1": _f(changes.get("h1")),
        "price_change_h6": _f(changes.get("h6")),
        "price_change_h24": _f(changes.get("h24")),
        "profile_claimed": None,        # a DexScreener-only notion
        "socials": [],
        "websites": [],
    }


def implausible_liquidity(liquidity: float | None, volume_h24: float | None) -> bool:
    """A liquidity figure too small for the day's trading to be a real pool (see IMPLAUSIBLE_*)."""
    return liquidity is not None and liquidity < IMPLAUSIBLE_LIQUIDITY_USD and \
        (volume_h24 or 0.0) > IMPLAUSIBLE_TURNOVER * max(liquidity, 0.01)


def is_curve_dex(name: str | None) -> bool:
    n = str(name or "").lower().replace("-", " ").replace("_", " ").replace(".", " ")
    return any(c.replace(".", " ") in n for c in BONDING_CURVE_DEXES)


# ----------------------------------------------------------------------------- Birdeye: one token
def call_birdeye_market(contract_address: str, api_key: str, chain: str | None = None,
                        gate: Callable[[], None] | None = None) -> dict[str, Any]:
    """
    Birdeye /defi/token_overview (18 compute units; the free plan has 30,000 a month). Birdeye aggregates every market it
    knows (419 for BONK), so its liquidity is far higher than a sum over the top pools; it has no pool list, so pool age,
    pool count and dead pools are unknown. It does carry holders, socials and short-window trade counts.

    ``gate`` spaces calls (the free key allows one request a second); orchestrate passes its shared Birdeye gate.
    """
    chain_id = normalize_chain(chain) or "solana"
    bchain = BIRDEYE_CHAIN.get(chain_id)
    if not bchain:
        raise SafeError(f"Birdeye does not cover {chain_id}")
    if gate:
        gate()
    resp = requests.get(f"{BIRDEYE_BASE}/defi/token_overview", params={"address": contract_address},
                        headers={"X-API-KEY": api_key, "x-chain": bchain, "accept": "application/json"},
                        timeout=REQUEST_TIMEOUT_SECONDS)
    resp.raise_for_status()
    payload = resp.json()
    if not isinstance(payload, dict) or not payload.get("success"):
        raise SafeError("Birdeye returned no data")
    d = payload.get("data") or {}
    # An unknown token comes back as HTTP 200 with every figure null (checked live with 0x...dEaD).
    if not isinstance(d, dict) or (d.get("price") is None and not _f(d.get("liquidity")) and not _f(d.get("v24hUSD"))):
        return _empty("birdeye")
    liquidity, volume = _f(d.get("liquidity")), _f(d.get("v24hUSD")) or 0.0
    implausible = implausible_liquidity(liquidity, volume)
    ext = d.get("extensions") or {}
    socials = [{"type": k, "url": ext[k]} for k in ("twitter", "telegram", "discord") if isinstance(ext.get(k), str) and ext[k]]
    website = ext.get("website") if isinstance(ext.get("website"), str) else None
    return {
        "found": True,
        "source": "birdeye",
        "pair_url": f"https://birdeye.so/token/{contract_address}?chain={bchain}",
        "price_usd": _f(d.get("price")),
        "liquidity_usd": None if implausible else liquidity,
        **({"reported_liquidity_usd": liquidity, "liquidity_note": "Birdeye's figure is too small for the volume traded "
            "(typical of a launchpad bonding curve), so it is treated as unknown"} if implausible else {}),
        "market_cap": _f(d.get("marketCap")),
        "fdv": _f(d.get("fdv")),
        "pair_count": _i(d.get("numberMarkets")),
        "dead_pair_count": None,
        "pair_created_at": None,
        "base_token_name": d.get("name"),
        "base_token_symbol": d.get("symbol"),
        "volume_m5": _f(d.get("v5mUSD")), "volume_h1": _f(d.get("v1hUSD")), "volume_h6": None, "volume_h24": _f(d.get("v24hUSD")),
        "buys_m5": _i(d.get("buy5m")), "sells_m5": _i(d.get("sell5m")),
        "buys_h1": _i(d.get("buy1h")), "sells_h1": _i(d.get("sell1h")),
        "buys_h6": None, "sells_h6": None,
        "buys_h24": _i(d.get("buy24h")), "sells_h24": _i(d.get("sell24h")),
        "price_change_m5": _f(d.get("priceChange5mPercent")),
        "price_change_h1": _f(d.get("priceChange1hPercent")),
        "price_change_h6": None,
        "price_change_h24": _f(d.get("priceChange24hPercent")),
        "holder_count": _i(d.get("holder")),
        "unique_wallets_h24": _i(d.get("uniqueWallet24h")),
        "last_trade_unix_time": _i(d.get("lastTradeUnixTime")),
        "profile_claimed": None,
        "socials": socials,
        "websites": [website] if website else [],
    }


# ----------------------------------------------------------------------------- Birdeye: how long has it traded?
AGE_WINDOW_DAYS = 400            # covers the 365-day "long held" and 180-day "established" thresholds in score.py
AGE_YOUNG_DAYS = 10              # first weekly point this recent: look again by the hour
AGE_HOURLY_WINDOW_DAYS = 3       # the young-pair penalty only applies under 24 hours


def _first_price_time(address: str, api_key: str, bchain: str, interval: str, since: int, until: int,
                      gate: Callable[[], None] | None) -> int | None:
    if gate:
        gate()
    resp = requests.get(f"{BIRDEYE_BASE}/defi/history_price",
                        params={"address": address, "address_type": "token", "type": interval, "time_from": since, "time_to": until},
                        headers={"X-API-KEY": api_key, "x-chain": bchain, "accept": "application/json"},
                        timeout=REQUEST_TIMEOUT_SECONDS)
    resp.raise_for_status()
    items = ((resp.json() or {}).get("data") or {}).get("items") or []
    times = [t for t in (_i(i.get("unixTime")) for i in items if isinstance(i, dict)) if t]
    return min(times) if times else None


def call_birdeye_age(contract_address: str, api_key: str, chain: str | None = None,
                     gate: Callable[[], None] | None = None, now: float | None = None) -> dict[str, Any]:
    """
    A LOWER BOUND on how long the token has traded, from Birdeye's price history (25 compute units, +25 for a token under
    10 days old). Birdeye's creation-date endpoint needs a paid plan (HTTP 401 on the free key, checked 2026-12-13), and
    without any age a fallback check cannot recognise an old, widely held token: in the benchmark, Birdeye-only scores
    flagged GRT, MANA, POL and ENA for powers that the "long history" rule discounts.

    Every rounding errs toward YOUNGER: a weekly point counts from the END of its week, and a token seen at the start of the
    window is "at least" that old. ``pair_created_at`` is in milliseconds like DexScreener's.
    """
    chain_id = normalize_chain(chain) or "solana"
    bchain = BIRDEYE_CHAIN.get(chain_id)
    if not bchain:
        raise SafeError(f"Birdeye does not cover {chain_id}")
    now_s = int(now if now is not None else time.time())
    since = now_s - AGE_WINDOW_DAYS * 86400
    first = _first_price_time(contract_address, api_key, bchain, "1W", since, now_s, gate)
    if first is None:
        return {"found": False, "source": "birdeye"}
    if first <= since + 8 * 86400:
        created, basis = since, f"traded for at least {AGE_WINDOW_DAYS} days (Birdeye price history)"
    elif now_s - first > AGE_YOUNG_DAYS * 86400:
        created, basis = min(first + 7 * 86400, now_s), "first weekly price point on Birdeye, counted from the end of that week"
    else:
        hourly_since = now_s - AGE_HOURLY_WINDOW_DAYS * 86400
        first_h = _first_price_time(contract_address, api_key, bchain, "1H", hourly_since, now_s, gate)
        if first_h is None or first_h <= hourly_since + 3600:
            created, basis = hourly_since, f"traded for at least {AGE_HOURLY_WINDOW_DAYS} days (Birdeye price history)"
        else:
            created, basis = min(first_h + 3600, now_s), "first hourly price point on Birdeye, counted from the end of that hour"
    return {"found": True, "source": "birdeye", "pair_created_at": created * 1000, "pair_created_at_basis": basis}


def needs_birdeye_age(gt: dict[str, Any] | None, be: dict[str, Any] | None) -> bool:
    """Ask Birdeye for an age only when it is the trading record and GeckoTerminal gave no pool date."""
    return is_trading(be) and not (is_trading(gt) and (gt or {}).get("pair_created_at"))


def with_age(be: dict[str, Any], age: dict[str, Any] | None) -> dict[str, Any]:
    if not (age or {}).get("found"):
        return be
    return {**be, "pair_created_at": age["pair_created_at"], "pair_created_at_basis": age["pair_created_at_basis"]}


# ----------------------------------------------------------------------------- merging
PROVIDER_LABELS = {"dexscreener": "DexScreener", "geckoterminal": "GeckoTerminal", "birdeye": "Birdeye"}

# Pool-derived fields come from GeckoTerminal first: its method (sum over the token's own pools) is the one call_dexscreener
# uses, so the score thresholds mean the same thing. Birdeye fills what GeckoTerminal lacks.
_PREFERENCE = ("geckoterminal", "birdeye")
_DISAGREEMENT_FIELDS = ("liquidity_usd", "volume_h24", "market_cap", "price_usd")


def label_for(source: str | None) -> str:
    parts = [PROVIDER_LABELS.get(p, p) for p in str(source or "").split("+") if p]
    return " and ".join(parts) or "market data"


def is_trading(record: dict[str, Any] | None) -> bool:
    """
    Did the token trade in the last 24 hours on this provider? GeckoTerminal and Birdeye keep pools DexScreener has dropped:
    in the fallback benchmark all 45 tokens DexScreener did not list but a fallback did had zero 24h volume and zero trades,
    some with stale "liquidity" up to $477K, while every token DexScreener listed showed activity. Idle pools are not a market.
    """
    rec = record or {}
    trades = (_f(rec.get("buys_h24")) or 0) + (_f(rec.get("sells_h24")) or 0)
    return bool(rec.get("found")) and ((_f(rec.get("volume_h24")) or 0) > 0 or trades > 0)


def merge_market(records: dict[str, dict[str, Any] | None]) -> dict[str, Any] | None:
    """
    One record in call_dexscreener's shape from the fallback providers that answered. None when none answered at all.
    ``found`` is True when a provider shows the token TRADING (see is_trading). A token a provider lists only with idle pools
    gets found False and ``inactive``, like a token DexScreener has dropped.
    """
    answered = {name: rec for name, rec in records.items() if isinstance(rec, dict)}
    if not answered:
        return None
    listed = [name for name in _PREFERENCE if is_trading(answered.get(name))]
    if not listed:
        idle = [name for name in _PREFERENCE if (answered.get(name) or {}).get("found")]
        return {"found": False, "source": "+".join(n for n in _PREFERENCE if n in answered), "fallback": True,
                **({"inactive": True, "idle_on": idle} if idle else {})}
    merged: dict[str, Any] = {"found": True, "fallback": True, "source": "+".join(listed), "providers": listed}
    field_sources: dict[str, str] = {}
    keys = {k for name in listed for k in answered[name] if k not in ("found", "source")}
    for key in sorted(keys):
        for name in listed:
            value = answered[name].get(key)
            if value is not None and value != [] and value != "":
                merged[key] = value
                field_sources[key] = name
                break
        else:
            merged[key] = None
    if (answered.get("geckoterminal") or {}).get("bonding_curve"):
        # GeckoTerminal identified the market as a launchpad bonding curve and left its depth unknown on purpose. Birdeye's
        # figure for the same curve is the curve's mis-measure (about $0.05), so it must not fill that gap.
        for key in ("liquidity_usd", "best_pair_liquidity_usd"):
            merged[key] = None
            field_sources[key] = "geckoterminal"
    merged["field_sources"] = field_sources
    disagreements = {}
    if len(listed) > 1:
        for key in _DISAGREEMENT_FIELDS:
            vals = {name: _f(answered[name].get(key)) for name in listed}
            nums = [v for v in vals.values() if v and v > 0]
            if len(nums) > 1 and max(nums) / min(nums) >= DISAGREEMENT_RATIO:
                disagreements[key] = vals
    merged["disagreements"] = disagreements
    return merged


# ----------------------------------------------------------------------------- ticker search
def _sym(value: Any) -> str:
    return str(value or "").strip().lstrip("$").strip().upper()


def search_geckoterminal(query: str, chains: frozenset[str]) -> list[dict[str, Any]]:
    """GeckoTerminal /search/pools, grouped into tokens (the base side of each pool, like the DexScreener search)."""
    _gt_budget()
    resp = requests.get(f"{GT_BASE}/search/pools", params={"query": query, "include": "base_token"},
                        headers={"accept": "application/json"}, timeout=REQUEST_TIMEOUT_SECONDS)
    resp.raise_for_status()
    body = resp.json()
    tokens = {i.get("id"): i.get("attributes") or {} for i in (body.get("included") or []) if isinstance(i, dict) and i.get("type") == "token"}
    grouped: dict[tuple[str, str], dict[str, Any]] = {}
    for p in body.get("data") or []:
        if not isinstance(p, dict):
            continue
        a = p.get("attributes") or {}
        tid = str((((p.get("relationships") or {}).get("base_token") or {}).get("data") or {}).get("id") or "")
        net, _, address = tid.partition("_")
        chain = GT_NETWORK_TO_CHAIN.get(net)
        if not address or chain not in chains:
            continue
        tok = tokens.get(tid) or {}
        entry = grouped.setdefault((chain, address), {
            "contract_address": address, "ticker": str(tok.get("symbol") or "").lstrip("$") or None, "name": tok.get("name"),
            "chain": chain, "liquidity_usd": None, "volume_h24": 0.0, "market_cap": None, "pair_url": None, "socials": [],
            "source": "geckoterminal"})
        reserve = _f(a.get("reserve_in_usd"))
        if reserve is not None and (entry["liquidity_usd"] is None or reserve > entry["liquidity_usd"]):
            entry["liquidity_usd"] = reserve
            entry["market_cap"] = _f(a.get("market_cap_usd")) or _f(a.get("fdv_usd"))
            entry["pair_url"] = f"https://www.geckoterminal.com/{net}/pools/{a.get('address')}" if a.get("address") else None
        entry["volume_h24"] += _f((a.get("volume_usd") or {}).get("h24")) or 0.0
    return list(grouped.values())


def search_birdeye(query: str, api_key: str, chains: frozenset[str], gate: Callable[[], None] | None = None) -> list[dict[str, Any]]:
    """Birdeye /defi/v3/search (25 compute units). Without a chain parameter it searches every chain in one call (checked live)."""
    if gate:
        gate()
    resp = requests.get(f"{BIRDEYE_BASE}/defi/v3/search",
                        params={"keyword": query, "target": "token", "sort_by": "volume_24h_usd", "sort_type": "desc", "limit": 20},
                        headers={"X-API-KEY": api_key, "x-chain": "solana", "accept": "application/json"},
                        timeout=REQUEST_TIMEOUT_SECONDS)
    resp.raise_for_status()
    payload = resp.json()
    if not isinstance(payload, dict) or not payload.get("success"):
        raise SafeError("Birdeye search returned no data")
    out = []
    for item in (payload.get("data") or {}).get("items") or []:
        for t in (item or {}).get("result") or []:
            if not isinstance(t, dict) or not t.get("address"):
                continue
            chain = normalize_chain(t.get("network"))
            if chain not in chains:
                continue
            out.append({"contract_address": t["address"], "ticker": str(t.get("symbol") or "").lstrip("$") or None,
                        "name": t.get("name"), "chain": chain, "liquidity_usd": _f(t.get("liquidity")),
                        "volume_h24": _f(t.get("volume_24h_usd")), "market_cap": _f(t.get("market_cap")) or _f(t.get("fdv")),
                        "pair_url": f"https://birdeye.so/token/{t['address']}?chain={BIRDEYE_CHAIN.get(chain, chain)}",
                        "socials": [], "source": "birdeye"})
    return out


def merge_search(query: str, results: dict[str, list[dict[str, Any]] | None],
                 rank: Callable[[dict[str, Any]], Any]) -> dict[str, Any] | None:
    """
    Same shape as search_dexscreener_by_ticker. Exact symbol/name matches only, unless there are none (then everything, as
    fuzzy suggestions). A token both providers know keeps GeckoTerminal's pool figures (comparable with DexScreener's) and
    records both sources. None when no provider answered.
    """
    answered = {name: rows for name, rows in results.items() if rows is not None}
    if not answered:
        return None
    q = _sym(query)
    merged: dict[tuple[str, str], dict[str, Any]] = {}
    for name in _PREFERENCE:
        for row in answered.get(name) or []:
            addr = row["contract_address"]
            key = (row["chain"], addr.lower() if addr.startswith("0x") else addr)
            if key in merged:
                have = merged[key]
                have["sources"] = [n for n in _PREFERENCE if n in set(have["sources"]) | {name}]
                for k, v in row.items():
                    if have.get(k) in (None, [], "") and v not in (None, [], ""):
                        have[k] = v
            else:
                merged[key] = {**row, "sources": [name]}
    rows = list(merged.values())
    for r in rows:
        r["exact_match"] = q in (_sym(r.get("ticker")), _sym(r.get("name")))
        r["source"] = "+".join(r.pop("sources"))
    exact = [r for r in rows if r["exact_match"]]
    chosen = exact or rows
    chosen.sort(key=rank, reverse=True)
    return {"found": bool(chosen), "candidates": chosen, "source": "+".join(n for n in _PREFERENCE if n in answered),
            "fallback": True}
