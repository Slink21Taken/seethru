"""
sentinel_agent/claims.py -- Claim Check: the ``verify_claim`` agent tool.

A user pastes a claim, a headline or a promo post ("$PEPE just got listed on Binance, LP locked, contract renounced").
The PLANNER turns it into structured claims as part of its tool call (no extra LLM call); everything after that is code:

  1. collect data, concurrently: Seethru's own token check (copycat detection, GoPlus, Helius, sell test), the exchanges'
     own market lists (exchanges.py), the news engine, the VARA register;
  2. a fixed rule per claim type turns that data into ONE verdict;
  3. every fact and every verdict is a citable evidence row; the verdicts also travel in ``ui["claims"]`` for the card
     and the code-written "Claim checks" block under the answer.

Verdicts (the AI never sets one):
  supported     a direct source confirms it (blockchain data, the exchange's own market list, VARA's register)
  contradicted  a direct source shows otherwise. Never from news alone: a story missing from the news proves nothing.
  reported      news reports it but nothing direct confirms it. Being reported is not the same as being true.
  insufficient  nothing to check it against, or a mixed result            (shown as "Not enough evidence")
  unavailable   a provider failed: an outage, not a finding               (shown as "Could not check")

Out of scope, by design: whether a social account was hacked or a post is "official". That needs the paid X API or
fetching arbitrary URLs, and the agent deliberately has no URL-fetching tool.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

import exchanges
import uae_register
from safety import clean_text, safe_error_message
from score import market_result

from . import adapters, guard, runtime
from .adapters import RowSink, TokenCheck, ref
from .tools import MAX_QUERIES, ToolArgs, ToolSpec, _clean_queries, register
from .types import ToolOutcome

CLAIM_TYPES = ("exchange_listing", "liquidity_locked", "ownership_renounced", "sellable", "news_event", "uae_licence")
TOKEN_TYPES = frozenset({"liquidity_locked", "ownership_renounced", "sellable"})
MAX_CLAIMS = 4
NEWS_WINDOW_HOURS = 720          # claims are often about older events; 30 days is the news engine's maximum

VERDICTS = ("supported", "contradicted", "reported", "insufficient", "unavailable")
LABELS = {"supported": "Supported", "contradicted": "Contradicted", "reported": "Reported",
          "insufficient": "Not enough evidence", "unavailable": "Could not check"}
LABELS_AR = {"supported": "تؤيده البيانات", "contradicted": "تنفيه البيانات", "reported": "منشور في الأخبار",
             "insufficient": "أدلة غير كافية", "unavailable": "تعذّر الفحص"}

# Thresholds (first guesses, to be tuned on bench/claims). Percentages.
LOCK_SUPPORTED_PCT = 95.0
LP_WALLET_CONTRADICTED_PCT = 50.0       # one personal wallet holding this much of the LP can pull it
TAX_CONTRADICTED_PCT = 10.0

# The regulators' own feeds in news_sources.py: a story that includes one of them carries the regulator's own release.
OFFICIAL_SOURCES = {
    "sec": "the SEC", "sec_press": "the SEC", "sec_litigation": "the SEC", "cftc": "the CFTC", "fed_press": "the Federal Reserve",
    "ecb_press": "the ECB", "boe": "the Bank of England", "fca": "the UK FCA", "fsb": "the Financial Stability Board",
    "doj": "the US Department of Justice", "sfc_hk": "Hong Kong's SFC", "whitehouse": "the White House",
}
_STOP = {"the", "and", "for", "has", "have", "had", "was", "were", "will", "its", "with", "from", "that", "this", "into", "over",
         "about", "after", "new", "says", "said", "just", "got", "get", "been", "are", "not", "did", "does"}


# ------------------------------------------------------------------------- arguments
class ClaimSpec(BaseModel):
    type: Literal["exchange_listing", "liquidity_locked", "ownership_renounced", "sellable", "news_event", "uae_licence"] = Field(
        ..., description="sellable = tax / honeypot / 'can sell' claims; news_event = any other reported event.")
    subject: str = Field(..., min_length=1, max_length=160,
                         description="Token ticker/name/address; for news_event the event in a few words; for uae_licence the company.")
    address: str | None = Field(None, description="The token's contract address, on every claim about it, when the text has one.")
    exchange: Literal["binance", "okx", "bybit", "coinbase", "kraken", "any"] | None = Field(
        None, description="exchange_listing only; 'any' = a major exchange.")
    tense: Literal["done", "upcoming"] = Field("done", description="'upcoming' for 'will list' / 'listing soon'.")
    negated: bool = Field(False, description="True if the claim says it is NOT so (e.g. 'not listed').")
    text: str = Field("", max_length=200, description="The claim in the user's words.")

    @field_validator("text", mode="before")
    @classmethod
    def _text(cls, v: Any) -> Any:
        v = clean_text(v if isinstance(v, str) else "", max_len=200)
        if guard.looks_like_injection(v):
            raise ValueError("claim text looks like an instruction")
        return v

    @field_validator("address", mode="before")
    @classmethod
    def _addr(cls, v: Any) -> Any:
        if v in (None, ""):
            return None
        found = adapters._app().detect_contract_address(clean_text(str(v), max_len=120))
        # Seen live on Render: the planner put the ticker ("WIF") here, and rejecting the field threw away the whole call.
        # A non-address is dropped instead; the address in the question (or the subject) fills it in.
        return found.address if found else None

    @model_validator(mode="after")
    def _shape(self) -> "ClaimSpec":
        token = self.type not in ("news_event", "uae_licence")
        subject = _clean_queries([self.subject], token=token)
        if len(subject) != 1:
            raise ValueError("subject must be one ticker, name or address" if token else "subject is empty")
        self.subject = subject[0]
        if token and self.address is None:
            found = adapters._app().detect_contract_address(self.subject)
            if found:
                self.address = found.address
        if self.type == "exchange_listing" and self.exchange is None:
            self.exchange = "any"
        if self.type != "exchange_listing":
            self.exchange = None
        return self


class VerifyClaimArgs(ToolArgs):
    claims: list[ClaimSpec] = Field(..., min_length=1, max_length=MAX_CLAIMS,
                                    description=f"1-{MAX_CLAIMS} testable claims split out of the user's text.")


# ------------------------------------------------------------------------- results
@dataclass
class Finding:
    verdict: str
    reasons: list[str]
    data: dict[str, Any] = field(default_factory=dict)

    def flipped(self) -> "Finding":
        """For a negated claim ("NOT listed"): direct evidence for the positive statement contradicts it, and vice versa."""
        swap = {"supported": "contradicted", "contradicted": "supported"}
        return Finding(swap.get(self.verdict, self.verdict), self.reasons, self.data)


def _pct(v: Any) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(f) else f


def _fmt_pct(v: float) -> str:
    return f"{v:.1f}".rstrip("0").rstrip(".") + "%"


# ------------------------------------------------------------------- token facts
@dataclass
class TokenFacts:
    status: str                         # TokenCheck.status
    label: str = ""
    chain: str | None = None
    address: str | None = None
    ticker: str | None = None
    score: dict = field(default_factory=dict)
    tools: dict = field(default_factory=dict)
    ids: list[str] = field(default_factory=list)
    detail: str = ""

    @property
    def solana(self) -> bool:
        return (self.chain or "").lower() == "solana"

    def tool(self, *names: str) -> tuple[str, dict]:
        """(status, data) of the first named tool that is present: status "ok" | "missing" | "error"."""
        for n in names:
            res = self.tools.get(n)
            if res:
                return ("ok" if res.get("status") == "ok" else "error"), (res.get("data") or {})
        return "missing", {}


def token_facts(chk: TokenCheck | None, ids: list[str]) -> TokenFacts:
    if chk is None:
        return TokenFacts(status="error", detail="not checked")
    if chk.status != "ok" or not chk.candidate:
        return TokenFacts(status=chk.status, label=guard.safe_name(chk.query, limit=40) or "the token", detail=chk.detail)
    c = chk.candidate
    dex = market_result(c.get("tool_results") or {}).get("data") or {}
    ticker = (c.get("ticker") or dex.get("base_token_symbol") or "").lstrip("$") or None
    return TokenFacts(status="ok", label=adapters.token_label(c), chain=c.get("chain"), address=c.get("contract_address"),
                      ticker=ticker, score=c.get("score") or {}, tools=c.get("tool_results") or {}, ids=ids)


def _token_unavailable(t: TokenFacts) -> Finding | None:
    if t.status == "ok":
        return None
    if t.status == "not_found":
        return Finding("insufficient", [f"Seethru found no token matching {t.label}, so there was nothing to check."])
    return Finding("unavailable", [f"The token lookup for {t.label} failed ({t.detail or 'provider unavailable'}); that is an "
                                   f"outage, not a finding."])


def rule_liquidity_locked(t: TokenFacts) -> Finding:
    bad = _token_unavailable(t)
    if bad:
        return bad
    status, d = t.tool("goplus_solana", "goplus")
    if status == "error":
        return Finding("unavailable", ["GoPlus, which reports LP locks, could not be reached; that is an outage, not a finding."])
    if t.score.get("no_market"):
        return Finding("insufficient", [f"No live market was found for {t.label}, so there is no pool whose liquidity could be locked."])
    pct = _pct(d.get("lp_locked_percent")) if d.get("found") else None
    if pct is None:
        return Finding("insufficient", [f"No LP lock data was returned for {t.label}'s main pool."])
    caveat = "How long the lock lasts is not checked."
    wallet = _pct(d.get("lp_top_unlocked_percent"))
    data = {"lp_locked_percent": pct, **({"lp_top_unlocked_percent": wallet} if wallet is not None else {})}
    if pct >= LOCK_SUPPORTED_PCT:
        return Finding("supported", [f"{_fmt_pct(pct)} of the main pool's LP tokens are burned or locked.", caveat], data)
    if wallet is not None and wallet >= LP_WALLET_CONTRADICTED_PCT:
        return Finding("contradicted", [f"Only {_fmt_pct(pct)} of the main pool's LP tokens are burned or locked, and one personal "
                                        f"wallet holds {_fmt_pct(wallet)} of them: it can withdraw that liquidity at any time."], data)
    rest = ("Most of the rest is held by contracts whose withdrawal rules Seethru does not read." if (wallet or 0) < 100 - pct - 1
            else f"One personal wallet holds {_fmt_pct(wallet or 0)} of them.")
    return Finding("insufficient", [f"{_fmt_pct(pct)} of the main pool's LP tokens are burned or locked. {rest}", caveat], data)


def rule_ownership_renounced(t: TokenFacts) -> Finding:
    bad = _token_unavailable(t)
    if bad:
        return bad
    if t.solana:
        status, d = t.tool("helius", "goplus_solana")
        if status == "error":
            return Finding("unavailable", ["The mint authority check could not be reached; that is an outage, not a finding."])
        mint, freeze = d.get("mint_authority_renounced"), d.get("freeze_authority_renounced")
        held = [n for n, v in (("mint authority (can create new tokens)", mint), ("freeze authority (can freeze holders)", freeze))
                if v is False]
        if held:
            return Finding("contradicted", [f"The issuer still holds the {' and the '.join(held)}."])
        if mint is True and freeze is True:
            return Finding("supported", ["Mint and freeze authority are both renounced: nobody can create new tokens or freeze "
                                         "holders."])
        return Finding("insufficient", ["The mint and freeze authority could not both be read."])
    status, d = t.tool("goplus")
    if status == "error":
        return Finding("unavailable", ["GoPlus, which reports contract ownership, could not be reached; that is an outage, not a "
                                       "finding."])
    if not d.get("found"):
        return Finding("insufficient", [f"GoPlus returned no contract data for {t.label}."])
    renounced = d.get("owner_renounced")
    if d.get("hidden_owner") is True:
        return Finding("contradicted", ["The contract has a hidden owner."])
    if renounced is True and d.get("can_take_back_ownership") is True:
        return Finding("contradicted", ["Ownership was given up, but the contract lets it be taken back."])
    if renounced is True:
        return Finding("supported", ["The contract's owner is the zero address: ownership was given up."])
    if renounced is False:
        return Finding("contradicted", [f"The contract still has an owner ({adapters.short_addr(d.get('owner_address'))})."])
    return Finding("insufficient", ["GoPlus did not report who owns the contract."])


def _sell_tax_pct(d: dict) -> float | None:
    v = _pct(d.get("sell_tax"))
    return None if v is None else round(v * 100, 1)


def rule_sellable(t: TokenFacts) -> Finding:
    bad = _token_unavailable(t)
    if bad:
        return bad
    gp_status, gp = t.tool("goplus_solana", "goplus")
    if t.solana:
        if gp_status == "error":
            return Finding("unavailable", ["GoPlus, which reads the token's transfer rules, could not be reached; that is an outage."])
        reasons = []
        if gp.get("non_transferable") is True:
            reasons.append("the token is marked non-transferable")
        if gp.get("default_account_frozen") is True:
            reasons.append("new holder accounts start frozen")
        fee = _pct(gp.get("transfer_fee_percent"))
        if fee is not None and fee >= TAX_CONTRADICTED_PCT:
            reasons.append(f"every transfer pays a {_fmt_pct(fee)} fee")
        if reasons:
            return Finding("contradicted", ["The token's own rules block or tax sales: " + "; ".join(reasons) + "."],
                           {"transfer_fee_percent": fee} if fee is not None else {})
        _, auth = t.tool("helius")
        if auth.get("freeze_authority_renounced") is False:
            return Finding("insufficient", ["The issuer can freeze holder accounts at any time, so selling depends on the issuer."])
        if gp.get("found") and gp.get("non_transferable") is False and auth.get("freeze_authority_renounced") is True:
            return Finding("supported", ["The token's own rules allow transfers" +
                                         (f" with a {_fmt_pct(fee)} fee" if fee else " with no transfer fee") + ".",
                                         "On Solana no sale is simulated; this reads the token's rules only."])
        return Finding("insufficient", ["The token's transfer rules could not all be read."])
    reasons_bad: list[str] = []
    data: dict[str, Any] = {}
    sale_status, sale = t.tool("sell_test")
    tested, rejected = int(sale.get("tested") or 0), int(sale.get("rejected") or 0)
    sale_found = sale_status == "ok" and sale.get("found") and tested
    if sale_found:
        data.update(sell_test_tested=tested, sell_test_ok=tested - rejected)
        if rejected:
            reasons_bad.append(f"simulated sales failed for {rejected} of {tested} real holders")
    tax = _sell_tax_pct(gp) if gp_status == "ok" else None
    if tax is not None:
        data["sell_tax"] = tax
        if tax >= TAX_CONTRADICTED_PCT:
            reasons_bad.append(f"the sell tax is {_fmt_pct(tax)}")
    honeypot = gp.get("is_honeypot") if gp_status == "ok" else None
    if honeypot is True and not (sale_found and not rejected):
        reasons_bad.append("GoPlus flags it as a honeypot (buyers cannot sell)")
    if gp.get("cannot_sell_all") is True:
        reasons_bad.append("holders cannot sell their whole balance")
    if reasons_bad:
        return Finding("contradicted", ["; ".join(reasons_bad).capitalize() + "."], data)
    if sale_found:
        extra = [" GoPlus flags it as a honeypot, but the simulated sales by real holders went through."] if honeypot else []
        return Finding("supported", [f"Simulated sales by {tested} real holders all went through"
                                     + (f"; the sell tax is {_fmt_pct(tax)}" if tax is not None else "") + "." + "".join(extra),
                                     "The simulation sends no transaction; an owner can still change the rules later."], data)
    if honeypot is False and tax is not None:
        return Finding("supported", [f"GoPlus found no sell block and a sell tax of {_fmt_pct(tax)}.",
                                     "Seethru's own sell test could not run for this token."], data)
    if gp_status == "error" and sale_status != "ok":
        return Finding("unavailable", ["The sell checks could not be reached; that is an outage, not a finding."], data)
    return Finding("insufficient", ["Neither the sell test nor GoPlus gave a clear answer for this token."], data)


# --------------------------------------------------------------------- listings
def _clone_of(t: TokenFacts) -> dict | None:
    """The bigger token this contract copies, as found by the token check: {"address", "why"} or None."""
    fake = t.score.get("imitates")
    if fake:
        return {"address": fake.get("address"), "why": f"it presents itself as {fake.get('symbol')} but is not the contract "
                                                       f"{fake.get('issuer')} issues"}
    other = t.score.get("impersonates")
    if other and not t.score.get("ticker_dominant"):
        return {"address": other.get("address"), "why": "another contract with the same ticker has far more real trading"}
    return None


_CHAIN_TO_COINBASE = {"ethereum": "ethereum", "solana": "solana", "base": "base", "arbitrum": "arbitrum",
                      "optimism": "optimism", "polygon": "polygon"}


def rule_listing(spec: ClaimSpec, ticker: str, results: list[dict], t: TokenFacts | None,
                 coinbase: list[dict] | None) -> Finding:
    upcoming = spec.tense == "upcoming"
    listed = [r for r in results if r["status"] == "listed"]
    failed = [r for r in results if r["status"] == "unavailable"]
    if t is not None:
        bad = _token_unavailable(t)
        if bad:
            return bad
    if not ticker:
        return Finding("insufficient", ["No ticker could be read for this token, so the exchange lists could not be searched."])
    if len(failed) == len(results):
        return Finding("unavailable", ["The exchange market list" + ("s" if len(results) > 1 else "") + " could not be read; that "
                                       "is an outage, not a finding."])
    names = ", ".join(r["name"] for r in listed)
    if listed:
        if t is not None and t.address:
            net = _CHAIN_TO_COINBASE.get((t.chain or "").lower())
            same_net = [c for c in coinbase or [] if net and c.get("network") == net]
            if same_net and any(exchanges.same_address(c["contract_address"], t.address) for c in same_net):
                return Finding("supported", [f"{names} trade{'s' if len(listed) == 1 else ''} {ticker}, and Coinbase names this exact "
                                             f"contract as its {ticker}."])
            if same_net:
                real = same_net[0]["contract_address"]
                return Finding("contradicted", [f"{names} trade{'s' if len(listed) == 1 else ''} a token called {ticker}, but Coinbase "
                                                f"names a different contract ({adapters.short_addr(real)}) as {ticker} on "
                                                f"{t.chain}, so this contract is not the one listed."])
            clone = _clone_of(t)
            if clone:
                return Finding("contradicted", [f"{names} trade{'s' if len(listed) == 1 else ''} a token called {ticker}, but this "
                                                f"contract is likely a copy: {clone['why']} ({adapters.short_addr(clone['address'])})."])
            version = t.score.get("version_of")
            if version:
                return Finding("supported", [f"{names} trade{'s' if len(listed) == 1 else ''} {ticker}" + (" already" if upcoming else "") + ".",
                                             f"This contract is the {t.chain} version of the coin that mainly trades on {version.get('chain')}. "
                                             f"The exchanges do not say which version they take, so check that before a transfer."])
            namesake = t.score.get("namesake")
            if namesake:
                return Finding("insufficient", [f"{names} trade{'s' if len(listed) == 1 else ''} {ticker}, but a far more active "
                                                f"{ticker} trades on {namesake.get('chain')} ({adapters.short_addr(namesake.get('address'))}). "
                                                f"This contract may be a bridged version or a copy; the exchanges do not publish which "
                                                f"one they list."])
            if (t.score.get("impersonation_cluster_size") or 0) > 1 and not t.score.get("ticker_dominant"):
                return Finding("insufficient", [f"{names} trade{'s' if len(listed) == 1 else ''} {ticker}, but several contracts share "
                                                f"that ticker and the exchanges do not publish which one they list."])
            who = (f"This contract is by far the most-traded {ticker} on {t.chain}." if t.score.get("ticker_dominant") else
                   f"Seethru found no busier {ticker} contract on any chain it searches.")
            return Finding("supported", [f"{names} trade{'s' if len(listed) == 1 else ''} {ticker}" +
                                         (" already" if upcoming else "") + ".",
                                         f"Matched by ticker: these exchanges do not publish contract addresses. {who}"])
        return Finding("supported", [f"{names} trade{'s' if len(listed) == 1 else ''} {ticker}" + (" already" if upcoming else "") + ".",
                                     "Matched by ticker only: a copy can use the same ticker. Paste the contract address to check "
                                     "that it is the listed token."])
    readable = [r for r in results if r["status"] == "not_listed"]
    where = ", ".join(r["name"] for r in readable)
    not_read = (" " + ", ".join(r["name"] for r in failed) + " could not be read.") if failed else ""
    if upcoming:
        return Finding("insufficient", [f"{ticker} is not trading on {where} yet, so an announced listing cannot be confirmed from "
                                        f"the market list." + not_read])
    if failed:
        return Finding("insufficient", [f"No live spot pair for {ticker} on {where}." + not_read])
    return Finding("contradicted", [f"No live spot pair for {ticker} on {where} (market list read {readable[0]['read_at']}). It may "
                                    f"trade under another ticker or be suspended."])


# ------------------------------------------------------------------------- news
def _keywords(text: str) -> list[str]:
    words = re.findall(r"[a-z0-9]+", (text or "").lower())
    return list(dict.fromkeys(w for w in words if len(w) >= 3 and w not in _STOP))


def matching_stories(payload: dict, subject: str) -> list[dict]:
    """Stories whose headline / summary / tickers carry the subject's key words (all of them for 1-2 words, else two thirds)."""
    keys = _keywords(subject)
    if not keys:
        return []
    need = len(keys) if len(keys) <= 2 else math.ceil(len(keys) * 2 / 3)
    out = []
    for s in payload.get("stories") or []:
        hay = " ".join([str(s.get("headline") or ""), str(s.get("summary") or ""), " ".join(s.get("tickers") or []),
                        " ".join(str((a or {}).get("title") or "") for a in s.get("articles") or [])]).lower()
        if sum(1 for k in keys if re.search(rf"\b{re.escape(k)}", hay)) >= need:
            out.append(s)
    return out


def _official(story: dict) -> str | None:
    for a in story.get("articles") or []:
        name = OFFICIAL_SOURCES.get(str((a or {}).get("source_id") or ""))
        if name:
            return name
    return None


def rule_news(spec: ClaimSpec, payload: dict | None, stories: list[dict]) -> Finding:
    stats = (payload or {}).get("stats") or {}
    if payload is None or (not stories and not stats.get("sources_ok")):
        return Finding("unavailable", ["No news source responded, so the absence of stories is not a finding."])
    if not stories:
        return Finding("insufficient", [f"No story matching it in the last {NEWS_WINDOW_HOURS // 24} days across "
                                        f"{stats.get('sources_ok', 0)} responding sources. That does not make it false."],
                       {"sources_ok": stats.get("sources_ok", 0)})
    best = max(stories, key=lambda s: int(s.get("source_count") or 1))
    n = int(best.get("source_count") or 1)
    independent = int(best.get("independent_count", n) or 0)
    official = next((o for o in (_official(s) for s in stories) if o), None)
    data = {"outlets": n}
    if spec.negated:
        return Finding("insufficient", [f"{n} independent outlet{'s' if n != 1 else ''} report the event this claim denies. News "
                                        f"alone cannot settle it."], data)
    if official:
        return Finding("reported", [f"Reported, including {official}'s own release, and by {n} independent "
                                    f"outlet{'s' if n != 1 else ''}.", "Seethru matches stories by their words; read the release "
                                    "to confirm it says exactly this."], data)
    if independent >= 2:
        return Finding("reported", [f"Reported by {n} independent outlets. Reports are not proof; no primary source was found."], data)
    if independent == 1:
        return Finding("insufficient", ["Reported by one outlet only; not corroborated by any other tracked source."], data)
    return Finding("insufficient", ["Only reposts, aggregators or community posts carry it; no independent outlet does."], data)


# -------------------------------------------------------------------- licences
def rule_uae(res: dict) -> Finding:
    status = res.get("status")
    if status == "listed":
        r = (res.get("licensed") or [{}])[0]
        return Finding("supported", [f"VARA's register lists {r.get('name', 'the company')}, licence {r.get('reference', '?')}, "
                                     f"{r.get('status', '')}. That legal entity only."])
    if status == "warned":
        return Finding("contradicted", ["VARA lists the company among entities suspected or found to operate without a licence."])
    if status == "not_found":
        return Finding("insufficient", ["Not on VARA's register under that name. That is not proof it is unlicensed: it may use "
                                        "another legal name or another UAE regulator."])
    return Finding("unavailable", ["VARA's register was not read (" + (res.get("detail") or "unavailable") + "). Look it up on the "
                                   "official register."])


# ------------------------------------------------------------------ wording
def checked_as(spec: ClaimSpec, label: str) -> str:
    """The statement Seethru actually tested, in code's words, so a mis-read claim is visible."""
    neg = "not " if spec.negated else ""
    if spec.type == "exchange_listing":
        where = "a major exchange" if spec.exchange in (None, "any") else exchanges.name_of(spec.exchange or "")
        if spec.tense == "upcoming":
            return f"{label} will {neg}be listed on {where}"
        return f"{label} is {neg}trading on {where}"
    if spec.type == "liquidity_locked":
        return f"{label}'s liquidity is {neg}locked or burned"
    if spec.type == "ownership_renounced":
        return f"{label}'s ownership is {neg}renounced"
    if spec.type == "sellable":
        return f"{label} can {'not ' if spec.negated else ''}be sold without a large tax"
    if spec.type == "uae_licence":
        return f"{label} is {neg}licensed by Dubai's VARA"
    return ("It is not true that: " if spec.negated else "") + label


# ----------------------------------------------------------------------- the tool
def _thunk(fn: Callable[[], Any]) -> Any:
    return fn()


# Which of a token card's evidence rows bear on each claim type (the verdict row is always cited first).
_ROW_FOR = {
    "liquidity_locked": lambda r: "holders and liquidity" in r.text,
    "sellable": lambda r: "holders and liquidity" in r.text or "authority checks" in r.text,
    "ownership_renounced": lambda r: "authority checks" in r.text,
    "exchange_listing": lambda r: r.source == "sentinel_score",
}


def _relevant(sink: RowSink, ids: list[str], claim_type: str) -> list[str]:
    keep = _ROW_FOR.get(claim_type)
    rows = {r.id: r for r in sink.rows}
    picked = [i for i in ids if keep and i in rows and keep(rows[i])]
    return picked or ids[:1]          # at least the token's score row


def _same_token(a: str, b: str) -> bool:
    return exchanges.normalize_ticker(a) == exchanges.normalize_ticker(b) and bool(exchanges.normalize_ticker(a))


def normalize_specs(specs: list[ClaimSpec]) -> list[ClaimSpec]:
    """Deterministic repairs of the planner's reading, before any lookup:
      * a token-property claim ("0% tax", "LP locked", "renounced") filed as news_event is re-typed when the call names a token;
      * a contract address given on one claim is copied to the other claims about the same ticker."""
    from . import router as router_mod
    token_specs = [s for s in specs if s.type not in ("news_event", "uae_licence")]
    out: list[ClaimSpec] = []
    for s in specs:
        if s.type == "news_event" and token_specs:
            words = f"{s.subject} {s.text}"
            kind = next((k for k, rx in (("sellable", router_mod._SELLABLE), ("liquidity_locked", router_mod._LOCKED),
                                         ("ownership_renounced", router_mod._RENOUNCED)) if rx.search(words)), None)
            if kind:
                base = token_specs[0]
                s = ClaimSpec(type=kind, subject=base.address or base.subject, address=base.address, negated=s.negated, text=s.text)
        out.append(s)
    token_out = [s for s in out if s.type not in ("news_event", "uae_licence")]
    addresses = list(dict.fromkeys(s.address for s in token_out if s.address))
    for s in token_out:
        if s.address is None and s.subject not in addresses:
            if len(addresses) == 1:
                s.address = addresses[0]          # one token in the post: every claim is about it
            else:
                s.address = next((o.address for o in token_out if o.address and _same_token(o.subject, s.subject)), None)
    return out


def _run(args: VerifyClaimArgs) -> ToolOutcome:
    specs = normalize_specs(list(args.claims))

    # ---- phase 1: everything that does not depend on another lookup, concurrently
    token_targets: list[str] = []
    for s in specs:
        if s.type in TOKEN_TYPES or (s.type == "exchange_listing" and s.address):
            target = s.address or s.subject
            if target not in token_targets:
                token_targets.append(target)
    ex_needed: list[str] = []
    for s in specs:
        if s.type == "exchange_listing":
            for e in (exchanges.ids() if s.exchange == "any" else [s.exchange]):
                if e and e not in ex_needed:
                    ex_needed.append(e)
    news_queries: list[str] = []
    for s in specs:
        if s.type == "news_event" and s.subject not in news_queries:
            news_queries.append(s.subject)
        if s.type == "exchange_listing" and s.tense == "upcoming":
            q = f"{exchanges.normalize_ticker(s.subject)} {exchanges.name_of(s.exchange) if s.exchange != 'any' else ''} listing".strip()
            if not s.address and q not in news_queries:
                news_queries.append(q)
    companies = [s.subject for s in specs if s.type == "uae_licence"]

    jobs: list[tuple[str, Any, Callable[[], Any]]] = []
    jobs += [("token", t, (lambda t=t: adapters.check_token_blocking(t))) for t in token_targets]
    jobs += [("markets", e, (lambda e=e: exchanges.markets(e))) for e in ex_needed]
    jobs += [("news", q, (lambda q=q: adapters.fetch_news(q, hours=NEWS_WINDOW_HOURS, max_stories=8))) for q in news_queries]
    jobs += [("uae", c, (lambda c=c: uae_register.lookup(c))) for c in dict.fromkeys(companies)]
    results = runtime.fan_out(_thunk, [j[2] for j in jobs])
    got: dict[tuple[str, Any], tuple[bool, Any]] = {(k, key): r for (k, key, _), r in zip(jobs, results)}

    sink = RowSink()
    lines: list[str] = []
    candidates: list[dict] = []
    checked: list[str] = []
    token_ids: dict[str, TokenFacts] = {}
    for target in token_targets:
        ok, res = got[("token", target)]
        chk = res if ok else TokenCheck(query=target, status="error", detail=safe_error_message(res))
        ids: list[str] = []
        if chk.status == "ok" and chk.candidate:
            ids, digest = adapters.evidence_from_candidate(sink, chk.candidate)
            lines.append(f"{ref(*ids)} {digest}")
            candidates.append(chk.candidate)
            for x in (chk.candidate.get("ticker"), chk.candidate.get("contract_address")):
                if x:
                    checked.append(str(x).lstrip("$").upper() if len(str(x)) <= 20 else str(x).lower())
        token_ids[target] = token_facts(chk, ids)
        checked.append(target.upper() if len(target) <= 20 else target.lower())

    # ---- phase 2: listings (need the token's ticker when an address was given) + Coinbase's contract list
    listing_rows: dict[tuple[str, str], str] = {}

    def listing_of(e: str, ticker: str) -> tuple[dict, str]:
        key = (e, ticker)
        res = exchanges.listing(e, ticker)
        if key not in listing_rows:
            name = res["name"]
            if res["status"] == "listed":
                quotes = ", ".join(res["quotes"][:5])
                code = f" (as {res['base']})" if res.get("base") and res["base"] != ticker else ""
                text = f"{name} spot market list: {ticker}{code} trades against {quotes} (read {res['read_at']})."
            elif res["status"] == "not_listed":
                text = f"{name} spot market list: no live pair for {ticker} (read {res['read_at']})."
            else:
                text = f"{name}'s market list could not be read ({res['detail'] or 'unavailable'}); no finding from {name}."
            listing_rows[key] = sink.add("exchange_listing", name, text, url=res.get("url"),
                                         data={"exchange": e, "ticker": ticker, "status": res["status"]})
        return res, listing_rows[key]

    news_payloads = {q: (got[("news", q)][1] if got[("news", q)][0] and isinstance(got[("news", q)][1], dict) else None)
                     for q in news_queries}
    news_rows: dict[str, list[str]] = {}

    def news_of(query: str) -> tuple[dict | None, list[dict], list[str]]:
        payload = news_payloads.get(query)
        stories = matching_stories(payload, query) if payload else []
        if query not in news_rows:
            ids = []
            for s in stories[:2]:
                rid, digest = adapters.evidence_from_story(sink, s, window_hours=NEWS_WINDOW_HOURS)
                ids.append(rid)
            news_rows[query] = ids
        return payload, stories, news_rows[query]

    out_claims: list[dict] = []
    tally: dict[str, int] = {}
    for i, spec in enumerate(specs, start=1):
        cid = f"C{i}"
        cite: list[str] = []
        label = spec.subject
        if spec.type in TOKEN_TYPES:
            t = token_ids[spec.address or spec.subject]
            label = t.label or label
            cite += _relevant(sink, t.ids, spec.type)
            finding = {"liquidity_locked": rule_liquidity_locked, "ownership_renounced": rule_ownership_renounced,
                       "sellable": rule_sellable}[spec.type](t)
        elif spec.type == "exchange_listing":
            t = token_ids.get(spec.address) if spec.address else None
            if t is not None:
                cite += _relevant(sink, t.ids, spec.type)
                label = t.label or label
            ticker = exchanges.normalize_ticker(t.ticker if t is not None and t.ticker else (None if spec.address else spec.subject))
            label = f"${ticker}" if ticker and t is None else label
            exs = exchanges.ids() if spec.exchange == "any" else [spec.exchange or ""]
            res_list = []
            for e in exs:
                if not ticker:
                    break
                res, rid = listing_of(e, ticker)
                res_list.append(res)
                cite.append(rid)
            coinbase = None
            if t is not None and t.address and any(r["status"] == "listed" for r in res_list):
                coinbase = exchanges.coinbase_contracts(ticker)
                if coinbase:
                    shown = "; ".join(f"{c['network']} {adapters.short_addr(c['contract_address'])}" for c in coinbase[:4])
                    cite.append(sink.add("exchange_listing", "Coinbase", f"Coinbase's asset list names these contracts for {ticker}: "
                                         f"{shown}.", url=f"https://api.exchange.coinbase.com/currencies/{ticker}",
                                         data={"exchange": "coinbase", "ticker": ticker}))
            finding = rule_listing(spec, ticker, res_list, t, coinbase)
            if spec.tense == "upcoming" and finding.verdict != "supported" and not spec.address:
                q = f"{ticker} {exchanges.name_of(spec.exchange) if spec.exchange != 'any' else ''} listing".strip()
                payload, stories, ids = news_of(q)
                cite += ids
                if stories:
                    n = max(int(s.get("source_count") or 1) for s in stories)
                    finding.reasons.append(f"{n} independent outlet{'s' if n != 1 else ''} report a listing.")
                    if n >= 2:
                        finding = Finding("reported", finding.reasons, finding.data)
        elif spec.type == "news_event":
            payload, stories, ids = news_of(spec.subject)
            cite += ids
            finding = rule_news(spec, payload, stories)
        else:
            ok, res = got[("uae", spec.subject)]
            res = res if ok else {"status": "unavailable", "detail": safe_error_message(res)}
            finding = rule_uae(res)
            label = guard.safe_name(spec.subject, limit=40) or spec.subject

        if spec.negated and spec.type != "news_event":
            finding = finding.flipped()
        verdict = finding.verdict
        tally[verdict] = tally.get(verdict, 0) + 1
        said, flagged = guard.withhold_if_hostile(spec.text or "", limit=160)
        as_tested = checked_as(spec, label)
        reason = " ".join(finding.reasons)
        text = f"Claim check {cid}: \"{as_tested}\" -> {LABELS[verdict]}. {reason}"
        rid = sink.add("claim_verdict", "claim_check", text,
                       data={"claim_id": cid, "type": spec.type, "verdict": verdict, **finding.data})
        lines.append(f"{ref(rid)} {cid} \"{as_tested}\": {LABELS[verdict]}. {reason}")
        out_claims.append({
            "id": cid, "type": spec.type, "text": "" if flagged else said, "checked_as": as_tested, "verdict": verdict,
            "label": LABELS[verdict], "label_ar": LABELS_AR[verdict], "reasons": finding.reasons,
            "evidence_ids": list(dict.fromkeys([rid, *cite])),
        })

    order = [v for v in VERDICTS if tally.get(v)]
    summary = f"{len(specs)} claim{'s' if len(specs) != 1 else ''}: " + ", ".join(f"{tally[v]} {LABELS[v].lower()}" for v in order)
    ui: dict[str, Any] = {"claims": out_claims}
    if candidates:
        ui["candidates"] = candidates
    stories_payloads = [p for p in news_payloads.values() if p and p.get("stories")]
    if stories_payloads:
        ui["stories"] = adapters.merge_payloads(stories_payloads, label=", ".join(news_queries))
    ok = any(c["verdict"] != "unavailable" for c in out_claims)
    return ToolOutcome(ok=ok, observation="\n".join(lines), evidence=sink.rows, ui=ui, summary=summary,
                       error=None if ok else "claim sources unavailable",
                       meta={"checked": checked, "claims": [c["id"] for c in out_claims], "news": bool(news_queries)})


register(ToolSpec(
    "verify_claim",
    "Fact-check 1-4 claims (from a post, headline or question) against direct sources: exchange listings, LP lock, ownership "
    "renounced, sellability/tax, a news event, or a VARA licence. Split the text into one entry per claim. Verdicts are set by "
    "code.",
    VerifyClaimArgs, _run, kind="claim"))
