// Everything an agent run renders below the search box: the live trace, notices
// for rate limits / connection loss / cancellation, the answer, the evidence it
// cites, the candidate cards and the news stories the tools returned. Existing
// components are reused as they are (CandidateCard, StoryCard, BriefingPanel).

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import AgentAnswer from './AgentAnswer'
import AgentEvidence from './AgentEvidence'
import AgentIcon from './AgentIcon'
import AgentTrace from './AgentTrace'
import { evidenceDomId, evidenceRefs, evidenceTargets, selectEvidence } from './agentModel'
import { flashElement } from './flash'
import { useCountdown } from './useCountdown'
import CandidateCard from '../components/CandidateCard'
import CandidateSkeleton from '../components/CandidateSkeleton'
import Icon from '../components/Icon'
import { pluralize } from '../components/format'
import BriefingPanel from '../news/BriefingPanel'
import StoryCard from '../news/StoryCard'
import { storyDomId } from '../news/newsModel'
import '../news/news.css'
import './agent.css'

const STORIES_PREVIEW = 4
const noop = () => {}

// Skeleton cards for token checks that are running right now: one per ticker /
// address the call was given, minus the cards that arrived since it started.
function pendingCandidateCount(state) {
  let pending = 0
  for (const item of state.timeline) {
    if (item.kind !== 'call' || item.status !== 'running') continue
    if (item.tool !== 'check_token' && item.tool !== 'compare_tokens') continue
    const asked = Math.max(1, item.args.filter((a) => a.key === 'queries' || a.key === 'query' || a.key === 'a' || a.key === 'b').length)
    const arrived = state.candidates.filter((c) => c.afterSeq >= (item.seq ?? 0)).length
    pending += Math.max(0, asked - arrived)
  }
  return Math.min(3, pending)
}

function RateLimitNotice({ error, endedAt, onRetry }) {
  const deadline = error.retryAfter != null && endedAt != null ? endedAt + error.retryAfter * 1000 : null
  const remaining = useCountdown(deadline)
  const waiting = deadline != null && remaining > 0
  const busy = error.kind === 'busy'
  const title = busy ? 'Sentinel is busy right now' : 'Slow down for a moment'
  const body = busy
    ? 'Other checks are using all the capacity at the moment. Nothing was lost; your question was not run.'
    : 'Sentinel limits how often the AI agent can run so everyone gets a turn. Your question was not run.'
  return (
    <div className="banner banner--warn ag-limit" role="status">
      <AgentIcon name="timer" size={18} />
      <div className="banner-body">
        <span className="banner-title">{title}</span>
        {body}
        {error.detail && error.detail !== error.message && <span className="ag-notice-reason"> {error.detail}</span>}
        <span className="ag-countdown" aria-hidden="true">
          {error.retryAfter == null ? ' Please try again shortly.' : waiting ? (
            <>
              {' '}Try again in <strong className="tnum">{remaining} s</strong>.
            </>
          ) : ' You can try again now.'}
        </span>
        <span className="sr-only">
          {error.retryAfter == null ? 'Please try again shortly.' : `Try again in ${error.retryAfter} seconds.`}
        </span>
      </div>
      <button type="button" className="btn btn-secondary btn-sm" onClick={onRetry} disabled={waiting}>
        <Icon name="refresh" size={14} />
        {waiting ? `Try again in ${remaining} s` : 'Try again'}
      </button>
    </div>
  )
}

function ErrorNotice({ state, onRetry }) {
  const { error, interrupted } = state
  const connection = error.kind === 'connection'
  return (
    <div className="banner banner--error ag-error" role="alert">
      <Icon name="alert" />
      <div className="banner-body">
        <span className="banner-title">{connection ? 'Connection lost' : 'The check did not finish'}</span>
        {error.message}
        {interrupted && ' What arrived before it stopped is shown below and may be incomplete.'}
      </div>
      <button type="button" className="btn btn-secondary btn-sm" onClick={onRetry}>
        <Icon name="refresh" size={14} />
        Try again
      </button>
    </div>
  )
}

function CancelledNotice({ onRetry, hasContent }) {
  return (
    <div className="banner banner--neutral ag-cancelled" role="status">
      <Icon name="info" />
      <div className="banner-body">
        <span className="banner-title">Cancelled</span>
        You stopped this run before it finished.{hasContent ? ' What it gathered so far is shown below.' : ''}
      </div>
      <button type="button" className="btn btn-secondary btn-sm" onClick={onRetry}>
        <Icon name="refresh" size={14} />
        Run again
      </button>
    </div>
  )
}

function StorySection({ payload, briefing, onCite, ticker, onTicker, showAll, onShowAll }) {
  const all = payload.stories
  const visible = ticker ? all.filter((s) => s.tickers.includes(ticker)) : all
  const shown = showAll ? visible : visible.slice(0, STORIES_PREVIEW)
  return (
    <section className="ag-news nv-root" aria-label="News the agent found">
      {briefing && (
        <BriefingPanel
          state={{ briefing, briefingState: 'ready', briefingMessage: '', refreshing: false }}
          stories={all}
          query=""
          hours={payload.windowHours}
          onCite={onCite}
          onRetry={noop}
          announce={noop}
        />
      )}
      <div className="ag-news-head">
        <h2 className="qp-section-title ag-news-title">
          {pluralize(all.length, 'story', 'stories')} from {pluralize(new Set(all.flatMap((s) => s.outlets.map((o) => o.sourceId))).size, 'outlet')}
        </h2>
        {ticker && (
          <button type="button" className="nv-tag ag-news-tag" onClick={() => onTicker('')} aria-label={`Remove ticker filter: ${ticker}`}>
            ${ticker}
            <Icon name="close" size={12} />
          </button>
        )}
      </div>
      <div className="nv-feed">
        {shown.map((s) => (
          <StoryCard key={s.id} story={s} onTickerClick={onTicker} activeTicker={ticker} />
        ))}
      </div>
      {visible.length > STORIES_PREVIEW && (
        <button type="button" className="btn btn-secondary btn-sm ag-more" onClick={() => onShowAll(!showAll)} aria-expanded={showAll}>
          {showAll ? 'Show fewer stories' : `Show all ${visible.length} stories`}
        </button>
      )}
    </section>
  )
}

export default function AgentResults({ state, onFollowUp, onRetry, zeroText }) {
  const live = state.status === 'running'
  const evidence = useMemo(() => selectEvidence(state), [state])
  const refs = useMemo(() => evidenceRefs(state), [state])
  const known = useMemo(() => new Set(evidence.map((e) => e.id)), [evidence])
  const [evidenceOpen, setEvidenceOpen] = useState(false)
  const [ticker, setTicker] = useState('')
  const [showAll, setShowAll] = useState(false)
  const pendingFlash = useRef(null)
  const [flashNonce, setFlashNonce] = useState(0)

  // Evidence chips: open the list, then highlight the row and whatever it backs.
  const onEvidence = useCallback(
    (id) => {
      pendingFlash.current = id
      setEvidenceOpen(true)
      setFlashNonce((n) => n + 1)
    },
    [],
  )
  useEffect(() => {
    const id = pendingFlash.current
    if (!id) return
    pendingFlash.current = null
    flashElement(document.getElementById(evidenceDomId(id)), { focus: true })
    const { storyId, candidateKey } = evidenceTargets(state.answer?.evidence.byId[id], state)
    if (storyId) flashElement(document.getElementById(storyDomId(storyId)), { scroll: false })
    if (candidateKey) flashElement(document.getElementById(`ag-cand-${candidateKey}`.replace(/[^A-Za-z0-9_-]/g, '_')), { scroll: false })
  }, [flashNonce, state])

  const payload = state.storiesPayload
  const focusStory = useCallback(
    (id) => {
      setShowAll(true)
      setTicker('')
      requestAnimationFrame(() => flashElement(document.getElementById(storyDomId(id)), { focus: true }))
    },
    [],
  )

  const status = state.status
  const hasStories = Boolean(payload?.stories.length)
  const candidates = state.candidates
  const answerText = state.answer?.md.trim()
  const rate = status === 'error' && (state.error?.kind === 'rate_limit' || state.error?.kind === 'busy')
  const showTrace = state.hasContent || live || (status !== 'error' && status !== 'idle')
  const showAnswer = (live && !state.answer) || Boolean(answerText) || (status === 'done' && state.answer?.suggestions.length > 0)
  const noOutput = status === 'done' && !answerText && candidates.length === 0 && !hasStories
  const incomplete = candidates.some((c) => c.candidate?.score?.data_completeness && c.candidate.score.data_completeness !== 'complete')
  const pendingCards = live ? pendingCandidateCount(state) : 0

  return (
    <div className="ag-results" aria-busy={live}>
      {rate && <RateLimitNotice error={state.error} endedAt={state.endedAt} onRetry={onRetry} />}
      {status === 'error' && !rate && state.error && <ErrorNotice state={state} onRetry={onRetry} />}
      {status === 'aborted' && <CancelledNotice onRetry={onRetry} hasContent={state.hasContent} />}

      {showTrace && !rate && <AgentTrace state={state} known={known} onEvidence={onEvidence} />}

      {showAnswer && !rate && <AgentAnswer state={state} known={known} onEvidence={onEvidence} onFollowUp={onFollowUp} running={live} />}

      {state.answer?.warnings.length > 0 && (
        <div className="qp-stack">
          {state.answer.warnings.map((w, i) => (
            <div key={i} className="banner banner--warn">
              <Icon name="alert" />
              <div className="banner-body">{w}</div>
            </div>
          ))}
        </div>
      )}

      {state.answer?.didYouMean.length > 0 && (
        <div className="qp-suggest" role="group" aria-label="Closest matches">
          <p className="qp-suggest-label text-label text-tertiary">Did you mean</p>
          <ul className="qp-suggest-list">
            {state.answer.didYouMean.map((x) => (
              <li key={`${x.chain}-${x.contract_address}`}>
                <button type="button" className="btn btn-secondary btn-sm" onClick={() => onFollowUp(x.contract_address)}>
                  {String(x.ticker || 'token').slice(0, 20)}
                  {x.name && x.name !== x.ticker ? ` · ${String(x.name).slice(0, 40)}` : ''} · {String(x.chain ?? '').slice(0, 20)}
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}

      <AgentEvidence evidence={evidence} refs={refs} open={evidenceOpen} onToggle={setEvidenceOpen} />

      {incomplete && status === 'done' && (
        <div className="banner banner--info">
          <Icon name="info" />
          <div className="banner-body">
            <span className="banner-title">Partial picture</span>
            Some checks could not run for this result. Treat unverified or partially verified scores as incomplete, not as a clean bill of health.
          </div>
        </div>
      )}

      {(candidates.length > 0 || pendingCards > 0) && (
        <div className="qp-candidates">
          <h2 className="qp-section-title">{candidates.length > 0 ? `${pluralize(candidates.length, 'candidate')} checked` : 'Checking candidates'}</h2>
          <div className="card-grid">
            {candidates.map((c) => (
              <div key={c.key} className="ag-cand" id={`ag-cand-${c.key}`.replace(/[^A-Za-z0-9_-]/g, '_')}>
                <CandidateCard candidate={c.candidate} />
              </div>
            ))}
            {Array.from({ length: pendingCards }, (_, i) => (
              <CandidateSkeleton key={`sk-${i}`} />
            ))}
          </div>
        </div>
      )}

      {hasStories && (
        <StorySection
          payload={payload}
          briefing={state.briefing}
          onCite={focusStory}
          ticker={ticker}
          onTicker={setTicker}
          showAll={showAll}
          onShowAll={setShowAll}
        />
      )}

      {noOutput && (
        <div className="zero-result">
          <Icon name="search" size={28} />
          <p className="zero-result-title">Nothing to verify</p>
          <p className="zero-result-text">{zeroText}</p>
        </div>
      )}
    </div>
  )
}
