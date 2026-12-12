import { useEffect, useMemo, useState } from 'react'
import { fetchNewsBriefing } from '../api'
import Icon from './Icon'
import './ticker.css'

// Live ticker-tape. BTC / ETH / SOL and Fear & Greed come from the news
// briefing's `market` block when the backend has it (refreshed every 5 min,
// matching the server cache). If it is unavailable the strip falls back to a
// static line of symbols (no invented prices) plus the product principles.
// The strip is decorative-but-informative: it can be paused (WCAG 2.2.2) and
// does not move at all under prefers-reduced-motion.

const SYMBOLS = ['BTC', 'ETH', 'SOL']
const REFRESH_MS = 5 * 60 * 1000

function usd(v) {
  const n = Number(v)
  if (!Number.isFinite(n)) return '—'
  return `$${n.toLocaleString('en-US', { maximumFractionDigits: n < 10 ? 3 : n < 1000 ? 2 : 0 })}`
}

function parseMarket(raw) {
  const prices = {}
  if (raw?.prices && typeof raw.prices === 'object') {
    for (const [sym, p] of Object.entries(raw.prices)) {
      const v = Number(p?.usd)
      if (Number.isFinite(v)) {
        const ch = Number(p?.change_24h_pct)
        prices[String(sym).toUpperCase()] = { usd: v, change: Number.isFinite(ch) ? ch : null }
      }
    }
  }
  const fg = Number(raw?.fear_greed?.value)
  return {
    prices,
    fearGreed: Number.isFinite(fg) ? { value: Math.round(fg), label: String(raw.fear_greed.label ?? '').slice(0, 24) } : null,
  }
}

function useMarket() {
  const [market, setMarket] = useState(null)
  useEffect(() => {
    const ctl = new AbortController()
    const load = () =>
      fetchNewsBriefing(undefined, { hours: 24, limit: 1, signal: ctl.signal })
        .then((d) => {
          const m = parseMarket(d?.market)
          setMarket(Object.keys(m.prices).length || m.fearGreed ? m : null)
        })
        .catch(() => {})
    load()
    const id = setInterval(load, REFRESH_MS)
    return () => {
      ctl.abort()
      clearInterval(id)
    }
  }, [])
  return market
}

function Item({ item }) {
  if (item.kind === 'price') {
    const dir = item.change == null ? 'flat' : item.change > 0 ? 'up' : item.change < 0 ? 'down' : 'flat'
    return (
      <li className="tick">
        <span className="tick-sym">${item.sym}</span>
        <span className="tick-px tnum">{item.px == null ? '—' : usd(item.px)}</span>
        {item.change != null && (
          <span className={`tick-ch tick-ch--${dir} tnum`}>
            {dir === 'up' ? '▲' : dir === 'down' ? '▼' : ''} {Math.abs(item.change).toFixed(2)}%
          </span>
        )}
      </li>
    )
  }
  return (
    <li className={`tick tick--note ${item.accent ? 'tick--accent' : ''}`}>
      {item.label}
      {item.value && <span className="tick-px tnum">{item.value}</span>}
    </li>
  )
}

export default function TickerTape({ inert }) {
  const market = useMarket()
  const [paused, setPaused] = useState(false)
  const live = Boolean(market && Object.keys(market.prices).length)

  const items = useMemo(() => {
    const out = SYMBOLS.map((sym) => ({
      kind: 'price',
      sym,
      px: market?.prices[sym]?.usd ?? null,
      change: market?.prices[sym]?.change ?? null,
    }))
    if (market?.fearGreed) {
      out.push({ kind: 'note', label: 'Fear & Greed', value: `${market.fearGreed.value} ${market.fearGreed.label}`.trim() })
    }
    out.push(
      { kind: 'note', label: 'DYOR, automated', accent: true },
      { kind: 'note', label: '20+ outlets cross-checked' },
      { kind: 'note', label: 'Verified or unverified, never “safe”', accent: true },
    )
    return out
  }, [market])

  return (
    <div className={`ticker ${paused ? 'ticker--paused' : ''}`} role="region" aria-label="Market ticker" inert={inert}>
      <span className="ticker-badge">
        {live && <span className="live-dot" aria-hidden="true" />}
        {live ? 'Live' : 'Sentinel'}
      </span>
      <div className="ticker-viewport">
        <div className="ticker-track">
          <ul className="ticker-list">
            {items.map((it, i) => (
              <Item key={i} item={it} />
            ))}
          </ul>
          <ul className="ticker-list" aria-hidden="true">
            {items.map((it, i) => (
              <Item key={i} item={it} />
            ))}
          </ul>
        </div>
      </div>
      <button
        type="button"
        className="icon-btn ticker-pause"
        aria-label={paused ? 'Resume ticker' : 'Pause ticker'}
        aria-pressed={paused}
        onClick={() => setPaused((p) => !p)}
      >
        <Icon name={paused ? 'play' : 'pause'} size={14} />
      </button>
    </div>
  )
}
