"""The UAE licence lookup: parsing, matching and (most important) wording. The fixture is invented, not VARA's data."""
import pytest

import uae_register as ur
from agent_helpers import agent_on, call, done_of, llm, steps, stream, world  # noqa: F401 - fixtures
from sentinel_agent import router, tools
from sentinel_agent.types import MAX_EVIDENCE_TEXT_CHARS
from routing import classify_query

ROWS = [("Acme FZE", "VL/26/01/001"), ("Payward FZCO", "VL/26/01/002"), ("BitGood MENA FZE", "VL/26/01/003"),
        ("Foo Dax Middle East FZE (Foo.com)", "VL/26/01/004")] + [(f"Filler {i} L.L.C", f"VL/25/01/{i:03d}") for i in range(10)]


def _register(rows=ROWS):
    cell = '<td data-label="{}" class="x">{}</td>'.format
    return "<table>" + "".join("<tr>" + cell("VASP Name", n) + cell("Reference", ref) + cell("Licensed Activities", "<p>Exchange Services</p><p>Broker-Dealer Services</p>")
                               + cell("Licence Issued", "2026/01/09") + cell("Status", "Active") + "</tr>" for n, ref in rows) + "</table>"


UNLICENSED = ('<table><tr><td data-label="Full Name of Entity">Shady Coins L.L.C and Shady Coins FZCO (together “Shady”)</td>'
              '<td data-label="Date">2025/03/13</td></tr></table>')


@pytest.fixture
def live(monkeypatch):
    monkeypatch.setenv("UAE_REGISTER_LIVE", "1")
    pages = {ur.VARA_REGISTER_URL: _register(), ur.VARA_UNLICENSED_URL: UNLICENSED}

    def get(url):
        if isinstance(pages[url], Exception):
            raise pages[url]
        return pages[url]
    monkeypatch.setattr(ur, "_get", get)
    return pages


def test_off_by_default_nothing_is_fetched(monkeypatch):
    monkeypatch.delenv("UAE_REGISTER_LIVE", raising=False)
    monkeypatch.setattr(ur, "_get", lambda url: pytest.fail("must not fetch while off"))
    assert ur.lookup("Acme")["status"] == "not_checked"


@pytest.mark.parametrize("query,status,name", [
    ("Acme", "listed", "Acme FZE"), ("acme fze", "listed", "Acme FZE"), ("Foo.com", "listed", "Foo Dax Middle East FZE (Foo.com)"),
    ("Kraken", "listed", "Payward FZCO"), ("Shady", "warned", None), ("shady coins", "warned", None),
    ("Bit", "not_found", None), ("Good", "not_found", None), ("Crypto", "not_found", None), ("Nobody Ltd", "not_found", None), ("", "not_found", None),
])
def test_matching(live, query, status, name):
    r = ur.lookup(query)
    assert r["status"] == status
    if name:
        assert [x["name"] for x in r["licensed"]] == [name]


def test_activities_and_fields_are_parsed(live):
    row = ur.lookup("Acme")["licensed"][0]
    assert row["reference"] == "VL/26/01/001" and row["status"] == "Active" and row["activities"] == "Exchange Services; Broker-Dealer Services"


def test_changed_layout_or_outage_is_never_nobody_is_licensed(live):
    live[ur.VARA_REGISTER_URL] = "<html>new design</html>"
    assert ur.lookup("Acme")["status"] == "unavailable"
    live[ur.VARA_REGISTER_URL] = TimeoutError("x")
    assert ur.lookup("Acme")["status"] == "unavailable"


def test_enforcement_list_outage_is_remembered(live):
    live[ur.VARA_UNLICENSED_URL] = TimeoutError("x")
    r = ur.lookup("Acme")
    assert r["status"] == "listed" and r["warned_ok"] is False


@pytest.mark.parametrize("q,names", [
    ("Is Binance licensed by VARA?", ["Binance"]), ("Is it true that Binance got a full licence from ADGM?", ["Binance"]),
    ("Is OKX regulated in Dubai?", ["OKX"]), ("Does Acme Digital have a licence in the UAE?", ["Acme Digital"]),
    ("licence status of Bybit in Dubai", ["Bybit"]), ("هل منصة Binance مرخصة في دبي؟", ["Binance"]),
    ("latest VARA licensing news", []), ("Is VARA licensed?", []), ("what is happening in Dubai", []),
])
def test_company_names_are_read_from_licence_questions(q, names):
    assert ur.companies_in(q) == names


def test_router_plans_the_lookup_and_does_not_mistake_the_company_for_a_token():
    q = "Is OKX regulated in Dubai?"
    needs = router.derive_needs(q)
    assert needs.companies == ["OKX"] and needs.tokens == []
    plan = [name for name, _ in router.plan_calls(classify_query(q), q)]
    assert plan[:2] == ["check_uae_licence", "uae_regulatory_search"]


def _run(*companies):
    spec = tools.get("check_uae_licence")
    args, err = tools.parse_args(spec, {"companies": list(companies), "why": "t"})
    assert err is None
    return tools.execute(spec, args)


def test_wording_never_turns_not_found_into_unlicensed(live, monkeypatch):
    long_name = "Very Long Virtual Assets Broker And Dealer Services Company Name International L.L.C"
    live[ur.VARA_REGISTER_URL] = _register(ROWS + [(long_name, "VL/26/01/099")])
    out = _run("Nobody", "Shady", "Very Long Virtual")
    text = " ".join(r.text for r in out.evidence)
    assert "Very Long: VARA" not in text and "Very Long Virtual: VARA's register lists Very Long Virtual Assets Broker" in text
    assert "Shady: VARA names Shady Coins L.L.C" in text and "withheld" not in text
    assert out.ok and "Not proof it is unlicensed" in text and "'suspected or found'" in text
    assert all(len(r.text) < MAX_EVIDENCE_TEXT_CHARS for r in out.evidence), "a clipped row would lose its caveat"
    assert all(r.url and r.url.startswith("https://") for r in out.evidence)
    monkeypatch.delenv("UAE_REGISTER_LIVE")
    off = _run("Acme")
    assert "NOT checked" in off.evidence[0].text and "says nothing about the company" in off.evidence[0].text


def test_agent_runs_the_lookup_then_the_news_search(client, world, llm, agent_on, live):
    llm.plan(call("check_uae_licence", companies=["Acme"]))
    llm.plan(call("uae_regulatory_search", queries=["Acme"]))
    llm.write({"answer_md": "VARA's register lists Acme FZE with licence VL/26/01/001, status Active [E1].",
               "claims": [{"text": "Acme FZE is on VARA's register", "evidence_ids": ["E1"]}], "suggestions": []})
    _, events = stream(client, "Is Acme licensed by VARA?")
    done = done_of(events)
    assert done["agent"]["tools_used"] == ["check_uae_licence", "uae_regulatory_search"] and not done["agent"].get("fallback")
    assert any(s.get("summary") == "Acme: on VARA's register" for s in steps(events))
