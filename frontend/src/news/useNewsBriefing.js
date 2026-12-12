// Owns the lifecycle of one briefing request: opens the SSE stream, folds
// stage / stories / briefing / error / done events into view state, and
// guarantees that only the most recent request can ever update that state
// (rapid searches, unmount and StrictMode double-effects are all safe).

import { useCallback, useEffect, useReducer, useRef } from 'react'
import { fetchNewsBriefing, streamNewsBriefing } from '../api'
import { cleanText, normalizeBriefing, normalizeNewsPayload } from './newsModel'

export const STEPS = [
  { step: 'fetch', label: 'Checking sources' },
  { step: 'cluster', label: 'Grouping stories' },
  { step: 'synthesize', label: 'Writing briefing' },
]

const initialState = {
  runId: 0,
  phase: 'idle', // idle | loading | ready | error
  streaming: false,
  refreshing: false,
  stages: [], // [{ step, status: running|done|failed, label }]
  data: null, // normalised payload (stories, stats, ...)
  market: null,
  topics: [],
  briefing: null,
  briefingState: 'idle', // idle | pending | ready | error | unavailable
  briefingMessage: '',
  notices: [],
  error: null, // { message, status? } when the whole request failed
  done: null, // { ok, durationMs }
}

function upsertStage(stages, stage) {
  const i = stages.findIndex((s) => s.step === stage.step)
  if (i === -1) return [...stages, stage]
  const next = [...stages]
  next[i] = { ...next[i], ...stage }
  return next
}

function settleStages(stages, status) {
  return stages.map((s) => (s.status === 'running' ? { ...s, status } : s))
}

function reducer(state, action) {
  if (action.type === 'start') {
    const keep = action.keepPrev && state.data
    return {
      ...initialState,
      runId: action.runId,
      phase: keep ? 'ready' : 'loading',
      streaming: true,
      refreshing: Boolean(keep),
      data: keep ? state.data : null,
      market: keep ? state.market : null,
      topics: state.topics, // keep the trending row stable while loading
      briefing: keep ? state.briefing : null,
      briefingState: keep ? state.briefingState : 'pending',
      briefingMessage: keep ? state.briefingMessage : '',
    }
  }
  // Ignore anything that belongs to a superseded request.
  if (action.runId !== state.runId) return state

  switch (action.type) {
    case 'stage':
      return { ...state, stages: upsertStage(state.stages, action.stage) }
    case 'stories':
      return {
        ...state,
        phase: 'ready',
        refreshing: false,
        data: action.payload,
        market: action.payload.market,
        topics: action.payload.topics,
        briefing: null,
        briefingState: 'pending',
        briefingMessage: '',
        stages: upsertStage(upsertStage(state.stages, { step: 'fetch', status: 'done' }), { step: 'cluster', status: 'done' }),
      }
    case 'briefing':
      return action.briefing
        ? { ...state, briefing: action.briefing, briefingState: 'ready', briefingMessage: '', stages: upsertStage(state.stages, { step: 'synthesize', status: 'done' }) }
        : { ...state, briefingState: 'unavailable', briefingMessage: 'The briefing came back empty.', stages: settleStages(state.stages, 'failed') }
    case 'soft-error': {
      // A non-fatal backend error while stories are already on screen.
      if (action.step === 'synthesize' || action.step === 'briefing' || action.step === 'llm') {
        return { ...state, briefingState: 'error', briefingMessage: action.message, stages: settleStages(state.stages, 'failed') }
      }
      return { ...state, notices: [...state.notices, action.message] }
    }
    case 'done': {
      if (!state.data) {
        return {
          ...state,
          phase: 'error',
          streaming: false,
          refreshing: false,
          error: { message: action.message || 'The backend finished without returning any stories.' },
          stages: settleStages(state.stages, 'failed'),
          done: { ok: false, durationMs: action.durationMs },
        }
      }
      const pending = state.briefingState === 'pending'
      return {
        ...state,
        streaming: false,
        refreshing: false,
        done: { ok: action.ok, durationMs: action.durationMs },
        briefingState: pending ? 'unavailable' : state.briefingState,
        briefingMessage: pending ? 'No AI briefing was produced for this result.' : state.briefingMessage,
        stages: settleStages(state.stages, pending ? 'failed' : 'done'),
      }
    }
    case 'connection-lost':
      // Stories already arrived: keep them, just report the briefing as interrupted.
      return {
        ...state,
        streaming: false,
        refreshing: false,
        done: { ok: false },
        briefingState: state.briefingState === 'pending' ? 'error' : state.briefingState,
        briefingMessage: state.briefingState === 'pending' ? 'Connection lost before the AI briefing finished.' : state.briefingMessage,
        stages: settleStages(state.stages, 'failed'),
      }
    case 'fallback':
      return {
        ...state,
        phase: 'ready',
        streaming: false,
        refreshing: false,
        data: action.payload,
        market: action.payload.market,
        topics: action.payload.topics,
        briefing: null,
        briefingState: 'unavailable',
        briefingMessage: 'The live AI briefing is unavailable, so only the sources and stories are shown.',
        stages: [
          { step: 'fetch', status: 'done' },
          { step: 'cluster', status: 'done' },
        ],
        done: { ok: true, durationMs: action.payload.stats?.durationMs ?? null },
      }
    case 'fatal':
      return {
        ...state,
        phase: 'error',
        streaming: false,
        refreshing: false,
        data: null,
        error: { message: action.message, status: action.status },
        stages: settleStages(state.stages, 'failed'),
        done: { ok: false },
      }
    default:
      return state
  }
}

export function useNewsBriefing() {
  const [state, dispatch] = useReducer(reducer, initialState)
  const runIdRef = useRef(0)
  const abortRef = useRef(null)

  const cancel = useCallback(() => {
    runIdRef.current += 1 // invalidates every in-flight callback
    abortRef.current?.()
    abortRef.current = null
  }, [])

  // Unmount (and StrictMode's simulated unmount) cancels whatever is running.
  useEffect(() => cancel, [cancel])

  const run = useCallback((params, { keepPrev = false } = {}) => {
    abortRef.current?.()
    const runId = ++runIdRef.current
    const live = () => runIdRef.current === runId
    dispatch({ type: 'start', runId, keepPrev })

    const opts = { hours: params.hours, category: params.category, limit: 30, refresh: params.refresh }
    let payload = null
    let lastError = null
    let fallbackCtl = null

    const fallback = (streamMessage) => {
      fallbackCtl = new AbortController()
      fetchNewsBriefing(params.query, { ...opts, signal: fallbackCtl.signal })
        .then((raw) => {
          if (!live()) return
          const p = normalizeNewsPayload(raw)
          if (!p) throw new Error('Unreadable response')
          dispatch({ type: 'fallback', runId, payload: p })
        })
        .catch((err) => {
          if (!live() || err?.name === 'AbortError') return
          const message = err?.status
            ? `The backend answered HTTP ${err.status}.`
            : streamMessage || 'Could not reach the Sentinel backend.'
          dispatch({ type: 'fatal', runId, message, status: err?.status })
        })
    }

    const stopStream = streamNewsBriefing(params.query, opts, (name, data) => {
      if (!live()) return
      switch (name) {
        case 'stage': {
          const step = cleanText(data?.step, 24)
          if (!step) break
          const status = data.status === 'done' ? 'done' : 'running'
          dispatch({ type: 'stage', runId, stage: { step, status, label: cleanText(data.label, 120) } })
          break
        }
        case 'stories': {
          const p = normalizeNewsPayload(data)
          if (!p) {
            lastError = { message: 'The backend returned an unreadable stories payload.' }
            break
          }
          payload = p
          dispatch({ type: 'stories', runId, payload: p })
          break
        }
        case 'briefing': {
          if (!payload) break
          dispatch({ type: 'briefing', runId, briefing: normalizeBriefing(data, payload.stories) })
          break
        }
        case 'error': {
          const message = cleanText(data?.message, 240) || 'The backend reported an error.'
          lastError = { step: cleanText(data?.step, 24), message }
          if (payload) dispatch({ type: 'soft-error', runId, step: lastError.step, message })
          break
        }
        case 'done':
          dispatch({
            type: 'done',
            runId,
            ok: data?.ok !== false,
            durationMs: typeof data?.duration_ms === 'number' ? data.duration_ms : null,
            message: lastError?.message,
          })
          break
        case 'connection-error':
          if (payload) dispatch({ type: 'connection-lost', runId })
          else if (lastError) dispatch({ type: 'fatal', runId, message: lastError.message })
          else fallback(cleanText(data?.message, 200))
          break
        default:
          break
      }
    })

    abortRef.current = () => {
      stopStream()
      fallbackCtl?.abort()
    }
  }, [])

  return { state, run, cancel }
}
