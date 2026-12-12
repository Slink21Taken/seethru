import { RelTime } from './common'
import { CheckIcon, RefreshIcon } from './icons'
import { STEPS } from './useNewsBriefing'

function StepDot({ status }) {
  if (status === 'done') return <CheckIcon width={12} height={12} />
  if (status === 'failed') return <span aria-hidden="true">!</span>
  return null
}

const STATUS_TEXT = { done: 'done', running: 'in progress', failed: 'did not complete', pending: 'waiting' }

/**
 * Slim status row. While a briefing streams it shows the three pipeline
 * stages; afterwards it becomes the freshness line + refresh button, so the
 * row never changes height (no layout shift).
 */
export default function StatusBar({ state, onRefresh }) {
  const { streaming, stages, data, done, phase } = state

  if (streaming) {
    const byStep = new Map(stages.map((s) => [s.step, s]))
    const extra = stages.filter((s) => !STEPS.some((x) => x.step === s.step))
    const rows = [
      ...STEPS.map((s) => ({ ...s, ...(byStep.get(s.step) || {}), status: byStep.get(s.step)?.status || 'pending', fixed: s.label })),
      ...extra.map((s) => ({ ...s, fixed: s.step })),
    ]
    const doneCount = rows.filter((r) => r.status === 'done').length
    const running = rows.some((r) => r.status === 'running')
    const pct = Math.min(96, Math.round(((doneCount + (running ? 0.45 : 0)) / rows.length) * 100))
    return (
      <div className="nv-status nv-status--busy" role="group" aria-label="Briefing progress">
        <ol className="nv-steps">
          {rows.map((r) => (
            <li key={r.step} className={`nv-step nv-step--${r.status}`} aria-current={r.status === 'running' ? 'step' : undefined}>
              <span className="nv-step-dot">
                <StepDot status={r.status} />
              </span>
              <span className="nv-step-label">{r.status === 'running' && r.label ? r.label : r.fixed}</span>
              <span className="nv-sr-only"> ({STATUS_TEXT[r.status]})</span>
            </li>
          ))}
        </ol>
        <div className="nv-progress" aria-hidden="true">
          <span className="nv-progress-bar" style={{ width: `${Math.max(pct, 6)}%` }} />
        </div>
      </div>
    )
  }

  return (
    <div className="nv-status nv-status--idle">
      <div className="nv-status-text">
        {phase === 'error' ? (
          <span>Couldn’t load the briefing.</span>
        ) : data ? (
          <>
            <span className={`nv-live-dot${done?.ok === false ? ' nv-live-dot--warn' : ''}`} aria-hidden="true" />
            <span>
              {done?.ok === false ? 'Partial result' : 'Live'} · updated <RelTime ms={data.generatedAt} />
            </span>
            <span className="nv-status-sep" aria-hidden="true">
              ·
            </span>
            <span>
              {data.stories.length} {data.stories.length === 1 ? 'story' : 'stories'}
            </span>
          </>
        ) : null}
      </div>
      <button type="button" className="nv-btn nv-btn--ghost nv-btn--sm" onClick={onRefresh}>
        <RefreshIcon width={14} height={14} />
        Refresh
      </button>
    </div>
  )
}
