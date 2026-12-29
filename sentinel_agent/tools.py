"""
sentinel_agent/tools.py -- the agent's tool registry (an ALLOWLIST: nothing outside it can be executed).

Each tool is declarative: a pydantic args model (-> the JSON schema handed to the LLM, with a required
``why`` of <= 140 chars shown in the trace) plus ``run(args) -> ToolOutcome``. ``run`` is blocking, never
raises, and runs in the dedicated agent thread pool; tools that take ``queries[]`` fan them out concurrently
because the Groq gpt-oss models emit only ONE tool call per turn.

There is deliberately NO generic URL-fetch tool (SSRF / prompt-injection surface). ``verify_claim`` (Claim
Check) plugs in through ``register(ToolSpec(...))`` from its own module; nothing here needs to change.
"""
from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, replace
from typing import Any, Callable, ClassVar

from pydantic import BaseModel, Field, field_validator

import uae_register
from safety import clean_text, safe_error_message
from score import market_result
from synthesize import count, verification_phrase

from . import adapters, guard, runtime
from .adapters import RowSink, TokenCheck, ref
from .types import MAX_WHY_CHARS, ToolOutcome

log = logging.getLogger("sentinel.agent.tools")

NEWS_CATEGORIES = ("markets", "regulation", "defi", "nft", "security", "tech", "uae", "macro", "other")
MAX_QUERIES = 3
_TOKEN_QUERY = re.compile(r"^\$?[A-Za-z0-9][A-Za-z0-9 ._\-]{0,39}$")


# ----------------------------------------------------------------- args models
def _clean_queries(value: Any, *, token: bool) -> list[str]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        raise ValueError("queries must be a list of strings")
    out: list[str] = []
    for item in value:
        if not isinstance(item, str):
            raise ValueError("queries must be a list of strings")
        text = clean_text(item, max_len=160 if token else 80)
        if not text:
            continue
        if guard.looks_like_injection(text):
            raise ValueError("query looks like an instruction, not a search term")
        if token and not (adapters._app().detect_contract_address(text) or _TOKEN_QUERY.match(text)):
            raise ValueError(f"'{text[:30]}' is not a ticker, token name or contract address")
        if text.lower() not in {x.lower() for x in out}:
            out.append(text)
    return out


class ToolArgs(BaseModel):
    """Base of every tool's arguments: a required, length-capped ``why`` shown (quoted) in the agent trace."""
    why: str = Field(..., min_length=1, max_length=MAX_WHY_CHARS,
                     description="Why you are making this call (max 140 chars).")

    @field_validator("why", mode="before")
    @classmethod
    def _why(cls, v: Any) -> Any:
        if isinstance(v, str):
            v = clean_text(v, max_len=MAX_WHY_CHARS)
        return v


class CheckTokenArgs(ToolArgs):
    queries: list[str] = Field(..., min_length=1, max_length=MAX_QUERIES,
                               description="1-3 tickers (e.g. WIF), token names or contract addresses to verify.")

    @field_validator("queries", mode="before")
    @classmethod
    def _q(cls, v: Any) -> list[str]:
        return _clean_queries(v, token=True)


class LookupTickerArgs(ToolArgs):
    query: str = Field(..., min_length=1, max_length=40, description="A ticker or token name to look up (no verification).")

    @field_validator("query", mode="before")
    @classmethod
    def _q(cls, v: Any) -> str:
        qs = _clean_queries([v] if isinstance(v, str) else v, token=True)
        if len(qs) != 1:
            raise ValueError("query must be one ticker or name")
        return qs[0]


class CompareTokensArgs(ToolArgs):
    a: str = Field(..., min_length=1, max_length=64, description="First token: ticker, name or contract address.")
    b: str = Field(..., min_length=1, max_length=64, description="Second token: ticker, name or contract address.")

    @field_validator("a", "b", mode="before")
    @classmethod
    def _q(cls, v: Any) -> str:
        qs = _clean_queries([v] if isinstance(v, str) else v, token=True)
        if len(qs) != 1:
            raise ValueError("each side must be one ticker, name or address")
        return qs[0]


class SearchNewsArgs(ToolArgs):
    queries: list[str] = Field(default_factory=list, max_length=MAX_QUERIES,
                               description="0-3 search terms (a topic, ticker or name). [] = top crypto headlines.")
    hours: int = Field(72, ge=1, le=720, description="Look-back window in hours (default 72).")
    category: str | None = Field(None, description="Optional category filter: " + ", ".join(NEWS_CATEGORIES) + ".")

    @field_validator("queries", mode="before")
    @classmethod
    def _q(cls, v: Any) -> list[str]:
        return _clean_queries(v if v is not None else [], token=False)

    @field_validator("category", mode="before")
    @classmethod
    def _cat(cls, v: Any) -> Any:
        if v in (None, ""):
            return None
        if not isinstance(v, str) or v.strip().lower() not in NEWS_CATEGORIES:
            raise ValueError("category must be one of: " + ", ".join(NEWS_CATEGORIES))
        return v.strip().lower()


class UaeRegulatoryArgs(ToolArgs):
    queries: list[str] = Field(default_factory=list, max_length=MAX_QUERIES,
                               description="0-3 UAE regulators/topics, e.g. VARA, ADGM, CBUAE, 'stablecoin licence'. [] = general UAE crypto regulation.")

    @field_validator("queries", mode="before")
    @classmethod
    def _q(cls, v: Any) -> list[str]:
        return _clean_queries(v if v is not None else [], token=False)


class UaeLicenceArgs(ToolArgs):
    companies: list[str] = Field(..., min_length=1, max_length=MAX_QUERIES,
                                 description="1-3 company or exchange names, e.g. Binance, OKX. Not regulators, not tokens.")

    @field_validator("companies", mode="before")
    @classmethod
    def _c(cls, v: Any) -> list[str]:
        return _clean_queries(v, token=False)


class MarketSnapshotArgs(ToolArgs):
    pass


# ------------------------------------------------------------------- registry
@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    args_model: type[ToolArgs]
    run: Callable[[Any], ToolOutcome]
    kind: str = "tool"          # coverage bookkeeping: "token" | "news" | "uae" | "market" | "tool"


_REGISTRY: dict[str, ToolSpec] = {}


def register(spec: ToolSpec) -> None:
    """Add (or replace) a tool. This is the hook Claim Check uses for ``verify_claim``."""
    _REGISTRY[spec.name] = spec


def unregister(name: str) -> None:
    _REGISTRY.pop(name, None)


def get(name: str) -> ToolSpec | None:
    return _REGISTRY.get(name)


def names() -> list[str]:
    return list(_REGISTRY)


def _compact(node: Any) -> Any:
    """Shrink a pydantic JSON schema: no titles / defaults, Optional[X] -> X (fewer tokens, plain JSON Schema)."""
    if isinstance(node, dict):
        if "anyOf" in node:
            alts = [a for a in node["anyOf"] if a.get("type") != "null"]
            if len(alts) == 1:
                merged = {**{k: v for k, v in node.items() if k != "anyOf"}, **alts[0]}
                return _compact(merged)
        return {k: _compact(v) for k, v in node.items() if k not in ("title", "default")}
    if isinstance(node, list):
        return [_compact(v) for v in node]
    return node


def _inline_refs(node: Any, defs: dict) -> Any:
    """Replace ``{"$ref": "#/$defs/X"}`` with X itself. The gpt-oss models ignore $ref'd item schemas and send strings where
    objects are required (seen live with verify_claim: Groq then rejects the call as tool_use_failed)."""
    if isinstance(node, dict):
        ref_ = node.get("$ref")
        if isinstance(ref_, str) and ref_.startswith("#/$defs/") and ref_[8:] in defs:
            merged = {**defs[ref_[8:]], **{k: v for k, v in node.items() if k != "$ref"}}
            return _inline_refs(merged, defs)
        return {k: _inline_refs(v, defs) for k, v in node.items() if k != "$defs"}
    if isinstance(node, list):
        return [_inline_refs(v, defs) for v in node]
    return node


def args_schema(spec: ToolSpec) -> dict:
    raw = spec.args_model.model_json_schema()
    return _compact(_inline_refs(raw, raw.get("$defs") or {}))


def openai_schemas() -> list[dict]:
    """The ``tools`` argument of llm_client.chat_tools."""
    return [{"type": "function", "function": {"name": s.name, "description": s.description,
                                              "parameters": args_schema(s)}} for s in _REGISTRY.values()]


def describe() -> list[dict]:
    return [{"name": s.name, "description": s.description, "args_schema": args_schema(s)} for s in _REGISTRY.values()]


def parse_args(spec: ToolSpec, raw: dict) -> tuple[ToolArgs | None, str | None]:
    """Validate model-supplied arguments. -> (args, None) or (None, short error for the model)."""
    from pydantic import ValidationError
    try:
        return spec.args_model.model_validate(raw), None
    except ValidationError as exc:
        parts = []
        for err in exc.errors()[:3]:
            loc = ".".join(str(x) for x in err.get("loc", ())) or "arguments"
            msg = str(err.get("msg", "invalid")).replace("Value error, ", "")
            parts.append(f"{loc}: {msg}")
        return None, "; ".join(parts)


def call_args(args: ToolArgs) -> dict:
    """Arguments as shown in the trace (everything except ``why``)."""
    return {k: v for k, v in args.model_dump().items() if k != "why" and v not in (None, [], "")}


def execute(spec: ToolSpec, args: ToolArgs) -> ToolOutcome:
    """Blocking, never raises: the loop runs this in the agent thread pool."""
    started = time.monotonic()
    try:
        outcome = spec.run(args)
    except Exception as exc:  # noqa: BLE001
        log.warning("tool %s crashed: %s", spec.name, type(exc).__name__)
        msg = safe_error_message(exc)
        outcome = ToolOutcome(ok=False, observation=f"{spec.name} failed: {msg}", error=msg,
                              summary=f"{spec.name} failed ({msg})")
    if not outcome.ms:
        outcome.ms = int((time.monotonic() - started) * 1000)
    return outcome


# ------------------------------------------------------------------ check_token
def _norm_target(text: str | None) -> str | None:
    if not text:
        return None
    t = str(text).strip().lstrip("$")
    return t.lower() if len(t) > 20 else t.upper()


def _checks_to_outcome(checks: list[TokenCheck], *, tool: str) -> ToolOutcome:
    sink = RowSink()
    lines: list[str] = []
    summaries: list[str] = []
    candidates: list[dict] = []
    subcalls: list[dict] = []
    checked: list[str] = []
    errors = 0
    for chk in checks:
        checked.append(_norm_target(chk.query) or "")
        if chk.status == "ok" and chk.candidate:
            c = chk.candidate
            ids, digest = adapters.evidence_from_candidate(sink, c)
            extra = f"; {count(chk.siblings, 'other contract shares', 'other contracts share')} this ticker (not checked; the most active one was)" if chk.siblings else ""
            lines.append(f"{ref(*ids)} {digest}{extra}")
            score = c.get("score") or {}
            rs = score.get("risk_score")
            label = adapters.token_label(c).lstrip("$")
            summaries.append(f"{label} risk {rs}" if rs is not None and score.get("data_completeness") != "none" else f"{label} not scored")
            candidates.append(c)
            for sc in adapters.subcalls_from_candidate(c):
                subcalls.append({**sc, "target": label})
            checked += [t for t in (_norm_target(c.get("ticker")), _norm_target(c.get("contract_address"))) if t]
        else:
            q = guard.safe_name(chk.query, limit=40) or "query"
            if chk.status == "provider_down":
                text = (f"DexScreener and the fallback providers (GeckoTerminal, Birdeye) could not be reached, so '{q}' could not be "
                        f"looked up. That is an outage, not a finding about the token.")
                errors += 1
            elif chk.status == "error":
                text = f"Checking '{q}' failed ({chk.detail or 'provider error'}); the token is unverified."
                errors += 1
            else:
                near = "; ".join(
                    f"{guard.safe_name(s.get('ticker'))} ({guard.safe_name(s.get('name'))}, {s.get('chain')})"
                    for s in chk.suggestions[:3] if s.get("ticker"))
                text = (f"No token has exactly the ticker or name '{q}' on {adapters.search_provider_label(chk.query)} "
                        f"(searched Solana and the main EVM chains)."
                        + (f" Closest matches: {near}." if near else ""))
            rid = sink.add("tool_status", tool, text, data={"query": q, "status": chk.status})
            lines.append(f"{ref(rid)} {text}")
            summaries.append(f"{q}: {'lookup failed' if chk.status != 'not_found' else 'not found'}")
    ok = errors < len(checks)
    return ToolOutcome(ok=ok, observation="\n".join(lines), evidence=sink.rows, ui={"candidates": candidates},
                       subcalls=subcalls, summary=" · ".join(summaries),
                       error=None if ok else "token lookups failed", meta={"checked": [c for c in checked if c]})


def _run_check_token(args: CheckTokenArgs) -> ToolOutcome:
    results = runtime.fan_out(adapters.check_token_blocking, args.queries)
    checks = [res if ok else TokenCheck(query=q, status="error", detail=safe_error_message(res))
              for q, (ok, res) in zip(args.queries, results)]
    return _checks_to_outcome(checks, tool="check_token")


def _fnum(v: Any) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _run_compare_tokens(args: CompareTokensArgs) -> ToolOutcome:
    results = runtime.fan_out(adapters.check_token_blocking, [args.a, args.b])
    checks = [res if ok else TokenCheck(query=q, status="error", detail=safe_error_message(res))
              for q, (ok, res) in zip([args.a, args.b], results)]
    outcome = _checks_to_outcome(checks, tool="compare_tokens")
    cards = [c.candidate for c in checks if c.status == "ok" and c.candidate]
    if len(cards) == 2:
        # Deltas are computed HERE, in code, from the cards -- the model only reads them.
        a, b = cards
        sa, sb = a.get("score") or {}, b.get("score") or {}
        da = market_result(a.get("tool_results") or {}).get("data") or {}
        db = market_result(b.get("tool_results") or {}).get("data") or {}
        la, lb = adapters.token_label(a), adapters.token_label(b)
        parts, data = [], {}
        ra, rb = sa.get("risk_score"), sb.get("risk_score")
        scored = (ra is not None and sa.get("data_completeness") != "none" and rb is not None and sb.get("data_completeness") != "none")
        if scored:
            diff = abs(int(ra) - int(rb))
            who = la if ra < rb else lb if rb < ra else None
            parts.append(f"risk score {ra} vs {rb} (difference {diff}; higher = riskier" + (f"; {who} scores lower" if who else "; equal") + ")")
            data.update({"risk_a": ra, "risk_b": rb, "risk_delta": diff})
        else:
            parts.append("risk scores are not comparable because at least one token is unscored")
        for key, name in (("liquidity_usd", "liquidity"), ("volume_h24", "24h volume")):
            x, y = _fnum(da.get(key)), _fnum(db.get(key))
            if x and y:
                hi, lo = (la, lb) if x >= y else (lb, la)
                ratio = max(x, y) / min(x, y)
                parts.append(f"{name} {adapters.fmt_usd(x)} vs {adapters.fmt_usd(y)} ({hi} is {ratio:.1f}x {lo})")
                data[f"{key}_ratio"] = round(ratio, 1)
        parts.append(f"{la}: {verification_phrase(sa)}")
        parts.append(f"{lb}: {verification_phrase(sb)}")
        sink = RowSink()
        rid = sink.add("comparison", "compare_tokens", f"Comparison {la} vs {lb}: " + "; ".join(parts) + ".", data=data)
        # the comparison row goes AFTER the per-token rows already in the outcome: re-id it after them
        n = len(outcome.evidence)
        row = sink.rows[0]
        outcome.evidence.append(replace(row, id=f"@{n + 1}"))
        outcome.observation += f"\n{ref(f'@{n + 1}')} Comparison: " + "; ".join(parts)
        outcome.summary = f"{la} vs {lb}: " + (f"risk {ra} vs {rb}" if scored else "not comparable")
    return outcome


# ----------------------------------------------------------------- lookup_ticker
def _run_lookup_ticker(args: LookupTickerArgs) -> ToolOutcome:
    res = adapters.lookup_ticker_blocking(args.query)
    sink = RowSink()
    lines: list[str] = []
    q = guard.safe_name(args.query, limit=40)
    if res.get("down"):
        rid = sink.add("tool_status", "lookup_ticker", f"DexScreener and the fallback providers (GeckoTerminal, Birdeye) could not be reached, "
                                                       f"so '{q}' could not be looked up (an outage, not a finding about the token).")
        return ToolOutcome(ok=False, observation=f"{ref(rid)} lookup unavailable", evidence=sink.rows,
                           summary=f"{q}: lookup unavailable", error="provider unavailable")
    cands = res.get("candidates") or []
    for i, c in enumerate(cands[:4], start=1):
        name, tick = guard.safe_name(c.get("name")), guard.safe_name(c.get("ticker"))
        parts = [f"{name or tick} (${tick.lstrip('$')}) on {c.get('chain')}"]
        data: dict[str, Any] = {"chain": c.get("chain"), "address": c.get("contract_address"), "rank": i}
        for key, label in (("volume_h24", "24h volume"), ("liquidity_usd", "liquidity")):
            v = adapters.fmt_usd(c.get(key))
            if v:
                parts.append(f"{label} {v}")
                data[key] = float(c[key])
        parts.append(f"contract {adapters.short_addr(c.get('contract_address'))}")
        provider = c.get("search_provider") or "dexscreener"
        if provider != "dexscreener":
            parts.append(f"found via {adapters.search_provider_label(args.query)} (DexScreener unavailable)")
        rid = sink.add("ticker_match", provider, f"Exact match {i} for '{q}': " + "; ".join(parts) + ".", data=data)
        lines.append(f"{ref(rid)} " + "; ".join(parts))
    if not cands:
        near = "; ".join(f"{guard.safe_name(s.get('ticker'))} ({guard.safe_name(s.get('name'))}, {s.get('chain')})"
                         for s in (res.get("suggestions") or [])[:3] if s.get("ticker"))
        rid = sink.add("tool_status", "lookup_ticker", f"No exact ticker/name match for '{q}' on DexScreener." + (f" Closest: {near}." if near else ""))
        lines.append(f"{ref(rid)} no exact match" + (f"; closest: {near}" if near else ""))
    summary = f"{q}: {count(len(cands), 'exact match', 'exact matches')}" if cands else f"{q}: no match"
    return ToolOutcome(ok=True, observation="\n".join(lines), evidence=sink.rows, summary=summary,
                       meta={"checked": []})


# -------------------------------------------------------------------- news tools
def _news_outcome(payloads: list[dict], queries: list[str], *, tool: str, hours: int, label: str, about: str = "",
                  keep: Callable[[dict], bool] | None = None, per_query: int = 3, cap: int = 6) -> ToolOutcome:
    merged = adapters.merge_payloads(payloads, label=", ".join(queries) or None)
    if keep is not None:
        merged = {**merged, "stories": [s for s in merged.get("stories", []) if keep(s)]}
        merged["stats"] = {**(merged.get("stats") or {}), "stories": len(merged["stories"])}
    stories = merged.get("stories") or []
    stats = merged.get("stats") or {}
    sink = RowSink()
    # per-query quota first so a compound search keeps every topic represented
    chosen: list[dict] = []
    seen: set[str] = set()
    for p in payloads:
        taken = 0
        for s in p.get("stories") or []:
            if s.get("id") in seen or (keep is not None and not keep(s)):
                continue
            seen.add(s.get("id"))
            chosen.append(s)
            taken += 1
            if taken >= per_query:
                break
    chosen = chosen[:cap]
    outlets: set[str] = set()
    for s in stories:
        outlets.update(adapters.story_outlets(s))
    n_failed = len(stats.get("sources_failed") or [])
    sources_ok = stats.get("sources_ok", 0)
    if stories:
        span = adapters.stories_span(stories)
        text = (f"{label}: {count(len(stories), 'story', 'stories')} from {count(len(outlets), 'outlet')}" + (f", {span}" if span else "")
                + (f" ({count(n_failed, 'feed')} did not respond)" if n_failed else "") + ".")
    elif not sources_ok:
        text = f"{label}: no news source responded, so the absence of stories is NOT a finding (outage)."
    else:
        text = f"{label}: no stories{about} found in {count(sources_ok, 'feed')} that responded."
    summary_id = sink.add("news_summary", tool, text, data={"stories": len(stories), "outlets": len(outlets),
                                                             "window_hours": hours, "sources_failed": n_failed,
                                                             **({"queries": list(queries)} if queries else {})})
    lines = [f"{ref(summary_id)} {text}"]
    for s in chosen:
        rid, digest = adapters.evidence_from_story(sink, s, window_hours=hours)
        lines.append(f"{ref(rid)} {digest}")
    ui = {"stories": merged}
    return ToolOutcome(ok=bool(stories) or bool(sources_ok), observation="\n".join(lines), evidence=sink.rows, ui=ui,
                       summary=f"{len(stories)} stories, {len(outlets)} outlets" if stories else "no stories",
                       error=None if (stories or sources_ok) else "news sources unavailable",
                       meta={"news": True, "stories": len(stories), "queries": list(queries)})


def _run_search_news(args: SearchNewsArgs) -> ToolOutcome:
    queries = args.queries or [""]
    results = runtime.fan_out(
        lambda q: adapters.fetch_news(q or None, hours=args.hours, max_stories=8, category=args.category), queries)
    payloads = [res for ok, res in results if ok and isinstance(res, dict)]
    # The search terms stay out of the evidence text: the writer listed them as if they were news.
    label = "News" if args.queries else "Top crypto headlines"
    about = f" about {', '.join(args.queries)}" if args.queries else ""
    if not payloads:
        return ToolOutcome(ok=False, observation="news search failed", error="news unavailable", summary="news unavailable")
    return _news_outcome(payloads, args.queries, tool="search_news", hours=args.hours, label=label, about=about, keep=adapters.is_news)


_UAE_HINT = re.compile(r"\b(?:uae|dubai|abu dhabi|vara|adgm|dfsa|fsra|cbuae|difc|dmcc|emirates|digital dirham)\b", re.I)
UAE_WINDOW_HOURS = 168


def _run_uae_regulatory(args: UaeRegulatoryArgs) -> ToolOutcome:
    queries = args.queries or ["VARA crypto", "UAE crypto regulation"]

    def one(q: str) -> list[dict]:
        out = [adapters.fetch_news(q, hours=UAE_WINDOW_HOURS, max_stories=8, category="uae")]
        reg_q = q if _UAE_HINT.search(q) else f"{q} UAE"
        out.append(adapters.fetch_news(reg_q, hours=UAE_WINDOW_HOURS, max_stories=8, category="regulation"))
        return out

    results = runtime.fan_out(one, queries)
    payloads = [p for ok, res in results if ok for p in res]
    if not payloads:
        return ToolOutcome(ok=False, observation="UAE regulatory search failed", error="news unavailable", summary="news unavailable")
    label = "UAE crypto regulation news"
    if not any(adapters.uae_story(s) for p in payloads for s in p.get("stories") or []):
        # "Compare $WIF and $BONK and any UAE regulation news": the planner may search UAE news ABOUT those tokens and find nothing
        desk = adapters.fetch_news(None, hours=UAE_WINDOW_HOURS, max_stories=8, category="uae")
        if desk.get("stories"):
            payloads = [desk]
            label = "Nothing was found on that exact point. Latest UAE crypto regulation news"
    return _news_outcome(payloads, queries, tool="uae_regulatory_search", hours=UAE_WINDOW_HOURS, label=label,
                         keep=lambda s: adapters.uae_story(s) and adapters.is_news(s), per_query=3, cap=6)


def _entity(name: str) -> str:
    """A legal name from the register. Often far longer than a token name (guard.safe_name would withhold it), so: refuse
    instruction-like text, drop markup characters, and shorten."""
    raw = clean_text(name, max_len=300)
    if guard.looks_like_injection(raw):
        return "[name withheld]"
    raw = re.sub(r"[^\w .,&()'/\-]", "", raw)
    return raw if len(raw) <= 70 else raw[:69].rstrip() + "…"


def _run_uae_licence(args: UaeLicenceArgs) -> ToolOutcome:
    """Every sentence is built here from the register rows; the wording never turns "not found" into "unlicensed"."""
    results = runtime.fan_out(uae_register.lookup, args.companies)
    sink = RowSink()
    lines: list[str] = []
    summaries: list[str] = []
    failed = 0
    for company, (ok, res) in zip(args.companies, results):
        res = res if ok else {"status": "unavailable", "detail": safe_error_message(res)}
        name = guard.safe_name(company, limit=40) or "company"
        status = res["status"]
        data: dict[str, Any] = {"company": name, "status": status, "read_at": res.get("read_at")}
        for r in res.get("warned") or []:
            text = (f"{name}: VARA names {_entity(r['name'])} (dated {r['date']}) in its table of entities 'suspected or found' to "
                    f"operate without a licence. Read {res['read_at']}.")
            rid = sink.add("register", "VARA", text, url=uae_register.VARA_UNLICENSED_URL, data={**data, "date": r["date"]})
            lines.append(f"{ref(rid)} {text}")
        for r in res.get("licensed") or []:
            text = (f"{name}: VARA's register lists {_entity(r['name'])}, licence {r['reference']}, {r['status']}, issued "
                    f"{r['issued']}; {r['activities'][:80]}. That legal entity only. Read {res['read_at']}.")
            rid = sink.add("register", "VARA", text, url=uae_register.VARA_REGISTER_URL,
                           data={**data, "reference": r["reference"], "issued": r["issued"]})
            lines.append(f"{ref(rid)} {text}")
        if status == "not_found":
            text = (f"No entry matching '{name}' on VARA's register (read {res['read_at']}). Not proof it is unlicensed: it may use another "
                    f"legal name, or be licensed by ADGM, DFSA or another regulator (not checked).")
        elif status in ("not_checked", "unavailable"):
            failed += status == "unavailable"
            text = (f"The licence status of '{name}' was NOT checked ({res.get('detail') or 'register unavailable'}). "
                    f"This says nothing about the company; look it up on the official registers.")
        else:
            text = ""
        if text:
            rid = sink.add("tool_status", "check_uae_licence", text, url=uae_register.VARA_REGISTER_URL, data=data)
            lines.append(f"{ref(rid)} {text}")
        summaries.append(f"{name}: " + {"listed": "on VARA's register", "warned": "on VARA's unlicensed list", "not_found": "not found on VARA's register",
                                         "not_checked": "not checked (live lookup is off)"}.get(status, "register unavailable"))
    for reg in uae_register.OFFICIAL_REGISTERS[2:]:          # the regulators Seethru does not read
        rid = sink.add("tool_status", "check_uae_licence", f"Seethru did not look at the {reg['name']}, so there is no finding either way from it.", url=reg["url"])
        lines.append(f"{ref(rid)} not checked: {reg['name']}")
    ok = failed < len(args.companies)
    return ToolOutcome(ok=ok, observation="\n".join(lines), evidence=sink.rows, summary=" · ".join(summaries),
                       error=None if ok else "register unavailable", meta={"licence": [c.lower() for c in args.companies]})


def _run_market_snapshot(args: MarketSnapshotArgs) -> ToolOutcome:
    payload = adapters.fetch_news(None, hours=24, max_stories=1)
    market = payload.get("market")
    sink = RowSink()
    ids, digest = adapters.evidence_from_market(sink, market)
    if not ids:
        rid = sink.add("tool_status", "market_snapshot", "Market data (prices, Fear & Greed) is unavailable right now.")
        return ToolOutcome(ok=False, observation=f"{ref(rid)} market data unavailable", evidence=sink.rows,
                           summary="market data unavailable", error="market unavailable")
    return ToolOutcome(ok=True, observation=" ".join(f"{ref(i)}" for i in ids) + " " + digest, evidence=sink.rows,
                       ui={"market": market}, summary=digest[:120], meta={"market": True})


# ---------------------------------------------------------------- registration
register(ToolSpec(
    "check_token",
    "Verify 1-3 tokens (ticker, name or contract address) with on-chain and market data. Returns a deterministic "
    "risk score and a verified/partially verified/unverified label. Pass several in `queries` (runs concurrently).",
    CheckTokenArgs, _run_check_token, kind="token"))
register(ToolSpec(
    "lookup_ticker",
    "Find which contracts match a ticker or name (no verification). Use it to disambiguate before check_token.",
    LookupTickerArgs, _run_lookup_ticker, kind="token"))
register(ToolSpec(
    "compare_tokens",
    "Verify two tokens side by side; risk, liquidity and volume deltas are computed in code.",
    CompareTokensArgs, _run_compare_tokens, kind="token"))
register(ToolSpec(
    "search_news",
    "Search news across many outlets for up to 3 topics/tickers at once. Returns stories with outlet counts and trust level.",
    SearchNewsArgs, _run_search_news, kind="news"))
register(ToolSpec(
    "uae_regulatory_search",
    "Search UAE / Dubai / Abu Dhabi crypto regulation news (VARA, ADGM, CBUAE, DFSA ...) for up to 3 regulators or topics.",
    UaeRegulatoryArgs, _run_uae_regulatory, kind="uae"))
register(ToolSpec(
    "check_uae_licence",
    "Look up whether 1-3 COMPANIES are on Dubai VARA's official register of licensed virtual asset providers, or on its "
    "list of unlicensed ones. Use it for any 'is X licensed / regulated / legal in Dubai or the UAE' question.",
    UaeLicenceArgs, _run_uae_licence, kind="licence"))
register(ToolSpec(
    "market_snapshot",
    "Current BTC/ETH/SOL prices and the crypto Fear & Greed index.",
    MarketSnapshotArgs, _run_market_snapshot, kind="market"))
