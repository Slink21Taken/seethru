// The report before it is filled in: same sheet, not lit yet, same questions in the same order. For a pasted address
// the rosette is already right, because it only depends on the address. Purely decorative (aria-hidden); progress is
// announced by ProcessTrace.
import Rosette from './Rosette'
import Ruler from './Ruler'
import { QUESTIONS } from './findings'
import './report.css'

export default function CandidateSkeleton({ seed }) {
  return (
    <div className="rep rep--waiting" aria-hidden="true">
      <div className="sheet">
        <div className="sheet-top">
          {seed && <Rosette seed={seed} size={220} className="sheet-rosette" draw />}
          <div className="sheet-id">
            <span className="skeleton" style={{ width: 180, height: 34 }} />
            <span className="skeleton" style={{ width: 90, height: 16, marginTop: 12 }} />
            <span className="skeleton" style={{ width: 'min(100%, 420px)', height: 18, marginTop: 12 }} />
          </div>
        </div>
        <Ruler score={null} />
      </div>
      <ul className="finds">
        {QUESTIONS.map((r, i) => (
          <li key={r.id} className="find">
            <span className="find-q">{r.q}</span>
            <div className="find-a">
              <span className="skeleton" style={{ width: `${[58, 44, 47, 62, 38, 50, 66, 54, 48][i]}%`, height: 16 }} />
            </div>
          </li>
        ))}
      </ul>
    </div>
  )
}
