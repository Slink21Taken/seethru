// Follow-up memory for the (stateless) agent backend: the last two questions, their answers, and the tokens of the last
// answer. It lives as long as those answers are on the page: "New check" or a reload starts over, so an old question can
// never decide what "this token" means. See conversationModel.js for the limits, which mirror sentinel_agent/schemas.py.

import { useCallback, useRef, useState } from 'react'
import { EMPTY_CONVERSATION, recordExchange } from './conversationModel'

export function useConversation() {
  const [conversation, setConversation] = useState(EMPTY_CONVERSATION)
  const latest = useRef(conversation) // so that a submit handler always sees the newest memory

  const set = useCallback((next) => {
    latest.current = next
    setConversation(next)
  }, [])

  /** Fold a finished run in: { query, answer, entities }. */
  const record = useCallback((exchange) => set(recordExchange(latest.current, exchange)), [set])
  const clear = useCallback(() => set(EMPTY_CONVERSATION), [set])
  const snapshot = useCallback(() => latest.current, [])

  return { conversation, snapshot, record, clear }
}
