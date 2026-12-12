// Risk gauge. A semicircular dial, 0-100, higher = more risk signals.
//
// Props
//   score         number 0-100, or null/undefined when genuinely unscored
//   bucket        score.bucket from the backend: "risk_scored" | "unscored" | "informational"
//   completeness  score.data_completeness: "complete" | "partial" | "none" (optional)
//   loading       true while data is in flight (skeleton)
//   showLabel     show the band label under the dial (default true; the card
//                 hides it because its verdict heading says the same thing)
//
// Honesty rules (product principle: never "safe", only verified/unverified):
//  - unscored / informational items get a neutral badge, never a zeroed dial
//    (an empty gauge would read as "0 risk").
//  - completeness "none" means NO source answered. A score of 0 there means
//    "we don't know", so the dial is drawn neutral with an em dash.
//  - "partial" keeps the colour (the score is real) but says so in text.
//  The dial colour itself is only ever a function of the score; verification
//  is signalled separately by DataCompletenessIndicator.

import { useEffect, useState } from 'react'
import { riskBand, riskColor, riskTextVar, RISK_LABELS, RISK_LABEL_CLASSES } from './riskBand'
import './candidate.css'

const CX = 80
const CY = 82
const R = 64
const ARC = `M ${CX - R} ${CY} A ${R} ${R} 0 0 1 ${CX + R} ${CY}`
const BAND_EDGES = [15, 35, 60, 85]

function tick(score) {
  const a = Math.PI * (score / 100)
  const x = (r) => (CX - r * Math.cos(a)).toFixed(2)
  const y = (r) => (CY - r * Math.sin(a)).toFixed(2)
  return { x1: x(R - 8), y1: y(R - 8), x2: x(R + 8), y2: y(R + 8) }
}

export default function RiskScoreDisplay({ score, bucket, completeness, loading, showLabel = true }) {
  const isUnscored = score == null || bucket === 'unscored' || bucket === 'informational'
  const isUnverified = !isUnscored && completeness === 'none'
  const target = isUnscored || isUnverified ? 0 : Math.max(0, Math.min(100, score))

  // Draw from 0 to the score after mount so the dial animates in.
  const [shown, setShown] = useState(0)
  useEffect(() => {
    const id = requestAnimationFrame(() => setShown(target))
    return () => cancelAnimationFrame(id)
  }, [target])

  if (loading) {
    return (
      <div className="gauge gauge--loading" aria-hidden="true">
        <div className="skeleton gauge-skeleton" />
      </div>
    )
  }

  if (isUnscored) {
    return (
      <div className="gauge gauge--badge">
        <span className="gauge-badge">
          <span className="gauge-badge-dot" aria-hidden="true" />
          {bucket === 'informational' ? 'News item' : 'Unscored claim'}
        </span>
        <span className="gauge-badge-note">
          {bucket === 'informational'
            ? 'Informational. No token risk assessment applies.'
            : 'Not enough information to score.'}
        </span>
      </div>
    )
  }

  const band = riskBand(score)
  const label = isUnverified ? 'Unverified' : RISK_LABELS[band]
  const fill = isUnverified ? 'var(--text-tertiary)' : riskColor(score)
  const valueText = isUnverified
    ? 'Unverified: no data source responded, so no score is available'
    : `${score} out of 100, ${label}`

  return (
    <div
      className={`gauge ${isUnverified ? 'gauge--unverified' : ''}`}
      role="meter"
      aria-label="Risk score"
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={isUnverified ? undefined : score}
      aria-valuetext={valueText}
      style={{ '--gauge-color': fill }}
    >
      <svg className="gauge-svg" viewBox="0 0 160 96" aria-hidden="true" focusable="false">
        <defs>
          <linearGradient id="gauge-scale" gradientUnits="userSpaceOnUse" x1={CX - R} y1="0" x2={CX + R} y2="0">
            <stop offset="0" stopColor="var(--risk-low)" />
            <stop offset="0.35" stopColor="var(--risk-caution)" />
            <stop offset="0.62" stopColor="var(--risk-elevated)" />
            <stop offset="0.85" stopColor="var(--risk-high)" />
            <stop offset="1" stopColor="var(--risk-severe)" />
          </linearGradient>
        </defs>
        <path className="gauge-track" d={ARC} pathLength="100" />
        {!isUnverified && <path className="gauge-scale" d={ARC} pathLength="100" stroke="url(#gauge-scale)" />}
        {!isUnverified && (
          <path
            className="gauge-fill"
            d={ARC}
            pathLength="100"
            style={{ stroke: fill, strokeDasharray: `${shown} 100` }}
          />
        )}
        {BAND_EDGES.map((e) => (
          <line key={e} className="gauge-tick" {...tick(e)} />
        ))}
        {!isUnverified && (
          <g className="gauge-knob" style={{ transform: `rotate(${(shown / 100) * 180}deg)` }}>
            <circle cx={CX - R} cy={CY} r="7" style={{ stroke: fill }} />
          </g>
        )}
      </svg>
      <div className="gauge-readout">
        <span className="gauge-numeral tnum">{isUnverified ? '—' : score}</span>
        {!isUnverified && <span className="gauge-denominator">/100</span>}
      </div>
      {showLabel && (
        <div
          className={`gauge-label ${isUnverified ? '' : RISK_LABEL_CLASSES[band]}`}
          style={isUnverified ? { color: riskTextVar(null) } : undefined}
        >
          {label}
        </div>
      )}
    </div>
  )
}
