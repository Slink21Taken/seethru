// What each source is asked for, as the About page tells it. List only sources the pipeline really calls
// (tests/test_qa_frontend.py checks this file).
export const SOURCE_ROLES = [
  { who: 'DexScreener', what: 'Prices, liquidity, trading and other tokens using the same ticker' },
  { who: 'GeckoTerminal and Birdeye', what: 'The same market figures when DexScreener does not answer. The report says so.' },
  { who: 'Helius', what: 'On Solana: who can mint, who can freeze, and what else the creator launched' },
  { who: 'GoPlus', what: 'Contract powers, taxes, honeypot flags, holders and liquidity locks' },
  { who: 'Public blockchain nodes, and Jupiter on Solana', what: 'The sell test: a simulated sale by real holders that sends no transaction' },
  { who: 'CoinGecko', what: 'Which contracts belong to the same coin on several chains' },
  { who: 'Binance, OKX, Bybit, Coinbase, Kraken', what: 'Their own market lists, to check “now listed on” claims' },
  { who: 'About 60 outlets and regulators', what: 'Global crypto media, UAE and MENA press. News searches and communities add to them, but do not count as outlets.' },
]
