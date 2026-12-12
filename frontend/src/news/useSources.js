// Loads GET /sources (the per-outlet status registry) for the coverage
// card and the "Sources & coverage" drawer.

import { useCallback, useEffect, useRef, useState } from 'react'
import { fetchSources } from '../api'
import { normalizeSources } from './newsModel'

export function useSources() {
  const [state, setState] = useState({ status: 'loading', sources: [], error: '' })
  const ctlRef = useRef(null)

  const reload = useCallback(() => {
    ctlRef.current?.abort()
    const ctl = new AbortController()
    ctlRef.current = ctl
    fetchSources({ signal: ctl.signal })
      .then((raw) => {
        if (ctl.signal.aborted) return
        setState({ status: 'ready', sources: normalizeSources(raw), error: '' })
      })
      .catch((err) => {
        if (ctl.signal.aborted || err?.name === 'AbortError') return
        setState((prev) => ({ ...prev, status: 'error', error: err?.status ? `HTTP ${err.status}` : 'Could not reach the backend.' }))
      })
  }, [])

  useEffect(() => {
    reload()
    return () => ctlRef.current?.abort()
  }, [reload])

  return { ...state, reload }
}
