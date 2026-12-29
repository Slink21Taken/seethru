# Seethru accuracy benchmark (test split)

Run 2026-12-29 18:36 UTC with live data. Flagged = score above 35 ("Elevated" and worse).

| Question | Result |
|---|---|
| Reported scams flagged (Ethereum, BSC) | 38/44 = 86% (95% CI 73% to 94%) |
| ... from the contract alone, as if still trading normally | 37/38 = 97% (95% CI 87% to 100%) of those with contract data |
| ... where the sell test could run: holders found unable to sell | 17/35 = 49% (95% CI 33% to 64%) |
| Any scam or drained token shown as low risk (15 or less) | 0/64 = 0% (95% CI 0% to 6%) |
| Drained Solana tokens: flagged / shown as unverified with no score | 10 / 10 of 20 |
| Established tokens wrongly flagged | 31/60 = 52% (95% CI 39% to 64%) |
| ... among the 250 largest coins | 16/30 = 53% (95% CI 36% to 70%) |
| Established tokens the sell test wrongly called unsellable | 1/39 = 3% (95% CI 0% to 13%) |

## Compared with 12 December 2026

Same 124 tokens, with live data of the new day. The rules changed in between because of a review of single reports: labelled exchange
wallets no longer count, and a few wallets that hold most of the supply, tokens nobody trades and replaceable contract code now add points.

| | 12 December | 29 December, before the holder rules | 29 December, final |
|---|---|---|---|
| Reported scams flagged | 36 of 44 | 38 of 44 | 38 of 44 |
| Established tokens wrongly flagged | 17 of 60 | 20 of 60 | 31 of 60 |

The step from 20 to 31 is the price of one decision: when a few wallets hold most of a token, Seethru says so on every token, whatever its
size or age. In 18 of the 31, the ten largest wallets hold at least 60% of the supply. 13 of the 31 would not be flagged without the
holder points; neither would 8 of the 38 scams.

How the final run was made: the rules were frozen and all 124 tokens measured. That run showed a bug: eight tokens without a market on a
decentralised exchange were reported as "nothing found" although their holders were known. It was fixed, which made the result worse by
five, and the 14 tokens the fix can affect were measured again. No weight was changed because of the result.

## Established tokens that were flagged

- AUTO (solana, rank 246): 100. mint authority NOT renounced (+30); freeze authority NOT renounced (+15); the reported liquidity ($1,826,150) looks staged: practically the whole supply sits in the pool (+30); top wallets hold 95% of supply (burned, locked, pool, contract and labelled exchange balances excluded) (+20); one wallet holds 88% of supply, and nobody has published whose it is (+15)
- GT (ethereum, rank 75): 100. mint authority NOT renounced (+30); freeze authority NOT renounced (+15); owner powers: a hidden owner, transfers can be paused (+15); top wallets hold 88% of supply (burned, locked, pool, contract and labelled exchange balances excluded) (+20); one wallet holds 64% of supply, and nobody has published whose it is (+15)
- NOPAL (ethereum, rank 158): 60. not found on DexScreener (+10); mint authority NOT renounced (+30); owner powers: the owner can change balances (+20)
- USDGO (solana, rank 60): 80. not found on DexScreener (+10); mint authority NOT renounced (+30); freeze authority NOT renounced (+15); an authority can move or burn tokens in any holder's wallet (+25)
- USAT (ethereum, rank 133): 40. owner powers: the contract's code can be replaced; counted at a third because this token has a long history and many holders (+2); top wallets hold 72% of supply (burned, locked, pool, contract and labelled exchange balances excluded) (+20); one wallet holds 47% of supply, and nobody has published whose it is (+13)
- CARDS (solana, rank 200): 40. top wallets hold 72% of supply (burned, locked, pool, contract and labelled exchange balances excluded) (+20); one wallet holds 55% of supply, and nobody has published whose it is (+15); none of the pool's liquidity is locked or burned, so it can be withdrawn; counted at a third because this token has a long history and many holders (+5)
- CRCLX (solana, rank 224): 48. mint authority NOT renounced; counted at a third because this token has a long history and many holders (+10); freeze authority NOT renounced; counted at a third because this token has a long history and many holders (+5); an authority can move or burn tokens in any holder's wallet; counted at a third because this token has a long history and many holders (+8); top wallets hold 59% of supply (burned, locked, pool, contract and labelled exchange balances excluded) (+20); none of the pool's liquidity is locked or burned, so it can be withdrawn; counted at a third because this token has a long history and many holders (+5)
- BTT (ethereum, rank 105): 59. low liquidity ($803) (+25); 2/5 pairs look dead/abandoned (near-zero liquidity) (+10); mint authority NOT renounced; counted at a third because this token has a long history and many holders (+10); almost nobody trades it: $149 of trading in 24 hours (+9)
- NIGHT (bsc, rank 81): 81. 7/21 pairs look dead/abandoned (near-zero liquidity) (+8); mint authority NOT renounced (+30); owner powers: the owner can change balances (+20); top wallets hold 53% of supply (burned, locked, pool, contract and labelled exchange balances excluded) (+16); one wallet holds 25% of supply, and nobody has published whose it is (+2)
- ALFW (base, rank 211): 50. not found on DexScreener (+10); owner powers: the contract's code can be replaced (+5); top wallets hold 100% of supply (burned, locked, pool, contract and labelled exchange balances excluded) (+20); one wallet holds 100% of supply, and nobody has published whose it is (+15)
- WBT (ethereum, rank 16): 73. freeze authority NOT renounced (+15); owner powers: the owner can change balances, transfers can be paused (+25); top wallets hold 82% of supply (burned, locked, pool, contract and labelled exchange balances excluded) (+20); one wallet holds 36% of supply, and nobody has published whose it is (+8)
- USX (solana, rank 149): 41. mint authority NOT renounced; counted at a third because this token has a long history and many holders (+10); freeze authority NOT renounced; counted at a third because this token has a long history and many holders (+5); top wallets hold 78% of supply (burned, locked, pool, contract and labelled exchange balances excluded) (+20); one wallet holds 23% of supply, and nobody has published whose it is (+1)
- CHFAU (ethereum, rank 175): 40. owner powers: the contract's code can be replaced (+5); top wallets hold 78% of supply (burned, locked, pool, contract and labelled exchange balances excluded) (+20); one wallet holds 40% of supply, and nobody has published whose it is (+10)
- OUSG (ethereum, rank 112): 90. not found on DexScreener (+10); sell test: 6 of 6 real holders were rejected when a sale was simulated (+40); owner powers: the contract's code can be replaced (+5); critical: holders may be unable to sell (simulated sales by real holders fail) -- score is at least 90 (+35)
- CASH (solana, rank 183): 58. mint authority NOT renounced; counted at a third because this token has a long history and many holders (+10); freeze authority NOT renounced; counted at a third because this token has a long history and many holders (+5); an authority can move or burn tokens in any holder's wallet; counted at a third because this token has a long history and many holders (+8); top wallets hold 77% of supply (burned, locked, pool, contract and labelled exchange balances excluded) (+20); one wallet holds 59% of supply, and nobody has published whose it is (+15)
- KAG (ethereum, rank 164): 90. low liquidity ($3,328) (+25); 4/6 pairs look dead/abandoned (near-zero liquidity) (+10); almost nobody trades it: $119 of trading in 24 hours (+10); owner powers: the contract's code can be replaced (+5); top wallets hold 100% of supply (burned, locked, pool, contract and labelled exchange balances excluded) (+20); one wallet holds 100% of supply, and nobody has published whose it is (+15)
- IOST (bsc, rank 724): 40. not found on DexScreener (+10); mint authority NOT renounced (+30)
- SN120 (base, rank 568): 75. not found on DexScreener (+10); mint authority NOT renounced (+30); top wallets hold 62% of supply (burned, locked, pool, contract and labelled exchange balances excluded) (+20); one wallet holds 61% of supply, and nobody has published whose it is (+15)
- BNT (ethereum, rank 740): 57. low liquidity ($1,370) (+25); mint authority NOT renounced; counted at a third because this token has a long history and many holders (+10); almost nobody trades it: $18 of trading in 24 hours (+10); owner powers: transfers can be paused; counted at a third because this token has a long history and many holders (+2); one wallet can withdraw 41% of the pool's liquidity (not locked or burned) (+5)
- AZTEC (ethereum, rank 473): 100. sell pressure: 19/27 sells in 1h (70%) (+15); mint authority NOT renounced (+30); the reported liquidity ($7,528,350) looks staged: only 2 wallets hold the token (+30); top wallets hold 100% of supply (burned, locked, pool, contract and labelled exchange balances excluded) (+20); one wallet holds 50% of supply, and nobody has published whose it is (+15)
- JETT (bsc, rank 539): 80. low liquidity ($247) (+25); almost nobody trades it: $104 of trading in 24 hours (+10); owner powers: transfers can be paused (+5); top wallets hold 100% of supply (burned, locked, pool, contract and labelled exchange balances excluded) (+20); one wallet holds 100% of supply, and nobody has published whose it is (+15)
- ACU (ethereum, rank 396): 100. low liquidity ($22,560) (+15); mint authority NOT renounced (+30); freeze authority NOT renounced (+15); owner powers: the owner can change balances (+20); top wallets hold 100% of supply (burned, locked, pool, contract and labelled exchange balances excluded) (+20); one wallet holds 92% of supply, and nobody has published whose it is (+15)
- PEOPLE (ethereum, rank 679): 61. mint authority NOT renounced (+30); almost nobody trades it: $491 of trading in 24 hours (+6); owner powers: the owner can change balances (+20)
- XAUM (ethereum, rank 308): 40. almost nobody trades it: $225 of trading in 24 hours (+9); owner powers: the contract's code can be replaced (+5); top wallets hold 98% of supply (burned, locked, pool, contract and labelled exchange balances excluded) (+20); one wallet holds 22% of supply, and nobody has published whose it is (+1)
- MF-ONE (ethereum, rank 300): 40. not found on DexScreener (+10); owner powers: the contract's code can be replaced (+5); top wallets hold 46% of supply (burned, locked, pool, contract and labelled exchange balances excluded) (+12); one wallet holds 46% of supply, and nobody has published whose it is (+13)
- FXNW (arbitrum, rank 430): 60. not found on DexScreener (+10); contract source code is not published, so hidden behaviour cannot be ruled out (+15); top wallets hold 96% of supply (burned, locked, pool, contract and labelled exchange balances excluded) (+20); one wallet holds 70% of supply, and nobody has published whose it is (+15)
- RAIL (ethereum, rank 344): 36. mint authority NOT renounced (+30); one wallet can withdraw 43% of the pool's liquidity (not locked or burned) (+6)
- FIDD (ethereum, rank 369): 75. the reported liquidity ($8,698,560) looks staged: only 1 wallets hold the token (+30); owner powers: the contract's code can be replaced (+5); top wallets hold 100% of supply (burned, locked, pool, contract and labelled exchange balances excluded) (+20); one wallet holds 100% of supply, and nobody has published whose it is (+15)
- MTBILL (ethereum, rank 374): 42. not found on DexScreener (+10); owner powers: the contract's code can be replaced (+5); top wallets hold 58% of supply (burned, locked, pool, contract and labelled exchange balances excluded) (+19); one wallet holds 36% of supply, and nobody has published whose it is (+8)
- ICNT (ethereum, rank 312): 78. low liquidity ($401) (+25); 2/4 pairs look dead/abandoned (near-zero liquidity) (+10); mint authority NOT renounced (+30); almost nobody trades it: $264 of trading in 24 hours (+8)
- MPLX (solana, rank 699): 40. mint authority NOT renounced; counted at a third because this token has a long history and many holders (+10); top wallets hold 68% of supply (burned, locked, pool, contract and labelled exchange balances excluded) (+20); none of the pool's liquidity is locked or burned, so it can be withdrawn; counted at a third because this token has a long history and many holders (+5)

## Scams that were missed

- none

## Limits

- Tokens with a provider still unavailable after four tries: 0.
- Scam labels: Sun et al. (arXiv 2403.16082), Ethereum and BSC incidents from 2020 to 2023. Most of these tokens no longer trade.
- Drained labels: SolRPDS (CC BY 4.0), Solana pools of 2024 that were emptied within three days. Suspected, not proven, rug pulls.
- Established = listed on CoinGecko with a supported contract. It is not a claim that they carry no risk.
- Scores are live, so a later run can differ. GoPlus may know some of these scams already; its flags are one of Seethru's inputs.
