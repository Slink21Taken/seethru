// "Is there an agent on this backend?" GET /agent/tools answers 404 when the
// SENTINEL_AGENT flag is off; the UI then silently keeps the classic flow.
//
// status: 'unknown' (not asked yet, or the backend could not be reached: the
// next submit asks again) | 'on' | 'off' (definitive for this page view).

import { useCallback, useEffect, useRef, useState } from 'react'
import { fetchAgentTools } from '../api'
import { normalizeAgentTools } from './agentModel'

const UNKNOWN = { status: 'unknown', tools: [], limits: null }
const OFF = { status: 'off', tools: [], limits: null }

export function useAgentCaps(enabled) {
  const [caps, setCaps] = useState(UNKNOWN)
  const capsRef = useRef(UNKNOWN)
  const probeRef = useRef(null)

  const commit = useCallback((next) => {
    capsRef.current = next
    setCaps(next)
    return next
  }, [])

  const probe = useCallback(() => {
    if (!probeRef.current) {
      probeRef.current = fetchAgentTools()
        .then((raw) => {
          const n = normalizeAgentTools(raw)
          return commit(n ? { status: 'on', ...n } : OFF)
        })
        .catch(() => UNKNOWN) // could not ask (offline, 5xx): try again on the next submit
        .finally(() => {
          probeRef.current = null
        })
    }
    return probeRef.current
  }, [commit])

  useEffect(() => {
    if (enabled) probe()
  }, [enabled, probe])

  /** Resolves to the current capability, asking the backend first if it is still unknown. */
  const resolve = useCallback(async () => (capsRef.current.status === 'unknown' ? probe() : capsRef.current), [probe])
  const markOff = useCallback(() => commit(OFF), [commit])

  return { caps, resolve, markOff }
}
