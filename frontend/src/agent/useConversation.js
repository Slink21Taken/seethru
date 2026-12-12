// Follow-up memory for the (stateless) agent backend: the last few turns and
// the entities the server returned, kept in sessionStorage only (gone when
// the tab closes) and sent back with the next request. See conversationModel.js
// for the limits, which mirror sentinel_agent/schemas.py.

import { useCallback, useEffect, useRef, useState } from 'react'
import { EMPTY_CONVERSATION, loadConversation, recordExchange, saveConversation } from './conversationModel'

function sessionStore() {
  try {
    return typeof window === 'undefined' ? null : window.sessionStorage
  } catch {
    return null // blocked storage: memory then lasts for this page view only
  }
}

export function useConversation() {
  const [conversation, setConversation] = useState(() => loadConversation(sessionStore()))
  const latest = useRef(conversation)

  useEffect(() => {
    latest.current = conversation
    saveConversation(sessionStore(), conversation)
  }, [conversation])

  /** Fold a finished run in: { query, answer, entities }. */
  const record = useCallback((exchange) => {
    setConversation((prev) => {
      const next = recordExchange(prev, exchange)
      latest.current = next
      return next
    })
  }, [])

  const clear = useCallback(() => {
    latest.current = EMPTY_CONVERSATION
    setConversation({ turns: [], entities: [] })
  }, [])

  // A ref mirror so a submit handler always sees the newest memory.
  const snapshot = useCallback(() => latest.current, [])

  return { conversation, snapshot, record, clear }
}
