import { LayersIcon } from './icons'
import { REGION_LABELS } from './newsModel'

/** Rail card: how many sources answered, a dot per source, and who failed. */
export default function CoverageCard({ coverage, sources, sourcesStatus, loading, onOpen, onLens, uaeCount }) {
  const { checked, ok, failed, pending } = coverage
  const enabled = sources.filter((s) => s.enabled && !s.standby)
  const byRegion = enabled.reduce((acc, s) => ({ ...acc, [s.region]: (acc[s.region] || 0) + 1 }), {})
  const failedNames = new Set(failed.map((f) => f.name.toLowerCase()))

  return (
    <>
      <section className="nv-card nv-coverage" aria-labelledby="nv-cov-title">
        <h2 className="nv-eyebrow" id="nv-cov-title">
          <LayersIcon width={14} height={14} />
          Sources &amp; coverage
        </h2>

        {loading && checked == null ? (
          <div className="nv-skel-block" aria-hidden="true">
            <div className="nv-skel nv-skel--title" />
            <div className="nv-skel nv-skel--line" />
            <div className="nv-skel nv-skel--line nv-skel--short" />
          </div>
        ) : checked != null ? (
          <>
            <p className="nv-cov-big">
              <span className="nv-cov-num">{ok ?? '?'}</span>
              <span className="nv-cov-of"> of {checked}</span>
              <span className="nv-cov-cap"> sources answered</span>
            </p>
            {sourcesStatus === 'ready' && enabled.length > 0 && (
              <ul className="nv-dots" aria-hidden="true">
                {enabled.map((s) => {
                  const bad = s.status === 'error' || failedNames.has(s.name.toLowerCase())
                  const cls = bad ? 'error' : s.status === 'ok' ? 'ok' : 'never'
                  return <li key={s.id} className={`nv-dot nv-dot--${cls}`} title={`${s.name}: ${bad ? 'failed' : s.status === 'ok' ? 'ok' : 'not checked yet'}`} />
                })}
              </ul>
            )}
            {Object.keys(byRegion).length > 0 && (
              <p className="nv-cov-regions">
                {Object.entries(byRegion)
                  .map(([r, n]) => `${REGION_LABELS[r] || r} ${n}`)
                  .join(' · ')}
              </p>
            )}
            {failed.length > 0 && (
              <p className="nv-cov-failed">
                <strong>{failed.length} didn’t answer:</strong> {failed.slice(0, 3).map((f) => f.name).join(', ')}
                {failed.length > 3 ? ` +${failed.length - 3} more` : ''}
              </p>
            )}
            {pending.length > 0 && (
              <p className="nv-quiet">{pending.length} still loading. Reload in a few seconds to include them.</p>
            )}
          </>
        ) : (
          <p className="nv-quiet">Source status isn’t available yet.</p>
        )}

        <button type="button" className="nv-btn nv-btn--ghost nv-btn--sm nv-cov-open" onClick={onOpen}>
          View all sources
        </button>
      </section>

      {uaeCount != null && (
      <section className="nv-card nv-lenscard" aria-labelledby="nv-lens-title">
        <h2 className="nv-eyebrow nv-eyebrow--lens" id="nv-lens-title">
          UAE &amp; MENA desk
        </h2>
        <p className="nv-lenscard-text">
          Gulf and regional outlets alongside VARA, ADGM and CBUAE updates, separated from the global feed.
        </p>
        <p className="nv-lenscard-count">
          <span className="nv-cov-num">{uaeCount}</span> <span className="nv-cov-cap">{uaeCount === 1 ? 'story' : 'stories'} in this briefing</span>
        </p>
        <button type="button" className="nv-btn nv-btn--lens nv-btn--sm" onClick={onLens}>
          Show UAE &amp; MENA only
        </button>
      </section>
      )}
    </>
  )
}
