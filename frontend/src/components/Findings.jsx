// The findings table of a report: one row per question, with its answer, its source and the points it added. Rows that
// added points light up their part of the ruler, and the other way round (`active` is shared with the sheet above).

import { StatusIcon } from './StatusChip'
import { POINTS } from './findings'
import SellTest from './SellTest'
import './report.css'

export default function Findings({ rows, loose = [], active, onActive, scored, footnote = true }) {
  const total = rows.reduce((n, r) => n + r.points, 0)
  return (
    <section aria-label="Findings">
      <div className="find-head">
        <h4 className="rep-h">What we found</h4>
        {scored && <span className="find-points-h">Points</span>}
      </div>
      <ul className="finds">
        {rows.map((r) => (
          <li
            key={r.id}
            className={`find ${active === r.id ? 'is-active' : ''} ${r.points > 0 ? 'find--counted' : ''}`}
            onMouseEnter={r.points > 0 ? () => onActive(r.id) : undefined}
            onMouseLeave={r.points > 0 ? () => onActive(null) : undefined}
          >
            <span className="find-q">{r.q}</span>
            <div className="find-a">
              <p className="find-answer">
                <StatusIcon status={r.status} />
                <span>{r.answer}</span>
              </p>
              {r.notes.map((n) => (
                <p key={n} className="find-note">
                  {n}
                </p>
              ))}
              {r.source && <p className="find-source">{r.source}</p>}
            </div>
            {scored && (
              <span className={`find-points ${r.points > 0 ? 'find-points--on' : ''}`}>
                {/* Nothing learned is not the same as nothing wrong: a dash, not a zero. */}
                {r.points > 0 ? `+${r.points}` : r.status === 'unavailable' ? '–' : '0'}
                <span className="sr-only">{r.points === 0 && r.status === 'unavailable' ? ' not counted' : ' risk points'}</span>
              </span>
            )}
            {r.picture && <SellTest {...r.picture} />}
          </li>
        ))}
      </ul>
      {loose.length > 0 && (
        <ul className="find-loose" aria-label="Also noted, not counted">
          {loose.map((t) => (
            <li key={t}>{t}</li>
          ))}
        </ul>
      )}
      {footnote && (
        <p className="rep-foot">
          {total > POINTS.cap && `The points add up to ${total}, and a score stops at ${POINTS.cap}. `}
          Fixed rules add up the points, without an AI model. The score is not a probability of fraud.
        </p>
      )}
    </section>
  )
}
