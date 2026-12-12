// Owns the lifecycle of one agent run: opens POST /agent/stream, folds every
// SSE event through the pure reducer in agentModel.js, and guarantees that
// only the most recent run can ever update the state (rapid re-submits,
// unmount and StrictMode's simulated unmount are all safe).

import { useCallback, useEffect, useReducer, useRef } from 'react'
import { AGENT_UNAVAILABLE_STATUSES, streamAgent } from '../api'
import { agentReducer, initialAgentState } from './agentModel'

export function useAgentRun() {
  const [state, dispatch] = useReducer(agentReducer, initialAgentState)
  const runRef = useRef(0)
  const abortRef = useRef(null)

  const stop = useCallback(() => {
    runRef.current += 1 // invalidates every in-flight callback
    abortRef.current?.()
    abortRef.current = null
  }, [])

  // Unmount (and StrictMode's simulated unmount) closes whatever is running.
  useEffect(() => stop, [stop])

  /**
   * start(body, { limits, onUnavailable }): body is the AgentRequest. If the
   * very first thing that happens is "this backend has no agent" (404 and
   * friends, e.g. the flag was switched off after the capability probe),
   * `onUnavailable` is called instead of showing an error, so the caller can
   * run the classic pipeline.
   */
  const start = useCallback((body, { limits = null, onUnavailable } = {}) => {
    abortRef.current?.()
    const runId = ++runRef.current
    dispatch({ type: 'start', runId, query: body.query, at: Date.now(), limits })
    let sawEvent = false
    abortRef.current = streamAgent(body, (name, data) => {
      if (runRef.current !== runId) return
      if (name !== 'connection-error') sawEvent = true
      if (
        name === 'connection-error' &&
        !sawEvent &&
        onUnavailable &&
        (AGENT_UNAVAILABLE_STATUSES.includes(data?.status) || data?.kind === 'unexpected')
      ) {
        dispatch({ type: 'reset' })
        onUnavailable()
        return
      }
      dispatch({ type: 'sse', name, data, at: Date.now() })
    })
    return runId
  }, [])

  const abort = useCallback(() => {
    dispatch({ type: 'abort', at: Date.now() })
    stop()
  }, [stop])

  const reset = useCallback(() => {
    stop()
    dispatch({ type: 'reset' })
  }, [stop])

  return { state, start, abort, reset }
}
