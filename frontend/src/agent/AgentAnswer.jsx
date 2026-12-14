// The agent's final answer: markdown with evidence chips, a grounding badge
// computed by code ("evidence-checked", never "safe"), the claims it rests on,
// and follow-up suggestions.

import { useId, useState } from 'react'
import AgentIcon from './AgentIcon'
import AgentMarkdown from './AgentMarkdown'
import ClaimChecks from './ClaimChecks'
import { stripClaimsBlock } from './agentModel'
import Icon from '../components/Icon'

function ConfidenceBadge({ value }) {
  const [open, setOpen] = useState(false)
  const id = useId()
  const pct = Math.round(value * 100)
  return (
    <div className="ag-conf-wrap">
      <span className="ag-conf">
        <AgentIcon name="verifier" size={14} />
        <span className="ag-conf-label">Evidence-checked</span>
        <strong className="ag-conf-pct tnum">{pct}%</strong>
        <span className="ag-conf-bar" aria-hidden="true">
          <span style={{ width: `${pct}%` }} />
        </span>
      </span>
      <button
        type="button"
        className="ag-conf-info"
        aria-expanded={open}
        aria-controls={id}
        aria-label="What does evidence-checked mean?"
        onClick={() => setOpen((v) => !v)}
      >
        <Icon name="help" size={14} />
      </button>
      <p className="ag-conf-explain" id={id} hidden={!open}>
        Computed by code, not reported by the model: the share of the answer’s claims whose evidence ids exist and whose numbers appear in
        that evidence. It measures grounding, not truth, and it is never a safety rating.
        {pct < 60 && ' Fewer claims than usual could be matched to evidence, so double-check the details before relying on this.'}
      </p>
    </div>
  )
}

function Claims({ claims, known, onEvidence }) {
  if (claims.length === 0) return null
  return (
    <details className="ag-claims">
      <summary>
        <span>How this answer is grounded</span>
        <span className="ag-count tnum">{claims.length} {claims.length === 1 ? 'claim' : 'claims'}</span>
        <Icon name="chevron-down" size={14} className="ag-chev" />
      </summary>
      <ul className="ag-claim-list">
        {claims.map((c, i) => (
          <li key={i} className="ag-claim">
            <span className="ag-claim-text">{c.text}</span>
            {c.evidenceIds.length > 0 ? (
              <span className="ag-claim-ev" role="group" aria-label="Evidence for this claim">
                {c.evidenceIds.map((id) =>
                  known.has(id) ? (
                    <button key={id} type="button" className="ag-ev" onClick={() => onEvidence(id)} aria-label={`Show evidence ${id}`}>
                      {id}
                    </button>
                  ) : (
                    <span key={id} className="ag-ev ag-ev--missing" title="This evidence id was not returned">
                      {id}
                      <span className="sr-only"> (not returned)</span>
                    </span>
                  ),
                )}
              </span>
            ) : (
              <span className="ag-claim-none">no evidence cited</span>
            )}
          </li>
        ))}
      </ul>
    </details>
  )
}

export default function AgentAnswer({ state, known, onEvidence, onFollowUp, running }) {
  const a = state.answer
  const mode = state.mode
  const head =
    mode === 'fallback'
      ? { icon: 'gauge', text: 'Rule-based answer', note: 'Written by deterministic code from the verified data, without an AI model. Scores are rule-based.' }
      : mode === 'fast_lane'
        ? { icon: 'bolt', text: 'Fast lane', note: 'A single-token question answered directly from verified data. Scores are rule-based, not model output.' }
        : { icon: 'sparkle', text: 'AI agent answer', note: 'Written from the evidence listed below. Scores are rule-based, not model output.' }

  return (
    <section className="answer card ag-answer" aria-label="Agent answer" aria-live="polite" aria-busy={running}>
      <header className="answer-head">
        <span className="answer-badge">
          <AgentIcon name={head.icon} size={14} />
          {head.text}
        </span>
        <span className="answer-note">{head.note}</span>
        {a?.confidence != null && <ConfidenceBadge value={a.confidence} />}
      </header>

      <ClaimChecks checks={state.claimChecks} known={known} onEvidence={onEvidence} query={state.query} />

      {a?.md.trim() ? (
        <AgentMarkdown markdown={state.claimChecks?.length ? stripClaimsBlock(a.md) : a.md} known={known} onEvidence={onEvidence} />
      ) : (
        <div className="answer-skeleton" aria-hidden="true">
          <span className="skeleton" style={{ width: '92%', height: 14 }} />
          <span className="skeleton" style={{ width: '84%', height: 14 }} />
          <span className="skeleton" style={{ width: '58%', height: 14 }} />
        </div>
      )}

      {a && <Claims claims={a.claims} known={known} onEvidence={onEvidence} />}

      {a && a.suggestions.length > 0 && (
        <div className="ag-follow" role="group" aria-label="Suggested follow-up questions">
          <span className="ag-label">Ask next</span>
          <ul className="ag-follow-list">
            {a.suggestions.map((s) => (
              <li key={s}>
                <button type="button" className="ag-follow-btn" onClick={() => onFollowUp(s)}>
                  <AgentIcon name="reply" size={14} />
                  <span className="ag-follow-text" dir="auto">{s}</span>
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  )
}
