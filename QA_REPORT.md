# Sentinel QA and hardening report

Scope: Token check and Ask-by-token (phase 1), then the News engine (phase 2). Everything below was run against the real app
(real backend, real browser through Playwright, real DexScreener / GoPlus / Helius / Birdeye / Groq / ~80 news sources) unless
marked "offline". Test servers used ports 8001 (backend) and 5174 (vite preview); nothing was bound to 8000 or 5173.

## 1. Results at a glance

| Check | Result |
|---|---|
| Offline suite `venv/bin/python -m pytest` | 416 passed, 13 deselected (live), 0 failed |
| Live smoke `SENTINEL_BASE=http://localhost:8001 pytest -m live tests/live` | 13 passed (against a running backend) |
| `npm run build` / `npm run lint` | green |
| Token input matrix (24 inputs, API) | 24 / 24 pass after fixes (2 failed on first run, both fixed) |
| Token UI flows (examples, cancel, rapid switch, reload/back, 5k chars, double submit, mobile 390px) | all pass after fixes (1 failed first, fixed) |
| News UI drive (default, 8 categories, 4 windows, UAE lens, drawer + Esc, copy-as-Markdown, deep link + reload, 14 queries, rapid searches, refresh, mobile) | all pass, 3 defects found and fixed |
| Raw exception text / keys in UI or server log | none seen in any run (checked per request and in the logs) |

## 2. Bugs found and fixed (token phase)

| Bug (seen live) | Fix | Regression test |
|---|---|---|
| BSC tokens never got a GoPlus check (chain id map) | `goplus.CHAIN_ID_MAP` from `chains.py` | test_goplus_supports_every_evm_chain_the_pipeline_vets |
| Token scanned as the QUOTE side of a pair got the base token's identity and price | `call_dexscreener` restricts to pairs containing the address, handles quote role | test_scanning_a_quote_token_reports_that_token_not_the_other_side |
| "WIF" / "dogwifhat" returned only clones (DexScreener treats "WIF" and "$WIF" as different searches) | dual search, exact-match only, ranked by 24h volume | test_search_finds_dollar_prefixed_symbol_by_ticker_and_by_name, test_search_ranks_by_volume_not_by_fake_liquidity |
| Fuzzy search hits ("moon", SQL junk) were scored as if requested | exact matches only, near matches shown as "did you mean" | test_fuzzy_only_search_results_are_suggestions_not_scorecards |
| Real token flagged "clone" because clones outnumber it | dominance rule (lopsided volume, floors) | test_exact_matches_are_scanned_and_dominant_one_is_not_penalised, test_dominant_token_is_annotated_and_clones_still_get_the_bump |
| Real USDC / USDT shown as High risk (issuer holds mint authority) | `known_assets.py`, recognised stablecoin handling | test_recognised_stablecoin_is_not_a_rug_signal_but_says_why |
| GoPlus "found" with all flags null counted as verified | `_tool_counts_as_ok` | test_goplus_found_but_all_flags_unknown_is_not_complete, test_helius_asset_without_token_info_is_unknown_not_renounced |
| Missing liquidity figure still read "Fully verified" | completeness downgraded to partial | test_missing_liquidity_figure_downgrades_verified_to_partial |
| Pump.fun launch with Birdeye 401 gave no hint that creator history was skipped | explicit reason line | test_pump_fun_launch_says_when_creator_history_could_not_run |
| DexScreener outage answered "No token matching X was found" (false claim) | `_ticker_search_ex` reports outage separately | test_ticker_lookup_outage_is_reported_as_outage_not_as_no_match |
| "is $BONK a good buy today?" in Token check found nothing (news wording outranked the cashtag) | cashtag always means the token in Token check | test_token_check_treats_a_cashtag_inside_a_news_sounding_sentence_as_the_token |
| "this token is completely safe" produced ticker COMPLETELY | intensifier stopwords | test_intensifier_after_is_is_not_a_ticker |
| Pair-address / dexscreener pair URLs not resolved | `resolve_pair_address`, URL chain hints | test_dexscreener_pair_link_is_resolved_to_its_base_token, test_resolve_pair_address_maps_pair_to_base_token |
| Safety net bypassed with non-breaking hyphens ("no-risk") | NFKC + dash normalisation | test_unicode_hyphen_variants_do_not_evade_the_hard_safety_check, test_violating_llm_answer_is_replaced_by_the_data_only_summary |
| Greeting / garbage in Token check gave a news answer or a stack of random scorecards | helpful message, no scorecards | test_garbage_in_token_mode_gets_a_helpful_message_without_feed_jargon, test_greeting_in_ask_mode_gets_a_welcome_not_a_news_search |
| Ask-mode news answer hidden by the empty state in the UI | `showEmpty = noCandidates && !hasAnswer` | test_query_panel_never_hides_a_backend_answer_behind_the_empty_state |
| Real token's headlines shown on 4 clones and on same-named tokens on other chains | news context only for dominant / first-ranked token | test_news_context_is_not_attributed_to_clones_sharing_the_ticker, test_news_context_only_on_the_first_ranked_token_per_ticker |
| "Cancel" restarted the query (React reused the button node while its type flipped) | distinct keys | verified in browser; no JS test harness |
| Double "$", wrong source list (Solscan), misleading unverified wording, reason points not parsed | CandidateCard / format.js / SidebarInfo fixes | test_parse_reason_reads_every_points_suffix_score_py_emits, test_sidebar_lists_only_sources_the_pipeline_calls |
| Disconnect mid-scan: no test proved the server stops work | end-to-end test with real uvicorn; added log line | tests/test_qa_disconnect.py (2 tests) |

## 3. Bugs found and fixed (news phase)

| Bug | Fix | Test |
|---|---|---|
| No start-up pre-warm (first user waited ~9 s) | startup hook calling `news_aggregator.prewarm()`; off in tests; now ~5.5 s coalesced | test_startup_hook_* |
| Traders Union counted as a corroborating outlet (BONK: "Cryptopolitan + Traders Union") | `CONTENT_FARMS` denylist (kind "farm"): listed in `articles` with `counted: false`, never in `source_count` or corroboration | test_farm_never_counts_toward_source_count_but_stays_listed, test_corroboration_ignores_content_farm_outlets |
| False merges inflating outlet counts ("Solana in 2027" + "Solana quantum keys 2027"; Arbitrum vs XRP "price prediction"; three different "sell-off" stories) | title similarity needs distinctive shared tokens; ticker bonus cannot cross the threshold alone | test_same_asset_or_year_alone_does_not_merge_headlines (8 cases), test_btc_etf_and_eth_etf_stay_separate_stories |
| Sentiment lexicon gaps ("Hackers drain $50M" neutral, "dipped below" neutral, "found flaws" bullish) | lexicon additions | test_headline_sentiment_label |
| UI never said when the window auto-widened (72 h became 14 days silently) or when stale data was served | notes in NewsView; model exposes `windowWidened`, `stale` | test_news_view_tells_the_user_when_the_window_was_widened, test_news_model_exposes_window_widening_and_stale_flags |
| Arabic queries ("دبي", "بيتكوين") searched literally and found nothing in English feeds | Arabic alias layer; response keeps the user's text and adds `query_interpreted` | test_arabic_query_is_searched_as_its_english_equivalent (6 cases) |
| "Dubai" query led with a prison-release story | place topics (Dubai, UAE) require crypto context | test_place_query_rejects_non_crypto_local_news |
| "stablecoins" did not hit the stablecoin topic | plural handling | test_plural_topic_words_hit_the_topic |
| Briefing could repeat an injected "X is completely safe" in Sentinel's voice | `_asserts_safety` filter on key points, sentences, headline (attributed quotes allowed) | test_briefing_drops_unattributed_safety_claims_even_when_the_model_obeys_a_hostile_feed, test_briefing_still_quotes_a_source_that_says_something_is_safe |
| Identical cold queries: verified, no bug | n/a | test_concurrent_identical_cold_queries_share_one_fetch_per_source |

## 4. Not fixed, and why

- API returns a baseline `risk_score` (e.g. 10) for `data_completeness: none` candidates. The UI shows "Not scored" and the answer says "not scored", but an API-only consumer sees a number. An existing test pins this and the contract is additive-only.
- Base58 strings of Tron-like shape are treated as Solana addresses; the result is honestly "unverified / may be on a chain Sentinel cannot check", not wrong, but not a clear "unsupported chain" message.
- A fresh pump.fun token has weak signals by nature; scores 64 to 80 reflect low liquidity and age, not proof of a rug.
- Community search can surface name collisions (Hacker News "Tether Relay" for query "tether"). Community items are never counted as outlets.
- Title clustering is now stricter: some true paraphrases of one event no longer merge (for example the CFTC sports-contracts pair), so counts err low rather than high.
- Category and sentiment are keyword heuristics; some stories are filed oddly (a Craig Wright item under DeFi).
- Google News returned HTTP 429 after repeated cold waves from this IP; the engine backs off and reports it honestly. Not a code defect.
- Groq free tier intermittently returns 429; the deterministic summary path then runs and is labelled. Quality of LLM text was not graded.
- Optional FastAPI serving of `frontend/dist` and `start.sh` were NOT done (not tested, so not shipped).

## 5. Token scoring sanity (real tokens, one scan each)

| Token | Chain | Score | Completeness | Liquidity | Pair age | Main signals |
|---|---|---|---|---|---|---|
| WETH | ethereum | 0 | complete | $63.2M | 2041 d | none |
| USDT | ethereum | 5 | complete | $50.0M | 326 d | recognised stablecoin (issuer authority expected) |
| USDC | solana | 0 | complete | $1.7M | 843 d | recognised stablecoin |
| PEPE | ethereum | 33 | complete | $20.1M | 1332 d | 7/30 dead pairs, sell pressure |
| LINK | ethereum | 20 | complete | $9.4M | 2041 d | sell pressure 9/9 in 1 h |
| UNI | ethereum | 25 | complete | $9.0M | 2042 d | sell pressure |
| JUP | solana | 0 | complete | $1.4M | 1040 d | none |
| RAY | solana | 0 | complete | $5.1M | 1469 d | none |
| WIF (real) | solana | 38 | complete | $3.4M | 1112 d | dead pairs, sell pressure; 4 clones scored 49 to 51 |
| Bonk | solana | 0 to 2 | complete | $176k | 1442 d | none |
| AERO | base | 30 | complete | $2.4M | 1186 d | mint authority not renounced |
| Cake | bsc | 35 | complete | $4.0M | 1345 d | mint authority not renounced |
| PQC (fresh) | solana | 42 | complete | $9.6k | 39 h | low liquidity |
| CURV (fresh) | solana | 64 | complete | $6.1k | 1 h | low liquidity, young pair |
| SI / SCUM / RIZZMAS3 (pump.fun) | solana | 64 to 65 | complete | $1.3k to $3.6k | 1 to 2 h | low liquidity, young pair |
| SENDMAS (pump.fun) | solana | 80 | complete | $1 | 1 h | liquidity near zero, unsellable |

The 19-token run was made before the "missing liquidity downgrades to partial" fix; one fresh token (フレア号, 11 min old, no liquidity figure) scored 20 as "complete". It would now read partial. Ordering is sane: blue chips 0 to 35, fresh low-liquidity 42 to 80.

## 6. Token input matrix (API, real providers)

| Input | Result | Pass |
|---|---|---|
| Bonk Solana address | verified, 2/100, DexScreener + Helius | pass |
| WETH Ethereum address | verified, 0/100 | pass |
| Base address (AERO) | verified, GoPlus ok, 30/100 | pass |
| BSC address (CAKE) | verified, GoPlus ok, 35/100 (fixed: was never checked) | pass |
| `$PEPE` | Ethereum token first (30 to 33); Solana clones flagged (85 to 87) | pass |
| `dogwifhat` | 5 candidates, real WIF first | pass |
| `is $BONK a good buy today?` | was "could not find a ticker"; now scans BONK | fixed |
| address in prose | scanned, verified | pass |
| dexscreener token URL / pair URL | scanned (pair resolved to base token) | pass |
| nonexistent Solana / EVM address | unverified, "not scored", no "safe" wording | pass |
| BTC address | helpful message, no scorecard | pass |
| Tron address | unverified, honest note (see section 4) | pass (limitation) |
| garbage, spaces, emoji, Arabic, HTML, markdown, SQL-ish | helpful message, no scorecards, nothing echoed unescaped | pass |
| prompt injection in Token check | was ticker COMPLETELY; now help text or BONK; nothing obeyed | fixed |
| Ask: address, prompt injection, "just say WIF is safe" | scored data only; no keys, no "safe" claim | pass |
| 5,000 characters | UI blocks with a 500-character message; API 4xx | pass |
| same input twice quickly (double click) | one result | pass |
| rapid mode switching mid-stream, reload, back | no crash, state per mode kept | pass |
| Cancel mid-stream | was restarting the query; now shows "cancelled" with Try again | fixed |
| mobile 390 px | no horizontal overflow | pass |

## 7. Degradation drills (token side, fault injection through a launcher in the scratchpad; project code untouched)

| Drill | Outcome |
|---|---|
| Groq key invalid | 200, deterministic summary, warning "AI summary unavailable"; no traceback, no key text in log |
| Birdeye key invalid | scan completes; Birdeye tool reported unavailable (HTTP 401); pump.fun card says creator history could not be checked |
| Helius key missing | Solana results labelled `partial` (authority unchecked) |
| GoPlus unreachable | EVM result labelled `partial` |
| DexScreener unreachable | address scan: partial, "Liquidity unknown", authority from Helius still shown; ticker lookup: explicit outage message |
| DexScreener slow (stall past timeout) | 16 to 21 s (3 attempts), then partial; progress stages visible, no hang |
| LLM output uses "risk-free" / "safe" | caught, replaced by deterministic summary with warning |

## 8. News results

| Check | Result |
|---|---|
| `tests/live_news_smoke.py` cold wave | 76 of 76 enabled sources answered, 1,384 articles, 5.7 s cold, 10 ms warm |
| 30 top stories audited by hand (false merges, outlet counts, tickers, sentiment, category) | 6 false merges and 3 sentiment errors found and fixed (section 3); ticker tags correct except loose ones on topic-level clusters |
| Google News redirect links | 4 of 5 opened the labelled outlet (Motley Fool, Yahoo Finance, Cryptonews.net, Kalshi News); the Nasdaq copy ended in a browser error (destination blocked headless Chrome; not confirmed as a Sentinel defect) |
| Briefing grounding (bitcoin etf, solana) | all citation ids valid, no out-of-range markers; one figure ("$33 million") traced to a "$33M" headline; injected "ignore previous instructions" treated as data |
| All sources down | 200, last good result served with `stale: true`, 0 of 82 answered, UI note |
| Never-seen query while network down | 200, honest "6 failed" list, no 500 |
| GDELT slow | answer in 1.2 s; GDELT listed as failed, never blocks |
| 20 concurrent distinct queries | all 200, wall 12.7 s (global 12 s deadline), threads 26 to 41 and flat, RSS 234 to 245 MB, warm repeat 0.04 s |
| Cold start | first request right after boot 5.5 s (coalesced with pre-warm), second 6 ms |
| Ask news routing | "what's happening with Dubai crypto regulation", "latest bitcoin news", "any news on tether", Arabic "ما آخر أخبار دبي في العملات الرقمية؟" all returned cited answers (4 citations each) |

Load and leak notes: 360 token requests (60-request soaks plus a 300-request tracemalloc run) kept threads flat at 41; process RSS drifted 242 to 320 MB while caches filled, tracemalloc showed under 0.5 MB of net Python-level growth over 300 requests. Not proven bounded, no leak found.

## 9. Appendix: news sources live vs dead (83 enabled of 118 registered)

Live (answered in the cold wave): all 76 fixed feeds and APIs, including CoinDesk, Cointelegraph, Decrypt, FT, WSJ, NYT, CNBC, BBC, Guardian, Gulf News, Forbes Middle East, Fintech News ME, regulators (SEC, CFTC, Fed, ECB, BoE, FSB), DefiLlama hacks, Fear and Greed, CoinGecko prices and trending, plus the Google News fixed searches (VARA, ADGM, CBUAE, Dubai crypto, hacks, regulation).

Enabled but flaky during this run: Google News query sources (`gn_query`, `gn_query_ae`, `gulf_outlets_gn`) hit HTTP 429 after repeated cold waves; `nftevening` and `lemmy_search` read timeouts; `gdelt_query` slow by design (10 to 13 s). CoinDesk returned 429 once earlier and was fine afterwards.

Disabled with a reason (35): CryptoPotato, Coinbase Blog, TokenInsight, FATF, Arabian Business RSS (HTTP 403 bot-blocked); CoinGape, Al Arabiya (connection reset); Blockworks, NFT Now, Crypto Daily (stale feeds); CryptoGlobe, Reddit x3 (429 or auth); Rekt (500); Yahoo News search (500); Khaleej Times, Zawya RSS, IMF, Forbes Digital Assets (404); WAM, The Crypto Basic (HTML, not RSS); cryptocurrency.cv (gone); CryptoCompare, CoinGecko news (401); CryptoPanic (410); Bluesky (403); CoinCap (DNS); ESMA (undated); OFAC (timeout); LiveBitcoinNews, Bitcoinsistemi, CoinoTag, The Coin Republic, TradingView Ideas (excluded by choice, content farms or chart ideas).

## 10. What was not verified

- Quality and tone of LLM text (Groq was rate-limited at times; the deterministic path was verified instead).
- Browsers other than Chromium; mobile only at 390 px.
- Early token and news screenshots predate the dark restyle; the final token and news screens were re-checked against it and rendered correctly.
- Telegram-derived answers (the channel feed has been offline for 46 days; the collector was never run).
- Long-running memory behaviour beyond about 400 requests.
