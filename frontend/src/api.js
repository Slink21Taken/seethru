// Thin wrapper over the FastAPI backend's SSE streaming endpoints.
// Backend: app.py's /scan/news/stream, /scan/token/stream, /query/stream
// (confirmed this session — see app.py's module docstring for what's
// verified vs. assumed in the pipeline underneath these routes).

// BASE_URL follows the host the page was loaded from instead of hardcoding localhost, so the site also works when it is
// opened from another device on the network.
//
// VITE_API_BASE overrides this explicitly when it is DEFINED:
//   - unset            -> same host as the page, port 8000 (local dev)
//   - "https://api.x"  -> a separate API host (production: Vercel -> Render)
//   - "" (empty)       -> same origin (API served behind the same proxy path)
// It uses `??`, not `||`: an empty string is a deliberate "same origin"
// choice and must NOT silently fall back to hostname:8000 in production.
// Local dev values live in frontend/.env.development so they can never leak
// into a production build (see frontend/.env.example).
const API_BASE = import.meta.env.VITE_API_BASE
const BASE_URL = (API_BASE ?? `${window.location.protocol}//${window.location.hostname}:8000`).replace(/\/+$/, '')

// Any answer is proof that the server is up, whatever was asked (shell/useServer.js).
const answerListeners = new Set()

/** Calls `fn` each time the server answers something. Returns a function that stops it. */
export function onServerAnswer(fn) {
  answerListeners.add(fn)
  return () => answerListeners.delete(fn)
}

const answered = () => answerListeners.forEach((fn) => fn())

/** fetch() on the API. A 5xx may be the host speaking for a server that is not up, so it proves nothing. */
async function request(path, init) {
  const res = await fetch(`${BASE_URL}${path}`, init)
  if (res.status < 500) answered()
  return res
}

const STREAM_PATHS = {
  news: '/scan/news/stream',
  token: '/scan/token/stream',
  general: '/query/stream',
}

/**
 * Opens an SSE connection for one query and calls onEvent(eventName, data)
 * for each frame the backend sends (stage / candidate / error / done,
 * as emitted by app.py's _stream_pipeline). Returns a function to abort
 * the connection early (e.g. if the user navigates away mid-query).
 * Token checks take options: `chain` (the chain a report link names) and `fresh` (ask the sources again, no stored answers).
 */
export function streamQuery(mode, query, onEvent, options) {
  return retryWhileBusy((emit) => openQuery(mode, query, emit, options), onEvent, 'retrieve')
}

// The server takes a few checks at a time, in all and per internet address (several people can share one). When it is full it
// says so before doing any work, so asking again is safe: wait as long as it asks for, a few times, before showing an error.
const BUSY_TRIES = 6
const LONGEST_WAIT_S = 10

/** Milliseconds to wait when an answer means "not now", else 0. Slightly random, so waiting pages do not all return at once. */
function notNow(kind, retryAfter) {
  if (kind !== 'busy' && kind !== 'rate_limit') return 0
  const seconds = Number(retryAfter) > 0 ? Number(retryAfter) : 3
  return seconds <= LONGEST_WAIT_S ? seconds * 1000 * (0.9 + Math.random() * 0.4) : 0
}

/**
 * Opens a stream with `start(onEvent)` (which returns its abort function) and opens it again while the server is busy.
 * `step`: the stage under which the page shows that it is waiting; without it the wait is silent.
 */
function retryWhileBusy(start, onEvent, step) {
  let stop = null
  let timer = 0
  let tries = 0
  const run = () => {
    let turnedAway = false
    stop = start((name, data) => {
      if (turnedAway) return
      const kind = name === 'error' ? data?.step : name === 'connection-error' ? data?.kind : null
      const wait = tries < BUSY_TRIES ? notNow(kind, data?.retry_after ?? data?.retryAfter) : 0
      if (!wait) {
        onEvent(name, data)
        return
      }
      turnedAway = true
      tries += 1
      stop()
      if (step) onEvent('stage', { step, status: 'running', label: 'The server is busy, trying again' })
      timer = setTimeout(run, wait)
    })
  }
  run()
  return () => {
    clearTimeout(timer)
    stop()
  }
}

const UNREACHABLE = 'Could not reach Seethru. Check your connection and try again.'

/**
 * A request got no answer. The host in front of the server turns some texts away by itself (seen with pasted code), and the
 * browser reports that like a lost connection: ask the server something plain before saying that it cannot be reached.
 */
async function explainNoAnswer() {
  return (await pingServer(AbortSignal.timeout(6000))) ? 'That text was turned away before it reached Seethru. Try a plain address, link, ticker or question.' : UNREACHABLE
}

function openQuery(mode, query, onEvent, { chain, fresh } = {}) {
  const path = STREAM_PATHS[mode]
  if (!path) throw new Error(`Unknown query mode: ${mode}`)

  const params = new URLSearchParams({ query })
  if (mode === 'token' && chain) params.set('chain', chain)
  if (mode === 'token' && fresh) params.set('fresh', 'true')
  const url = `${BASE_URL}${path}?${params}`
  const source = new EventSource(url)
  let opened = false
  let aborted = false
  source.onopen = () => {
    opened = true
    answered()
  }

  // True once the stream has ended for good (a terminal event was delivered,
  // or the caller aborted). Anything the browser reports afterwards -- most
  // notably the generic `error` it fires when the server closes the
  // connection -- is noise and must not reach onEvent.
  let finished = false
  const finish = () => {
    finished = true
    source.close()
  }

  const bind = (eventName) => {
    source.addEventListener(eventName, (e) => {
      if (finished) return
      // A native connection failure also dispatches an 'error' event, but as
      // a plain Event with no `data`; that case is reported once, below, as
      // 'connection-error'. Only a server-sent `event: error` frame carries data.
      if (eventName === 'error' && typeof e.data !== 'string') return
      let data
      try {
        data = JSON.parse(e.data)
      } catch {
        data = { raw: e.data }
      }
      onEvent(eventName, data)
      // The backend keeps streaming after a failed single candidate
      // (error step 'orchestrate'); every other error, and 'done', ends the stream.
      if (eventName === 'done' || (eventName === 'error' && data?.step !== 'orchestrate')) {
        finish()
      }
    })
  }

  bind('stage')
  bind('candidate')
  bind('error')
  bind('done')

  source.onerror = (e) => {
    // Browsers also fire `error` for server-sent `event: error` frames
    // (a MessageEvent with data); those were handled above.
    if (finished || typeof e?.data === 'string') return
    // Native EventSource error (connection lost, server unreachable) --
    // distinct from a backend-emitted "error" event, which arrives as
    // structured JSON above. This is the raw-network-failure case.
    finish()
    const why = opened ? Promise.resolve('The connection closed before the check was finished. Try again.') : explainNoAnswer()
    why.then((message) => !aborted && onEvent('connection-error', { message }))
  }

  return () => {
    aborted = true
    finish()
  }
}

// ---------------------------------------------------------------------------
// News briefing API (API_CONTRACT.md section 2). Used by src/news/**.
// ---------------------------------------------------------------------------

// Build the shared query string for /news/briefing and /news/briefing/stream.
// Empty / undefined options are omitted so the backend applies its defaults.
function newsQueryString(query, opts = {}) {
  const p = new URLSearchParams()
  const q = typeof query === 'string' ? query.trim() : ''
  if (q) p.set('query', q)
  if (opts.hours) p.set('hours', String(opts.hours))
  if (opts.category) p.set('category', opts.category)
  if (opts.limit) p.set('limit', String(opts.limit))
  if (opts.refresh) p.set('refresh', 'true')
  return p.toString()
}

async function getJson(path, signal) {
  const res = await request(path, {
    headers: { Accept: 'application/json' },
    signal,
  })
  if (!res.ok) {
    const err = new Error(`HTTP ${res.status}`)
    err.status = res.status
    err.retryAfter = (await readHttpFailure(res)).retryAfter
    throw err
  }
  return res.json()
}

/** Asks for any sign of life; an answer is reported through onServerAnswer. Two addresses, in case one of them is blocked. */
export async function pingServer(signal) {
  for (const path of ['/health', '/market']) {
    try {
      const res = await request(path, { signal, cache: 'no-store' })
      if (res.status < 500) return true
    } catch {
      if (signal?.aborted) return false
    }
  }
  return false
}

/** One-shot (no LLM) briefing: the aggregate_news payload with briefing: null. */
export function fetchNewsBriefing(query, opts = {}) {
  const qs = newsQueryString(query, opts)
  return getJson(`/news/briefing${qs ? `?${qs}` : ''}`, opts.signal)
}

/** The headlines a token report was sent without: { term, news_context: {...} | null }. */
export async function fetchNewsContext(term, { signal } = {}) {
  for (let tries = 0; ; tries += 1) {
    try {
      return await getJson(`/news/context?${new URLSearchParams({ term })}`, signal)
    } catch (err) {
      const wait = tries < BUSY_TRIES ? notNow({ 503: 'busy', 429: 'rate_limit' }[err?.status], err?.retryAfter) : 0
      if (!wait || signal?.aborted) throw err
      await new Promise((resolve) => setTimeout(resolve, wait))
      signal?.throwIfAborted()
    }
  }
}

/** Prices for the header: { prices: { BTC: { usd, change_24h_pct }, ... } }. */
export function fetchMarket(opts = {}) {
  return getJson('/market', opts.signal)
}

/** GET /sources -> { count, sources: [...] } */
export function fetchSources(opts = {}) {
  return getJson('/sources', opts.signal)
}

// Idle limit for a stream: the LLM step can take a while, but nothing at all
// (not even a keep-alive comment) for this long means the connection is dead.
const STREAM_IDLE_MS = 90_000

// A 404/405/501 from the agent endpoints means "this backend has no agent"
// (SENTINEL_AGENT is off): the UI treats it as a capability, not an error.
export const AGENT_UNAVAILABLE_STATUSES = [404, 405, 501]

/**
 * Parse the JSON body of a failed HTTP response ({ detail, retry_after }, as
 * answered by prod.py's guard rails) plus the Retry-After header. Never throws.
 */
async function readHttpFailure(res) {
  let detail = ''
  let retryAfter = null
  try {
    const body = await res.json()
    if (typeof body?.detail === 'string') detail = body.detail.slice(0, 300)
    else if (typeof body?.detail?.message === 'string') detail = body.detail.message.slice(0, 300)
    const ra = Number(body?.retry_after)
    if (Number.isFinite(ra) && ra > 0) retryAfter = ra
  } catch {
    // not JSON (a proxy error page): the status code alone has to do
  }
  if (retryAfter == null) {
    const header = Number(res.headers?.get?.('Retry-After'))
    if (Number.isFinite(header) && header > 0) retryAfter = header
  }
  if (retryAfter != null) retryAfter = Math.min(3600, Math.max(1, Math.ceil(retryAfter)))
  return { detail, retryAfter }
}

/**
 * Shared SSE-over-fetch reader (GET or POST) used by the news briefing and
 * the agent. Calls onEvent(eventName, data) for each frame, plus the
 * client-side 'connection-error' ({ message, status?, kind?, detail?,
 * retryAfter? }) when the request fails, the stream ends without a 'done',
 * or it goes idle.
 *
 * Uses fetch + ReadableStream rather than EventSource so there is no silent
 * auto-reconnect (which would replay the whole run), a POST body can be sent,
 * and HTTP errors are distinguishable from network errors. `: keepalive`
 * comment lines are swallowed (they only reset the idle timer). HTTP 429 /
 * 503 JSON { detail, retry_after } is surfaced as kind 'rate_limit' / 'busy'
 * with retryAfter in seconds.
 *
 * options: { method, body (JSON-serialised), idleMs, expectSse,
 *            friendlyHttp (use the server's detail text for 429/503),
 *            unfinishedMessage }
 *
 * Returns an abort function. After it is called, onEvent is never invoked
 * again.
 */
export function sseFetch(path, options = {}, onEvent) {
  const {
    method = 'GET',
    body,
    idleMs = STREAM_IDLE_MS,
    expectSse = false,
    friendlyHttp = false,
    unfinishedMessage = 'The connection closed before the stream finished.',
  } = options
  const controller = new AbortController()
  let closed = false
  let idleTimer = null

  const emit = (name, data) => {
    if (closed) return
    try {
      onEvent(name, data)
    } catch (err) {
      console.error('sseFetch handler error', err)
    }
  }
  const stop = () => {
    closed = true
    clearTimeout(idleTimer)
    controller.abort()
  }
  const armIdle = () => {
    clearTimeout(idleTimer)
    idleTimer = setTimeout(() => {
      if (closed) return
      emit('connection-error', { message: 'Seethru stopped answering.', kind: 'idle' })
      stop()
    }, idleMs)
  }

  const headers = { Accept: 'text/event-stream' }
  const init = { method, headers, cache: 'no-store', signal: controller.signal }
  if (body !== undefined) {
    headers['Content-Type'] = 'application/json'
    init.body = typeof body === 'string' ? body : JSON.stringify(body)
  }

  ;(async () => {
    try {
      armIdle()
      const res = await request(path, init)
      if (!res.ok || !res.body) {
        const { detail, retryAfter } = await readHttpFailure(res)
        let message = 'Seethru had a problem with this request.'
        let kind = 'http'
        if (res.status === 429) {
          kind = 'rate_limit'
          if (friendlyHttp) message = detail || 'Too many requests right now.'
        } else if (res.status === 503) {
          kind = 'busy'
          if (friendlyHttp) message = detail || 'The service is busy right now.'
        }
        const data = { message, status: res.status, kind }
        if (detail) data.detail = detail
        if (retryAfter != null) data.retryAfter = retryAfter
        emit('connection-error', data)
        stop()
        return
      }
      if (expectSse && !/text\/event-stream/i.test(res.headers.get('content-type') || '')) {
        // e.g. a SPA host answering every unknown path with index.html: not an SSE endpoint.
        emit('connection-error', { message: 'Seethru sent an unexpected answer.', status: res.status, kind: 'unexpected' })
        stop()
        return
      }

      const reader = res.body.getReader()
      const decoder = new TextDecoder()
      let buffer = ''
      let eventName = 'message'
      let dataLines = []
      let sawDone = false

      const dispatch = () => {
        if (dataLines.length === 0) {
          eventName = 'message'
          return
        }
        const raw = dataLines.join('\n')
        let data
        try {
          data = JSON.parse(raw)
        } catch {
          data = { raw }
        }
        const name = eventName
        eventName = 'message'
        dataLines = []
        if (name === 'done') sawDone = true
        emit(name, data)
      }

      const handleLine = (line) => {
        if (line === '') return dispatch()
        if (line.startsWith(':')) return // keep-alive comment
        const idx = line.indexOf(':')
        const field = idx === -1 ? line : line.slice(0, idx)
        let value = idx === -1 ? '' : line.slice(idx + 1)
        if (value.startsWith(' ')) value = value.slice(1)
        if (field === 'event') eventName = value || 'message'
        else if (field === 'data') dataLines.push(value)
      }

      while (!closed) {
        const { value, done } = await reader.read()
        if (done) break
        armIdle()
        buffer += decoder.decode(value, { stream: true })
        const lines = buffer.split(/\r\n|\n|\r/)
        buffer = lines.pop() ?? ''
        for (const line of lines) {
          handleLine(line)
          if (closed || sawDone) break // `done` is always last: anything after it in the same chunk is ignored
        }
        if (sawDone) {
          reader.cancel().catch(() => {})
          break
        }
      }

      if (!closed && !sawDone) {
        emit('connection-error', { message: unfinishedMessage, kind: 'closed' })
      }
      stop()
    } catch (err) {
      if (closed || err?.name === 'AbortError') return
      emit('connection-error', { message: await explainNoAnswer(), kind: 'network' })
      stop()
    }
  })()

  return stop
}

/**
 * Streams /news/briefing/stream and calls onEvent(eventName, data) for each
 * SSE frame: stage / stories / briefing / error / done, plus the client-side
 * 'connection-error' ({ message, status? }) when the request fails, the
 * stream ends without a 'done', or it goes idle.
 *
 * Returns an abort function. After it is called, onEvent is never invoked
 * again.
 */
export function streamNewsBriefing(query, opts = {}, onEvent) {
  const qs = newsQueryString(query, opts)
  const path = `/news/briefing/stream${qs ? `?${qs}` : ''}`
  const options = { unfinishedMessage: 'The connection closed before the briefing finished.' }
  return retryWhileBusy((emit) => sseFetch(path, options, emit), onEvent, 'fetch')
}

// ---------------------------------------------------------------------------
// Agent API (API_CONTRACT.md section 5). Used by src/agent/** and QueryPanel.
// ---------------------------------------------------------------------------

/**
 * GET /agent/tools. Resolves to the raw JSON ({ tools, limits }) when the
 * agent is enabled and to null when this backend has no agent (404, or a
 * 200 that is not the tools document, e.g. an SPA fallback page). Any other
 * failure (network, 5xx) rejects, so the caller can tell "disabled" from
 * "could not ask".
 */
export async function fetchAgentTools(opts = {}) {
  let res
  try {
    res = await request('/agent/tools', {
      headers: { Accept: 'application/json' },
      cache: 'no-store',
      signal: opts.signal,
    })
  } catch (err) {
    if (err?.name === 'AbortError') throw err
    const e = new Error(UNREACHABLE)
    e.network = true
    throw e
  }
  if (AGENT_UNAVAILABLE_STATUSES.includes(res.status)) return null
  if (!res.ok) {
    const e = new Error(`HTTP ${res.status}`)
    e.status = res.status
    throw e
  }
  let json
  try {
    json = await res.json()
  } catch {
    return null
  }
  if (!json || typeof json !== 'object' || !Array.isArray(json.tools)) return null
  return json
}

/**
 * POST /agent/stream. `body` is the AgentRequest { query, history, entities }.
 * onEvent(name, data) receives agent_step / candidate / stories / briefing /
 * stage / error / done, plus 'connection-error' (see sseFetch; 429/503 carry
 * kind 'rate_limit' / 'busy' and retryAfter). Returns an abort function.
 */
export function streamAgent(body, onEvent) {
  const options = {
    method: 'POST',
    body,
    expectSse: true,
    friendlyHttp: true,
    idleMs: 60_000,
    unfinishedMessage: 'The connection closed before the answer was finished.',
  }
  return retryWhileBusy((emit) => sseFetch('/agent/stream', options, emit), onEvent)
}

// ---------------------------------------------------------------------------
// Watchlist API (watch.py). Used by src/watch/**.
// ---------------------------------------------------------------------------

/**
 * One /watch call. `key` is the browser's random list key (sent as a header, never in a URL). Resolves to the JSON body;
 * rejects with an Error whose `status` is the HTTP status and whose message is safe to show.
 */
export async function watchRequest(path, key, { method = 'GET', body } = {}) {
  let res
  try {
    res = await request(path, {
      method,
      cache: 'no-store',
      headers: {
        Accept: 'application/json',
        ...(key ? { 'X-Watch-Key': key } : {}),
        ...(body ? { 'Content-Type': 'application/json' } : {}),
      },
      body: body ? JSON.stringify(body) : undefined,
    })
  } catch {
    throw new Error(UNREACHABLE)
  }
  if (!res.ok) {
    const { detail } = await readHttpFailure(res)
    const err = new Error(detail || 'The watchlist could not be updated. Please try again.')
    err.status = res.status
    throw err
  }
  return res.json()
}
