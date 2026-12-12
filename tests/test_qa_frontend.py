"""Frontend helpers + static checks, run through node when it is available (skipped otherwise). Offline."""

import json
import pathlib
import shutil
import subprocess

import pytest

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
    src = (FRONTEND / "components" / "SidebarInfo.jsx").read_text()
    line = next(l for l in src.splitlines() if l.startswith("const SOURCES"))
    assert "Solscan" not in line and "DexScreener" in line and "GoPlus" in line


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
