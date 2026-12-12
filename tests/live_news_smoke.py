#!/usr/bin/env python
"""Live smoke test for the news engine (NOT collected by pytest; hits the real internet).

    venv/bin/python tests/live_news_smoke.py [--json] [--queries "bitcoin etf" "Dubai VARA"]

Prints per-source status, cold vs warm latency, story counts per query and two sample stories.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import news_aggregator as na  # noqa: E402
import news_corroboration as nc  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--queries", nargs="*", default=["bitcoin etf", "Dubai VARA", "solana"])
    ap.add_argument("--json", action="store_true", help="dump sample stories as JSON")
    args = ap.parse_args()

    t = time.time()
    cold = na.aggregate_news(refresh=True)
    cold_s = time.time() - t
    t = time.time()
    warm = na.aggregate_news()
    warm_ms = (time.time() - t) * 1000
    st = cold["stats"]
    print(f"COLD  {cold_s:5.2f}s  checked={st['sources_checked']} ok={st['sources_ok']} articles={st['articles_fetched']} "
          f"stories_total={st['stories_total']} failed={len(st['sources_failed'])}")
    print(f"WARM  {warm_ms:6.1f}ms cached={warm['stats']['cached']}")
    for f in st["sources_failed"]:
        print(f"  FAILED {f['source']}: {f['error']}")

    print("\nPER-SOURCE (enabled)")
    rows = [r for r in na.list_sources() if r["enabled"]]
    for r in sorted(rows, key=lambda r: (r["last_status"] != "ok", r["id"])):
        print(f"  {r['id']:22s} {r['last_status']:6s} n={r['last_article_count']:3d} {r['last_duration_ms'] or 0:5d}ms {r['last_error'] or ''}")
    ok = [r for r in rows if r["last_status"] == "ok"]
    print(f"  -> {len(ok)}/{len(rows)} enabled sources OK; disabled (annotated): {len(na.list_sources()) - len(rows)}")

    print("\nMARKET", json.dumps(cold["market"])[:300])
    print("TOPICS", [(t['name'], t['count']) for t in cold["topics"][:8]])

    print("\nQUERIES")
    for q in [None, *args.queries]:
        t = time.time()
        r = na.aggregate_news(q)
        s = r["stats"]
        print(f"  {str(q):14s} {time.time() - t:5.2f}s stories={s['stories_total']:4d} window={r['window_hours']}h "
              f"widened={s['window_widened']} failed={[f['source'] for f in s['sources_failed']]}")

    print("\nCORROBORATION")
    for q in ["SOL", "BTC", "BONK", "NOTACOIN9"]:
        t = time.time()
        try:
            c = nc.call_news_corroboration(q)
            print(f"  {q:10s} {time.time() - t:5.2f}s found={c['found']} outlets={c['corroborating_post_count']} e.g. {c['sources'][:4]}")
        except Exception as e:  # noqa: BLE001
            print(f"  {q:10s} raised {type(e).__name__}: {e}")

    print("\nSAMPLE STORIES")
    best = [s for s in cold["stories"] if s["source_count"] >= 3][:1] + [s for s in cold["stories"] if s["source_count"] == 1][:1]
    for s in best:
        print(json.dumps(s, indent=2, ensure_ascii=False) if args.json else
              f"  [{s['trust']['level']}] {s['headline']} ({s['source_count']} outlets: {', '.join(s['outlets'][:5])}) "
              f"{s['category']} {s['tickers']} {s['sentiment']}")
    bad = [s for s in cold["stories"] if not s["articles"] or not s["url"].startswith("http")]
    print("\nCONTRACT CHECK:", "OK" if not bad and cold["stories"] else f"{len(bad)} bad stories / empty")
    return 0 if cold["stories"] and not bad else 1


if __name__ == "__main__":
    raise SystemExit(main())
