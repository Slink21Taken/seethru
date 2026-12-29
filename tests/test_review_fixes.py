"""Regression tests for the review of December 2026 (seethru-issues.csv); the issue numbers are in the docstrings. Offline."""

import json
import pathlib
import shutil
import subprocess
from types import SimpleNamespace

import pytest

import address_detect
import deployments
import lang
import news_text
import sell_test_solana as sts
import synthesize as syn
import verdict
import watch
from sentinel_agent import adapters, claims, router, validators

SRC = pathlib.Path(__file__).resolve().parent.parent / "frontend" / "src"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node not installed")
SOL = "EKpQGSJtjMFqKZ9KQanSqYXRcF8fBopzLHYxdM65zcjm"
SOL2 = "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263"
EVM = "0x6982508145454Ce325dDbE47a25d4ec3d2311933"
EVM2 = "0x25d887Ce7a35172C62FeBFD67a1856F20FaEbB00"


# Vite resolves '../api' and fills import.meta.env; plain node does neither, so a small hook does it for these tests.
_HOOKS = """
import { registerHooks } from 'node:module'
import { existsSync } from 'node:fs'
registerHooks({
  resolve(spec, ctx, next) {
    if (spec.startsWith('.') && ctx.parentURL) {
      const url = new URL(spec, ctx.parentURL)
      if (!existsSync(url) && existsSync(new URL(url.href + '.js'))) return { url: url.href + '.js', shortCircuit: true, format: 'module' }
    }
    return next(spec, ctx)
  },
  load(url, ctx, next) {
    const out = next(url, ctx)
    if (url.includes('/src/') && out.source) out.source = String(out.source).replaceAll('import.meta.env', '({})')
    return out
  },
})
"""


def run_js(code: str):
    run = subprocess.run([NODE, "--input-type=module", "-e", _HOOKS + code], capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, run.stderr[-1500:]
    return json.loads(run.stdout.strip().splitlines()[-1])


def js(path: str) -> str:
    return (SRC / path).as_uri()


# ------------------------------------------------------------------ one label everywhere
@needs_node
def test_the_page_and_the_backend_use_the_same_bands():
    """C2, M8: the card, the summary and the watchlist gave one number different names."""
    page = run_js(f"""const {{ RISK_LABELS, bandOf, riskBand }} = await import('{js("components/riskBand.js")}')
console.log(JSON.stringify({{ labels: RISK_LABELS, bands: Array.from({{ length: 101 }}, (_, i) => riskBand(i)),
  verdictWins: bandOf({{ risk_score: 5, verdict: {{ band: 'incomplete' }} }}) }}))""")
    assert page["bands"] == [verdict.band_of(n)[0] for n in range(101)]
    assert all(page["labels"][band] == label for _, band, label in verdict.BANDS)
    assert page["labels"]["incomplete"] == "Incomplete" and page["verdictWins"] == "incomplete"


# ------------------------------------------------------------------ links and input
@needs_node
def test_a_report_has_a_link_that_opens_the_same_report():
    """H6: a report had no address of its own, so reload and Back lost it."""
    out = run_js(f"""const r = await import('{js("shell/routes.js")}')
const at = (h) => [r.routeFromHash(h), r.reportFromHash(h)]
console.log(JSON.stringify([at(r.reportHref('Solana', '{SOL}')), at('#token/{EVM}'), at('#token/PEPE'), at('#token'), at('#watchlist'),
  at('#token/solana/<script>'), at('#token/nochain/{EVM}'), at('#news/x')]))""")
    assert out[0] == ["token", {"text": SOL, "chain": "solana", "href": f"#token/solana/{SOL}"}]
    assert out[1][1]["text"] == EVM and out[1][1]["chain"] is None and out[2][1]["text"] == "PEPE"
    assert out[3] == ["token", None] and out[4] == ["watch", None]
    assert out[5][1] is None and out[6][1] is None and out[7] == [None, None]


@needs_node
@pytest.mark.parametrize("text", [EVM[:-1], EVM + "ab", "0x" + "a" * 64, "0x" + "z" * 40])
def test_a_damaged_address_is_explained_not_searched_as_a_name(text):
    """L1: a pasted address with a missing character ended in "no token found"."""
    page = run_js(f"""const {{ detectInput }} = await import('{js("components/detect.js")}')
console.log(JSON.stringify(detectInput({json.dumps(text)})))""")
    assert page["kind"] == "broken" and page["problem"] and address_detect.almost_an_address(text)
    assert address_detect.almost_an_address(EVM) is None and address_detect.almost_an_address("is PEPE any good?") is None


def _stream_kwargs(app_module, monkeypatch, client, url):
    seen = {}

    async def pipeline(q, mode, request=None, **kw):
        seen.update(kw, q=q)
        yield "event: done\ndata: {}\n\n"
    monkeypatch.setattr(app_module, "_stream_pipeline", pipeline)
    assert client.get(url).status_code == 200
    return seen


@pytest.mark.parametrize("given,used", [("bsc", "bsc"), ("BNB", "bsc"), ("solana", "solana"), ("nochain", None), ("", None)])
def test_a_link_can_name_the_chain(client, app_module, monkeypatch, given, used):
    seen = _stream_kwargs(app_module, monkeypatch, client, f"/scan/token/stream?query={EVM}&chain={given}")
    assert seen["chain"] == used and seen["fresh"] is False


def test_recheck_asks_for_new_data(client, app_module, monkeypatch):
    """H7: Re-check returned the stored answer."""
    assert _stream_kwargs(app_module, monkeypatch, client, f"/scan/token/stream?query={EVM}&fresh=true")["fresh"] is True


# ------------------------------------------------------------------ copies and versions
def _coin(chain, address, price=None):
    return {"chain": chain, "address": address, "price_usd": price}


def test_a_listed_version_on_another_chain_is_not_a_copy(monkeypatch):
    """C3: a bridged version and a copy looked the same."""
    deployments._CACHE.clear()
    monkeypatch.setattr(deployments, "_listing", lambda chain, address: {"ethereum": EVM, "bsc": EVM2.lower(), "solana": SOL})
    original = _coin("ethereum", EVM)
    assert deployments.same_coin(_coin("bsc", EVM2), original) is True
    assert deployments.same_coin(_coin("bsc", "0x" + "1" * 40), original) is False
    assert deployments.same_coin(_coin("solana", SOL.lower()), original) is False        # Solana addresses are case-sensitive
    assert deployments.same_coin(_coin("base", EVM2), original) is False


def test_during_an_outage_only_the_price_can_say_it_is_the_same_coin(monkeypatch):
    def down(chain, address):
        raise ConnectionError
    monkeypatch.setattr(deployments, "_listing", down)
    deployments._CACHE.clear()
    original = _coin("ethereum", EVM, 0.00001)
    assert deployments.same_coin(_coin("bsc", EVM2, 0.0000101), original) is True
    assert deployments.same_coin(_coin("bsc", EVM2, 0.00002), original) is False
    assert deployments.same_coin(_coin("bsc", EVM2), original) is None


def test_a_listed_version_is_not_reported_as_a_fake_listing(monkeypatch):
    token = claims.TokenFacts("ok", chain="bsc", address=EVM2, ticker="PEPE", score={
        "data_completeness": "complete", "risk_score": 0, "version_of": {"chain": "ethereum", "address": EVM}})
    monkeypatch.setattr(claims, "_token_unavailable", lambda t: None)
    out = claims.rule_listing(SimpleNamespace(tense="done"), "PEPE", [{"status": "listed", "name": "Binance", "read_at": "now"}], token, None)
    assert out.verdict == "supported" and "bsc version" in " ".join(out.reasons) and "no busier" not in " ".join(out.reasons)


# ------------------------------------------------------------------ the sell test on Solana
@pytest.fixture
def jupiter(monkeypatch):
    """A Solana node and Jupiter that say what the test wants. ``logs``: one entry per simulated sale, None = goes through."""
    world = SimpleNamespace(logs=[None], states=["initialized"] * 3, quote=(200, {"q": 1}), methods=[])
    monkeypatch.setattr(sts, "_JUPITER_RETRY_SECONDS", 0)

    def reply(status, body):
        def check():
            if status >= 400:
                raise sts.requests.HTTPError(str(status))
        return SimpleNamespace(status_code=status, json=lambda: body, raise_for_status=check)

    def post(url, json=None, **kw):
        if url.endswith("/swap"):
            return reply(200, {"swapTransaction": "AAAA"})
        world.methods.append(json["method"])
        if json["method"] == "getMultipleAccounts":
            rows = [{"data": {"parsed": {"info": {"tokenAmount": {"amount": "5000000"}, "state": s}}}} for s in world.states]
            return reply(200, {"result": {"value": rows}})
        log = world.logs[min(world.methods.count("simulateTransaction"), len(world.logs)) - 1]
        return reply(200, {"result": {"value": {"err": None if log is None else {"InstructionError": [1, "x"]}, "logs": [log or ""]}}})

    def get(url, **kw):
        q = world.quote.pop(0) if isinstance(world.quote, list) else world.quote
        return reply(*q)
    monkeypatch.setattr(sts.requests, "post", post)
    monkeypatch.setattr(sts.requests, "get", get)
    world.run = lambda: sts.simulate_sales_solana(SOL, [{"owner": SOL2, "token_account": SOL2}] * 3)
    return world


def test_solana_sales_are_simulated(jupiter):
    """critiques.txt: on Solana no sale was ever tried."""
    out = jupiter.run()
    assert (out["verdict"], out["tested"], out["rejected"]) == ("sellable", 3, 0) and out["sales"] == [{"holder": SOL2, "ok": True}] * 3
    jupiter.logs = ["Error: Account is frozen"]
    assert jupiter.run()["verdict"] == "blocked"
    jupiter.logs = ["custom program error: slippage tolerance exceeded"]
    assert jupiter.run()["verdict"] == "unknown"                       # the market moved: that says nothing about the token
    jupiter.states, jupiter.logs = ["frozen"] * 3, [None]
    assert jupiter.run()["verdict"] == "blocked"
    assert set(jupiter.methods) == {"getMultipleAccounts", "simulateTransaction"}        # nothing is ever sent


def test_no_route_and_a_busy_jupiter_are_different_answers(jupiter):
    jupiter.quote = (400, {"errorCode": "TOKEN_NOT_TRADABLE"})
    assert jupiter.run()["verdict"] == "no_route"
    jupiter.quote = [(429, {}), (200, {"q": 1})]                      # live: two tokens compared at once
    assert jupiter.run()["verdict"] == "sellable"
    jupiter.quote = [(429, {}), (429, {})]
    with pytest.raises(Exception):
        jupiter.run()


@needs_node
def test_the_picture_of_the_sell_test_shows_every_holder_as_tested():
    """One lane per real holder, a silent one stays silent, and no picture when it would not match the count beside it."""
    sales = [{"holder": SOL, "ok": True}, {"holder": SOL2, "ok": False}, {"holder": EVM, "ok": None}]
    sec = {"found": True, "holder_count": 9, "top10_holder_percent": 20, "transfer_fee_percent": 5,
           "top_holders": [{"address": SOL, "percent": 10, "label": "Binance"}, {"address": SOL2, "percent": 5}]}

    def picture(**sale):
        candidate = {"claim_type": "contract_address", "chain": "solana", "contract_address": SOL, "score": {"reasons": []}, "tool_results": {
            "goplus_solana": {"status": "ok", "data": sec}, "sell_test": {"status": "ok", "data": {"found": True, "verdict": "mixed", **sale}}}}
        return run_js(f"""const {{ buildReport }} = await import('{js("components/findings.js")}')
console.log(JSON.stringify(buildReport({json.dumps(candidate)}, null).rows.find((r) => r.id === 'sell').picture))""")
    out = picture(tested=2, rejected=1, sales=sales)
    assert [(s["name"], s["state"]) for s in out["sales"]] == [("Binance", "ok"), ("DezXA…B263", "no"), ("0x698…1933", "unknown")]
    assert out["seed"] == SOL and out["tax"] == 5
    assert picture(tested=6, rejected=1, sales=sales) is None and picture(tested=2, rejected=1) is None        # an older stored report


def test_the_ai_is_not_told_whose_wallets_were_tested():
    data = {"found": True, "verdict": "sellable", "tested": 1, "rejected": 0, "sales": [{"holder": SOL, "ok": True}]}
    assert syn._prompt_tool_data("sell_test", data, merged=None) == {"found": True, "verdict": "sellable", "tested": 1, "rejected": 0}


# ------------------------------------------------------------------ what the text may say
def test_a_documented_rug_pull_comes_first():
    """C2: Squid Game was summed up as a number."""
    incident = {"name": "Squid Game", "date": "November 2021", "what": "the makers sold everything and left"}
    scored = [{"score": {"incident": incident}}]
    assert syn.lead_with_incidents("It has a high score.", scored).startswith("**Squid Game, November 2021:** the makers sold")
    told = "The Squid Game token was a rug pull in 2021."
    assert syn.lead_with_incidents(told, scored) == told and syn.lead_with_incidents("Fine.", [{"score": {}}]) == "Fine."


def test_a_tax_reaches_the_model_in_percent():
    out = syn._taxes_in_percent({"buy_tax": "0.01", "sell_tax": "0.055", "is_honeypot": False})
    assert out == {"buy_tax_percent": 1.0, "sell_tax_percent": 5.5, "is_honeypot": False}
    assert "buy_tax_percent" not in syn._taxes_in_percent({"buy_tax": None})


def test_short_answers_show_the_checked_facts():
    facts = [{"text": "WIF scores 5.", "evidence_ids": ["E1"]}, {"text": "BONK scores 3.", "evidence_ids": ["E2", "E3"]}]
    out = validators._with_facts("Both have low scores [E1].", facts)
    assert out.splitlines()[2:] == ["- WIF scores 5 [E1]", "- BONK scores 3 [E2][E3]"]
    assert validators._with_facts("العملتان منخفضتا المخاطر [E1].", facts) == "العملتان منخفضتا المخاطر [E1]."      # English facts
    listed = "Both:\n- WIF [E1]\n- BONK [E2]"
    assert validators._with_facts(listed, facts) == listed and validators._with_facts("One.", facts[:1]) == "One."


@pytest.mark.parametrize("query,asks", [("Is this token safe?", True), ("هل هذه العملة آمنة؟", True), ("Is $PEPE safe?", False),
                                        (f"Is this token safe? {EVM}", False)])
def test_a_question_about_no_token_in_particular_asks_which_one(query, asks):
    """C4, M11: it was answered with a search for nothing, or about an earlier token."""
    assert router.which_token(query, router.derive_needs(query)) is asks


# ------------------------------------------------------------------ news
@pytest.mark.parametrize("headline,news", [
    ("Pepe price prediction 2027: can PEPE reach $1?", False), ("Analyst predicts Solana price of $900", False),
    ("Pepe Price (PEPE) in US Dollars and Euros", False), ("Best crypto presales to buy now", False),
    ("Vietnam grants first crypto exchange license to SCEX", True), ("SEC charges operators of a presale scam", True)])
def test_forecasts_and_adverts_are_not_evidence(headline, news):
    """H8: price guesses stood next to facts."""
    assert adapters.is_news({"headline": headline}) is news


def test_uae_news_is_about_crypto():
    """H5: bank and property news from the UAE filled the answer."""
    def story(headline):
        return {"headline": headline, "summary": "", "category": "uae", "articles": [{"title": headline, "region": "uae"}]}
    assert adapters.uae_story(story("Dubai's VARA licenses a crypto exchange"))
    assert not adapters.uae_story(story("ADGM signs up three asset managers and a law firm"))
    assert not adapters.uae_story(story("Dubai property sales reach a new record"))
    assert news_text.passes_gate("crypto", "ADGM grants Binance a licence", "") and not news_text.passes_gate("crypto", "ADGM grants a bank a licence", "")


# ------------------------------------------------------------------ watchlist
def test_new_rules_are_not_reported_as_a_riskier_token():
    """A score that rises because Seethru changed its rules is not news about the token."""
    old, new = {"risk_score": 5, "liquidity_usd": 1e6}, {"risk_score": 40, "liquidity_usd": 1e6, "rules": "2"}
    assert watch.compare(old, new) == []
    base = watch.roll_baseline(old, new, [])
    assert base["risk_score"] == 40 and base["rules"] == "2"
    assert [a["kind"] for a in watch.compare(base, {**new, "risk_score": 75})] == ["risk"]


@needs_node
def test_a_removed_token_can_be_brought_back():
    """L4: one click on the cross deleted a token and what it was compared with."""
    out = run_js(f"""
const calls = [], items = [{{ chain: 'solana', address: '{SOL}' }}, {{ chain: 'ethereum', address: '{EVM}' }}]
let list = items
globalThis.localStorage = {{ getItem: () => 'k'.repeat(48), setItem() {{}}, removeItem() {{}} }}
globalThis.window = {{ location: {{ hash: '', protocol: 'http:', hostname: 'x' }} }}
const timers = []
globalThis.setTimeout = (fn, ms) => (timers.push({{ fn, ms }}), timers.length)
globalThis.clearTimeout = (id) => {{ if (timers[id - 1]) timers[id - 1].fn = null }}
globalThis.fetch = async (url, init) => {{
  const path = String(url).replace(/^https?:\\/\\/[^/]+/, '')
  calls.push(path)
  if (path === '/watch/remove') list = list.filter((i) => i.address !== JSON.parse(init.body).address)
  return {{ ok: true, status: 200, headers: {{ get: () => null }}, json: async () => ({{ items: list }}), text: async () => JSON.stringify({{ items: list }}) }}
}}
const w = await import('{js("watch/watchStore.js")}')
await w.refresh()
w.removeToken('solana', '{SOL}')
const undone = w.undoRemove('solana', '{SOL}')
const afterUndo = calls.filter((c) => c === '/watch/remove').length
w.removeToken('solana', '{SOL}')
const last = timers.filter((t) => t.ms === 6000 && t.fn).at(-1)
await last.fn()
console.log(JSON.stringify({{ undone, afterUndo, removed: calls.filter((c) => c === '/watch/remove').length, left: list.map((i) => i.address) }}))""")
    assert out == {"undone": True, "afterUndo": 0, "removed": 1, "left": [EVM]}


def test_arabic_has_the_new_sentence():
    assert lang.is_arabic(validators.which_token(arabic=True).answer_md) and not lang.is_arabic(validators.which_token().answer_md)
