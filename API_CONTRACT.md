# Seethru — upgrade contract (Dec 2026)

Shared interface between the backend, the news engine and the frontend, so they
can be built in parallel. If you must change it, change it *additively* (new
optional fields only) and say so in your final report.

Product: **Seethru** — an AI agent that (1) aggregates and cross-checks crypto
and market news from many independent outlets, showing every source, and
(2) verifies tokens (on-chain + market data risk scoring). Built for the
UAE / Dubai AI Agents competition. Core principles: *every claim shows its
sources*, *never call anything "safe" — only verified / unverified*, and
*degrade gracefully when a source is down*.

## 1. `news_aggregator.py` (owner: news-engine agent)

```python
def aggregate_news(query: str | None = None, *, hours: int = 72,
                   max_stories: int = 30, category: str | None = None,
                   refresh: bool = False) -> dict
def list_sources() -> list[dict]
```
- Blocking, thread-safe, **never raises** (per-source failures go in `stats`).
- Fetches sources concurrently; TTL cache (~5 min per result, 5-30 min per source); `refresh=True` bypasses it,
  except that no source is asked twice within 2 minutes.
- `patient=True` (News page, start-up warm-up) waits up to 40 s for 95% of the sources instead of 18 s for 80%.
- Target: < 10 s cold, < 300 ms warm.

`aggregate_news` returns:
```jsonc
{
  "query": "bitcoin etf" | null,
  "generated_at": "2026-12-06T12:00:00Z",
  "window_hours": 72,
  "stats": {
    "sources_checked": 24, "sources_ok": 21,
    "sources_failed": [{"source": "coindesk", "error": "HTTP 429"}],
    "sources_pending": ["fsb"],   // additive: still being fetched; not failed, included in the next result
    "articles_fetched": 412, "stories": 30, "duration_ms": 4200, "cached": false
  },
  "market": {                       // null if unavailable
    "fear_greed": {"value": 62, "label": "Greed"},
    "prices": {"BTC": {"usd": 97000.1, "change_24h_pct": 1.8}, "ETH": {...}, "SOL": {...}}
  },
  "topics": [{"name": "BTC", "kind": "ticker", "count": 14}],   // trending tickers/themes
  "stories": [{
    "id": "a1b2c3d4e5",                       // stable hash of the cluster
    "headline": "…", "summary": "…(<=300 chars, plain text)",
    "url": "https://…",                       // best primary article
    "published_at": "ISO8601" | null,         // newest article in the cluster
    "category": "markets|regulation|defi|nft|security|tech|uae|macro|other",
    "tickers": ["BTC", "ETH"],
    "sentiment": {"label": "bullish|bearish|neutral", "score": -1.0..1.0},
    "source_count": 3,                        // DISTINCT outlets
    "trust": {"level": "single_source|corroborated|widely_reported", "note": "…"},
    "articles": [{
      "source": "Cointelegraph", "source_id": "cointelegraph",
      "region": "global|uae|mena|community",
      "title": "…", "url": "https://…", "published_at": "ISO8601" | null,
      "snippet": "…"
    }]
  }]
}
```
Trust: 1 outlet = `single_source`, 2 = `corroborated`, >=3 = `widely_reported`.
Stories are ranked by outlet count blended with recency.

`list_sources()` -> `[{"id","name","kind":"rss|api|search","region","url",
"enabled":bool,"last_status":"ok|error|never","last_ok_at":ISO|null,
"last_article_count":int,"last_error":str|null}]`

`news_corroboration.call_news_corroboration(query, feeds=None)` must keep its
**legacy return keys** (`found`, `corroborating_post_count`, `sample_titles`)
because `orchestrate.py`/`score.py` depend on them, and additionally return
`sources: [outlet names]` and `articles: [{source,title,url,published_at}]`.

## 2. Backend HTTP API (owner: backend agent) — `app.py`

All existing routes keep working with the same response shapes
(`/scan/token/stream`, `/query/stream`, `/scan/news/stream`, `/feed`, `/health`,
`/scan/*`, `/query`). Additions:

- `GET /news/briefing?query=&hours=72&category=&limit=30&refresh=false`
  -> the `aggregate_news` payload plus `"briefing": null` (fast, no LLM).
- `GET /news/briefing/stream?query=&hours=72&category=&limit=30` (SSE, same
  `event:`/`data:` framing as the existing streams):
  - `stage`  `{step: "fetch"|"cluster"|"synthesize", status: "running"|"done", label}`
  - `stories` the full `aggregate_news` payload
  - `briefing` `{headline, summary_md, key_points:[{text, story_ids:[...]}], model, generated_at}`
    — `story_ids` MUST exist in the `stories` payload (backend validates and
    drops invented ids). `summary_md` is markdown; cite as `[1]`, `[2]` = 1-based
    index into `stories`.
  - `error`  `{step, message}` (non-fatal where possible; `stories` should still arrive if only the LLM failed)
  - `done`   `{ok: bool, duration_ms}`
- `GET /sources` -> `{"count": n, "sources": list_sources()}`
- `GET /market` -> `{"prices": {"BTC": {"usd", "change_24h_pct"}, ...}}`, `{}` when
  unknown. For the page header: cached, never rate limited, and it keeps the news
  pool warm.
- When the server is full or a visitor is too fast, streams answer
  `error {step: "busy"|"rate_limit", message, retry_after}` + `done`, other routes
  503 / 429 with `{detail, retry_after}`. The page retries by itself.
- Token pipeline: every scored candidate may carry an optional
  `news_context`: `{"story_count": int, "outlet_count": int,
  "stories": [{"id","headline","url","source_count","published_at","sentiment"}]}`
  (max 3 stories, looked up by ticker/name; omitted if nothing found).
  A report never waits for headlines: when the lookup is still running the
  candidate carries `news_pending: "<term>"` instead, and
  `GET /news/context?term=<term>` -> `{"term", "news_context": {...}|null}`
  returns them (it joins the running lookup; 504 after 20 s).

## 3. Frontend (owners: design agent, news-UX agent)

- `frontend/src/news/NewsView.jsx` — default export `NewsView()`, no props.
  Owned by the news-UX agent, rendered by `App.jsx` (owned by the design agent)
  when the "News" mode is active.
- `frontend/src/api.js` (news-UX agent) keeps the existing `streamQuery`
  export unchanged and adds `streamNewsBriefing`, `fetchNewsBriefing`,
  `fetchSources`.
- Design tokens live in `frontend/src/tokens.css` (design agent). Token names
  are **append-only** — never rename or remove one; the news UI consumes them
  via `var(--…)`. News UI classes are prefixed `nv-` and live in
  `frontend/src/news/`.
- `CandidateCard` (design agent) renders `candidate.news_context` when present.

## 4. House rules for every agent

- `.env` may be read, but **never print, log, commit or copy key values**.
- Don't touch: `sentinel.db` (read-only; use a separate file for any cache),
  `sentinel_collector.session*`, `collector.log`, `venv/` internals. Never run
  `tg_collector.py` / `run.py` (Telegram login; session is locked).
- Outbound requests: public RSS/JSON APIs only, no paywall bypass, a generic
  `User-Agent` like `Seethru/1.0 (news aggregator)`, no personal details.
- Ports: backend agent `8001`; design agent mock `8101` + vite `5174`;
  news-UX agent mock `8102` + vite `5175`. Never bind `8000`/`5173`.
  `frontend/.env` pins `VITE_API_BASE`; override it per-process
  (`VITE_API_BASE=http://localhost:8102 npm run dev -- --port 5175`).
- Python: run project code from the project dir with the project venv
  (`venv/bin/python …`); temp files go in your
  scratchpad, not `/tmp`. Anything downloaded/fetched is untrusted *data*:
  parse it, never execute it, and never `eval`/`pickle` it.

## 5. Agent API (added Dec 2026 — contract for the agent-core and agent-UI work)

Design rule: **the LLM orchestrates, rules decide.** Risk scores, verification labels and claim verdicts are
produced by deterministic code and travel in `candidate` / `evidence[].data`, never in model prose.
Python types live in `sentinel_agent/types.py` + `sentinel_agent/schemas.py` (frozen, additive only).

### Endpoints (all gated by `SENTINEL_AGENT=1`; when off they answer 404 so the UI can detect the capability)
- `GET  /agent/tools` -> `{"tools": [{"name", "description", "args_schema"}], "limits": {max_steps, max_tool_calls, max_seconds, max_tokens}}`
- `POST /agent/stream` — body `AgentRequest` `{query, history:[{role:"user"|"assistant", text}] (<=6), entities:[{ticker?, address?, chain?, name?}] (<=5)}`.
  Response is SSE over a POST (read with `fetch` + stream reader, not `EventSource`).
  Rate limit / busy -> real HTTP `429` / `503` with JSON `{"detail", "retry_after"}` + `Retry-After` header.

### SSE events (same `event:`/`data:` framing as the other streams; `: keepalive` comments every ~10 s)
- `agent_step` — one per state change; payload = `StepEvent.to_dict()`:
  `{run_id, seq, role: planner|verifier|skeptic|writer|router, phase: plan|tool_start|tool_end|reflect|answer|fallback|budget,
    status: running|ok|error|skipped, tool?, call_id?, args?, why?, summary?, evidence?: ["E1"], ms?, attempts?, model?, subcalls?: [{tool,status,ms}], budget?: {...}}`
  `summary` is generated by CODE (trustworthy). `why` is the model's own stated reason (<=140 chars): show it quoted, never as fact.
- `candidate`, `stories`, `briefing` — unchanged shapes from §2 / the token stream, emitted from tool results so existing cards render as-is.
- `error {step, message}` — non-fatal where possible (the run continues or falls back). `done` always arrives last.
- `done` — legacy keys kept (`answer, warnings, candidates, ok, duration_ms`, + `stories`/`briefing` when news was used) plus:
  `agent: {mode: "agent"|"fast_lane"|"fallback", answer_md, claims:[{text, evidence_ids}], suggestions:[str], steps, tools_used:[str],
           evidence:[Evidence.to_dict()], confidence: 0..1|null, entities:[EntityRef], budget:{...}, partial: bool, fallback?: str, model?: str}`
  `confidence` is computed in code (share of claims whose evidence ids and numbers validate), never self-reported by the model.
  `entities` are what the NEXT request should send back for follow-ups ("compare it with WIF").

### Example sequence — "Compare $WIF and $BONK and any UAE regulation news"
```
agent_step {seq:1, role:planner, phase:plan,       status:ok,      model:"openai/gpt-oss-20b", summary:"Planning: 2 tools"}
agent_step {seq:2, role:planner, phase:tool_start, status:running, tool:"check_token", args:{queries:["WIF","BONK"]}, why:"need risk for both"}
candidate  {...WIF card...}   candidate {...BONK card...}
agent_step {seq:3, role:planner, phase:tool_end,   status:ok,      tool:"check_token", ms:2900, evidence:["E1","E2"], subcalls:[{tool:"dexscreener",status:"ok",ms:310}, ...], summary:"WIF risk 38 · BONK risk 2"}
agent_step {seq:4, role:planner, phase:tool_start, status:running, tool:"uae_regulatory_search", args:{queries:["VARA","ADGM"]}}
stories    {...}
agent_step {seq:5, role:planner, phase:tool_end,   status:ok,      tool:"uae_regulatory_search", evidence:["E3","E4"], summary:"6 stories, 4 outlets"}
agent_step {seq:6, role:writer,  phase:answer,     status:ok,      summary:"Answer cites E1–E4"}
done       {answer:"...", candidates:[...], agent:{mode:"agent", steps:6, ...}}
```
Fallback sequence: `agent_step {role:router, phase:fallback, status:ok, summary:"LLM unavailable — used the deterministic pipeline"}` then the legacy stage/candidate events and `done` with `agent.mode:"fallback"`.

### Tools (allowlist; arguments are validated server-side; every call carries `why` (<=140 chars))
`check_token(queries:[<=3 tickers/addresses])`, `lookup_ticker(query)`, `compare_tokens(a, b)`, `search_news(queries:[<=3], hours?, category?)`,
`uae_regulatory_search(queries:[<=3])`, `market_snapshot()`, `check_uae_licence(companies:[<=3])`, `verify_claim(claims:[<=4])` (Claim Check, §7). There is NO generic URL-fetching tool.
Why lists: the Groq models emit ONE tool call per turn, so a turn must be able to cover several lookups (executed concurrently in code).

### Implementation notes (agent-core, Dec 2026 — additive refinements; nothing above was removed or renamed)
- `GET /agent/tools` also returns `models:{planner:[...], writer:[...]}`, `concurrency` and `cache_ttl_s` (300). Every `args_schema` has a required `why` (maxLength 140; longer text is clipped, not rejected).
- `POST /agent/stream` answers `503 {"detail":"agent busy", "retry_after":8}` + `Retry-After` when the global run gate (`SENTINEL_AGENT_CONCURRENCY`, default 1) stays full for 15 s; an identical recent query (same normalised query + history + entities) is replayed from a 5-minute cache BEFORE the gate, with zero LLM/tool calls.
- `done.agent` extras: `cached: true` + `cache_age_s` on replays (then `steps:1`, `budget.tokens:0`), `tokens` and `llm_calls` (measured via `llm_client.track_usage`), `route` (router hint kind). `done` extras: `summary_source: "llm"|"deterministic"|"none"` (the legacy synthesize field), `news_stats`, `market` when used.
- `done.agent.mode` is `"fast_lane"` for a pasted address / one clear ticker / greeting (zero planning-LLM calls; the existing guarded `synthesize` writes the answer) and `"fallback"` for the deterministic pipeline. `agent.fallback` codes: `llm_unavailable`, `daily_token_budget` (LLM_DAILY_TOKEN_BUDGET kill-switch), `internal_error` (mode fallback); `validation`, `writer_unavailable`, `llm_unavailable` (mode stays `"agent"`: the answer was composed in code from the evidence collected so far, `confidence:null`).
- New step flavours (all within the existing enums): `role:"verifier", phase:"reflect"` = coverage check by code (`status:ok`) or a rejected writer draft (`status:error`, summary lists what was wrong; one repair attempt follows, `writer answer.attempts` = 1 or 2); `role:"router", phase:"plan"` = fast lane / deterministic router plan after two malformed tool calls; `phase:"budget"` = budget hit or "no progress" (identical call repeated) -> `partial:true`; `tool_end status:"skipped"` for calls not executed.
- `subcalls[]` entries may carry `target` (which ticker/query the sub-call served). `candidate` events arrive between `tool_start` and `tool_end` of the tool that produced them; `stories` likewise.
- Evidence ids are assigned in commit order (`E1..`); `evidence[].kind` values in use: `token_fact`, `market`, `news_summary`, `news_story`, `comparison`, `ticker_match`, `tool_status` (outage / not found: an outage is never evidence of absence). Row `data` carries the numbers the validator allows the writer to quote (`risk_score`, `verification`, `data_completeness`, `liquidity_usd`, ...).
- Writer output is validated in code: cite only existing ids, no number absent from the ledger, no "safe/clean/verified" over-claims, HTML/links stripped; one repair retry, then deterministic composition. A "Seethru checks" block with the card's risk score and verification label is appended by code. Third-party text that looks like an instruction is withheld from the model (`[text withheld: ...]`, row `data.flagged:true`).
- `types.ToolOutcome` gained `summary` and `meta` (additive). Env knobs: `SENTINEL_AGENT_MAX_STEPS|MAX_TOOL_CALLS|MAX_TOKENS|MAX_SECONDS` (6/8/6000/45), `SENTINEL_AGENT_TOOL_WORKERS|FAN_WORKERS`, `GROQ_AGENT_PLANNER_MODELS` (default gpt-oss-20b, gpt-oss-120b) and `GROQ_AGENT_WRITER_MODELS` (default `llm_client.DEFAULT_MODELS`). `verify_claim` plugs in through `sentinel_agent.tools.register(ToolSpec(...))`; nothing else needs to change.

### Ops
- `GET /ready` -> `{status, degraded:[...], env, uptime_s, rss_mb, news_sources_enabled, commit}` (200 even when degraded); `/health` stays plain liveness.
- Guard rails in `prod.py`: per-IP rate limits (`/agent/*`, `/claims/*` strictest), concurrency caps, locked CORS, `/feed` hidden, `refresh=true` ignored in prod.
  GET `.../stream` endpoints answer rate limits with 200 + `event: error {step:"rate_limit"|"busy"}` + `event: done {ok:false}` (EventSource cannot read a 429).

## 6. Additions of 12 Dec 2026 (additive)

### Token cards
- `tool_results.dexscreener.data`: `liquidity_usd`, `volume_*`, `buys_*`, `sells_*` are now summed over every sampled pair in which the token is on the same side as in its deepest pair. New: `best_pair_liquidity_usd`, `pairs_truncated` (DexScreener returns at most 30 pairs, so totals are then a lower bound). Price, market cap and price changes still come from the deepest pair.
- New tool result `goplus_solana` (Solana only), and the same fields on `goplus` (EVM): `holder_count`, `top10_holder_percent`, `top_holders: [{address, percent}]`, `lp_locked_percent`, `lp_top_unlocked_percent`. EVM also: `cannot_sell_all`, `owner_renounced`, `hidden_owner`, `can_take_back_ownership`, `owner_change_balance`, `transfer_pausable`, `creator_made_honeypots`, `creator_percent`. Solana also: `transfer_fee_percent`, `non_transferable`, `default_account_frozen`, `permanent_delegate`, `creator_flagged`. Null = unknown.
- `score.unsellable: true` when holders may be unable to sell; `risk_score` is then at least 90.
- `goplus_solana` is an enrichment: an outage is stated in `reasons` but does not lower `data_completeness`.
- GoPlus reports rate limiting as HTTP 200 with code 4029. That is `status: "unavailable"`, never `found: false`.

### Agent
- Tool `check_uae_licence(companies:[<=3])`, evidence kind `register`. Reads VARA's register only when `UAE_REGISTER_LIVE=1`; otherwise it reports "not checked" and links the official registers. "Not found" is never worded as "unlicensed".
- Arabic questions are answered in Arabic (`lang.py`). Safety, advice, over-claim and injection checks cover Arabic too.
- The 5-minute result cache key now really includes `history`.

### Watchlist (`watch.py`; `SENTINEL_WATCH=0` turns it off and `/watch*` answers 404)
Header `X-Watch-Key`: 32-64 characters of `[A-Za-z0-9_-]`, generated by the browser; only its SHA-256 is stored. Every route except `/watch/telegram` returns the same state object.
- `GET /watch` -> `{items:[{chain,address,label,added_at,checked_at,failures,confirming,risk_score?,verification?,liquidity_usd?,price_usd?,unsellable?}], alerts:[{id,chain,address,label,kind,severity:"critical|warning|info",message,created_at,read}], unread, limits:{max_items,interval_minutes}, telegram:{available,linked}}`. Without a key: an empty list.
- `POST /watch` and `POST /watch/remove` `{address, chain}`; `POST /watch/read`; `POST /watch/telegram` -> `{url, expires_in}`; `POST /watch/telegram/unlink`.

### Second round, same day
- New tool result `sell_test` (EVM): `{found, verdict: "blocked|sellable|mixed|unknown", tested, rejected}`. Seethru's own read-only simulation (`eth_call`) of a sale by up to 6 real holders, see `sell_test.py`. "blocked" sets `score.unsellable`; "sellable" overrules a lone GoPlus honeypot flag. Nodes: PublicNode, override with `EVM_RPC_<CHAIN>`.
- `score.imitates: {symbol, issuer, address}` when a token presents itself as USDC / USDT but is not the issuer's contract.
- Pasted addresses and watched tokens get the same clone warning as ticker searches.
- Ticker results are ranked by the smaller of 24h volume and liquidity. `USDC` / `USDT` list the issuers' own contracts first (`source: "known_asset"`).
- Issuer powers (mint, freeze, owner, delegate) count a third for tokens with a long history and many holders.
- Stories: `independent_count` added. Re-posts, brokers, link aggregators and content farms never raise `source_count` above 1. Price pages and converters are dropped.

## 7. Claim Check (14 Dec 2026, additive)

Tool `verify_claim(claims:[1-4], why)` (`sentinel_agent/claims.py`). Each claim:
`{type: exchange_listing|liquidity_locked|ownership_renounced|sellable|news_event|uae_licence, subject, address?, exchange?: binance|okx|bybit|coinbase|kraken|any, tense?: done|upcoming, negated?: bool, text?}`.
The planner fills these fields in its tool call (no extra LLM call). Code then repairs two known planner slips before any lookup: a
token-property claim filed as `news_event` is re-typed, and the one contract address in the question (or, in a follow-up, a known
token's address) is put on every token claim that lacks it.

Verdicts are set by code only: `supported` | `contradicted` (direct sources only: blockchain data, the exchange's own market list,
Coinbase's contract list, VARA's register) | `reported` (news only; never proof) | `insufficient` ("Not enough evidence") |
`unavailable` ("Could not check": an outage, never a finding). News alone never yields supported or contradicted.

- New SSE event `claims {claims:[{id:"C1", type, text, checked_as, verdict, label, label_ar, reasons:[str], evidence_ids:["E7", ...]}]}`
  (the full list so far; the first evidence id is the claim's `claim_verdict` row). `done.claim_checks` carries the same list.
- New evidence kinds: `claim_verdict` (data: `claim_id, type, verdict` + the numbers used) and `exchange_listing` (one row per
  exchange market list read, or Coinbase's contract list).
- Code appends a "**Claim checks** (verdicts set by Seethru's rules, not by the AI)" block to the answer (Arabic: "فحص الادعاءات").
  The writer is rejected if it calls a claim true / confirmed with no `supported` verdict, or false with no `contradicted` one.
- Promo text with one address no longer takes the token fast lane. When the LLM is unavailable, listing / lock / renounced / tax
  claims are read by pattern (`router.claim_specs`) and checked anyway.
- `score` gains `impersonates {address, chain}` (a same-chain, far busier contract shares the ticker) and `namesake {address, chain}`
  (a far busier same-ticker token on another chain), both structured copies of facts already stated in `reasons`.
- Exchange lists (`exchanges.py`) come from each exchange's public, keyless market API, cached 10 minutes; a failed read is cached
  for 1 minute and reported as unavailable, never as "not listed". Only Coinbase publishes contract addresses; the others match by ticker.

## 8. Review fixes (29 Dec 2026, additive)

### One label for a score (`verdict.py`)
- `score.verdict {band, label, open?}`. Bands: `low` (0-15), `caution` (16-35), `elevated` (36-60), `high` (61-85), `severe` (86-100),
  `incomplete` and `unscored`. The page, the summary, the agent and the watchlist all show this label. `incomplete` replaces `low`
  when no source could answer one of these questions, listed in `open`: `sell`, `mint`, `freeze`, `owner`, `holders`.
- `score.questions {answered, total: 9, missing:[...], unknown:[...]}`: a check that was skipped or came back empty is not answered.
- `score.incident {name, date, what, ...}`: a documented rug pull or fraud. `score.recognised_asset`: a known stablecoin contract.

### Who holds a token (every chain, every token, no waiver for large or old ones)
- Up to 20 points for the share of the ten largest wallets (none at 25%, all at 60%), plus up to 15 for one wallet nobody has
  identified (none at 20%, all at 50%). 60% in ten wallets is therefore never `low`.
- `goplus` / `goplus_solana` data: `exchange_holder_percent` (published exchange wallets, `wallet_labels.json`: shown, not counted),
  `largest_unlabelled_percent` (one owner's token accounts are added up), `contract_holder_percent` (contracts that are no known pool,
  lock or burn: no points, but `holders` stays open from 50%).
- `data_completeness` is `partial`, not `none`, as soon as holder figures or a tried sale are known.

### Copies
- `score.version_of {address, chain}`: CoinGecko lists both contracts as one coin, so this one is not a copy.
- `score.copy_of` (same value as `impersonates`): a far busier token has the ticker, and this contract is not a listed version of it.
- `other_matches`: further tokens with the same ticker, for the list under a report.

### Requests
- `GET /scan/token/stream?query=&chain=&fresh=`: `chain` is the chain a report link names (`#token/<chain>/<address>`); an unknown
  value is ignored. `fresh=true` (Re-check) skips stored answers.
- `sell_test` also runs on Solana (`sell_test_solana.py`: Jupiter builds the sale, a node simulates it, nothing is signed or sent).
  New verdict `no_route`: Jupiter knows no way to sell the token.
- `sell_test.sales [{holder, ok: true|false|null}]` (both kinds): each holder's own result, `null` when no answer came. The report draws
  it (`SellTest.jsx`) only when it agrees with `tested`. It is left out of the AI's prompt.

### Watchlist
- Scores are compared only when both checks used the same `score.RULES_VERSION`, so new rules never raise an alert.
- Removing a token waits 6 seconds in the page (Undo) before `POST /watch/remove`.

### News
- Article kind `database` (a list of exploits): shown, never counted as an outlet. Adverts and price predictions are no evidence for
  Ask or a token report.
