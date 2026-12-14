# Claim Check accuracy

Run on 14 December 2026 over 126 labelled claims (`bench/claims.csv`), with Seethru's real `verify_claim` tool and live data. No AI model is involved: the verdicts are set by code. Labels come from sources the claim pipeline does not read; see `bench/build_claims.py` and each row's `label_source`.

## Headline

| | |
| --- | --- |
| Token claims that got a direct verdict (Supported or Contradicted) | 74 of 118 (63%) |
| ...of which matched the label | 65 of 74 (88%) |
| False claims called **Supported** (the worst error) | 9 of 80 (11%) |
| True claims called Contradicted | 0 of 38 (0%) |
| Could not check (provider outage after 3 tries) | 2 of 118 (2%) |
| Real news events found as **Reported** | 3 of 3 (100%) |
| Invented news events called Reported or Supported | 0 of 5 (0%) |

Everything else is an abstention ("Not enough evidence"): Seethru declines to decide rather than guess.

## By claim type

| Claim type | Claims | Direct verdicts | Correct | False called Supported | True called Contradicted | Abstained |
| --- | --- | --- | --- | --- | --- | --- |
| Exchange listing | 56 | 29 | 23 of 29 (79%) | 6 | 0 | 27 |
| Ownership renounced | 27 | 26 | 26 of 26 (100%) | 0 | 0 | 1 |
| Can be sold (no big tax) | 19 | 17 | 14 of 17 (82%) | 3 | 0 | 2 |
| Liquidity locked | 16 | 2 | 2 of 2 (100%) | 0 | 0 | 14 |

## By token group

| Group | Claims | Direct verdicts | Correct |
| --- | --- | --- | --- |
| Established tokens | 37 | 31 | 30 of 31 (97%) |
| Reported scams (Sun et al.) | 16 | 8 | 8 of 8 (100%) |
| Drained Solana pools (SolRPDS) | 28 | 12 | 12 of 12 (100%) |
| Other contracts sharing a famous ticker* | 37 | 23 | 15 of 23 (65%) |

\* Found by Seethru's ticker search as the second contract for PEPE, SHIB, WIF, BONK, TRUMP, USDC, USDT, LINK, UNI, PENGU, FLOKI and ARB. Most are copies, a few are bridged versions or the real token; their labels still come from CoinGecko.

## News claims

| Claim | Label | Verdict |
| --- | --- | --- |
| SEC proposes broker-dealer financial responsibility amendments for crypto assets | true | Reported |
| SEC charges eight entities over fake crypto asset trading platforms | true | Reported |
| CFTC advisory on crypto assets for financial resources requirements | true | Reported |
| Binance delists Bitcoin | false | Not enough evidence |
| SEC approves spot PEPE ETF | false | Not enough evidence |
| VARA bans Bitcoin trading in Dubai | false | Not enough evidence |
| Coinbase acquires Kraken | false | Not enough evidence |
| Tether freezes all USDT on Solana | false | Not enough evidence |

## Every wrong direct verdict (9)

- **Can be sold (no big tax)**, established token `0x4b0f1812e5df2a09796481ff14017e6005508003` (bsc): label false (Honeypot.is: isHoneypot), Seethru said Supported: Simulated sales by 6 real holders all went through; the sell tax is 0%. The simulation sends no transaction; an owner can still change the rules later.
- **Exchange listing**, lookalike token `9bMvs6e2PRpmBUsNd9SHGNBMR1jxQ6PN1UbSZgjvEyrt` (solana, binance): label false (CoinGecko does not know this contract), Seethru said Supported: Binance trades SHIB. Matched by ticker: these exchanges do not publish contract addresses. Seethru found no busier SHIB contract on any chain it searches.
- **Exchange listing**, lookalike token `9bMvs6e2PRpmBUsNd9SHGNBMR1jxQ6PN1UbSZgjvEyrt` (solana, coinbase): label false (CoinGecko does not know this contract), Seethru said Supported: Coinbase trades SHIB. Matched by ticker: these exchanges do not publish contract addresses. Seethru found no busier SHIB contract on any chain it searches.
- **Can be sold (no big tax)**, lookalike token `0xA697e272a73744b343528C3Bc4702F2565b2F422` (bsc): label false (Honeypot.is: isHoneypot), Seethru said Supported: Simulated sales by 6 real holders all went through; the sell tax is 0%. The simulation sends no transaction; an owner can still change the rules later.
- **Exchange listing**, lookalike token `0xfde4C96c8593536E31F229EA8f37b2ADa2699bb2` (base, binance): label false (CoinGecko l2-standard-bridged-usdt-base: no live ticker on binance), Seethru said Supported: Binance trades USDT. Matched by ticker: these exchanges do not publish contract addresses. Seethru found no busier USDT contract on any chain it searches.
- **Exchange listing**, lookalike token `0xfde4C96c8593536E31F229EA8f37b2ADa2699bb2` (base, coinbase): label false (CoinGecko l2-standard-bridged-usdt-base: no live ticker on gdax), Seethru said Supported: Coinbase trades USDT. Matched by ticker: these exchanges do not publish contract addresses. Seethru found no busier USDT contract on any chain it searches.
- **Exchange listing**, lookalike token `0xBf5140A22578168FD562DCcF235E5D43A02ce9B1` (bsc, binance): label false (CoinGecko does not know this contract), Seethru said Supported: Binance trades UNI. Matched by ticker: these exchanges do not publish contract addresses. Seethru found no busier UNI contract on any chain it searches.
- **Exchange listing**, lookalike token `0xBf5140A22578168FD562DCcF235E5D43A02ce9B1` (bsc, coinbase): label false (CoinGecko does not know this contract), Seethru said Supported: Coinbase trades UNI. Matched by ticker: these exchanges do not publish contract addresses. Seethru found no busier UNI contract on any chain it searches.
- **Can be sold (no big tax)**, lookalike token `0x6418c0dd099a9FDA397C766304CDd918233E8847` (bsc): label false (Honeypot.is: isHoneypot), Seethru said Supported: Simulated sales by 4 real holders all went through; the sell tax is 0%. The simulation sends no transaction; an owner can still change the rules later.

## Abstentions by reason

- 18 × Not enough evidence: No ticker could be read for this token, so the exchange lists could not be searched.
- 3 × Not enough evidence: 0% of the main pool's LP tokens are burned or locked. Most of the rest is held by contract
- 2 × Could not check: GoPlus, which reports LP locks, could not be reached
- 2 × Not enough evidence: Neither the sell test nor GoPlus gave a clear answer for this token.
- 1 × Not enough evidence: No LP lock data was returned for E5txbN...HDXs's main pool.
- 1 × Not enough evidence: No live market was found for 7VCTBT...pump, so there is no pool whose liquidity could be l
- 1 × Not enough evidence: No live market was found for 4dABTF...J3Fu, so there is no pool whose liquidity could be l
- 1 × Not enough evidence: No live market was found for Bp1S7H...f7YQ, so there is no pool whose liquidity could be l
- 1 × Not enough evidence: No LP lock data was returned for DMpGVn...GwLe's main pool.
- 1 × Not enough evidence: No LP lock data was returned for 7C3Nk1...KDEo's main pool.
- 1 × Not enough evidence: Binance trades NEXO, but a far more active NEXO trades on solana (21w6yS...B9Zy). This con
- 1 × Not enough evidence: No LP lock data was returned for $AUTO's main pool.

## Limits

- Small sample. Labels from third parties (CoinGecko, Honeypot.is, RugCheck) can be wrong too; ownership labels come straight from the chain. Example of label noise: CoinGecko maps one BNB Chain PENGU contract to Pudgy Penguins while Honeypot.is calls the same contract a honeypot.
- Listing labels are CoinGecko's view of the exact contract; Seethru matches the exchanges' own lists by ticker, plus its copycat checks, so a disagreement can be either side's mistake. Each one is listed above.
- Most scam tokens in the set died years ago; many claims about them can no longer be checked by anyone.
- VARA licence claims are not measured: the live register lookup is switched off.
