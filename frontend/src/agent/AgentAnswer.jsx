// The agent's final answer: markdown with evidence chips, how many of its statements match their evidence (counted by
// code, never by the model, and never worded as a grade), the statements themselves, and questions to ask next.

import { useId, useState } from 'react'
import AgentMarkdown from './AgentMarkdown'
import ClaimChecks from './ClaimChecks'
import { fallbackReason, stripClaimsBlock } from './agentModel'
import Icon from '../components/Icon'

function MatchBadge({ claims, confidence, newsOnly, words }) {
  const [open, setOpen] = useState(false)
  const id = useId()
  const matched = Math.round(confidence * claims)
  return (
    <div className="ag-conf-wrap">
      <span className="ag-conf">{words.matched(matched, claims)}</span>
      <button type="button" className="ag-conf-info" aria-expanded={open} aria-controls={id} aria-label={words.matchedHelp} onClick={() => setOpen((v) => !v)}>
        <Icon name="help" size={14} />
      </button>
      <p className="ag-conf-explain" id={id} hidden={!open}>
        {words.matchedWhy}
      </p>
      {newsOnly && <p className="ag-conf-only">{words.newsOnly}</p>}
    </div>
  )
}

function Claims({ claims, known, onEvidence, words }) {
  if (claims.length === 0) return null
  return (
    <details className="ag-claims">
      <summary>
        <span>{words.statements(claims.length)}</span>
        <Icon name="chevron-down" size={14} className="ag-chev" />
      </summary>
      <ul className="ag-claim-list">
        {claims.map((c, i) => (
          <li key={i} className="ag-claim">
            <span className="ag-claim-text">{c.text}</span>
            {c.evidenceIds.length > 0 ? (
              <span className="ag-claim-ev" role="group" aria-label="Evidence for this statement">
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
              <span className="ag-claim-none">{words.noEvidence}</span>
            )}
          </li>
        ))}
      </ul>
    </details>
  )
}

const NEWS_KINDS = new Set(['news_story', 'news_summary', 'news_context'])

export default function AgentAnswer({ state, known, onEvidence, onFollowUp, running, words }) {
  const a = state.answer
  const byCode = Boolean(state.fallback) || (a && !a.byAi)
  const reason = words.dir === 'ltr' ? fallbackReason(state.fallback) : ''
  const cited = (a?.claims ?? []).flatMap((c) => c.evidenceIds).map((id) => a.evidence.byId[id]).filter(Boolean)
  const newsOnly = cited.length > 0 && cited.every((e) => NEWS_KINDS.has(e.kind))

  return (
    <section className="answer card ag-answer" dir={words.dir} aria-label={words.answer} aria-live="polite" aria-busy={running}>
      <header className="answer-head">
        <h2 className="answer-title">{words.answer}</h2>
        {a && <span className="answer-note">{byCode ? `${words.byCode}${reason && ` ${reason}.`}` : words.byAi}</span>}
      </header>

      <ClaimChecks checks={state.claimChecks} known={known} onEvidence={onEvidence} words={words} />

      {a?.md.trim() ? (
        <AgentMarkdown markdown={state.claimChecks?.length ? stripClaimsBlock(a.md) : a.md} known={known} onEvidence={onEvidence} />
      ) : (
        <div className="answer-skeleton" aria-hidden="true">
          <span className="skeleton" style={{ width: '92%', height: 14 }} />
          <span className="skeleton" style={{ width: '84%', height: 14 }} />
          <span className="skeleton" style={{ width: '58%', height: 14 }} />
        </div>
      )}

      {a?.warnings.length > 0 && (
        <ul className="answer-notes">
          {a.warnings.map((w) => (
            <li key={w}>{w}</li>
          ))}
        </ul>
      )}

      {a?.confidence != null && a.claims.length > 0 && !byCode && (
        <MatchBadge claims={a.claims.length} confidence={a.confidence} newsOnly={newsOnly} words={words} />
      )}

      {a && !a.claims.every((c) => a.md.includes(c.text.replace(/[ .]+$/, ''))) && <Claims claims={a.claims} known={known} onEvidence={onEvidence} words={words} />}

      {a && a.suggestions.length > 0 && (
        <div className="ag-follow" role="group" aria-label={words.next}>
          <span className="ag-label">{words.next}</span>
          <ul className="ag-follow-list">
            {a.suggestions.map((s) => (
              <li key={s}>
                <button type="button" className="ag-follow-btn" onClick={() => onFollowUp(s)}>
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
