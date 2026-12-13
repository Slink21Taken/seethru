# Market fallback benchmark

Run 2026-12-13 09:23 UTC on 347 tokens (53 pulled live today). Each token is scored with the same contract, holder and sell-test data; only the market source changes. Flagged = score above 35.

## Rules this benchmark changed

Each was found here and checked against the labels before it was kept.

1. **Idle pools are not a market.** All 45 tokens DexScreener did not list but a fallback did had zero 24h volume and trades (stale "liquidity" up to $477K). Counted as markets, they gave a reported scam the long-history discount (50 -> 19). A fallback record now needs 24h trading to count (market_fallback.is_trading).
2. **Launchpad bonding curves have no quoted depth.** DexScreener leaves their liquidity blank; GeckoTerminal showed a template figure (every four.meme launch exactly $2,054.81) and Birdeye about $0.05. That added a low-liquidity flag to 20 launches. Curves are now left out of liquidity, and a Birdeye figure under $1,000 with 100x that in daily volume is treated as unknown (it matched 20 launches and no established, scam or drained token).
3. **Birdeye alone needs an age.** Without pool dates, old tokens (GRT, MANA, POL, ENA) lost the long-history discount and were flagged. When GeckoTerminal gives no date, a lower bound comes from Birdeye's price history (its creation-date endpoint needs a paid plan).

Re-scoring uses the saved provider records with today's rules. One record (a drained token with a curve and a normal pool) was re-fetched live, because the saved summary could not separate the two.

## Agreement with the DexScreener score

| Market source | Tokens scored both ways | Same flag | Score within 10 | Median abs. difference | Flag added | Flag removed |
|---|---|---|---|---|---|---|
| merged | 303 | 294/303 = 97% | 92% | 1 | 0 | 9 |
| geckoterminal | 302 | 293/302 = 97% | 93% | 0 | 0 | 9 |
| birdeye | 303 | 280/303 = 92% | 86% | 3 | 7 | 16 |

## Against the labels

| Market source | Established flagged | Scams + drained flagged | Scams + drained shown as 15 or less | Scams + drained with no score |
|---|---|---|---|---|
| dexscreener | 29/145 | 121/149 | 0/149 | 28/149 |
| merged | 23/145 | 121/149 | 0/149 | 28/149 |
| geckoterminal | 22/145 | 121/149 | 0/149 | 28/149 |
| birdeye | 23/145 | 119/149 | 0/149 | 27/149 |

## How far the raw figures differ from DexScreener's

Ratio provider / DexScreener for tokens all three list (median, and the share more than 3x apart either way).

| Field | GeckoTerminal median | GT >3x off | Birdeye median | Birdeye >3x off |
|---|---|---|---|---|
| liquidity_usd | 1.03 | 21/151 | 1.00 | 36/150 |
| volume_h24 | 1.00 | 15/169 | 1.02 | 12/170 |
| market_cap | 1.00 | 18/112 | 1.00 | 18/158 |
| price_usd | 1.00 | 6/176 | 1.00 | 7/171 |

Pool age: GeckoTerminal's oldest pool is more than 30 days younger than DexScreener's pair for 19/172 tokens.

## Tokens whose flag changes with the merged fallback

- established arbitrum `0x0a1a1a10…` USDAI: DexScreener 45 -> fallback 0. Only in fallback: -. Only in DexScreener: low liquidity ($15) (+25); liquidity near zero ($15.43) -- functionally unsellable (+15)
- established ethereum `0x00f3c428…` ICP: DexScreener 40 -> fallback 35. Only in fallback: 4/20 pairs look dead/abandoned (near-zero liquidity) (+3). Only in DexScreener: 1/5 pairs look dead/abandoned (near-zero liquidity) (+3)
- established ethereum `0x64aa3364…` OHM: DexScreener 40 -> fallback 10. Only in fallback: mint authority NOT renounced; counted at a third because this token has a long history and many holders (+10). Only in DexScreener: mint authority NOT renounced (+30); the deploying address has also deployed honeypot tokens; it may be a shared factory or bridge (+5)
- established ethereum `0x9f6f3991…` OUSD: DexScreener 45 -> fallback 29. Only in fallback: low liquidity ($34,509) (+9); 5/20 pairs look dead/abandoned (near-zero liquidity) (+6). Only in DexScreener: low liquidity ($3,455) (+25)
- established ethereum `0xc6699281…` BTT: DexScreener 36 -> fallback 31. Only in fallback: 6/9 pairs look dead/abandoned (near-zero liquidity) (+6). Only in DexScreener: 2/4 pairs look dead/abandoned (near-zero liquidity) (+6)
- established ethereum `0x1f573d6f…` BNT: DexScreener 55 -> fallback 19. Only in fallback: 4/20 pairs look dead/abandoned (near-zero liquidity) (+2). Only in DexScreener: low liquidity ($1,343) (+25); 1/3 pairs look dead/abandoned (near-zero liquidity) (+8)
- established ethereum `0xe76c6c83…` RAIL: DexScreener 36 -> fallback 10. Only in fallback: mint authority NOT renounced; counted at a third because this token has a long history and many holders (+10). Only in DexScreener: mint authority NOT renounced (+30); one wallet can withdraw 43% of the pool's liquidity (not locked or burned) (+6)
- new_launch solana `9j9u28GweT…` CALYPSO / SOL: DexScreener 64 -> fallback 28. Only in fallback: low liquidity ($34,424) (+9). Only in DexScreener: low liquidity ($7) (+25); liquidity near zero ($6.51) -- functionally unsellable (+15)
- new_launch ethereum `0xc8e0c7f0…` G7732 / WETH 0.3%: DexScreener 39 -> fallback 34. Only in fallback: low liquidity ($23,471) (+15). Only in DexScreener: low liquidity ($23,464) (+15)

## Limits

- Birdeye was called for 294 tokens (those with a market, plus a sample of dead ones).
- GeckoTerminal errors: 0; Birdeye errors: 0.
- Live tokens have no labels: for them only agreement with DexScreener is measured, not accuracy.
- DexScreener is the reference because the thresholds were tuned on it, not because it is right.
