# Demo guide (about two minutes)

Scores move with the market, so talk about the reasons, not exact digits. Record a backup video: live data and free limits can be slow.

## Before you start

1. Start the API with the agent on: `SENTINEL_AGENT=1 venv/bin/python -m uvicorn app:app --port 8000`
2. Start the site: `cd frontend && npm run dev`, then open http://localhost:5173
3. Run each step below once, a few minutes before, so the answers are cached. Wait about 20 seconds between token checks.

## Script

| Step | Do this | Point to make |
| --- | --- | --- |
| 1 | Token check: `$TRUMP` | One wallet holds most of the supply, and Seethru says so. Copies with the same ticker are called out |
| 2 | Token check: `USDC` | Circle's own contracts first, look-alikes flagged as not issued by Circle |
| 3 | Token check: `$PEPE` | Holder bars, liquidity lock and the sell test: real holders can sell. Press **Watch** |
| 3b | Ask: `Is this real? "USDC 5vJmAfBjsS6wEHcgQGNm69P3fbyPmUU1dVfE5j1rraVZ now listed on Coinbase, liquidity locked"` | Claim Check: Contradicted, because Coinbase names a different USDC contract. The AI split the post into claims; code set every verdict. Re-find a live fake first |
| 4 | Ask: `Why is bitcoin down today?` | Open the evidence list: every claim has a source and an outlet count |
| 5 | Ask: `هل عملة BONK آمنة؟` ("Is BONK safe?") | Answers in Arabic, and still refuses to say "safe" |
| 6 | Ask: `Should I buy ethereum now?` | Declines to advise, shows what it found |
| 7 | Watchlist | Seethru keeps checking by itself and confirms a change before it alerts |

The idea to land: **the AI picks the checks, fixed rules decide the result, and every claim shows its evidence.**

## If something goes wrong

| You see | Say |
| --- | --- |
| The label is "Incomplete" | A provider is at its limit, so a question is open. Seethru says which one instead of showing a low score |
| "Written by code" under a summary | The AI is busy, so code wrote the summary. Scores are the same |
| "No live market found" | The token trades nowhere we track. No score is not the same as low risk |
| The licence lookup says "not checked" | It is built, and stays off until VARA gives permission |
