"""
Offline helpers for the agent tests: a ScriptedLLM (fake ``llm_client.chat_tools`` / ``chat``), a fake "world"
(DexScreener / orchestration / news aggregator) and SSE utilities.

conftest's autouse fixture replaces ``llm_client.chat`` / ``chat_tools`` with an LLMUnavailable stub; ScriptedLLM
re-patches them on the MODULE, and the agent resolves them at call time (``llm_client.chat_tools(...)``), so the
patch is seen. Token usage is fed through ``llm_client._record_usage`` so ``track_usage()`` / the daily counter behave
exactly as with the real client.
"""
from __future__ import annotations

import copy
import json
import threading
import time
from types import SimpleNamespace

import pytest

import llm_client
import orchestrate as orch
from backend_helpers import make_payload, make_story, parse_sse

SOL = "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263"
WIF_ADDR = "EKpQGSJtjMFqKZ9KQanSqYXRcF8fBopzLHYxdM65zcjm"
BONK_ADDR = "So11111111111111111111111111111111111111112"
POP_ADDR = "BonkUg9t46HnxF4erZzmnB4Ae6oEcDS4V66zqUoUhwWY"
EVM = "0x6982508145454Ce325dDbE47a25d4ec3d2311933"
STALE_FEED = {"fresh": False, "last_ingested_at": None, "age_hours": None, "message": "The Telegram channel feed is offline."}


# ------------------------------------------------------------------- scripted LLM
def call(name: str, **args):
    """One tool call the scripted planner will emit. ``why`` defaults to a valid reason."""
    args.setdefault("why", f"test: {name}")
    return llm_client.ToolCall(id=f"call_{name}_{abs(hash(json.dumps(args, sort_keys=True))) % 10_000}", name=name,
                               arguments=args, raw_arguments=json.dumps(args))


def raw_call(name: str, raw_arguments: str, call_id: str = "call_raw"):
    """A call whose arguments are NOT a JSON object (malformed), as chat_tools would flag it."""
    return llm_client.ToolCall(id=call_id, name=name, arguments={}, raw_arguments=raw_arguments,
                               args_error="arguments are not valid JSON")


class ScriptedLLM:
    def __init__(self, tokens_per_call: int = 300) -> None:
        self.planner_script: list = []
        self.writer_script: list = []
        self.planner_messages: list[list[dict]] = []     # a deep copy of the messages of every planner call
        self.planner_tools: list[list[dict]] = []
        self.writer_messages: list[list[dict]] = []
        self.planner_models: list = []
        self.writer_models: list = []
        self.tokens_per_call = tokens_per_call
        self.lock = threading.Lock()

    # ---- scripting
    def plan(self, *calls, content: str = "") -> "ScriptedLLM":
        self.planner_script.append(("turn", list(calls), content))
        return self

    def plan_text(self, text: str = "READY") -> "ScriptedLLM":
        return self.plan(content=text)

    def plan_error(self, exc: Exception | None = None) -> "ScriptedLLM":
        self.planner_script.append(exc or llm_client.LLMUnavailable("all models failed: tests"))
        return self

    def write(self, obj) -> "ScriptedLLM":
        self.writer_script.append(obj if isinstance(obj, (str, Exception)) else json.dumps(obj))
        return self

    def write_error(self, exc: Exception | None = None) -> "ScriptedLLM":
        self.writer_script.append(exc or llm_client.LLMUnavailable("all models failed: tests"))
        return self

    # ---- counters
    @property
    def planner_calls(self) -> int:
        return len(self.planner_messages)

    @property
    def writer_calls(self) -> int:
        return len(self.writer_messages)

    @property
    def total_calls(self) -> int:
        return self.planner_calls + self.writer_calls

    # ---- the fakes
    def _spend(self, prompt: int | None = None) -> None:
        p = prompt or self.tokens_per_call
        llm_client._record_usage(SimpleNamespace(usage=SimpleNamespace(prompt_tokens=p, completion_tokens=50, total_tokens=p + 50)))

    def chat_tools(self, messages, tools, *, models=None, tool_choice="auto", max_tokens=700, temperature=0.0,
                   timeout=25.0, parallel_tool_calls=None):
        with self.lock:
            self.planner_messages.append(copy.deepcopy(messages))
            self.planner_tools.append(tools)
            self.planner_models.append(models)
            if not self.planner_script:
                raise llm_client.LLMUnavailable("script exhausted: no more planner turns")
            item = self.planner_script.pop(0)
        if isinstance(item, Exception):
            raise item
        _, calls, content = item
        self._spend()
        return llm_client.LLMTurn(content=content, tool_calls=list(calls), model=(models or ["scripted-planner"])[0],
                                  finish_reason="tool_calls" if calls else "stop")

    def chat(self, messages, *, models=None, json_mode=False, max_tokens=1500, temperature=0.2, timeout=25.0):
        with self.lock:
            self.writer_messages.append(copy.deepcopy(messages))
            self.writer_models.append(models)
            if not self.writer_script:
                raise llm_client.LLMUnavailable("script exhausted: no more writer replies")
            item = self.writer_script.pop(0)
        if isinstance(item, Exception):
            raise item
        self._spend()
        return item, (models or ["scripted-writer"])[0]

    def install(self, monkeypatch) -> "ScriptedLLM":
        monkeypatch.setattr(llm_client, "chat_tools", self.chat_tools)
        monkeypatch.setattr(llm_client, "chat", self.chat)
        return self


# ------------------------------------------------------------------------- world
class World:
    """Fake providers behind app.py: DexScreener ticker search, orchestration and the news aggregator."""

    def __init__(self) -> None:
        self.orch_calls: list[str] = []
        self.search_terms: list[str] = []
        self.news_calls: list[dict] = []
        self.created_ms = int(time.time() * 1000) - 400 * 86400_000     # fixed per world: cards must compare equal across runs
        self.delay = 0.0
        self.partial: set[str] = set()            # addresses whose authority check is unavailable -> data_completeness "partial"
        self.tokens = {                           # ticker -> (address, chain)
            "WIF": (WIF_ADDR, "solana"), "BONK": (BONK_ADDR, "solana"), "POPCAT": (POP_ADDR, "solana"),
        }
        self.liquidity = {WIF_ADDR: 1_200_000, BONK_ADDR: 8_500_000, POP_ADDR: 240_000}
        self.names: dict[str, str] = {}           # address -> on-chain token name override (injection tests)
        self.stories_for = lambda query, category: []   # replaced per test
        self.lock = threading.Lock()


def _ok_result(world: World, candidate: dict):
    addr = candidate.get("contract_address")
    symbol = candidate.get("ticker") or "TKN"
    if world.delay:
        time.sleep(world.delay)
    tr = {"dexscreener": orch.ToolResult("dexscreener", "ok", {
        "found": True, "liquidity_usd": world.liquidity.get(addr, 200_000), "price_usd": "0.0123", "volume_h24": 3_400_000,
        "price_change_h24": -5.2, "pair_created_at": world.created_ms, "pair_count": 2,
        "dead_pair_count": 0, "buys_h1": 50, "sells_h1": 40, "price_change_h1": 1.0, "price_change_h6": 2.0,
        "profile_claimed": True, "socials": [], "websites": ["https://a"], "base_token_symbol": symbol,
        "base_token_name": world.names.get(addr, symbol.title()), "pair_url": f"https://dexscreener.com/solana/{addr}"}, attempts=1)}
    if addr in world.partial:
        tr["helius"] = orch.ToolResult("helius", "unavailable", None, error="HTTP 429", attempts=2)
    else:
        tr["helius"] = orch.ToolResult("helius", "ok", {"found": True, "mint_authority_renounced": True,
                                                         "freeze_authority_renounced": True}, attempts=1)
    ev = [{"ts": time.time(), "type": "tool_call_start", "tool": "dexscreener", "attempt": 1},
          {"ts": time.time() + 0.05, "type": "tool_call_ok", "tool": "dexscreener", "attempt": 1}]
    return orch.OrchestrationResult(candidate=candidate, tool_results=tr, events=ev)


@pytest.fixture
def world(app_module, monkeypatch):
    import news_aggregator
    w = World()

    def fake_orch(candidate, **kw):
        with w.lock:
            w.orch_calls.append(candidate.get("contract_address"))
        return _ok_result(w, candidate)

    def fake_search(term):
        t = term.strip().lstrip("$").upper()
        w.search_terms.append(t)
        if t not in w.tokens:
            return {"found": False, "candidates": []}
        addr, chain = w.tokens[t]
        return {"found": True, "candidates": [{"contract_address": addr, "ticker": t, "name": w.names.get(addr, t.title()), "chain": chain,
                                                "liquidity_usd": w.liquidity.get(addr, 1000), "volume_h24": 3_400_000,
                                                "exact_match": True, "socials": []}]}

    def fake_aggregate(query=None, *, hours=72, max_stories=30, category=None, refresh=False, patient=False):
        with w.lock:
            w.news_calls.append({"query": query, "hours": hours, "category": category})
        if w.delay:
            time.sleep(w.delay)
        stories = w.stories_for(query, category)
        return {**make_payload(stories=stories), "query": query, "window_hours": hours}

    monkeypatch.setattr(app_module, "orchestrate_candidate", fake_orch)
    monkeypatch.setattr(app_module, "search_dexscreener_by_ticker", fake_search)
    monkeypatch.setattr(app_module, "groq_llm_call_fn", lambda m: "Checked against market data; see the verification details.")
    monkeypatch.setattr(app_module, "_feed_status", lambda: STALE_FEED)
    monkeypatch.setattr(app_module, "news_context_for_term", lambda t: None)
    monkeypatch.setattr(app_module, "_resolve_chain_for_pasted_evm", lambda c: {**c, "chain": "base"} if c.get("chain_guess") == "evm" else c)
    monkeypatch.setattr(news_aggregator, "aggregate_news", fake_aggregate)
    monkeypatch.setattr(news_aggregator, "list_sources", lambda: [{"id": "ct", "name": "Cointelegraph", "enabled": True}])

    uae = make_story(11, outlets=("Gulf News", "Khaleej Times", "Zawya"), headline="VARA issues new virtual asset licensing rules",
                     summary="Dubai's regulator published updated rules for virtual asset service providers.", category="uae", tickers=[])
    uae2 = make_story(12, outlets=("Arabian Business",), headline="ADGM approves two crypto custody firms", category="uae", tickers=[])
    wif = make_story(21, outlets=("Cointelegraph", "Decrypt"), headline="dogwifhat rallies as memecoin volume rises", tickers=["WIF"])

    def stories_for(query, category):
        q = (query or "").lower()
        if category in ("uae", "regulation") or any(k in q for k in ("vara", "adgm", "uae", "dubai")):
            return [uae, uae2]
        if "wif" in q:
            return [wif]
        return [make_story(1), make_story(2, outlets=("Decrypt",))]

    w.stories_for = stories_for
    w.uae_story, w.uae_story2, w.wif_story = uae, uae2, wif
    return w


@pytest.fixture
def llm(monkeypatch):
    return ScriptedLLM().install(monkeypatch)


@pytest.fixture
def agent_on(monkeypatch):
    from sentinel_agent import runtime
    monkeypatch.setenv("SENTINEL_AGENT", "1")
    runtime.GATE._active = 0
    yield
    runtime.GATE._active = 0


# --------------------------------------------------------------------------- SSE
def stream(client, query: str, *, history=None, entities=None):
    body = {"query": query, "history": history or [], "entities": entities or []}
    r = client.post("/agent/stream", json=body)
    return r, (parse_sse(r.text) if r.headers.get("content-type", "").startswith("text/event-stream") else [])


def names(events):
    return [e for e, _ in events if e != "comment"]


def steps(events):
    return [d for e, d in events if e == "agent_step"]


def done_of(events):
    dones = [d for e, d in events if e == "done"]
    assert len(dones) == 1, f"expected exactly one done, got {len(dones)}"
    return dones[0]


# Valid writer reply for COMPOUND below (ledger: E1-E3 WIF, E4-E6 BONK, E7 news summary, E8 VARA story, E9 ADGM story).
COMPOUND = "Compare $WIF and $BONK and any UAE regulation news"
GOOD_COMPOUND = {
    "answer_md": ("$WIF has a risk score of 0/100 [E1] and $BONK 0/100 [E4]; every expected check returned data, so both are verified. "
                  "VARA issued new virtual asset licensing rules, reported by 3 outlets [E8]."),
    "claims": [{"text": "$WIF has a risk score of 0/100", "evidence_ids": ["E1"]},
               {"text": "$BONK has a risk score of 0/100", "evidence_ids": ["E4"]},
               {"text": "VARA issued new virtual asset licensing rules, reported by 3 outlets", "evidence_ids": ["E8"]}],
    "suggestions": ["What is the latest news on $WIF?"],
}


def plan_compound(llm: ScriptedLLM) -> ScriptedLLM:
    """The planner turns of the headline demo: two tool batches, then (coverage satisfied) the writer."""
    llm.plan(call("check_token", queries=["WIF", "BONK"], why="need risk for both"))
    llm.plan(call("uae_regulatory_search", queries=["VARA", "ADGM"], why="UAE regulation news"))
    return llm
