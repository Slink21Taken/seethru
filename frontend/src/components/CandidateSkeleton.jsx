// Loading placeholder with the same footprint as CandidateCard, so results
// replace it without layout shift. Purely decorative (aria-hidden); progress is
// announced by ProcessTrace.
import './candidate.css'

export default function CandidateSkeleton() {
  return (
    <div className="card cand cand-skeleton" aria-hidden="true">
      <div className="cand-head">
        <span className="skeleton" style={{ width: 44, height: 44, borderRadius: 'var(--radius-md)' }} />
        <div className="cand-id" style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
          <span className="skeleton" style={{ width: '46%', height: 22 }} />
          <span className="skeleton" style={{ width: '64%', height: 16 }} />
        </div>
      </div>
      <div className="cand-verdict">
        <div className="gauge">
          <span className="skeleton gauge-skeleton" />
        </div>
        <div className="cand-verdict-body">
          <span className="skeleton" style={{ width: '52%', height: 22 }} />
          <span className="skeleton" style={{ width: '90%', height: 14 }} />
          <span className="skeleton" style={{ width: '70%', height: 14 }} />
          <span className="skeleton" style={{ width: 132, height: 24, borderRadius: 999 }} />
        </div>
      </div>
      <div className="cand-section">
        <span className="skeleton" style={{ width: 120, height: 12 }} />
        <span className="skeleton" style={{ width: '100%', height: 132, borderRadius: 'var(--radius-md)' }} />
      </div>
    </div>
  )
}
