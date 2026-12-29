// Everything an agent run renders below the search box. While it runs, the live steps come first. Once it is done the answer
// does, then the tokens and stories it is about; the evidence and the steps are folded away below for whoever wants to check.

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import AgentAnswer from './AgentAnswer'
import AgentEvidence from './AgentEvidence'
import AgentIcon from './AgentIcon'
import AgentTrace, { Notices } from './AgentTrace'
import { evidenceDomId, evidenceRefs, evidenceTargets, selectEvidence } from './agentModel'
import { wordsFor } from './words'
import { flashElement } from './flash'
import { useCountdown } from './useCountdown'
import TokenResults from '../components/TokenResults'
import Icon from '../components/Icon'
import StoryCard from '../news/StoryCard'
import { storyDomId } from '../news/newsModel'
import { chainLabel } from '../components/candidate'
import '../news/news.css'
import './agent.css'

const STORIES_PREVIEW = 4

// Empty places for token checks that are running right now: one per ticker /
// address the call was given, minus the reports that arrived since it started.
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
  const title = busy ? 'Seethru is busy right now' : 'Slow down for a moment'
  const body = busy
    ? 'Other checks are using all the capacity at the moment. Nothing was lost; your question was not run.'
    : 'Seethru limits how often the AI agent can run so everyone gets a turn. Your question was not run.'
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

function StorySection({ payload, ticker, onTicker, showAll, onShowAll, words }) {
  const all = payload.stories
  const visible = ticker ? all.filter((s) => s.tickers.includes(ticker)) : all
  const shown = showAll ? visible : visible.slice(0, STORIES_PREVIEW)
  return (
    <section className="ag-news nv-root" aria-label="News found for this question">
      <div className="ag-news-head" dir={words.dir}>
        <h2 className="qp-section-title ag-news-title">
          {words.stories(all.length, new Set(all.flatMap((s) => s.outlets.filter((o) => o.counted).map((o) => o.source))).size)}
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
          {showAll ? words.fewerStories : words.moreStories(visible.length)}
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
  const words = useMemo(() => wordsFor(state.query), [state.query]) // an Arabic question gets Arabic labels too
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
    const { storyId } = evidenceTargets(state.answer?.evidence.byId[id], state)
    if (storyId) flashElement(document.getElementById(storyDomId(storyId)), { scroll: false })
  }, [flashNonce, state])

  const payload = state.storiesPayload
  const status = state.status
  const hasStories = Boolean(payload?.stories.length)
  const candidates = state.candidates
  const answerText = state.answer?.md.trim()
  const rate = status === 'error' && (state.error?.kind === 'rate_limit' || state.error?.kind === 'busy')
  const showTrace = state.hasContent || live || (status !== 'error' && status !== 'idle')
  const showAnswer = (live && !state.answer) || Boolean(answerText) || (status === 'done' && state.answer?.suggestions.length > 0)
  const noOutput = status === 'done' && !answerText && candidates.length === 0 && !hasStories
  const pendingCards = live ? pendingCandidateCount(state) : 0
  const slots = useMemo(() => [...candidates.map((c) => c.candidate), ...Array(pendingCards).fill(null)], [candidates, pendingCards])
  const trace = showTrace && !rate && <AgentTrace state={state} known={known} onEvidence={onEvidence} words={words} />

  return (
    <div className="ag-results" aria-busy={live}>
      {rate && <RateLimitNotice error={state.error} endedAt={state.endedAt} onRetry={onRetry} />}
      {status === 'error' && !rate && state.error && <ErrorNotice state={state} onRetry={onRetry} />}
      {status === 'aborted' && <CancelledNotice onRetry={onRetry} hasContent={state.hasContent} />}

      {!rate && <Notices state={state} words={words} />}
      {live && trace}

      {showAnswer && !rate && <AgentAnswer state={state} known={known} onEvidence={onEvidence} onFollowUp={onFollowUp} running={live} words={words} />}

      {state.answer?.didYouMean.length > 0 && (
        <div className="qp-suggest" role="group" aria-label="Closest matches">
          <p className="qp-suggest-label">{words.didYouMean}</p>
          <ul className="qp-suggest-list">
            {state.answer.didYouMean.map((x) => (
              <li key={`${x.chain}-${x.contract_address}`}>
                <button type="button" className="btn btn-secondary btn-sm" onClick={() => onFollowUp(x.contract_address)}>
                  {String(x.ticker || 'token').slice(0, 20)}
                  {x.name && x.name !== x.ticker ? `, ${String(x.name).slice(0, 40)}` : ''} on {chainLabel(x.chain, x.contract_address)}
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}

      {slots.length > 0 && <TokenResults slots={slots} running={live} />}

      {hasStories && (
        <StorySection
          payload={payload}
          words={words}
          ticker={ticker}
          onTicker={setTicker}
          showAll={showAll}
          onShowAll={setShowAll}
        />
      )}

      <AgentEvidence evidence={evidence} refs={refs} open={evidenceOpen} onToggle={setEvidenceOpen} words={words} />
      {!live && trace}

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
