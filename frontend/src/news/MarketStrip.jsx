import { ArrowDownIcon, ArrowUpIcon } from './icons'
import { formatUsd } from './newsModel'

// Five bands from "extreme fear" to "extreme greed". Colour is supplementary:
// the value and the label are always printed.
const BANDS = [
  { to: 25, color: 'var(--orange-600, #EA580C)' },
  { to: 45, color: 'var(--orange-400, #FB923C)' },
  { to: 55, color: 'var(--text-tertiary, #6B706C)' },
  { to: 75, color: 'var(--green-500, #22C55E)' },
  { to: 100, color: 'var(--green-400, #4ADE80)' },
]

const SEGMENTS = BANDS.map((b, i) => ({ ...b, from: i === 0 ? 0 : BANDS[i - 1].to }))

const CX = 60
const CY = 58
const R = 46

function pointAt(value, radius = R) {
  const angle = Math.PI * (1 - value / 100) // 0 -> left (180deg), 100 -> right (0deg)
  return [CX + radius * Math.cos(angle), CY - radius * Math.sin(angle)]
}

function arc(from, to) {
  const [x1, y1] = pointAt(from)
  const [x2, y2] = pointAt(to)
  return `M ${x1.toFixed(2)} ${y1.toFixed(2)} A ${R} ${R} 0 0 1 ${x2.toFixed(2)} ${y2.toFixed(2)}`
}

function Gauge({ value, label }) {
  const [mx, my] = pointAt(value)
  return (
    <div className="nv-gauge" role="img" aria-label={`Fear and Greed index: ${value} out of 100${label ? `, ${label}` : ''}`}>
      <svg viewBox="0 0 120 70" className="nv-gauge-svg" aria-hidden="true" focusable="false">
        {SEGMENTS.map((b) => (
          <path key={b.to} d={arc(b.from + 0.8, b.to - 0.8)} stroke={b.color} strokeWidth="9" fill="none" strokeLinecap="butt" opacity="0.9" />
        ))}
        <circle cx={mx} cy={my} r="6.5" fill="var(--surface-raised, #141716)" stroke="var(--text-primary, #F4F4F1)" strokeWidth="2.5" />
      </svg>
      <div className="nv-gauge-read">
        <span className="nv-gauge-value">{value}</span>
      </div>
    </div>
  )
}

function PriceTile({ p }) {
  const change = p.change
  const dir = change == null ? 'flat' : change > 0 ? 'up' : change < 0 ? 'down' : 'flat'
  const sign = change > 0 ? '+' : change < 0 ? '−' : ''
  return (
    <div className="nv-price">
      <span className="nv-price-sym">{p.symbol}</span>
      <span className="nv-price-usd">{formatUsd(p.usd)}</span>
      {change != null ? (
        <span className={`nv-price-change nv-price-change--${dir}`}>
          {dir === 'up' && <ArrowUpIcon width={12} height={12} />}
          {dir === 'down' && <ArrowDownIcon width={12} height={12} />}
          {sign}
          {Math.abs(change).toFixed(1)}%<span className="nv-sr-only"> in the last 24 hours</span>
        </span>
      ) : (
        <span className="nv-price-change nv-price-change--flat">24h n/a</span>
      )}
    </div>
  )
}

export function MarketStripSkeleton() {
  return (
    <div className="nv-market nv-market--skeleton" aria-hidden="true">
      <div className="nv-skel nv-skel--market" />
    </div>
  )
}

export default function MarketStrip({ market }) {
  if (!market) return null
  const { fearGreed, prices } = market
  return (
    <section className="nv-market" aria-label="Market snapshot">
      {fearGreed && (
        <div className="nv-fg">
          <Gauge value={fearGreed.value} label={fearGreed.label} />
          <div className="nv-fg-text">
            <span className="nv-label">Fear &amp; Greed</span>
            <span className="nv-fg-label">{fearGreed.label || 'Index'}</span>
          </div>
        </div>
      )}
      <div className="nv-prices">
        {prices.map((p) => (
          <PriceTile key={p.symbol} p={p} />
        ))}
      </div>
    </section>
  )
}
