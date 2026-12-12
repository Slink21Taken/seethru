// Live agent trace: what the agent decided, which tools it called, what each
// returned, and what it is allowed to cite. Every row is driven by a REAL
// `agent_step` event (see agentModel.js); nothing here is a timed animation.
//
// Trust rules the markup enforces:
//   - `why` is the MODEL's stated reason: shown quoted and labelled as such.
//   - `summary` / numbers / scores are computed by code: shown as "Result".
//   - Status is never colour-only: every state has its own icon shape and a
//     text label (visible for failures, screen-reader text for the rest).
//
// Props
//   state       the agentReducer state
//   known       Set of evidence ids whose details are available (after `done`)
//   onEvidence  (id) => void   highlight that evidence row
//   defaultOpen force the initial open state (tests / screenshots)

import { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react'
import AgentIcon from './AgentIcon'
import Icon from '../components/Icon'
import { copyText } from './clipboard'
import { elapsedSeconds, fallbackNotice, groupTimeline, itemTitle, selectActivity, selectMeters, selectSummary, traceToJson } from './agentModel'
import { useTicker } from './useTicker'
import './agent.css'

const STATUS_TEXT = { running: 'running', ok: 'done', error: 'failed', skipped: 'skipped', stopped: 'stopped', unknown: 'status not reported' }
const MODE_META = {
  agent: { label: 'Agent', icon: 'sparkle' },
  fast_lane: { label: 'Fast lane', icon: 'bolt' },
  fallback: { label: 'Rule-based fallback', icon: 'gauge' },
}

const fmtMs = (ms) => (ms == null ? '' : ms < 1000 ? `${Math.round(ms)} ms` : `${(ms / 1000).toFixed(1)} s`)
const fmtAge = (s) => (s < 90 ? `${Math.round(s)} s` : `${Math.round(s / 60)} min`)
const fmtSecs = (s) => (s == null ? '' : `${s.toFixed(1)} s`)
const fmtNum = (n) => Math.round(n).toLocaleString('en-US')

function StatusMark({ status }) {
  const icon = { ok: 'check', error: 'close', skipped: 'minus', stopped: 'stop', unknown: 'dot', partial: 'alert' }[status]
  return (
    <span className={`ag-mark ag-mark--${status}`} aria-hidden="true">
      {status === 'running' ? <span className="spinner" /> : <AgentIcon name={icon} size={status === 'stopped' ? 12 : 13} strokeWidth={2.4} />}
    </span>
  )
}

function ArgChips({ args }) {
  const groups = useMemo(() => {
    const out = []
    for (const a of args) {
      const g = out.find((x) => x.key === a.key)
      if (g) g.values.push(a.text)
      else out.push({ key: a.key, values: [a.text] })
    }
    return out
  }, [args])
  if (groups.length === 0) return null
  return (
    <ul className="ag-args" aria-label="Arguments">
      {groups.map((g) => (
        <li key={g.key} className="ag-arg">
          <span className="ag-arg-k">{g.key}</span>
          {g.values.map((v, i) => (
            <span key={`${v}-${i}`} className="ag-chip">
              {v}
            </span>
          ))}
        </li>
      ))}
    </ul>
  )
}

function WhyQuote({ text }) {
  return (
    <figure className="ag-why">
      <figcaption className="ag-label">
        <AgentIcon name="quote" size={12} />
        Model’s stated reason
      </figcaption>
      <blockquote className="ag-why-text">“{text}”</blockquote>
    </figure>
  )
}

function Subcalls({ subcalls }) {
  if (subcalls.length === 0) return null
  return (
    <ul className="ag-subs" aria-label="Data sources queried">
      {subcalls.map((s, i) => {
        const icon = { ok: 'check', error: 'close', skipped: 'minus' }[s.status] ?? 'dot'
        return (
          <li key={`${s.tool}-${i}`} className={`ag-sub ag-sub--${s.status}`}>
            <AgentIcon name={icon} size={11} strokeWidth={2.6} />
            <span className="ag-sub-name">
              {s.tool}
              {s.target && <span className="ag-sub-target"> · {s.target}</span>}
            </span>
            {s.ms != null && <span className="ag-sub-ms tnum">{fmtMs(s.ms)}</span>}
            <span className="sr-only">{s.status === 'ok' ? 'succeeded' : s.status === 'error' ? 'failed' : s.status}</span>
          </li>
        )
      })}
    </ul>
  )
}

function EvidenceChips({ ids, known, onEvidence }) {
  if (ids.length === 0) return null
  return (
    <ul className="ag-evs" aria-label="Evidence">
      {ids.map((id) => {
        const active = known.has(id)
        return (
          <li key={id}>
            <button
              type="button"
              className="ag-ev"
              disabled={!active}
              onClick={() => onEvidence(id)}
              title={active ? `Show evidence ${id}` : 'Evidence details arrive when the run finishes'}
              aria-label={active ? `Show evidence ${id}` : `Evidence ${id} (details arrive when the run finishes)`}
            >
              {id}
            </button>
          </li>
        )
      })}
    </ul>
  )
}

function StepRow({ item, live, known, onEvidence }) {
  const status = item.status === 'running' && !live ? 'stopped' : item.status
  const title = itemTitle(item)
  const isTool = item.kind === 'call'
  const showStatusText = status !== 'ok'
  return (
    <li className={`ag-step ag-step--${status} ag-step--${item.kind}`}>
      <StatusMark status={status} />
      <div className="ag-step-body">
        <div className="ag-step-top">
          <span className="ag-step-title">
            {isTool ? <code className="ag-tool">{title}</code> : title}
            {showStatusText ? (
              <span className="ag-status-text"> · {STATUS_TEXT[status]}</span>
            ) : (
              <span className="sr-only">: {STATUS_TEXT[status]}</span>
            )}
          </span>
          <span className="ag-step-meta tnum">
            {item.attempts > 1 && <span className="ag-attempts">{item.attempts} attempts</span>}
            {item.ms != null && (
              <span className="ag-lat">
                <AgentIcon name="timer" size={12} />
                {fmtMs(item.ms)}
              </span>
            )}
          </span>
        </div>
        <ArgChips args={item.args} />
        {item.why && <WhyQuote text={item.why} />}
        {item.summary && item.kind !== 'stage' && (
          <p className="ag-result">
            {item.phase !== 'plan' && <span className="ag-label ag-label--code">Result</span>}
            {item.summary}
          </p>
        )}
        {item.model && item.phase === 'plan' && <p className="ag-model">model {item.model}</p>}
        <Subcalls subcalls={item.subcalls} />
        <EvidenceChips ids={item.evidence} known={known} onEvidence={onEvidence} />
      </div>
    </li>
  )
}

function Meters({ meters }) {
  if (meters.length === 0) return null
  return (
    <ul className="ag-meters" aria-label="Run budget">
      {meters.map((m) => {
        const seconds = m.unit === 's'
        const used = seconds ? m.used.toFixed(1) : fmtNum(m.used)
        const max = m.max != null ? (seconds ? Math.round(m.max) : fmtNum(m.max)) : null
        return (
          <li key={m.id} className={`ag-meter${m.near ? ' ag-meter--near' : ''}`}>
            <div className="ag-meter-top">
              <span className="ag-meter-label">{m.label}</span>
              <span className="ag-meter-val tnum">
                {used}
                {max != null && <span className="ag-meter-max"> / {max}</span>}
              </span>
            </div>
            {m.pct != null && (
              <div
                className="ag-meter-bar"
                role="meter"
                aria-label={`${m.label} used`}
                aria-valuemin={0}
                aria-valuemax={m.max}
                aria-valuenow={Math.min(m.used, m.max)}
                aria-valuetext={`${used} of ${max}${m.near ? ', near the limit' : ''}`}
              >
                <span style={{ width: `${m.pct}%` }} />
              </div>
            )}
            {m.near && <span className="ag-meter-note">near limit</span>}
          </li>
        )
      })}
    </ul>
  )
}

/** Banners that must stay visible even when the step list is collapsed. */
function Notices({ state }) {
  const budgetNote = state.budgetHit
  const notice = fallbackNotice(state.fallback, state.mode)
  return (
    <div className="ag-notices">
      {notice && (
        <div className="banner banner--info ag-notice ag-notice--fallback" role="note">
          <AgentIcon name="gauge" size={18} />
          <div className="banner-body">
            <span className="banner-title">{notice.title}</span>
            {notice.body}
            {notice.reason && <span className="ag-notice-reason"> Reason given: {notice.reason}.</span>}
          </div>
        </div>
      )}
      {state.answer?.cached && (
        <div className="banner banner--neutral ag-notice ag-notice--cached" role="note">
          <AgentIcon name="timer" size={18} />
          <div className="banner-body">
            <span className="banner-title">Replayed from cache</span>
            This exact question was answered recently{state.answer.cacheAgeS != null ? ` (${fmtAge(state.answer.cacheAgeS)} ago)` : ''}, so no new AI or data calls were made.
          </div>
        </div>
      )}
      {(state.partial || (budgetNote && state.status === 'running')) && (
        <div className="banner banner--warn ag-notice ag-notice--partial" role="note">
          <Icon name="alert" />
          <div className="banner-body">
            <span className="banner-title">{state.partial ? 'Partial result' : 'Budget limit reached'}</span>
            {state.partial
              ? 'The agent ran out of budget (steps, tool calls, tokens or time) before every check finished, so this answer may be incomplete. Everything shown is still backed by the evidence listed.'
              : `${budgetNote}. Finishing with what has been gathered so far.`}
          </div>
        </div>
      )}
      {state.errors.length > 0 && state.status !== 'error' && (
        <div className="banner banner--warn ag-notice ag-notice--errors" role="note">
          <Icon name="alert" />
          <div className="banner-body">
            <span className="banner-title">{state.errors.length === 1 ? 'A step reported a problem' : `${state.errors.length} steps reported problems`}</span>
            The run continued without it.
            <ul className="ag-notice-list">
              {state.errors.slice(0, 3).map((e, i) => (
                <li key={i}>{e.message}</li>
              ))}
            </ul>
          </div>
        </div>
      )}
    </div>
  )
}

export default function AgentTrace({ state, known, onEvidence, defaultOpen = null }) {
  const bodyId = useId()
  const live = state.status === 'running'
  const now = useTicker(live, 250)
  const [userOpen, setUserOpen] = useState(defaultOpen)
  const [copied, setCopied] = useState(false)
  const copyTimer = useRef(null)
  const open = userOpen ?? (live || (state.status === 'error' && state.hasContent))

  useEffect(() => () => clearTimeout(copyTimer.current), [])

  const summary = selectSummary(state, now)
  const meters = selectMeters(state, now)
  const groups = useMemo(() => groupTimeline(state.timeline), [state.timeline])
  const activity = selectActivity(state)
  const seconds = elapsedSeconds(state, now)
  const mode = MODE_META[state.mode] ?? (live ? null : MODE_META.agent)
  const finished = state.status === 'done'
  const stopped = state.status === 'error' || state.status === 'aborted'

  const copyTrace = useCallback(async () => {
    const ok = await copyText(JSON.stringify(traceToJson(state), null, 2))
    setCopied(ok ? 'yes' : 'fail')
    clearTimeout(copyTimer.current)
    copyTimer.current = setTimeout(() => setCopied(false), 2200)
  }, [state])

  const announce = live
    ? `${activity || 'Working'}. ${summary.steps} steps so far.`
    : finished
      ? `Agent finished: ${summary.line}.`
      : stopped
        ? 'Agent stopped before finishing.'
        : ''

  const headMark = live ? 'running' : finished ? (state.partial ? 'partial' : 'ok') : stopped ? 'error' : 'unknown'

  return (
    <section className={`ag-trace${live ? ' ag-trace--live' : ''}${finished ? ' ag-trace--done' : ''}${open ? ' ag-trace--open' : ''}`} aria-label="Agent trace">
      <header className="ag-head">
        <button
          type="button"
          className="ag-head-main"
          aria-expanded={open}
          aria-controls={bodyId}
          onClick={() => setUserOpen(!open)}
        >
          <StatusMark status={headMark} />
          <span className="ag-head-text">
            <span className="ag-eyebrow">Agent trace</span>
            <span className="ag-head-title">
              {live ? (
                <>
                  {activity || 'Starting the agent'}
                  <span className="ag-dots" aria-hidden="true">…</span>
                </>
              ) : stopped ? (
                <>
                  {state.status === 'aborted' ? 'Cancelled' : 'Stopped before finishing'}
                  <span className="ag-head-sub"> · {summary.line}</span>
                </>
              ) : (
                <span className="tnum">{summary.line}</span>
              )}
            </span>
          </span>
          <span className="ag-head-end">
            {mode && (
              <span className={`ag-pill ag-pill--${state.mode ?? 'agent'}`}>
                <AgentIcon name={mode.icon} size={12} />
                {mode.label}
              </span>
            )}
            {state.partial && <span className="ag-pill ag-pill--partial">Partial</span>}
            {live && seconds != null && <span className="ag-clock tnum">{fmtSecs(seconds)}</span>}
            <span className="ag-toggle-text">{open ? 'Hide steps' : 'Show steps'}</span>
            <Icon name="chevron-down" size={16} className="ag-chev" />
          </span>
        </button>
        <button
          type="button"
          className="btn btn-ghost btn-sm ag-copy"
          onClick={copyTrace}
          disabled={state.timeline.length === 0}
          aria-label="Copy trace as JSON"
          title="Copy trace as JSON"
        >
          <Icon name={copied === 'yes' ? 'check' : 'copy'} size={14} />
          <span className="ag-copy-text">{copied === 'yes' ? 'Copied' : copied === 'fail' ? 'Copy failed' : 'Copy trace as JSON'}</span>
        </button>
      </header>

      <Notices state={state} />

      <div className="ag-body" id={bodyId} hidden={!open}>
        <Meters meters={meters} />
        {groups.length === 0 ? (
          <p className="ag-empty">Waiting for the agent’s first step…</p>
        ) : (
          <ol className="ag-groups">
            {groups.map((g) => (
              <li key={`${g.role}-${g.items[0].id}`} className={`ag-group ag-group--${g.role}${g.known ? '' : ' ag-group--unknown'}`}>
                <div className="ag-group-head">
                  <span className="ag-role-icon" aria-hidden="true">
                    <AgentIcon name={g.known ? g.role : 'agent'} size={13} />
                  </span>
                  <span className="ag-role">{g.label}</span>
                  <span className="ag-role-blurb">{g.blurb}</span>
                </div>
                <ol className="ag-steps" aria-label={`${g.label} steps`}>
                  {g.items.map((item) => (
                    <StepRow key={item.id} item={item} live={live} known={known} onEvidence={onEvidence} />
                  ))}
                </ol>
              </li>
            ))}
          </ol>
        )}
        <p className="ag-legend">
          <AgentIcon name="info" size={13} />
          Quoted text is the model’s own stated reason, not a fact. Results, numbers and scores are computed by code.
        </p>
      </div>

      <p className="sr-only" role="status" aria-live="polite">
        {announce}
        {copied === 'yes' ? ' Trace copied as JSON.' : ''}
      </p>
    </section>
  )
}
