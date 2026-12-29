import { useState, useRef, useCallback, useEffect, useId, useMemo } from 'react'
import { streamQuery } from '../api'
import AgentResults from '../agent/AgentResults'
import FollowUpContext from '../agent/FollowUpContext'
import { buildAgentRequest, describeContext } from '../agent/conversationModel'
import { useAgentCaps } from '../agent/useAgentCaps'
import { useAgentRun } from '../agent/useAgentRun'
import { useConversation } from '../agent/useConversation'
import Develop, { Fold } from './Develop'
import ProcessTrace from './ProcessTrace'
import Icon from './Icon'
import Prose from './Prose'
import Rosette from './Rosette'
import TokenResults from './TokenResults'
import { chainLabel } from './candidate'
import { detectInput } from './detect'
import { ADJUSTMENTS, QUESTIONS } from './findings'
import './query.css'

// Real example inputs. The first address is Bonk's Solana mint; tickers resolve via
// DexScreener search. None of the copy promises safety, only verification.
const BONK = 'DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263'

const MODE_COPY = {
  token: {
    title: 'Token check',
    heading: 'Is it the real token, and can you sell it?',
    placeholder: 'Contract address, DexScreener link or ticker',
    empty: 'Enter an address, link or ticker.',
    action: 'Check token',
    examples: [
      { label: 'Bonk, by address', text: BONK },
      { label: 'TRUMP, a ticker many tokens use', text: 'TRUMP' },
      { label: 'WIF, by ticker', text: 'WIF' },
    ],
    zero: 'No token matched that input. Try the full contract address, or the exact ticker. Seethru will not guess.',
  },
  general: {
    title: 'Ask Seethru',
    heading: 'Ask about a token, a claim or a story.',
    lede: 'Seethru picks the checks, runs them, and answers with numbered evidence. Write in English or Arabic.',
    placeholder: 'Ask about a token, address or story',
    empty: 'Type a question, an address or a ticker.',
    action: 'Ask',
    examples: [
      { text: `Verify ${BONK}`, label: 'Verify DezXAZ8z…PB263', runs: 'Runs a token check' },
      { text: 'What is the latest on the Bitcoin ETF?', runs: 'Searches the news' },
      { text: 'Check $PEPE', runs: 'Checks the busiest token and lists the others' },
    ],
    zero: 'Nothing matched that question. Try a contract address, an exact ticker or a more specific story.',
  },
}

const COPY_FALLBACK = MODE_COPY.general

// Questions only the agent can answer: several tools at once, checking a claim, Arabic.
const AGENT_EXAMPLES = [
  { text: 'Compare $WIF and $BONK and any UAE regulation news', runs: 'Runs two token checks and a UAE news search' },
  {
    text: 'Is this true? USDC 5vJmAfBjsS6wEHcgQGNm69P3fbyPmUU1dVfE5j1rraVZ now listed on Coinbase',
    label: 'Is this true? “USDC 5vJmAf…rraVZ now listed on Coinbase”',
    runs: 'Checks the claim against the exchange’s own market list',
  },
  { text: 'ما آخر أخبار تنظيم العملات الرقمية في الإمارات؟', runs: 'Searches UAE news and answers in Arabic' },
  { text: 'Check $PEPE', runs: 'Checks the busiest token and lists the others' },
]

// What the page can already say about the input, before anything is sent.
const HINTS = {
  empty: 'An address names exactly one token. Anyone can reuse a ticker.',
  solana: 'A Solana address. This checks exactly one token.',
  evm: 'An Ethereum-style address. Seethru finds the chain it trades on.',
  link: 'A DexScreener link. Seethru reads the token address from it.',
  ticker: 'A ticker is only a name. Seethru lists the tokens it finds using it.',
  text: 'Seethru looks for an address or a ticker in this sentence.',
}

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

export default function QueryPanel({ mode, active = true, handoff = null, onReport }) {
  const baseCopy = MODE_COPY[mode] ?? COPY_FALLBACK
  const inputRef = useRef(null)
  const abortRef = useRef(null)
  const settledRef = useRef(false) // first terminal event wins (see onEvent)
  const handledRef = useRef(null) // the handoff that has been submitted, so it runs once
  const inputId = useId()

  const [query, setQuery] = useState('')
  const [submitted, setSubmitted] = useState('')
  const chainRef = useRef(null) // the chain named by the link that started this check, if any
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
      examples: AGENT_EXAMPLES,
      placeholder: followUp ? 'Follow up, e.g. compare it with BONK' : baseCopy.placeholder,
    }
  }, [agentOn, baseCopy, followUp])
  const agentStatus = agent.state.status
  const effStatus = isAgentRun ? (agentStatus === 'aborted' ? 'error' : agentStatus) : status

  const typed = useMemo(() => detectInput(query), [query])
  const running = effStatus === 'running'
  const hasActivity = effStatus !== 'idle'

  // Close the stream if the panel unmounts mid-query. A handoff whose stream was closed that way may run again, which is
  // what lets it survive React's double mount in development.
  useEffect(
    () => () => {
      abortRef.current?.()
      handledRef.current = null
    },
    [],
  )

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
    (value, { fresh = false } = {}) => {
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
      }, { chain: chainRef.current, fresh })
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
    (text, { chain = null, fresh = false } = {}) => {
      const value = text.trim()
      if (!value || running) return
      const broken = detectInput(value).problem
      if (broken) {
        setInputError(`${broken} Copy it again.`)
        return
      }
      if (value.length > MAX_QUERY_CHARS) {
        setInputError(`That is ${value.length.toLocaleString('en-US')} characters; the limit is ${MAX_QUERY_CHARS}. Paste just the contract address, link or ticker.`)
        return
      }
      setInputError(null)

      abortRef.current?.()
      agent.reset()
      const ticket = ++submitRef.current
      chainRef.current = chain

      if (!agentEnabled) {
        startLegacy(value, { fresh })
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
  useEffect(() => {
    if (!handoff || running || handledRef.current === handoff.at) return
    handledRef.current = handoff.at
    setQuery(handoff.text)
    submitQuery(handoff.text, { chain: handoff.chain })
  }, [handoff, running, submitQuery])

  const onSubmit = (e) => {
    e.preventDefault()
    if (query.trim()) submitQuery(query)
    else {
      setInputError(copy.empty)
      inputRef.current?.focus()
    }
  }

  const again = (options) => submitQuery(submitted, { chain: chainRef.current, ...options })
  const showReport = useCallback((token) => onReport?.(token, submitted), [onReport, submitted])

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
    setInputError(null)
    convo.clear() // "New check" starts over: the next question must not be read as a follow-up to the last ones
    if (!agentEnabled) onReport?.(null)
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

  // One place per token, in the final (ranked) order from the start; the ones still being checked are null.
  const expected = stages.find((s) => s.step === 'orchestrate')?.total ?? candidateEvents[0]?.total ?? null
  const slots =
    result?.candidates ??
    Array.from(
      { length: Math.max(expected ?? 0, candidateEvents.length) },
      (_, i) => candidateEvents.find((c, at) => (c.index ?? at) === i)?.candidate ?? null,
    )
  const candidates = slots.filter(Boolean)
  const pending = running ? (expected != null ? Math.max(0, expected - candidateEvents.length) : candidateEvents.length ? 0 : 1) : 0

  const hasIncompleteData = candidates.some(
    (c) => c?.score?.data_completeness && c.score.data_completeness !== 'complete',
  )
  const aSourceFailed = candidates.some((c) => Object.values(c?.tool_results ?? {}).some((r) => r?.status === 'unavailable'))
  // QA FIX: results with no candidates (a news answer in Ask, "did you mean", a greeting, "nothing found") used to be
  // swallowed by the generic "Nothing to verify" card, hiding the answer the backend had written.
  const hasAnswer = Boolean(result?.answer && String(result.answer).trim())
  const noCandidates = status === 'done' && candidates.length === 0
  const showEmpty = noCandidates && !hasAnswer
  const suggestions = Array.isArray(result?.suggestions) ? result.suggestions.filter((x) => x?.contract_address) : []

  const results = (candidates.length > 0 || pending > 0) && (
    <TokenResults
      slots={slots}
      running={running}
      seed={detectInput(submitted).address}
      onRecheck={agentEnabled ? undefined : () => again({ fresh: true })}
      onShown={agentEnabled ? undefined : showReport}
    />
  )

  // Notes about the input belong at the top; notes about the wording of the summary belong with the summary.
  const notes = result?.warnings ?? []
  const topNotes = showEmpty ? notes : notes.filter((w) => /^The address you pasted/.test(w))
  const summaryNotes = notes.filter((w) => !topNotes.includes(w))

  const progress = !isAgentRun && (
    <ProcessTrace
      stages={stages}
      candidateEvents={candidateEvents}
      running={running}
      finished={status === 'done'}
      failed={status === 'error'}
      startedAt={startedAt}
      endedAt={endedAt}
    />
  )
  // Finished, and the search box still shows the query: the one-line trace takes the place of the recap.
  const progressInRecap = Boolean(progress) && status === 'done' && query.trim() === submitted

  const summary = (running || result) && !showEmpty && (
    <section className="answer" aria-label="AI summary" aria-live="polite">
      <header className="answer-head">
        <h2 className="answer-title">
          {noCandidates ? (suggestions.length > 0 ? 'No exact match' : 'Answer') : result?.summary_source === 'deterministic' ? 'Data summary' : 'AI summary'}
        </h2>
        <span className="answer-note">
          {noCandidates
            ? 'Nothing here is a safety verdict.'
            : result?.summary_source === 'deterministic'
              ? 'Written by code from the data in the report, without an AI model.'
              : 'Written from the data in the report. The AI cannot change the score.'}
        </span>
      </header>
      <Develop
        ready={Boolean(result)}
        placeholder={
          <div className="answer-skeleton">
            <span className="skeleton" style={{ width: '92%', height: 14 }} />
            <span className="skeleton" style={{ width: '84%', height: 14 }} />
            <span className="skeleton" style={{ width: '58%', height: 14 }} />
          </div>
        }
      >
        <Prose>{result?.answer}</Prose>
        {summaryNotes.length > 0 && (
          <ul className="answer-notes">
            {summaryNotes.map((w) => (
              <li key={w}>{w}</li>
            ))}
          </ul>
        )}
      </Develop>
    </section>
  )

  return (
    <div className={`qp qp--${mode} ${hasActivity ? 'qp--active' : 'qp--idle'}`}>
      <div className="qp-intro">
        {mode === 'token' && !hasActivity && (
          <Rosette key={typed.address ?? 'blank'} seed={typed.address ?? 'seethru'} size={260} className="qp-engraving" draw />
        )}
        <h1 className={hasActivity ? 'sr-only' : 'qp-title'}>{hasActivity ? copy.title : copy.heading}</h1>
        {!hasActivity && copy.lede && <p className="qp-lede">{copy.lede}</p>}

        <form className="searchbox-form" role="search" onSubmit={onSubmit}>
          <label className="sr-only" htmlFor={inputId}>
            {copy.placeholder}
          </label>
          <div className="searchbox">
            <span className="searchbox-mark" aria-hidden="true">
              {typed.address ? <Rosette key={typed.address} seed={typed.address} size={44} draw /> : <Icon name="search" size={22} />}
            </span>
            <input
              id={inputId}
              ref={inputRef}
              type="text"
              dir="auto"
              className={`searchbox-input ${typed.kind === 'solana' || typed.kind === 'evm' ? 'searchbox-input--address' : ''}`}
              value={query}
              onChange={(e) => {
                setQuery(e.target.value)
                if (inputError) setInputError(null)
              }}
              aria-invalid={inputError ? 'true' : undefined}
              aria-describedby={inputError ? `${inputId}-err` : mode === 'token' ? `${inputId}-hint` : undefined}
              placeholder={copy.placeholder}
              disabled={running}
              autoComplete="off"
              autoCapitalize="off"
              spellCheck={false}
              enterKeyHint="search"
            />
            {running ? (
              // distinct keys: React must REPLACE the node. Re-using one <button> and flipping its type from
              // "button" to "submit" inside the click made the browser run the new type's activation
              // behaviour, so "Cancel" re-submitted the form and the query restarted (seen live).
              <button key="cancel" type="button" className="btn btn-secondary searchbox-btn" onClick={cancel}>
                Cancel
              </button>
            ) : (
              <button key="submit" type="submit" className="btn btn-primary searchbox-btn">
                {copy.action}
              </button>
            )}
          </div>
        </form>
        {inputError && (
          <p className="qp-input-error" id={`${inputId}-err`} role="alert">
            {inputError}
          </p>
        )}
        {mode === 'token' && !hasActivity && !inputError && (
          <p className="qp-hint" id={`${inputId}-hint`}>
            {typed.problem ?? HINTS[typed.kind]}
          </p>
        )}
        {agentOn && <FollowUpContext conversation={convo.conversation} onClear={clearMemory} />}
      </div>

      {!hasActivity && (mode === 'token' ? <TokenIdle examples={copy.examples} onPick={runExample} /> : <AskIdle examples={copy.examples} onPick={runExample} />)}

      {hasActivity && (
        <div className="qp-results" aria-busy={running}>
          <div className="qp-recap">
            {progressInRecap ? (
              progress
            ) : (
              <p className="qp-recap-text">
                {running ? 'Checking' : effStatus === 'done' ? 'Results for' : 'Query'}
                <q className="qp-recap-query" dir="auto">{submitted}</q>
              </p>
            )}
            <button type="button" className="btn btn-secondary btn-sm" onClick={reset}>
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
              <Fold show={!progressInRecap}>{progress}</Fold>

              {status === 'error' && (
                <ErrorBanner message={error} onRetry={() => again()} canRetry={!running} />
              )}

              {topNotes.length > 0 && (
                <div className="qp-stack">
                  {topNotes.map((w, i) => (
                    <div key={i} className="banner banner--warn">
                      <Icon name="alert" />
                      <div className="banner-body">{w}</div>
                    </div>
                  ))}
                </div>
              )}

              <Fold show={hasIncompleteData && status === 'done'}>
                <div className="banner banner--info">
                  <Icon name="info" />
                  <div className="banner-body">
                    {aSourceFailed ? 'Some sources did not answer.' : 'The sources do not know everything about this token.'} The report marks each
                    question that stayed open, and an open question is not a clean result.
                  </div>
                </div>
              </Fold>

              {/* On Token check the report is the answer, so it comes first and nothing jumps when the summary arrives. */}
              {mode === 'token' ? (
                <>
                  {results}
                  {summary}
                </>
              ) : (
                <>
                  {summary}
                  {results}
                </>
              )}

              {suggestions.length > 0 && (
                <div className="qp-suggest" role="group" aria-label="Closest matches">
                  <p className="qp-suggest-label">Did you mean</p>
                  <ul className="qp-suggest-list">
                    {suggestions.map((x) => (
                      <li key={`${x.chain}-${x.contract_address}`}>
                        <button type="button" className="btn btn-secondary btn-sm" onClick={() => runExample(x.contract_address)}>
                          {x.ticker || 'token'}
                          {x.name && x.name !== x.ticker ? `, ${x.name}` : ''} on {chainLabel(x.chain, x.contract_address)}
                        </button>
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              {showEmpty && (
                <div className="zero-result">
                  <p className="zero-result-title">Nothing to check</p>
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

/** Token check before a check: examples, and the questions every report answers with what each can add to the score. */
function TokenIdle({ examples, onPick }) {
  return (
    <>
      <p className="qp-try">
        Try{' '}
        {examples.map((ex) => (
          <button key={ex.text} type="button" onClick={() => onPick(ex.text)}>
            {ex.label}
          </button>
        ))}
      </p>
      <section className="blank" aria-labelledby="blank-title">
        <div className="blank-intro">
          <h2 id="blank-title">What a report answers</h2>
          <p>
            Every token gets the same nine questions. Fixed rules turn the answers into points, and the points add up to a score from
            0 to 100. More points mean more warning signs.
          </p>
          <p>Zero never means safe. It means nothing was found today.</p>
          <p>The pattern is drawn from the contract address. A copy has another address, so it gets another pattern.</p>
        </div>
        <table className="blank-table">
          <thead>
            <tr>
              <th scope="col">Question</th>
              <th scope="col">Where the answer comes from</th>
              <th scope="col">Points it can add</th>
            </tr>
          </thead>
          <tbody>
            {QUESTIONS.map((r) => (
              <tr key={r.id}>
                <th scope="row">{r.q}</th>
                <td>{r.how}</td>
                <td>{r.stake}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <div className="blank-intro">
          <h2 id="blank-adjust">When the points change</h2>
          <p>The same finding does not always weigh the same.</p>
        </div>
        <table className="blank-table blank-table--two" aria-labelledby="blank-adjust">
          <thead>
            <tr>
              <th scope="col">When</th>
              <th scope="col">What happens to the score</th>
            </tr>
          </thead>
          <tbody>
            {ADJUSTMENTS.map((r) => (
              <tr key={r.id}>
                <th scope="row">{r.when}</th>
                <td>{r.then}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
    </>
  )
}

/** Ask before a question: things to ask, written the way people ask them. */
function AskIdle({ examples, onPick }) {
  return (
    <section className="asks" aria-label="Example questions">
      <ul>
        {examples.map((ex) => (
          <li key={ex.text}>
            <button type="button" onClick={() => onPick(ex.text)}>
              <span className="asks-q" dir="auto">
                {ex.label ?? ex.text}
              </span>
              <span className="asks-runs">{ex.runs}</span>
            </button>
          </li>
        ))}
      </ul>
    </section>
  )
}
