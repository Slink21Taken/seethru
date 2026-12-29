"""Frontend helpers + static checks, run through node when it is available (skipped otherwise). Offline."""

import json
import pathlib
import shutil
import subprocess

import pytest

import app
import score

FRONTEND = pathlib.Path(__file__).resolve().parent.parent / "frontend" / "src"
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="node not installed")


def run_js(code: str):
    out = subprocess.run([NODE, "--input-type=module", "-e", code], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_parse_reason_reads_every_points_suffix_score_py_emits():
    """Live: '(weak signal, +5)' and the combined clone+social '(+35+25)' were shown as 'context' with no points."""
    res = run_js(f"""
import {{ parseReason }} from '{(FRONTEND / "components" / "format.js").as_uri()}'
const cases = ['low liquidity ($15,743) (+19)', 'no claimed profile, socials, or website found (weak signal, +5)',
  '2 different contracts share this ticker, AND two share the same handle -- strong (+35+25)',
  'short-window price-change data unavailable (neutral)', 'recognised USDC stablecoin (Circle): issuer holds it',
  '1 other token share this ticker on this chain; context only']
console.log(JSON.stringify(cases.map((c) => {{ const r = parseReason(c); return [r.points, r.kind] }})))
""")
    assert res == [[19, "signal"], [5, "signal"], [60, "signal"], [0, "unknown"], [0, "info"], [0, "info"]]


def test_sidebar_lists_only_sources_the_pipeline_calls():
    """Solscan was listed as a data source but is never called (creator history runs on Helius)."""
    src = (FRONTEND / "components" / "sources.js").read_text()  # shown on the About page (the sidebar is gone)
    assert "Solscan" not in src
    for name in ("DexScreener", "GeckoTerminal", "Birdeye", "Helius", "GoPlus"):
        assert name in src, name


def test_report_points_match_the_weights_that_set_the_score():
    """Token check tells people how many points each question can add; those numbers must be the real ones."""
    points = run_js(f"""
import {{ POINTS }} from '{(FRONTEND / "components" / "findings.js").as_uri()}'
console.log(JSON.stringify(POINTS))
""")
    assert points == {
        "unsellableFloor": score.UNSELLABLE_FLOOR,
        "mint": score.WEIGHT_MINT_NOT_RENOUNCED,
        "freeze": score.WEIGHT_FREEZE_NOT_RENOUNCED,
        "owner": max(score.MAX_OWNER_POWERS, score.WEIGHT_PERMANENT_DELEGATE, score.WEIGHT_CLOSED_SOURCE),
        "liquidity": score.WEIGHT_LOW_LIQUIDITY,
        "nearZero": score.WEIGHT_NEAR_ZERO_LIQUIDITY,
        "staged": max(score.WEIGHT_STAGED_MARKET_TWO, score.WEIGHT_NO_CORROBORATION),
        "pool": score.WEIGHT_LP_WITHDRAWABLE,
        "holders": score.WEIGHT_HOLDER_CONCENTRATION,
        "copy": app.WEIGHT_IMPERSONATION,
        "copyShared": app.WEIGHT_IMPERSONATION_CONFIRMED_SOCIAL,
        "oneWallet": score.WEIGHT_MAJORITY_WALLET,
        "noRoute": score.WEIGHT_NO_SELL_ROUTE,
        "fakeStablecoin": score.WEIGHT_IMITATES_STABLECOIN,
        "noTrading": score.WEIGHT_NO_TRADING,
        "incidentFloor": score.INCIDENT_FLOOR,
        "cap": score.MAX_SCORE,
        "mismatch": score.WEIGHT_TICKER_MISMATCH,
        "trading": max(score.WEIGHT_YOUNG_PAIR, score.WEIGHT_SELL_PRESSURE, score.WEIGHT_ACCELERATING_SELLOFF, score.WEIGHT_DEAD_PAIRS),
    }


def test_report_shows_every_reason_and_its_points_add_up():
    """The bar under the score is stacked from the backend's reasons, so none may go missing between the two."""
    reasons = ["low liquidity ($1,312) (+25)", "young pair (1059 min old) (+6)", "17/18 pairs look dead/abandoned (near-zero liquidity) (+10)",
               "mint authority NOT renounced (+30)", "a reason nobody has written a question for (+7)"]
    report = run_js(f"""
import {{ buildReport }} from '{(FRONTEND / "components" / "findings.js").as_uri()}'
const candidate = {{ chain: 'solana', tool_results: {{}}, score: {{ risk_score: 78, reasons: {json.dumps(reasons)} }} }}
console.log(JSON.stringify(buildReport(candidate, null)))
""")
    assert sum(s["points"] for s in report["segments"]) == 78
    shown = json.dumps(report).lower()
    for text in ("$1,312", "1059 min old", "17/18 pairs", "nobody has written a question for"):
        assert text in shown, text


def test_report_does_not_warn_about_powers_nobody_can_use():
    """Live: PEPE is renounced, so score.py ignores its pause function, yet the report warned "Transfers can be paused"."""
    rows = run_js(f"""
import {{ buildReport }} from '{(FRONTEND / "components" / "findings.js").as_uri()}'
const row = (extra) => {{
  const data = {{ found: true, owner_renounced: true, hidden_owner: false, can_take_back_ownership: false, transfer_pausable: true, lp_top_unlocked_percent: 0.2, ...extra }}
  const r = buildReport({{ chain: 'ethereum', tool_results: {{ goplus: {{ status: 'ok', data }} }}, score: {{ risk_score: 0, reasons: [] }} }}, null)
  return ['owner', 'pool'].map((id) => r.rows.find((x) => x.id === id))
}}
console.log(JSON.stringify([row({{}}), row({{ hidden_owner: true }}), row({{ owner_renounced: false }}), row({{ is_open_source: false }})]))
""")
    (owner, pool), (hidden, _), (held, _), (closed, _) = rows
    assert owner["status"] == "good" and "pause transfers" in owner["notes"][0]
    assert hidden["status"] == "bad" and held["status"] == "bad"
    assert closed["status"] == "bad" and "not published" in closed["answer"]
    assert "0%" not in pool["answer"]


def test_query_panel_never_hides_a_backend_answer_behind_the_empty_state():
    src = (FRONTEND / "components" / "QueryPanel.jsx").read_text()
    assert "const showEmpty = noCandidates && !hasAnswer" in src


def test_news_model_exposes_window_widening_and_stale_flags():
    """The backend widens a thin 72 h query to 14 days; the UI used to say nothing, so 'last 3 days' looked like 14 days of news."""
    res = run_js(f"""
import {{ normalizeNewsPayload }} from '{(FRONTEND / "news" / "newsModel.js").as_uri()}'
const p = normalizeNewsPayload({{ window_hours: 336, stats: {{ sources_checked: 24, sources_ok: 21, window_widened: true, stale: false,
  sources_failed: [{{ source: 'a', error: 'x' }}, {{ source: 'b', error: 'y' }}, {{ source: 'c', error: 'z' }}] }}, stories: [] }})
console.log(JSON.stringify([p.windowHours, p.stats.windowWidened, p.stats.stale, p.stats.checked, p.stats.ok, p.stats.failed.length]))
""")
    assert res == [336, True, False, 24, 21, 3]


def test_news_view_tells_the_user_when_the_window_was_widened():
    src = (FRONTEND / "news" / "NewsView.jsx").read_text()
    assert "windowWidened" in src and "widened this search" in src and "last good result" in src
