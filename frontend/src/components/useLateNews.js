// Headlines for a token report. The server sends the report as soon as the checks are done; when the headline search is still
// running it says so (`news_pending`), and the page asks for the result of that same search here.
//
// Returns null (nothing to show), { waiting: true }, { context } or { context: null, failed }.

import { useEffect, useState } from 'react'
import { fetchNewsContext } from '../api'

export function useLateNews(candidate, ask) {
  const context = candidate?.news_context
  const term = context ? null : candidate?.news_pending
  const [late, setLate] = useState(null)

  useEffect(() => {
    if (!term || !ask) return undefined
    const ctl = new AbortController()
    fetchNewsContext(term, { signal: ctl.signal })
      .then((d) => setLate({ context: d?.news_context ?? null }))
      .catch(() => {
        if (!ctl.signal.aborted) setLate({ context: null, failed: true })
      })
    return () => ctl.abort()
  }, [term, ask])

  if (context) return { context }
  if (!term) return null
  return late ?? { waiting: true }
}
