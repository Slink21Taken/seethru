# Seethru

**The second opinion you get before you trust a crypto token or a headline.**

Seethru is an AI agent that checks tokens, crypto news and UAE regulation, in English and Arabic. It shows the evidence behind
every answer and never calls anything safe. Built for the Create AI Agents Championship in Dubai. Prototype, not financial advice.

## What it does

- **Ask:** the agent picks the checks for your question, runs them, and answers with numbered evidence and a live trace.
- **Token check:** a 0 to 100 risk score with the points behind it, on Solana, Ethereum, BNB Chain, Base, Arbitrum, Polygon, Optimism and Avalanche.
  Market data, contract rules, owner powers, taxes, holders and liquidity locks.
- **Sell test:** simulates a sale by real holders with a read-only blockchain call, to see whether the token can be sold at all.
- **Fakes:** finds the real token behind a ticker, flags copies (also when their address is pasted), and spots invented liquidity.
- **Claim Check:** paste a post or headline ("listed on Binance, LP locked, renounced, 0% tax") and each claim gets a verdict
  set by code from direct sources: the exchanges' own market lists, the blockchain, VARA's register. News alone can only
  make a claim "Reported", never confirmed.
- **News:** groups articles from 80+ sources into events and counts independent outlets. Reposts and content farms never count.
- **Watchlist:** re-checks saved tokens, confirms a change with a second check, then alerts (app, browser, optional Telegram bot).

## How it works

The AI plans and writes. Plain code sets every score, label and outlet count, and rejects any draft that invents a number, cites a
source that does not exist or calls a token safe. If the AI is unavailable, the checks still run and code writes the summary.

```
question -> planner (LLM) -> tools from a fixed list -> evidence E1..En -> rules: score + validation -> cited answer
```

| Part | Where |
| --- | --- |
| API and streaming | `app.py`, `prod.py` |
| Agent loop, tools, validators | `sentinel_agent/` |
| Token data and scoring | `orchestrate.py`, `goplus.py`, `sell_test.py`, `known_assets.py`, `score.py` |
| Market fallback (GeckoTerminal + Birdeye when DexScreener fails) | `market_fallback.py` |
| Claim Check (verdict rules, exchange market lists) | `sentinel_agent/claims.py`, `exchanges.py` |
| News engine | `news_*.py`, `briefing.py` |
| Watchlist and alerts | `watch.py` |
| UAE licence lookup | `uae_register.py` |
| Arabic support | `lang.py` |
| Website (React + Vite) | `frontend/` |
| Accuracy benchmark | `bench/` |

## Run it locally

Needs Python 3.12 and Node 20 or newer.

```bash
python3 -m venv venv && venv/bin/pip install -r requirements-dev.txt
cp .env.example .env            # add GROQ_API_KEY; HELIUS_API_KEY and BIRDEYE_API_KEY are recommended
SENTINEL_AGENT=1 venv/bin/python -m uvicorn app:app --port 8000
```

```bash
cd frontend && npm install && npm run dev      # http://localhost:5173
```

Tests: `venv/bin/python -m pytest` (offline), and in `frontend/`: `npm run lint && npm run build`.

## Deploy

**API on Render:** New > Blueprint > this repository. `render.yaml` sets the build and start commands and asks for the keys.
Leave `ALLOWED_ORIGINS` as a placeholder until the site has an address. The free plan sleeps when idle and loses its files, so the
watchlist is off there; `render.yaml` says what to change on a paid plan.

**Website on Vercel:** import the repository, set **Root Directory** to `frontend`, and add `VITE_API_BASE=https://<your-api>.onrender.com`.
Then set `ALLOWED_ORIGINS=https://<your-app>.vercel.app` on Render and redeploy the API.

All settings are described in `.env.example`.

## Accuracy

Measured on 29 December 2026 on 124 tokens that were not used to tune the rules ([full report](bench/RESULTS_test.md)):

| | |
| --- | --- |
| Reported scams flagged | 38 of 44 (86%) |
| Scams or drained tokens shown as low risk | 0 of 64 |
| Established tokens wrongly flagged | 31 of 60 (52%) |

The false alarms are mostly tokens whose issuer keeps strong control or that a few wallets hold: Seethru reports that on every token,
however large or old. Reducing them is the next accuracy goal.

## Limits

- A check describes today. An owner can change the rules tomorrow.
- The UAE licence lookup is off by default: VARA's website terms require permission for anything beyond personal, non-commercial use.
- Data comes from free plans of DexScreener, GeckoTerminal, GoPlus (about 10 checks a minute), Helius, Birdeye, public blockchain
  nodes and Groq.
- DexScreener and GeckoTerminal limit requests per IP address, and hosts like Render share outbound addresses between customers.
  On Render, DexScreener answered every request with HTTP 429. When it fails, Seethru asks GeckoTerminal and Birdeye (keyed, so
  its limit is per account) together, labels every figure with its provider, and marks the check "partially verified". See
  [the fallback benchmark](bench/RESULTS_market_fallback.md) for how the scores compare.

## Credits

Scam labels in `bench/`: [Sun et al.](https://github.com/dianxiang-sun/rug_pull_dataset) (arXiv 2403.16082) and
[SolRPDS](https://github.com/DeFiLabX/SolRPDS) (CC BY 4.0). Fonts: Geist and Source Serif 4 (SIL Open Font License, see `frontend/public/fonts/`).
