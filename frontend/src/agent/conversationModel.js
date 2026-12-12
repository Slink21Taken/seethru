// Pure helpers for follow-up memory. The backend is stateless: the client keeps
// the last few turns and the entities the server returned (done.agent.entities)
// and sends both back with the next request. Everything here mirrors the
// limits and validators of sentinel_agent/schemas.py so a request is never
// rejected (HTTP 422) because of something we stored earlier.
//
// No React in here, so it is testable with plain node.

import { cleanText } from '../news/newsModel.js'

export const MAX_TURNS = 6
export const MAX_TURN_CHARS = 600
export const MAX_ENTITIES = 5
export const MAX_QUERY_CHARS = 500
export const STORAGE_KEY = 'sentinel.agent.conversation.v1'

const EVM = /^0x[a-fA-F0-9]{40}$/
const SOLANA = /^[1-9A-HJ-NP-Za-km-z]{32,44}$/
const TICKER = /^[A-Za-z0-9]{1,15}$/
const CHAINS = new Set(['solana', 'ethereum', 'base', 'bsc', 'arbitrum', 'polygon', 'optimism', 'avalanche'])

/** One EntityRef the server will accept, or null. A ticker or a valid address is required. */
export function sanitizeEntity(raw) {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null
  const out = {}
  if (typeof raw.ticker === 'string') {
    const t = raw.ticker.trim().replace(/^\$/, '')
    if (TICKER.test(t)) out.ticker = t.toUpperCase()
  }
  if (typeof raw.address === 'string') {
    const a = raw.address.trim()
    if (EVM.test(a) || SOLANA.test(a)) out.address = a
  }
  if (!out.ticker && !out.address) return null
  if (typeof raw.chain === 'string') {
    const c = raw.chain.trim().toLowerCase()
    if (CHAINS.has(c)) out.chain = c
  }
  const name = cleanText(raw.name, 60)
  if (name) out.name = name
  return out
}

/** Valid, de-duplicated entities, at most MAX_ENTITIES. */
export function sanitizeEntities(raw) {
  if (!Array.isArray(raw)) return []
  const seen = new Set()
  const out = []
  for (const item of raw) {
    const e = sanitizeEntity(item)
    if (!e) continue
    const key = e.address ? `a:${e.address.toLowerCase()}` : `t:${e.ticker}:${e.chain ?? ''}`
    if (seen.has(key)) continue
    seen.add(key)
    out.push(e)
    if (out.length >= MAX_ENTITIES) break
  }
  return out
}

export function sanitizeTurns(raw) {
  if (!Array.isArray(raw)) return []
  const out = []
  for (const t of raw) {
    if (!t || (t.role !== 'user' && t.role !== 'assistant')) continue
    const text = cleanText(t.text, MAX_TURN_CHARS)
    if (!text) continue
    out.push({ role: t.role, text })
  }
  return out.slice(-MAX_TURNS)
}

/** A plain-text excerpt of a markdown answer, for the history sent back to the model. */
export function plainExcerpt(markdown, max = MAX_TURN_CHARS) {
  const text = String(markdown ?? '')
    .replace(/```[\s\S]*?```/g, ' ')
    .replace(/!\[[^\]]*\]\([^)]*\)/g, ' ')
    .replace(/\[([^\]]+)\]\([^)]*\)/g, '$1')
    .replace(/\[(?:E\d{1,3})(?:\s*,\s*E\d{1,3})*\]/g, '')
    .replace(/[*_`#>|~]/g, '')
    .replace(/^\s*[-+]\s+/gm, '')
    .replace(/\s+/g, ' ')
    .replace(/\s+([.,;:!?])/g, '$1')
  return cleanText(text, max)
}

/** Append one user/assistant exchange and keep only the last MAX_TURNS turns. */
export function appendExchange(turns, userText, assistantText) {
  const next = sanitizeTurns(turns)
  const user = cleanText(userText, MAX_TURN_CHARS)
  const assistant = plainExcerpt(assistantText)
  if (user) next.push({ role: 'user', text: user })
  if (assistant) next.push({ role: 'assistant', text: assistant })
  return next.slice(-MAX_TURNS)
}

/** The AgentRequest body for POST /agent/stream. */
export function buildAgentRequest(query, conversation) {
  return {
    query: String(query ?? '').trim().slice(0, MAX_QUERY_CHARS),
    history: sanitizeTurns(conversation?.turns),
    entities: sanitizeEntities(conversation?.entities),
  }
}

export function entityLabel(e) {
  if (!e) return ''
  if (e.ticker) return `$${e.ticker}`
  if (e.name) return e.name
  if (e.address) return `${e.address.slice(0, 4)}…${e.address.slice(-4)}`
  return ''
}

/** "Following up on $WIF and $BONK" (null when there is nothing to follow up on). */
export function describeContext(conversation) {
  const labels = sanitizeEntities(conversation?.entities).map(entityLabel).filter(Boolean)
  if (labels.length === 0) return null
  const shown = labels.slice(0, 3)
  const extra = labels.length - shown.length
  const joined = shown.length > 1 ? `${shown.slice(0, -1).join(', ')} and ${shown[shown.length - 1]}` : shown[0]
  return `Following up on ${joined}${extra > 0 ? ` +${extra}` : ''}`
}

export const EMPTY_CONVERSATION = Object.freeze({ turns: [], entities: [] })

export function parseConversation(json) {
  try {
    const raw = typeof json === 'string' ? JSON.parse(json) : json
    return { turns: sanitizeTurns(raw?.turns), entities: sanitizeEntities(raw?.entities) }
  } catch {
    return { turns: [], entities: [] }
  }
}

/** Fold a finished run into the conversation. Entities are replaced only when the server sent the key. */
export function recordExchange(conversation, { query, answer, entities }) {
  return {
    turns: appendExchange(conversation?.turns, query, answer),
    entities: Array.isArray(entities) ? sanitizeEntities(entities) : sanitizeEntities(conversation?.entities),
  }
}

// -- storage (sessionStorage only; injected so tests can pass a fake) -----------------

export function loadConversation(storage) {
  try {
    return parseConversation(storage?.getItem(STORAGE_KEY))
  } catch {
    return { turns: [], entities: [] }
  }
}

export function saveConversation(storage, conversation) {
  try {
    if (!conversation || (conversation.turns.length === 0 && conversation.entities.length === 0)) {
      storage?.removeItem(STORAGE_KEY)
    } else {
      storage?.setItem(
        STORAGE_KEY,
        JSON.stringify({ turns: sanitizeTurns(conversation.turns), entities: sanitizeEntities(conversation.entities) }),
      )
    }
  } catch {
    // storage full / blocked (private mode): memory just lasts for the page view
  }
}
