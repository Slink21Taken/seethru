// Live pipeline tracker. Every state shown here is driven by a REAL SSE event
// (stage / candidate / done / error from app.py's _stream_pipeline) - nothing
// is a timed or fake animation.
//
// The backend emits stage events with status "running" | "done", but it only
// emits an explicit "done" for some steps (orchestrate never gets one). So a
// step is also treated as done as soon as a LATER step has started.
//
// Props
//   stages           latest event per step: [{ step, status, label, index?, total? }]
//   candidateEvents  [{ index, total, label, candidate }]
//   running          stream is open
//   finished         "done" event received
//   failed           stream ended with an error
//   startedAt/endedAt  ms timestamps (for the elapsed readout)

import { useEffect, useState } from 'react'
import Icon from './Icon'
import { riskBand, riskTextVar } from './riskBand'
import './query.css'

const STEPS = [
  { step: 'retrieve', title: 'Retrieve', idle: 'Find candidates for your query' },
  { step: 'orchestrate', title: 'Verify', idle: 'Check market and on-chain sources' },
  { step: 'synthesize', title: 'Summarize', idle: 'Write the AI summary with sources' },
]

function useElapsed(running, startedAt, endedAt) {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    if (!running) return undefined
    const id = setInterval(() => setNow(Date.now()), 200)
    return () => clearInterval(id)
  }, [running])
  if (!startedAt) return null
  return Math.max(0, ((endedAt ?? now) - startedAt) / 1000)
}

function stepStates({ stages, finished, failed }) {
  const seen = Object.fromEntries(stages.map((s) => [s.step, s]))
  const lastSeenIdx = STEPS.reduce((acc, s, i) => (seen[s.step] ? i : acc), -1)
  return STEPS.map((s, i) => {
    const ev = seen[s.step]
    let state = 'pending'
    if (finished || i < lastSeenIdx) state = 'done'
    else if (ev) state = ev.status === 'done' ? 'done' : failed ? 'error' : 'running'
    return { ...s, ev, state }
  })
}

function StepMark({ state }) {
  if (state === 'done') {
    return (
      <span className="trace-mark trace-mark--done" aria-hidden="true">
        <Icon name="check" size={13} strokeWidth={2.6} />
      </span>
    )
  }
  if (state === 'running') return <span className="trace-mark trace-mark--running" aria-hidden="true"><span className="spinner" /></span>
  if (state === 'error') {
    return (
      <span className="trace-mark trace-mark--error" aria-hidden="true">
        <Icon name="close" size={13} strokeWidth={2.6} />
      </span>
    )
  }
  return <span className="trace-mark trace-mark--pending" aria-hidden="true" />
}

const STATE_TEXT = { done: 'complete', running: 'in progress', error: 'failed', pending: 'waiting' }

export default function ProcessTrace({ stages, candidateEvents, running, finished, failed, startedAt, endedAt }) {
  const elapsed = useElapsed(running, startedAt, endedAt)
  const steps = stepStates({ stages, finished, failed })
  const active = steps.find((s) => s.state === 'running')
  const orch = stages.find((s) => s.step === 'orchestrate')
  const total = orch?.total ?? candidateEvents[0]?.total ?? null
  const checked = candidateEvents.length
  const pct = total ? Math.min(100, Math.round((checked / total) * 100)) : 0

  const headline = finished
    ? 'Verification complete'
    : failed
      ? 'Stopped before finishing'
      : active?.ev?.label || 'Starting…'

  return (
    <section
      className={`trace ${running ? 'trace--live' : ''} ${finished ? 'trace--done' : ''}`}
      aria-label="Verification progress"
    >
      <header className="trace-head">
        <span className="trace-title">{headline}</span>
        {elapsed != null && <span className="trace-time tnum">{elapsed.toFixed(1)}s</span>}
      </header>
      <ol className="trace-steps">
        {steps.map((s) => (
          <li key={s.step} className={`trace-step trace-step--${s.state}`}>
            <StepMark state={s.state} />
            <div className="trace-step-body">
              <span className="trace-step-title">
                {s.title}
                <span className="sr-only">: {STATE_TEXT[s.state]}</span>
              </span>
              <span className="trace-step-detail">
                {s.state === 'pending' ? s.idle : s.ev?.label || s.idle}
              </span>
              {s.step === 'orchestrate' && total > 0 && s.state !== 'pending' && (
                <div className="trace-progress">
                  <div
                    className="trace-progress-bar"
                    role="progressbar"
                    aria-label="Candidates verified"
                    aria-valuemin={0}
                    aria-valuemax={total}
                    aria-valuenow={checked}
                  >
                    <span style={{ width: `${s.state === 'done' ? 100 : pct}%` }} />
                  </div>
                  <span className="trace-progress-count tnum">
                    {checked} of {total}
                  </span>
                </div>
              )}
              {s.step === 'orchestrate' && candidateEvents.length > 0 && (
                <ul className="trace-found" aria-label="Candidates checked so far">
                  {candidateEvents.map((c, i) => {
                    // an unverified candidate (no source returned data) has no meaningful score
                    const unverified = c.candidate?.score?.data_completeness === 'none'
                    const score = unverified ? null : c.candidate?.score?.risk_score
                    const band = riskBand(score)
                    return (
                      <li key={i} className="trace-found-item">
                        <span className="trace-found-label">{c.label}</span>
                        <span className="trace-found-score tnum" style={{ color: riskTextVar(band) }}>
                          {score ?? '—'}
                        </span>
                      </li>
                    )
                  })}
                </ul>
              )}
            </div>
          </li>
        ))}
      </ol>
      <p className="sr-only" role="status" aria-live="polite">
        {finished ? 'Verification complete' : failed ? 'Verification stopped' : active?.ev?.label ?? ''}
      </p>
    </section>
  )
}
