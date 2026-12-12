import { useState, useRef, useCallback, useEffect, useId, useMemo } from 'react'
import { streamQuery } from '../api'
import AgentResults from '../agent/AgentResults'
import FollowUpContext from '../agent/FollowUpContext'
import { buildAgentRequest, describeContext } from '../agent/conversationModel'
import { useAgentCaps } from '../agent/useAgentCaps'
import { useAgentRun } from '../agent/useAgentRun'
import { useConversation } from '../agent/useConversation'
import ProcessTrace from './ProcessTrace'
import CandidateCard from './CandidateCard'
import CandidateSkeleton from './CandidateSkeleton'
import HeroPreview from './HeroPreview'
import Prose from './Prose'
import Icon from './Icon'
import { pluralize } from './format'
import './query.css'

// Real example inputs. The address is Bonk's Solana mint; tickers resolve via
// DexScreener search. None of the copy promises safety, only verification.
const MODE_COPY = {
  token: {
    eyebrow: 'Token verification',
    heading: (
      <>
        Verify a token <em>before</em> you trust the call.
      </>
    ),
    lede:
      'Paste a contract address (Solana or an EVM chain such as Ethereum, Base or BNB Chain), a DexScreener link or a ticker. Sentinel cross-checks liquidity, mint and freeze authority, pair history and sell pressure across independent sources, then scores risk with transparent rules. Every finding shows where it came from.',
    placeholder: 'Contract address, link or ticker, e.g. BONK',
    action: 'Verify',
    working: 'Verifying…',
    examples: [
      {
        icon: 'coins',
        title: 'Contract address',
        hint: 'Bonk on Solana · DezXAZ8z…',
        text: 'DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263',
      },
      { icon: 'search', title: 'Ticker lookup', hint: '$WIF, found via DexScreener', text: 'WIF' },
      {
        icon: 'chat',
        title: 'Plain language',
        hint: '“what do you know about POPCAT”',
        text: 'what do you know about POPCAT',
      },
    ],
    zero: 'No token matched that input. Try the full contract address, or the exact ticker. Sentinel will not guess.',
    help: 'Tip: paste the full contract address to check one exact token. Tickers are shared by many clones.',
  },
  general: {
    eyebrow: 'Ask Sentinel',
    heading: (
      <>
        Ask about crypto, <em>with sources</em> for every answer.
      </>
    ),
    lede:
      'Ask in plain language. Sentinel works out whether you need news, a token check or both, verifies what it finds against market and on-chain data, and cites the outlets and sources behind each claim.',
    placeholder: 'Ask about a token, address or story',
    action: 'Ask',
    working: 'Working…',
    examples: [
      {
        icon: 'coins',
        title: 'Verify a contract',
        hint: 'Bonk on Solana · DezXAZ8z…',
        text: 'Verify DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263',
      },
      { icon: 'newspaper', title: 'Follow a story', hint: 'Cross-checked across outlets', text: 'What is the latest on the Bitcoin ETF?' },
      { icon: 'search', title: 'Check a ticker', hint: '$PEPE, every same-ticker clone listed', text: 'Check $PEPE' },
    ],
    zero: 'Nothing matched that question. Try a contract address, an exact ticker or a more specific story.',
  },
}

const COPY_FALLBACK = MODE_COPY.general

// With the agent on, the middle example becomes the multi-tool showcase query.
const AGENT_EXAMPLE = {
  icon: 'layers',
  title: 'Compare + cross-check',
  hint: '$WIF vs $BONK and UAE regulation news',
  text: 'Compare $WIF and $BONK and any UAE regulation news',
}

const PILLARS = [
  { icon: 'globe', strong: '20+', label: 'independent news outlets' },
  { icon: 'database', strong: '4', label: 'market and on-chain data sources' },
  { icon: 'gauge', strong: 'Rule-based', label: 'risk score, no LLM in the number' },
  { icon: 'link', strong: 'Every claim', label: 'links to its sources' },
]

// Backend accepts 500 characters (safety.MAX_QUERY_CHARS); say so instead of a misleading network error.
const MAX_QUERY_CHARS = 500

function ErrorBanner({ message, onRetry, canRetry }) {
  return (
    <div className="banner banner--error qp-error" role="alert">
      <Icon name="alert" />
      <div className="banner-body">
        <span className="banner-title">The check did not finish</span>
        {message}
      </div>
      {canRetry && (
        <button type="button" className="btn btn-secondary btn-sm" onClick={onRetry}>
          <Icon name="refresh" size={14} />
          Try again
        </button>
      )}
    </div>
  )
}

export default function QueryPanel({ mode, active = true, handoff = null }) {
  const baseCopy = MODE_COPY[mode] ?? COPY_FALLBACK
  const inputRef = useRef(null)
  const abortRef = useRef(null)
  const settledRef = useRef(false) // first terminal event wins (see onEvent)
  const inputId = useId()

  const [query, setQuery] = useState('')
  const [submitted, setSubmitted] = useState('')
  const [status, setStatus] = useState('idle') // idle | running | done | error
  const [stages, setStages] = useState([])
  const [candidateEvents, setCandidateEvents] = useState([])
  const [result, setResult] = useState(null)
  const [error, setError] = useState(null)
  const [startedAt, setStartedAt] = useState(null)
  const [endedAt, setEndedAt] = useState(null)
  const [inputError, setInputError] = useState(null)

  // Agent mode (Ask tab only): used when GET /agent/tools says the backend has one,
  // otherwise the classic /query/stream flow below runs exactly as before.
  const agentEnabled = mode === 'general'
  const { caps, resolve: resolveCaps, markOff } = useAgentCaps(agentEnabled)
  const agentOn = agentEnabled && caps.status === 'on'
  const agent = useAgentRun()
  const convo = useConversation()
  const [runKind, setRunKind] = useState('legacy') // which engine produced the current run
  const submitRef = useRef(0) // invalidates a submit that is still waiting for the capability probe
  const recordedRef = useRef(0)
  const isAgentRun = runKind === 'agent'
  const followUp = agentOn && Boolean(describeContext(convo.conversation))
  const copy = useMemo(() => {
    if (!agentOn) return baseCopy
    return {
      ...baseCopy,
      examples: baseCopy.examples.map((ex, i) => (i === 1 ? AGENT_EXAMPLE : ex)),
      placeholder: followUp ? 'Follow up, e.g. compare it with BONK' : baseCopy.placeholder,
    }
  }, [agentOn, baseCopy, followUp])
  const agentStatus = agent.state.status
  const effStatus = isAgentRun ? (agentStatus === 'aborted' ? 'error' : agentStatus) : status

  const running = effStatus === 'running'
  const hasActivity = effStatus !== 'idle'

  // Close the stream if the panel unmounts mid-query.
  useEffect(() => () => abortRef.current?.(), [])

  // "/" focuses the search box (like most search UIs), when this panel is visible.
  useEffect(() => {
    if (!active) return undefined
    const onKey = (e) => {
      if (e.key !== '/' || e.metaKey || e.ctrlKey || e.altKey) return
      const t = e.target
      const typing = t instanceof HTMLElement && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName))
      if (typing) return
      e.preventDefault()
      inputRef.current?.focus()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [active])

  // The classic pipeline: GET /query/stream (or /scan/token/stream).
  const startLegacy = useCallback(
    (value) => {
      setRunKind('legacy')
      setSubmitted(value)
      setStatus('running')
      setStages([])
      setCandidateEvents([])
      setResult(null)
      setError(null)
      setStartedAt(Date.now())
      setEndedAt(null)
      settledRef.current = false

      abortRef.current = streamQuery(mode, value, (eventName, data) => {
        // EventSource also fires its native `error` handler for a server-sent
        // `event: error` frame, so a backend error is followed by a generic
        // "connection-error". Keep the first terminal event (the specific one).
        if (settledRef.current) return
        if (eventName === 'stage') {
          setStages((prev) => {
            const idx = prev.findIndex((s) => s.step === data.step)
            if (idx === -1) return [...prev, data]
            const next = [...prev]
            next[idx] = data
            return next
          })
        } else if (eventName === 'candidate') {
          setCandidateEvents((prev) => [...prev, data])
        } else if (eventName === 'done') {
          settledRef.current = true
          setResult(data)
          setStatus('done')
          setEndedAt(Date.now())
        } else if (eventName === 'error' || eventName === 'connection-error') {
          settledRef.current = true
          setError(data.message || `Something went wrong during ${data.step ?? 'the check'}.`)
          setStatus('error')
          setEndedAt(Date.now())
        }
      })
    },
    [mode],
  )

  // The agent: POST /agent/stream with the remembered turns + entities.
  const startAgent = useCallback(
    (value, limits) => {
      setRunKind('agent')
      setSubmitted(value)
      setStatus('idle')
      setError(null)
      agent.start(buildAgentRequest(value, convo.snapshot()), {
        limits,
        // The flag was switched off since the capability probe: fall back silently.
        onUnavailable: () => {
          markOff()
          startLegacy(value)
        },
      })
    },
    [agent, convo, markOff, startLegacy],
  )

  const submitQuery = useCallback(
    (text) => {
      const value = text.trim()
      if (!value || running) return
      if (value.length > MAX_QUERY_CHARS) {
        setInputError(`That is ${value.length.toLocaleString('en-US')} characters; the limit is ${MAX_QUERY_CHARS}. Paste just the contract address, link or ticker.`)
        return
      }
      setInputError(null)

      abortRef.current?.()
      agent.reset()
      const ticket = ++submitRef.current

      if (!agentEnabled) {
        startLegacy(value)
        return
      }
      if (caps.status === 'on') {
        startAgent(value, caps.limits)
        return
      }
      if (caps.status === 'off') {
        startLegacy(value)
        return
      }
      // Capability not known yet (probe still running, or the backend was unreachable): ask once more
      // while showing the busy state, then pick the engine.
      setRunKind('legacy')
      setSubmitted(value)
      setStatus('running')
      setStages([])
      setCandidateEvents([])
      setResult(null)
      setError(null)
      setStartedAt(Date.now())
      setEndedAt(null)
      settledRef.current = false
      resolveCaps().then((c) => {
        if (submitRef.current !== ticket) return
        if (c.status === 'on') startAgent(value, c.limits)
        else startLegacy(value)
      })
    },
    [agent, agentEnabled, caps, resolveCaps, running, startAgent, startLegacy],
  )

  // "Full check" on the watchlist hands an address over: run it once per hand-off.
  const handledRef = useRef(null)
  useEffect(() => {
    if (!handoff || running || handledRef.current === handoff.at) return
    handledRef.current = handoff.at
    setQuery(handoff.text)
    submitQuery(handoff.text)
  }, [handoff, running, submitQuery])

  const onSubmit = (e) => {
    e.preventDefault()
    submitQuery(query)
  }

  const runExample = (text) => {
    setQuery(text)
    submitQuery(text)
  }

  const cancel = () => {
    submitRef.current += 1
    if (isAgentRun) {
      agent.abort()
      return
    }
    settledRef.current = true
    abortRef.current?.()
    setError('The check was cancelled before it finished.')
    setStatus('error')
    setEndedAt(Date.now())
  }

  const reset = () => {
    submitRef.current += 1
    settledRef.current = true
    abortRef.current?.()
    agent.reset()
    setRunKind('legacy')
    setStatus('idle')
    setStages([])
    setCandidateEvents([])
    setResult(null)
    setError(null)
    setQuery('')
    inputRef.current?.focus()
  }

  // Remember a finished agent run (turns + the entities the server returned) for follow-ups.
  const { record: recordExchange } = convo
  const agentState = agent.state
  useEffect(() => {
    if (agentState.status !== 'done' || !agentState.answer || recordedRef.current === agentState.runId) return
    recordedRef.current = agentState.runId
    recordExchange({ query: agentState.query, answer: agentState.answer.md, entities: agentState.answer.entities })
  }, [agentState, recordExchange])

  const clearMemory = () => {
    convo.clear()
    inputRef.current?.focus()
  }

  // Cards: stream them in as they are verified; swap to the final list on done.
  const candidates = result?.candidates ?? candidateEvents.map((c) => c.candidate)
  const expected = stages.find((s) => s.step === 'orchestrate')?.total ?? candidateEvents[0]?.total ?? null
  const remaining = expected != null ? Math.max(0, expected - candidateEvents.length) : candidateEvents.length ? 0 : 1
  const pendingCards = running ? Math.min(3, remaining) : 0

  const hasIncompleteData = candidates.some(
    (c) => c?.score?.data_completeness && c.score.data_completeness !== 'complete',
  )
  // QA FIX: results with no candidates (a news answer in Ask, "did you mean", a greeting, "nothing found") used to be
  // swallowed by the generic "Nothing to verify" card, hiding the answer the backend had written.
  const hasAnswer = Boolean(result?.answer && String(result.answer).trim())
  const noCandidates = status === 'done' && candidates.length === 0
  const showEmpty = noCandidates && !hasAnswer
  const suggestions = Array.isArray(result?.suggestions) ? result.suggestions.filter((x) => x?.contract_address) : []

  return (
    <div className={`qp ${hasActivity ? 'qp--active' : 'qp--idle'}`}>
      <div className="qp-top">
        <div className="qp-intro">
          <p className="eyebrow">
            <span className="live-dot" aria-hidden="true" />
            {copy.eyebrow}
            {agentOn && <span className="ag-eyebrow-pill">Agent</span>}
          </p>
          {hasActivity ? (
            <h1 className="qp-title-compact">{copy.eyebrow}</h1>
          ) : (
            <h1 className="qp-title text-display-xl">
              <span className="qp-tagline">DYOR, automated.</span>
              <span className="qp-headline">{copy.heading}</span>
            </h1>
          )}
          {!hasActivity && <p className="qp-lede">{copy.lede}</p>}

          <form className="searchbox-form" role="search" onSubmit={onSubmit}>
            <label className="sr-only" htmlFor={inputId}>
              {copy.placeholder}
            </label>
            <div className="searchbox">
              <Icon name="search" size={20} className="searchbox-icon" />
              <input
                id={inputId}
                ref={inputRef}
                type="text"
                dir="auto"
                className="searchbox-input"
                value={query}
                onChange={(e) => {
                  setQuery(e.target.value)
                  if (inputError) setInputError(null)
                }}
                aria-invalid={inputError ? 'true' : undefined}
                aria-describedby={inputError ? `${inputId}-err` : undefined}
                placeholder={copy.placeholder}
                disabled={running}
                autoComplete="off"
                autoCapitalize="off"
                spellCheck={false}
                enterKeyHint="search"
              />
              {!query && !running && (
                <kbd className="searchbox-kbd" aria-hidden="true">
                  /
                </kbd>
              )}
              {running ? (
                // distinct keys: React must REPLACE the node. Re-using one <button> and flipping its type from
                // "button" to "submit" inside the click made the browser run the new type's activation
                // behaviour, so "Cancel" re-submitted the form and the query restarted (seen live).
                <button key="cancel" type="button" className="btn btn-secondary searchbox-btn" onClick={cancel}>
                  Cancel
                </button>
              ) : (
                <button key="submit" type="submit" className="btn btn-primary searchbox-btn" disabled={!query.trim()}>
                  {copy.action}
                  <Icon name="arrow-right" size={16} />
                </button>
              )}
            </div>
          </form>
          {inputError && (
            <p className="qp-input-error" id={`${inputId}-err`} role="alert">
              {inputError}
            </p>
          )}
          {agentOn && <FollowUpContext conversation={convo.conversation} onClear={clearMemory} showHint={hasActivity} />}

          {!hasActivity && (
            <>
              <p className="qp-examples-label text-label text-tertiary" id={`${inputId}-ex`}>
                Try an example
              </p>
              <ul className="examples" aria-labelledby={`${inputId}-ex`}>
                {copy.examples.map((ex) => (
                  <li key={ex.text}>
                    <button type="button" className="example" onClick={() => runExample(ex.text)}>
                      <span className="example-icon">
                        <Icon name={ex.icon} size={18} />
                      </span>
                      <span className="example-text">
                        <span className="example-title">{ex.title}</span>
                        <span className="example-hint">{ex.hint}</span>
                      </span>
                      <Icon name="arrow-right" size={16} className="example-go" />
                    </button>
                  </li>
                ))}
              </ul>
              <ul className="pillars" aria-label="What Sentinel checks">
                {PILLARS.map((p) => (
                  <li key={p.label} className="pillar">
                    <Icon name={p.icon} size={18} />
                    <span>
                      <strong>{p.strong}</strong> {p.label}
                    </span>
                  </li>
                ))}
              </ul>
            </>
          )}
        </div>

        {!hasActivity && <HeroPreview />}
      </div>

      {hasActivity && (
        <div className="qp-results" aria-busy={running}>
          <div className="qp-recap">
            <p className="qp-recap-text">
              {running ? 'Checking' : effStatus === 'done' ? 'Results for' : 'Query'}
              <q className="qp-recap-query" dir="auto">{submitted}</q>
            </p>
            <button type="button" className="btn btn-ghost btn-sm" onClick={reset}>
              New check
            </button>
          </div>

          {isAgentRun ? (
            <AgentResults
              key={agent.state.runId}
              state={agent.state}
              onFollowUp={runExample}
              onRetry={() => submitQuery(submitted)}
              zeroText={copy.zero}
            />
          ) : (
            <>
              <ProcessTrace
                stages={stages}
                candidateEvents={candidateEvents}
                running={running}
                finished={status === 'done'}
                failed={status === 'error'}
                startedAt={startedAt}
                endedAt={endedAt}
              />

              {status === 'error' && (
                <ErrorBanner message={error} onRetry={() => submitQuery(submitted)} canRetry={!running} />
              )}

              {(running || result) && !showEmpty && (
                <section className="answer card" aria-label="AI summary" aria-live="polite">
                  <header className="answer-head">
                    <span className="answer-badge">
                      <Icon name={noCandidates ? 'info' : 'sparkle'} size={14} />
                      {noCandidates ? 'Sentinel' : result?.summary_source === 'deterministic' ? 'Data summary' : 'AI summary'}
                    </span>
                    <span className="answer-note">
                      {noCandidates
                        ? 'Nothing here is a safety verdict.'
                        : result?.summary_source === 'deterministic'
                          ? 'Generated directly from the verified data below, without an AI model. Scores are rule-based.'
                          : 'Written from the verified data below. Scores are rule-based, not model output.'}
                    </span>
                  </header>
                  {result ? (
                    <Prose>{result.answer}</Prose>
                  ) : (
                    <div className="answer-skeleton" aria-hidden="true">
                      <span className="skeleton" style={{ width: '92%', height: 14 }} />
                      <span className="skeleton" style={{ width: '84%', height: 14 }} />
                      <span className="skeleton" style={{ width: '58%', height: 14 }} />
                    </div>
                  )}
                </section>
              )}

              {suggestions.length > 0 && (
                <div className="qp-suggest" role="group" aria-label="Closest matches">
                  <p className="qp-suggest-label text-label text-tertiary">Did you mean</p>
                  <ul className="qp-suggest-list">
                    {suggestions.map((x) => (
                      <li key={`${x.chain}-${x.contract_address}`}>
                        <button type="button" className="btn btn-secondary btn-sm" onClick={() => runExample(x.contract_address)}>
                          {x.ticker || 'token'}
                          {x.name && x.name !== x.ticker ? ` · ${x.name}` : ''} · {x.chain}
                        </button>
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              {result?.warnings?.length > 0 && (
                <div className="qp-stack">
                  {result.warnings.map((w, i) => (
                    <div key={i} className="banner banner--warn">
                      <Icon name="alert" />
                      <div className="banner-body">{w}</div>
                    </div>
                  ))}
                </div>
              )}

              {hasIncompleteData && status === 'done' && (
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
                  <h2 className="qp-section-title">
                    {candidates.length > 0 ? pluralize(candidates.length, 'candidate') + ' checked' : 'Checking candidates'}
                  </h2>
                  <div className="card-grid">
                    {candidates.map((c, i) => (
                      <CandidateCard key={i} candidate={c} />
                    ))}
                    {Array.from({ length: pendingCards }, (_, i) => (
                      <CandidateSkeleton key={`sk-${i}`} />
                    ))}
                  </div>
                </div>
              )}

              {showEmpty && (
                <div className="zero-result">
                  <Icon name="search" size={28} />
                  <p className="zero-result-title">Nothing to verify</p>
                  <p className="zero-result-text">{copy.zero}</p>
                </div>
              )}
            </>
          )}
        </div>
      )}
    </div>
  )
}
