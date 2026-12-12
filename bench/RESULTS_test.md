# Sentinel accuracy benchmark (test split)

Run 2026-12-12 18:10 UTC with live data, once, with the rules frozen beforehand. Flagged = score above 35 ("Elevated" and worse).

| Question | Result |
|---|---|
| Reported scams flagged (Ethereum, BSC) | 36/44 = 82% (95% CI 68% to 90%) |
| ... from the contract alone, as if still trading normally | 30/38 = 79% (95% CI 64% to 89%) of those with contract data |
| ... where the sell test could run: holders found unable to sell | 17/35 = 49% (95% CI 33% to 64%) |
| Any scam or drained token shown as low risk (15 or less) | 0/64 = 0% (95% CI 0% to 6%) |
| Drained Solana tokens: flagged / shown as unverified with no score | 9 / 11 of 20 |
| Established tokens wrongly flagged | 17/60 = 28% (95% CI 19% to 41%) |
| ... among the 250 largest coins | 7/30 = 23% (95% CI 12% to 41%) |
| Established tokens the sell test wrongly called unsellable | 1/30 = 3% (95% CI 1% to 17%) |

## Two corrections made after the run

- **No market, no score.** As run, 9 of the 64 scam and drained tokens (all drained Solana tokens) were shown as low risk with a score of 10, because
  nothing was wrong with their contracts. Tokens without any live market now get no score. That follows directly from the recorded data, so it is
  applied in the table. It changes no flag: the 82% and 28% figures are as run.
- **The "contract alone" line.** The stand-in market used for it accidentally triggered the staged-market rule, which gave 38 of 38. The line above is
  recomputed from each token's recorded contract findings only.

## Established tokens that were flagged

- AUTO (solana, rank 246): 65. mint authority NOT renounced (+30); freeze authority NOT renounced (+15); top wallets hold 97% of supply (burned, locked, pool and contract balances excluded) (+15)
- GT (ethereum, rank 75): 82. 1/3 pairs look dead/abandoned (near-zero liquidity) (+2); mint authority NOT renounced (+30); freeze authority NOT renounced (+15); owner powers: a hidden owner, transfers can be paused (+15); top wallets hold 100% of supply (burned, locked, pool and contract balances excluded) (+15)
- NOPAL (ethereum, rank 158): 60. not found on DexScreener (+10); mint authority NOT renounced (+30); owner powers: the owner can change balances (+20)
- USDGO (solana, rank 60): 95. not found on DexScreener (+10); mint authority NOT renounced (+30); freeze authority NOT renounced (+15); an authority can move or burn tokens in any holder's wallet (+25); top wallets hold 95% of supply (burned, locked, pool and contract balances excluded) (+15)
- NIGHT (bsc, rank 81): 74. 3/15 pairs look dead/abandoned (near-zero liquidity) (+4); mint authority NOT renounced (+30); owner powers: the owner can change balances (+20); top wallets hold 59% of supply (burned, locked, pool and contract balances excluded) (+15)
- WBT (ethereum, rank 16): 60. freeze authority NOT renounced (+15); owner powers: the owner can change balances, transfers can be paused (+25); top wallets hold 82% of supply (burned, locked, pool and contract balances excluded) (+15)
- KAG (ethereum, rank 164): 55. low liquidity ($3,291) (+25); 2/4 pairs look dead/abandoned (near-zero liquidity) (+10); top wallets hold 100% of supply (burned, locked, pool and contract balances excluded) (+15)
- IOST (bsc, rank 724): 41. mint authority NOT renounced (+30); top wallets hold 38% of supply (burned, locked, pool and contract balances excluded) (+6)
- ELF (bsc, rank 482): 55. low liquidity ($750) (+25); 1/2 pairs look dead/abandoned (near-zero liquidity) (+10); one wallet can withdraw 100% of the pool's liquidity (not locked or burned) (+15)
- SN120 (base, rank 568): 40. not found on DexScreener (+10); mint authority NOT renounced (+30)
- BNT (ethereum, rank 740): 55. low liquidity ($1,320) (+25); 1/3 pairs look dead/abandoned (near-zero liquidity) (+8); mint authority NOT renounced; counted at a third because this token has a long history and many holders (+10); owner powers: transfers can be paused; counted at a third because this token has a long history and many holders (+2); one wallet can withdraw 41% of the pool's liquidity (not locked or burned) (+5)
- AZTEC (ethereum, rank 473): 75. mint authority NOT renounced (+30); the reported liquidity ($7,624,128) looks staged: only 2 wallets hold the token (+30); top wallets hold 100% of supply (burned, locked, pool and contract balances excluded) (+15)
- ACU (ethereum, rank 396): 100. low liquidity ($13,340) (+20); mint authority NOT renounced (+30); freeze authority NOT renounced (+15); owner powers: the owner can change balances (+20); top wallets hold 100% of supply (burned, locked, pool and contract balances excluded) (+15)
- PEOPLE (ethereum, rank 679): 70. mint authority NOT renounced (+30); owner powers: the owner can change balances (+20); top wallets hold 82% of supply (burned, locked, pool and contract balances excluded) (+15)
- RAIL (ethereum, rank 344): 36. mint authority NOT renounced (+30); one wallet can withdraw 43% of the pool's liquidity (not locked or burned) (+6)
- FIDD (ethereum, rank 369): 50. the reported liquidity ($10,451,159) looks staged: only 1 wallets hold the token (+30); top wallets hold 100% of supply (burned, locked, pool and contract balances excluded) (+15)
- ICNT (ethereum, rank 312): 40. not found on DexScreener (+10); mint authority NOT renounced (+30)

## Scams that were missed

- none

## Limits

- Tokens with a provider still unavailable after four tries: 0.
- Scam labels: Sun et al. (arXiv 2403.16082), Ethereum and BSC incidents from 2020 to 2023. Most of these tokens no longer trade.
- Drained labels: SolRPDS (CC BY 4.0), Solana pools of 2024 that were emptied within three days. Suspected, not proven, rug pulls.
- Established = listed on CoinGecko with a supported contract. It is not a claim that they carry no risk.
- Scores are live, so a later run can differ. GoPlus may know some of these scams already; its flags are one of Sentinel's inputs.
