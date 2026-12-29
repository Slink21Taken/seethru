// BTC / ETH / SOL prices for the header, from GET /market (refreshed every 5 minutes, matching the server cache). Empty
// until there is something real to show.

import { useEffect, useState } from 'react'
import { fetchMarket } from '../api'

const SYMBOLS = ['BTC', 'ETH', 'SOL']
const REFRESH_MS = 5 * 60 * 1000

function parsePrices(raw) {
  const prices = raw?.prices && typeof raw.prices === 'object' ? raw.prices : {}
  return SYMBOLS.flatMap((sym) => {
    const usd = Number(prices[sym]?.usd)
    if (!Number.isFinite(usd) || prices[sym]?.usd == null) return []
    const change = Number(prices[sym]?.change_24h_pct)
    return [{ sym, usd, change: prices[sym]?.change_24h_pct != null && Number.isFinite(change) ? change : null }]
  })
}

export function useMarket() {
  const [prices, setPrices] = useState([])
  useEffect(() => {
    const ctl = new AbortController()
    const load = () =>
      fetchMarket({ signal: ctl.signal })
        .then((d) => setPrices(parsePrices(d)))
        .catch(() => {})
    load()
    const id = setInterval(load, REFRESH_MS)
    return () => {
      ctl.abort()
      clearInterval(id)
    }
  }, [])
  return prices
}
