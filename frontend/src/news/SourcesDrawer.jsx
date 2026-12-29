import { useEffect, useMemo, useRef } from 'react'
import { ExtLink, RegionBadge, RelTime } from './common'
import { AlertIcon, CloseIcon } from './icons'
import { formatDuration, REGION_LABELS } from './newsModel'

const REGION_ORDER = ['uae', 'mena', 'global', 'community']
const STATUS_LABEL = { ok: 'Answered', error: 'No answer', never: 'Not asked yet', disabled: 'Not used', standby: 'In reserve' }
const KIND_LABEL = { rss: 'Feed', api: 'Data service', search: 'Search' }

function SourceRow({ s, failedNames }) {
  const failedNow = failedNames.has(s.name.toLowerCase()) || failedNames.has(s.id.toLowerCase())
  const status = !s.enabled ? 'disabled' : s.standby ? 'standby' : failedNow || s.status === 'error' ? 'error' : s.status
  return (
    <li className={`nv-src nv-src--${status}`}>
      <span className={`nv-src-dot nv-src-dot--${status}`} aria-hidden="true" />
      <div className="nv-src-main">
        <div className="nv-src-head">
          <ExtLink href={s.url} className="nv-src-name" icon={Boolean(s.url)}>
            {s.name}
          </ExtLink>
          <span className="nv-kind">{KIND_LABEL[s.kind]}</span>
          <RegionBadge region={s.region} />
        </div>
        <div className="nv-src-meta">
          <span className={`nv-src-status nv-src-status--${status}`}>{STATUS_LABEL[status]}</span>
          {s.lastOkAt != null ? (
            <span>
              last answer <RelTime ms={s.lastOkAt} />
            </span>
          ) : null}
          {s.articleCount != null && (
            <span>
              {s.articleCount} article{s.articleCount === 1 ? '' : 's'}
            </span>
          )}
        </div>
        {(status === 'error' || status === 'disabled') && s.error && <div className="nv-src-error">{s.error}</div>}
      </div>
    </li>
  )
}

/** Right-hand modal drawer built on <dialog> (focus trap, Escape and inert background come from the platform). */
export default function SourcesDrawer({ open, onClose, coverage, sources, status, error, onReload }) {
  const ref = useRef(null)

  useEffect(() => {
    const d = ref.current
    if (!d) return
    if (open && !d.open) d.showModal()
    if (!open && d.open) d.close()
  }, [open])

  const failedNames = useMemo(() => new Set(coverage.failed.flatMap((f) => [f.name.toLowerCase()])), [coverage.failed])
  const groups = useMemo(() => {
    const map = new Map(REGION_ORDER.map((r) => [r, []]))
    for (const s of sources) (map.get(s.region) || map.set(s.region, []).get(s.region)).push(s)
    const rank = (s) => (failedNames.has(s.name.toLowerCase()) || s.status === 'error' ? 0 : s.enabled ? 1 : 2)
    return [...map.entries()]
      .filter(([, list]) => list.length)
      .map(([region, list]) => [region, [...list].sort((a, b) => rank(a) - rank(b) || a.name.localeCompare(b.name))])
  }, [sources, failedNames])

  const { checked, ok } = coverage
  const pctOk = checked ? Math.round(((ok ?? 0) / checked) * 100) : 0
  const pctFail = checked ? Math.round((coverage.failed.length / checked) * 100) : 0

  return (
    <dialog
      ref={ref}
      className="nv-drawer"
      aria-labelledby="nv-drawer-title"
      onClose={onClose}
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose()
      }}
    >
      {open && (
        <div className="nv-drawer-inner">
          <header className="nv-drawer-head">
            <div>
              <h2 className="nv-drawer-title" id="nv-drawer-title">
                Sources &amp; coverage
              </h2>
              <p className="nv-quiet">
                {coverage.outlets != null && coverage.checked != null
                  ? `${coverage.checked} sources: the feeds of ${coverage.outlets} outlets, plus news searches, communities and price services.`
                  : 'Every source Seethru asks, and what happened the last time.'}
              </p>
            </div>
            <button type="button" className="nv-icon-btn" onClick={onClose} aria-label="Close sources panel">
              <CloseIcon width={18} height={18} />
            </button>
          </header>

          {checked != null && (
            <div className="nv-drawer-summary">
              <p className="nv-cov-big">
                <span className="nv-cov-num">{ok ?? '?'}</span>
                <span className="nv-cov-of"> of {checked}</span>
                <span className="nv-cov-cap"> sources answered</span>
              </p>
              <div className="nv-bar" role="img" aria-label={`${ok ?? 0} of ${checked} sources answered, ${coverage.failed.length} did not`}>
                <span className="nv-bar-ok" style={{ width: `${pctOk}%` }} />
                <span className="nv-bar-fail" style={{ width: `${pctFail}%` }} />
              </div>
              {coverage.hasStats && (
                <dl className="nv-stats">
                  {coverage.articles != null && (
                    <div>
                      <dt>Articles read</dt>
                      <dd>{coverage.articles}</dd>
                    </div>
                  )}
                  {coverage.stories != null && (
                    <div>
                      <dt>Stories</dt>
                      <dd>{coverage.stories}</dd>
                    </div>
                  )}
                  {coverage.durationMs != null && (
                    <div>
                      <dt>Took</dt>
                      <dd>{formatDuration(coverage.durationMs)}</dd>
                    </div>
                  )}
                  <div>
                    <dt>Fetched</dt>
                    <dd>{coverage.cached ? 'A moment ago' : 'Just now'}</dd>
                  </div>
                </dl>
              )}
            </div>
          )}

          {coverage.pending.length > 0 && (
            <p className="nv-quiet">
              Still loading when this briefing was built: {coverage.pending.join(', ')}. Reload in a few seconds to include them.
            </p>
          )}

          {coverage.failed.length > 0 && (
            <div className="nv-failbox" role="group" aria-label="Sources that did not answer">
              <strong>
                <AlertIcon width={14} height={14} /> {coverage.failed.length} didn’t answer this time
              </strong>
              <ul>
                {coverage.failed.map((f) => (
                  <li key={f.name}>
                    <span className="nv-failbox-name">{f.name}</span>
                    {f.error && <span className="nv-muted">: {f.error}</span>}
                  </li>
                ))}
              </ul>
              <p className="nv-quiet">The stories come from the sources that did answer, so some may be missing.</p>
            </div>
          )}

          {status === 'loading' && sources.length === 0 && (
            <div className="nv-skel-block" aria-hidden="true">
              {Array.from({ length: 6 }, (_, i) => (
                <div className="nv-skel nv-skel--row" key={i} />
              ))}
            </div>
          )}

          {status === 'error' && (
            <div className="nv-notice" role="status">
              <AlertIcon width={16} height={16} />
              <div className="nv-notice-body">
                Couldn’t load the full source list ({error}). The summary above comes from the last briefing.
              </div>
              <button type="button" className="nv-btn nv-btn--ghost nv-btn--sm" onClick={onReload}>
                Retry
              </button>
            </div>
          )}

          {groups.map(([region, list]) => (
            <section key={region} className="nv-src-group" aria-labelledby={`nv-srcgrp-${region}`}>
              <h3 className="nv-src-grouphead" id={`nv-srcgrp-${region}`}>
                {REGION_LABELS[region] || region} <span className="nv-chip-n">{list.length}</span>
              </h3>
              <ul className="nv-src-list">
                {list.map((s) => (
                  <SourceRow key={s.id} s={s} failedNames={failedNames} />
                ))}
              </ul>
            </section>
          ))}
        </div>
      )}
    </dialog>
  )
}
