// The score as a ruler, 0 to 100, with the reasons stacked along it: the bar IS the sum, so a reader can see what the
// number is made of. Higher means more warning signs.
//
// Honesty rules (product principle: never "safe", only verified / unverified):
//  - without a score there is no needle and no bar, only an empty scale, because a needle at 0 would read as "no risk".
//  - `segments` are the backend's own points. When they add up to more than 100 the bar is squeezed to the capped score.

import { RISK_LABELS, RISK_RANGES, riskBand } from './riskBand'
import './report.css'

const EDGES = [0, ...RISK_RANGES.map((r) => r.to)]
const TICKS = Array.from({ length: 51 }, (_, i) => i * 2)

export default function Ruler({ score, band = riskBand(score), segments = [], active = null, onActive, compact = false }) {
  const scored = score != null
  const sum = segments.reduce((n, s) => n + s.points, 0)
  const scale = sum > 0 && scored ? Math.max(sum, score) : 1

  return (
    <div
      className={`ruler ${compact ? 'ruler--compact' : ''} ${scored ? '' : 'ruler--empty'}`}
      role={scored ? 'meter' : undefined}
      aria-label={scored ? 'Risk score' : undefined}
      aria-valuemin={scored ? 0 : undefined}
      aria-valuemax={scored ? 100 : undefined}
      aria-valuenow={scored ? score : undefined}
      aria-valuetext={scored ? `${score} out of 100, ${RISK_LABELS[band]}` : undefined}
      aria-hidden={scored ? undefined : 'true'}
      style={{ '--score': scored ? score : 0, '--band': scored && band !== 'incomplete' ? `var(--risk-${band})` : 'var(--border-strong)' }}
    >
      <div className="ruler-bar">
        {scored &&
          !compact &&
          segments.map((s, i) => (
            <span
              key={s.id}
              className={`ruler-seg ${active === s.id ? 'is-active' : ''} ${active && active !== s.id ? 'is-dim' : ''}`}
              style={{ width: `${(s.points / scale) * score}%`, '--i': i }}
              onMouseEnter={onActive ? () => onActive(s.id) : undefined}
              onMouseLeave={onActive ? () => onActive(null) : undefined}
            >
              <span className="ruler-seg-n">+{s.points}</span>
            </span>
          ))}
        {scored && compact && <span className="ruler-seg" style={{ width: `${score}%`, '--i': 0 }} />}
        {scored && <span className="ruler-needle" />}
      </div>
      {!compact && (
        <>
          <svg className="ruler-ticks" viewBox="0 0 100 10" preserveAspectRatio="none" aria-hidden="true" focusable="false">
            {TICKS.map((t) => (
              <line key={t} x1={t} x2={t} y1="0" y2={t % 10 === 0 ? 7 : 4} />
            ))}
            {EDGES.map((e) => (
              <line key={`edge-${e}`} className="ruler-edge" x1={e} x2={e} y1="0" y2="10" />
            ))}
          </svg>
          <div className="ruler-names" aria-hidden="true">
            {RISK_RANGES.map((r, i) => (
              <span key={r.band} className={scored && r.band === band ? 'is-here' : ''} style={{ width: `${r.to - EDGES[i]}%` }}>
                <span className="ruler-from">{r.from}</span>
                <span className="ruler-name">{r.short}</span>
              </span>
            ))}
          </div>
        </>
      )}
    </div>
  )
}
