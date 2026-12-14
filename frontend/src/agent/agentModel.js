// Pure model for the live agent trace (API_CONTRACT.md section 5): a reducer
// that folds the SSE events of POST /agent/stream (agent_step, candidate,
// stories, briefing, stage, error, done, plus client-side connection errors)
// into one view model, and selectors that derive what the UI shows from it.
//
// No React and no DOM in here, so it runs under plain node (see
// tests/test_agent_frontend.py). The payload is built from model output and
// scraped third parties, so every string is normalised defensively: cleaned
// of markup / control / bidi characters, length-capped, and URLs are only
// ever kept when they are http(s). Unknown roles, phases and statuses are
// carried through as harmless slugs and rendered generically.
//
// Design rule from the contract: "the LLM orchestrates, rules decide".
//   - `why` is the MODEL's stated reason: it is stored apart, so the UI can
//     show it quoted and labelled, never as fact.
//   - `summary`, numbers, scores and evidence come from code.

import { cleanText, normalizeBriefing, normalizeNewsPayload, safeUrl } from '../news/newsModel.js'
import { sanitizeEntities } from './conversationModel.js'

export const ROLES = ['planner', 'verifier', 'skeptic', 'writer', 'router']
export const PHASES = ['plan', 'tool_start', 'tool_end', 'reflect', 'answer', 'fallback', 'budget']
const STATUSES = new Set(['running', 'ok', 'error', 'skipped'])

export const ROLE_META = {
  planner: { label: 'Planner', blurb: 'Decides which tools to call' },
  verifier: { label: 'Verifier', blurb: 'Checks the facts against sources' },
  skeptic: { label: 'Skeptic', blurb: 'Looks for gaps and contradictions' },
  writer: { label: 'Writer', blurb: 'Writes the answer from the evidence' },
  router: { label: 'Router', blurb: 'Chooses which path answers' },
}

export const PHASE_TITLES = {
  plan: 'Plan',
  tool_start: 'Tool call',
  tool_end: 'Tool result',
  reflect: 'Reflection',
  answer: 'Final answer',
  fallback: 'Deterministic fallback',
  budget: 'Budget limit',
}

// What the agent is doing, in words, for the live status line.
const TOOL_ACTIVITY = {
  check_token: 'Checking tokens',
  lookup_ticker: 'Looking up a ticker',
  compare_tokens: 'Comparing tokens',
  search_news: 'Searching news',
  uae_regulatory_search: 'Searching UAE regulatory news',
  check_uae_licence: 'Checking the VARA register',
  market_snapshot: 'Reading market data',
  verify_claim: 'Checking a claim',
}

const EVIDENCE_ID = /^[A-Za-z][A-Za-z0-9_-]{0,15}$/
const MAX_STEPS_KEPT = 80
const MAX_CANDIDATES = 12
const MAX_ERRORS = 8

// ---------------------------------------------------------------------------
// Small normalisers
// ---------------------------------------------------------------------------

const finite = (v) => (typeof v === 'number' && Number.isFinite(v) ? v : null)
const nonNeg = (v) => (typeof v === 'number' && Number.isFinite(v) && v >= 0 ? v : null)

/** A lowercase [a-z0-9_-] token, safe to use in a CSS class. '' when nothing usable is left. */
export function slug(value, max = 24) {
  return cleanText(value, max)
    .toLowerCase()
    .replace(/[^a-z0-9_-]+/g, '-')
    .replace(/^-+|-+$/g, '')
}

function toolName(value) {
  return cleanText(value, 48).replace(/[^\w.:-]/g, '')
}

function idText(value, max = 64) {
  if (typeof value === 'string' || typeof value === 'number') return cleanText(String(value), max)
  return ''
}

function scalarText(v, max = 60) {
  if (v == null) return ''
  if (typeof v === 'string' || typeof v === 'number' || typeof v === 'boolean') return cleanText(String(v), max)
  try {
    return cleanText(JSON.stringify(v), max)
  } catch {
    return ''
  }
}

/** Tool arguments as chips: arrays become one chip per element. */
export function argChips(args) {
  if (!args || typeof args !== 'object' || Array.isArray(args)) return []
  const out = []
  for (const [k, v] of Object.entries(args).slice(0, 8)) {
    const key = cleanText(k, 24)
    if (!key) continue
    for (const item of (Array.isArray(v) ? v : [v]).slice(0, 6)) {
      const text = scalarText(item)
      if (text) out.push({ key, text })
    }
  }
  return out.slice(0, 14)
}

function evidenceIds(raw) {
  if (!Array.isArray(raw)) return []
  const out = []
  for (const x of raw) {
    if (typeof x !== 'string') continue
    const id = x.trim()
    if (EVIDENCE_ID.test(id) && !out.includes(id)) out.push(id)
    if (out.length >= 24) break
  }
  return out
}

function normalizeSubcalls(raw) {
  if (!Array.isArray(raw)) return []
  return raw
    .map((s) => {
      if (!s || typeof s !== 'object') return null
      const tool = toolName(s.tool)
      if (!tool) return null
      const target = cleanText(s.target, 40) // which ticker / query the sub-call served (additive field)
      return { tool, status: STATUSES.has(s.status) ? s.status : 'unknown', ms: nonNeg(s.ms) == null ? null : Math.round(s.ms), ...(target ? { target } : {}) }
    })
    .filter(Boolean)
    .slice(0, 12)
}

// ---------------------------------------------------------------------------
// Budget
// ---------------------------------------------------------------------------

function pick(obj, keys) {
  if (!obj || typeof obj !== 'object') return null
  for (const k of keys) {
    const v = nonNeg(obj[k])
    if (v != null) return v
  }
  return null
}

/**
 * Budget snapshot from a step or from done.agent.budget. The documented shape
 * is Budget.snapshot() ({steps, max_steps, tool_calls, max_tool_calls, tokens,
 * max_tokens, elapsed_ms, max_ms}); a few aliases are accepted because the
 * contract only says `{...}`.
 */
export function normalizeBudget(raw) {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null
  const used = raw.used && typeof raw.used === 'object' ? raw.used : null
  const lim = [raw.limits, raw.limit, raw.max].find((x) => x && typeof x === 'object') ?? null
  const elapsedMs = pick(raw, ['elapsed_ms']) ?? pick(used, ['elapsed_ms'])
  const maxMs = pick(raw, ['max_ms']) ?? pick(lim, ['max_ms'])
  const out = {
    steps: pick(raw, ['steps', 'steps_used']) ?? pick(used, ['steps']),
    maxSteps: pick(raw, ['max_steps', 'steps_max']) ?? pick(lim, ['max_steps', 'steps']),
    toolCalls: pick(raw, ['tool_calls', 'tool_calls_used']) ?? pick(used, ['tool_calls']),
    maxToolCalls: pick(raw, ['max_tool_calls', 'tool_calls_max']) ?? pick(lim, ['max_tool_calls', 'tool_calls']),
    tokens: pick(raw, ['tokens', 'tokens_used', 'total_tokens']) ?? pick(used, ['tokens']),
    maxTokens: pick(raw, ['max_tokens', 'tokens_max']) ?? pick(lim, ['max_tokens', 'tokens']),
    seconds:
      elapsedMs != null ? elapsedMs / 1000 : pick(raw, ['seconds', 'elapsed_s', 'elapsed', 'seconds_used']) ?? pick(used, ['seconds', 'elapsed_s']),
    maxSeconds: maxMs != null ? maxMs / 1000 : pick(raw, ['max_seconds', 'seconds_max']) ?? pick(lim, ['max_seconds', 'seconds']),
  }
  return Object.values(out).every((v) => v == null) ? null : out
}

/** GET /agent/tools -> { tools: [{name, description}], limits } in view-model form. */
export function normalizeAgentTools(raw) {
  if (!raw || typeof raw !== 'object' || !Array.isArray(raw.tools)) return null
  const tools = raw.tools
    .map((t) => ({ name: toolName(t?.name), description: cleanText(t?.description, 200) }))
    .filter((t) => t.name)
    .slice(0, 24)
  const l = raw.limits && typeof raw.limits === 'object' ? raw.limits : {}
  const maxMs = pick(l, ['max_ms'])
  const limits = {
    maxSteps: pick(l, ['max_steps']),
    maxToolCalls: pick(l, ['max_tool_calls']),
    maxTokens: pick(l, ['max_tokens']),
    maxSeconds: pick(l, ['max_seconds']) ?? (maxMs != null ? maxMs / 1000 : null),
  }
  return { tools, limits }
}

// ---------------------------------------------------------------------------
// Steps
// ---------------------------------------------------------------------------

const STATUS_RANK = { unknown: 0, running: 0, skipped: 1, ok: 2, error: 2 }

/** One agent_step payload -> a defensive internal step, or null if it is not an object. */
export function normalizeStep(raw) {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null
  const seq = finite(raw.seq)
  const role = slug(raw.role) || 'agent'
  const phase = slug(raw.phase) || 'step'
  const status = STATUSES.has(raw.status) ? raw.status : 'unknown'
  const ms = nonNeg(raw.ms)
  const attempts = nonNeg(raw.attempts)
  return {
    runId: idText(raw.run_id),
    seq: seq == null ? null : Math.trunc(seq),
    role,
    phase,
    status,
    tool: toolName(raw.tool),
    callId: idText(raw.call_id),
    args: argChips(raw.args),
    why: cleanText(raw.why, 200),
    summary: cleanText(raw.summary, 320),
    evidence: evidenceIds(raw.evidence),
    ms: ms == null ? null : Math.round(ms),
    attempts: attempts == null || attempts < 1 ? null : Math.min(99, Math.round(attempts)),
    model: cleanText(raw.model, 60),
    subcalls: normalizeSubcalls(raw.subcalls),
    budget: normalizeBudget(raw.budget),
  }
}

function stepKey(s) {
  if (s.seq != null) return `s${s.seq}`
  if (s.callId) return `c${s.callId}:${s.phase}`
  return `p:${s.role}:${s.phase}:${s.tool}:${s.summary}`
}

// A later duplicate may add detail but never move a step backwards (ok -> running).
function mergeStep(prev, next) {
  const out = { ...prev }
  for (const [k, v] of Object.entries(next)) {
    if (k === 'status' || k === 'order' || k === 'arrival') continue
    const empty = v == null || v === '' || (Array.isArray(v) && v.length === 0)
    if (!empty) out[k] = v
  }
  out.status = (STATUS_RANK[next.status] ?? 0) >= (STATUS_RANK[prev.status] ?? 0) ? next.status : prev.status
  return out
}

function roleMeta(role) {
  const known = ROLE_META[role]
  if (known) return { ...known, known: true }
  const label = role ? role.charAt(0).toUpperCase() + role.slice(1).replace(/[-_]+/g, ' ') : 'Agent'
  return { label, blurb: 'Agent step', known: false }
}

function buildItem(id, start, end) {
  const a = start ?? end
  const b = end ?? start
  const status = end ? end.status : start.status
  const evidence = [...new Set([...(start?.evidence ?? []), ...(end?.evidence ?? [])])]
  return {
    id,
    kind: 'call',
    role: a.role,
    phase: 'tool',
    status,
    tool: a.tool || b.tool,
    callId: a.callId || b.callId,
    args: start?.args?.length ? start.args : end?.args ?? [],
    why: start?.why || end?.why || '',
    summary: end?.summary || start?.summary || '',
    evidence,
    ms: end?.ms ?? start?.ms ?? null,
    attempts: end?.attempts ?? start?.attempts ?? null,
    model: end?.model || start?.model || '',
    subcalls: end?.subcalls?.length ? end.subcalls : start?.subcalls ?? [],
    seq: a.seq,
    order: Math.min(start?.order ?? Infinity, end?.order ?? Infinity),
  }
}

function mergeItems(open, done) {
  const out = { ...open }
  for (const [k, v] of Object.entries(done)) {
    if (k === 'id' || k === 'seq' || k === 'order' || k === 'kind') continue
    const empty = v == null || v === '' || (Array.isArray(v) && v.length === 0)
    if (!empty) out[k] = v
  }
  return out
}

function standaloneItem(s) {
  return {
    id: `step-${s.seq ?? s.order}-${s.phase}`,
    kind: 'step',
    role: s.role,
    phase: s.phase,
    status: s.status,
    tool: s.tool,
    callId: s.callId,
    args: s.args,
    why: s.why,
    summary: s.summary,
    evidence: s.evidence,
    ms: s.ms,
    attempts: s.attempts,
    model: s.model,
    subcalls: s.subcalls,
    seq: s.seq,
    order: s.order,
  }
}

/**
 * Steps (any arrival order, duplicates already merged) -> display items.
 * A tool_start and tool_end that share a call_id become ONE call item whose
 * status is the end's; a tool_end without call_id pairs with the oldest open
 * start of the same tool. Legacy `stage` rows (deterministic fallback) are
 * interleaved by arrival.
 */
export function deriveTimeline(stepsByKey, stages = []) {
  const sorted = Object.values(stepsByKey).sort((a, b) => a.order - b.order || a.arrival - b.arrival)
  const entries = [
    ...sorted.map((s) => ({ order: s.order, arrival: s.arrival, step: s })),
    ...stages.map((g) => ({ order: g.order, arrival: g.arrival, stage: g })),
  ].sort((a, b) => a.order - b.order || a.arrival - b.arrival)

  const items = []
  const byCall = new Map() // callId -> { start, end, index }
  const anonOpen = [] // anonymous tool_start records waiting for a tool_end
  const openSteps = new Map() // role|phase|tool -> index of a standalone step still "running" (e.g. writer: "Writing the answer…")

  const place = (rec, index) => {
    const anchor = rec.start ?? rec.end
    const id = anchor.callId ? `call-${anchor.callId}` : `call-s${anchor.order}`
    items[index] = buildItem(id, rec.start, rec.end)
  }

  for (const entry of entries) {
    if (entry.stage) {
      const g = entry.stage
      items.push({
        id: `stage-${g.step}`,
        kind: 'stage',
        role: 'router',
        phase: 'stage',
        status: g.status,
        tool: '',
        callId: '',
        args: [],
        why: '',
        summary: g.label,
        evidence: [],
        ms: null,
        attempts: null,
        model: '',
        subcalls: [],
        seq: null,
        order: g.order,
      })
      continue
    }
    const s = entry.step
    const isStart = s.phase === 'tool_start'
    const isEnd = s.phase === 'tool_end'
    if (!isStart && !isEnd) {
      // The real backend sends the writer step twice (running, then ok) without a call_id: show it once.
      const key = `${s.role}|${s.phase}|${s.tool}`
      const item = standaloneItem(s)
      const at = openSteps.get(key)
      if (at != null && s.status !== 'running') {
        items[at] = mergeItems(items[at], item)
        openSteps.delete(key)
      } else {
        if (s.status === 'running') openSteps.set(key, items.length)
        items.push(item)
      }
      continue
    }
    if (s.callId) {
      let rec = byCall.get(s.callId)
      if (!rec) {
        rec = { start: null, end: null, index: items.length }
        byCall.set(s.callId, rec)
        items.push(null)
      }
      if (isStart) rec.start = s
      else rec.end = s
      place(rec, rec.index)
      continue
    }
    if (isStart) {
      const rec = { start: s, end: null, index: items.length }
      anonOpen.push(rec)
      items.push(null)
      place(rec, rec.index)
    } else {
      const at = anonOpen.findIndex((r) => !r.end && (!s.tool || !r.start.tool || r.start.tool === s.tool))
      if (at !== -1) {
        const rec = anonOpen[at]
        rec.end = s
        anonOpen.splice(at, 1)
        place(rec, rec.index)
      } else {
        const rec = { start: null, end: s, index: items.length }
        items.push(null)
        place(rec, rec.index)
      }
    }
  }
  return items.filter(Boolean)
}

/** Consecutive items of one role are grouped under a role header. */
export function groupTimeline(items) {
  const groups = []
  for (const item of items) {
    const last = groups[groups.length - 1]
    if (last && last.role === item.role) last.items.push(item)
    else groups.push({ role: item.role, ...roleMeta(item.role), items: [item] })
  }
  return groups
}

/** A short title for a timeline item. */
export function itemTitle(item) {
  if (item.kind === 'call') return item.tool || 'Tool call'
  if (item.kind === 'stage') return item.summary || 'Pipeline step'
  return PHASE_TITLES[item.phase] || (item.phase && item.phase !== 'step' ? item.phase.replace(/[-_]+/g, ' ') : 'Step')
}

// ---------------------------------------------------------------------------
// Why the answer was computed by rules (agent.fallback codes, API_CONTRACT.md section 5)
// ---------------------------------------------------------------------------

const FALLBACK_REASONS = {
  llm_unavailable: 'the language model could not be reached',
  daily_token_budget: 'the daily AI token budget is used up',
  internal_error: 'the agent hit an internal error',
  validation: 'the model’s draft did not pass the evidence checks',
  writer_unavailable: 'the answer writer was unavailable',
}

/**
 * Banner copy for a run that was not written by the model. mode "fallback" =
 * the whole deterministic pipeline ran; mode "agent" with a code = the agent
 * collected evidence but the answer was composed in code from it.
 */
export function fallbackNotice(fallback, mode) {
  if (!fallback) return null
  const code = fallback.reason || ''
  const why = FALLBACK_REASONS[code] ?? (code ? code.replace(/_/g, ' ') : '')
  const composed = mode !== 'fallback'
  return {
    title: composed ? 'Answer composed by code from the evidence' : 'Answered by rules, not by the AI agent',
    body: composed
      ? 'The model could not finish the written answer, so it was composed by code from the evidence collected so far. Risk scores and verification labels are produced by deterministic code either way.'
      : 'The LLM was unavailable or over budget — answer computed by rules. Risk scores and verification labels are produced by deterministic code either way.',
    reason: why ? why.charAt(0).toUpperCase() + why.slice(1) : '',
  }
}

// ---------------------------------------------------------------------------
// Evidence, candidates, claims, answer
// ---------------------------------------------------------------------------

const KIND_LABELS = {
  token_fact: 'Token fact',
  news_story: 'News story',
  market: 'Market data',
  claim_evidence: 'Claim evidence',
  news_summary: 'News summary',
  news_context: 'News context',
  ticker_match: 'Ticker match',
  register: 'Official register',
  tool_status: 'Tool status',
}

/** DOM id of an evidence row (ids are validated to [A-Za-z0-9_-]). */
export const evidenceDomId = (id) => `ag-ev-${id}`

export function evidenceKindLabel(kind) {
  if (KIND_LABELS[kind]) return KIND_LABELS[kind]
  return kind ? kind.charAt(0).toUpperCase() + kind.slice(1).replace(/[-_]+/g, ' ') : 'Evidence'
}

function fmtFact(v) {
  if (typeof v === 'number' && Number.isFinite(v)) {
    const abs = Math.abs(v)
    if (abs >= 1000) return Math.round(v).toLocaleString('en-US')
    return String(Number.isInteger(v) ? v : Number(v.toPrecision(4)))
  }
  if (typeof v === 'boolean') return v ? 'yes' : 'no'
  return cleanText(String(v), 40)
}

/** Evidence.to_dict() -> { id, kind, source, text, url (http/https or null), facts }. */
export function normalizeEvidence(raw) {
  if (!raw || typeof raw !== 'object') return null
  const id = typeof raw.id === 'string' ? raw.id.trim() : ''
  if (!EVIDENCE_ID.test(id)) return null
  const facts = []
  if (raw.data && typeof raw.data === 'object' && !Array.isArray(raw.data)) {
    for (const [k, v] of Object.entries(raw.data)) {
      if (v == null || typeof v === 'object') continue
      const key = cleanText(k, 28)
      const value = fmtFact(v)
      if (key && value) facts.push({ key: key.replace(/_/g, ' '), value })
      if (facts.length >= 6) break
    }
  }
  return {
    id,
    kind: slug(raw.kind, 32),
    source: cleanText(raw.source, 80),
    text: cleanText(raw.text, 320),
    url: safeUrl(raw.url),
    facts,
  }
}

function normalizeClaims(raw) {
  if (!Array.isArray(raw)) return []
  return raw
    .map((c) => {
      if (!c || typeof c !== 'object') return null
      const text = cleanText(c.text, 320)
      if (!text) return null
      return { text, evidenceIds: evidenceIds(c.evidence_ids) }
    })
    .filter(Boolean)
    .slice(0, 16)
}

// 0..1 only. Anything else (a percentage, a negative, a hostile 1.7) is "not provided":
// guessing would put a made-up number next to the word "evidence-checked".
function normalizeConfidence(v) {
  const n = finite(v)
  return n != null && n >= 0 && n <= 1 ? n : null
}

const looksLikeCandidate = (o) => o && typeof o === 'object' && ('score' in o || 'tool_results' in o || 'claim_type' in o)

function candidateKey(c, label, index) {
  if (c.contract_address) return `a:${String(c.contract_address).toLowerCase()}:${c.chain ?? ''}`
  if (c.ticker) return `t:${String(c.ticker).toUpperCase()}:${c.claim_type ?? ''}`
  if (label) return `l:${label}`
  if (c.summary) return `s:${String(c.summary).slice(0, 80)}`
  return `i:${index}`
}

function addCandidate(list, data, afterSeq = 0) {
  const candidate = data && typeof data === 'object' && data.candidate && typeof data.candidate === 'object' ? data.candidate : looksLikeCandidate(data) ? data : null
  if (!candidate) return list
  const label = cleanText(data.label, 60)
  const key = candidateKey(candidate, label, list.length)
  const entry = { key, label, candidate, afterSeq }
  const at = list.findIndex((x) => x.key === key)
  if (at !== -1) {
    const next = [...list]
    next[at] = entry
    return next
  }
  return [...list, entry].slice(0, MAX_CANDIDATES)
}

// ---------------------------------------------------------------------------
// News (stories / briefing), namespaced so DOM ids never clash with the News tab
// ---------------------------------------------------------------------------

const STORY_PREFIX = 'ag-'

function prefixStories(rawStories, tag) {
  return rawStories.map((s, i) => {
    const base = s && typeof s === 'object' && s.id != null && String(s.id).trim() ? String(s.id) : `${tag}-${i}`
    return { ...s, id: `${STORY_PREFIX}${base}` }
  })
}

function parseStoriesEvent(data, tag) {
  const raw = Array.isArray(data) ? { stories: data } : data
  if (!raw || typeof raw !== 'object') return null
  const stories = Array.isArray(raw.stories) ? prefixStories(raw.stories, tag) : []
  return normalizeNewsPayload({ ...raw, stories })
}

function mergeStories(prev, next) {
  if (!next) return prev
  if (!prev) return next
  const seen = new Set(prev.stories.map((s) => s.id))
  const stories = [...prev.stories, ...next.stories.filter((s) => !seen.has(s.id))]
  stories.forEach((s, i) => {
    s.index = i + 1
  })
  return { ...prev, stories }
}

function parseBriefing(raw, stories) {
  if (!raw || typeof raw !== 'object' || !stories) return null
  const mapped = {
    ...raw,
    key_points: Array.isArray(raw.key_points)
      ? raw.key_points.map((k) => ({ ...k, story_ids: Array.isArray(k?.story_ids) ? k.story_ids.map((x) => `${STORY_PREFIX}${x}`) : [] }))
      : raw.key_points,
  }
  return normalizeBriefing(mapped, stories.stories)
}

// ---------------------------------------------------------------------------
// Citations: "[E1]" / "(E1, E2)" markers in the answer text
// ---------------------------------------------------------------------------

const EVIDENCE_CITE = /[[(](E\d{1,3}(?:\s*[,;]\s*E\d{1,3})*)[\])]/g

/**
 * Split text into plain strings and { cite: 'E1' } markers. Ids that are not in
 * `known` stay literal text (never offer a link to evidence that does not exist).
 */
export function splitEvidenceCites(text, known) {
  const out = []
  let last = 0
  for (const m of String(text).matchAll(EVIDENCE_CITE)) {
    const ids = m[1].split(/\s*[,;]\s*/)
    if (!ids.every((id) => known.has(id))) continue
    if (m.index > last) out.push(text.slice(last, m.index))
    ids.forEach((id) => out.push({ cite: id }))
    last = m.index + m[0].length
  }
  if (last < text.length) out.push(text.slice(last))
  return out
}

// ---------------------------------------------------------------------------
// Reducer
// ---------------------------------------------------------------------------

export const initialAgentState = {
  status: 'idle', // idle | running | done | error | aborted
  runId: 0,
  query: '',
  startedAt: null,
  endedAt: null,
  limits: null,
  agentRunId: '', // the server's run_id; steps from any other run are ignored
  steps: {}, // by stepKey
  stages: [], // legacy pipeline stages (deterministic fallback)
  timeline: [],
  stepsSeen: 0,
  arrival: 0,
  maxSeq: 0,
  ignored: 0,
  budget: null, // latest snapshot (highest seq)
  budgetSeq: -1,
  budgetHit: null, // summary of a `budget` phase step
  mode: null, // agent | fast_lane | fallback (from done; inferred while running)
  fallback: null, // { reason, summary } when the deterministic pipeline took over
  partial: false,
  model: '',
  candidates: [],
  claimChecks: [], // Claim Check verdicts, set by the server's rules (never by the model)
  storiesPayload: null,
  briefingRaw: null,
  briefing: null,
  errors: [], // non-fatal { step, message }
  error: null, // terminal { kind, message, status, retryAfter, detail }
  interrupted: false, // the stream broke after content had arrived
  answer: null,
  hasContent: false,
}

function withTimeline(state) {
  return { ...state, timeline: deriveTimeline(state.steps, state.stages) }
}

function hasContent(s) {
  return s.stepsSeen > 0 || s.stages.length > 0 || s.candidates.length > 0 || s.claimChecks.length > 0 || Boolean(s.storiesPayload)
}

const VERDICTS = new Set(['supported', 'contradicted', 'reported', 'insufficient', 'unavailable'])
const VERDICT_LABELS = {
  supported: 'Supported',
  contradicted: 'Contradicted',
  reported: 'Reported',
  insufficient: 'Not enough evidence',
  unavailable: 'Could not check',
}

/** Claim Check rows from a `claims` event or `done.claim_checks`. Unknown verdicts become "Could not check", never a guess. */
export function normalizeClaimChecks(raw) {
  if (!Array.isArray(raw)) return []
  return raw
    .filter((c) => c && typeof c === 'object')
    .slice(0, 12)
    .map((c, i) => {
      const verdict = VERDICTS.has(c.verdict) ? c.verdict : 'unavailable'
      return {
        id: cleanText(c.id, 8) || `C${i + 1}`,
        type: cleanText(c.type, 40),
        text: cleanText(c.text, 200),
        checkedAs: cleanText(c.checked_as, 240),
        verdict,
        label: VERDICT_LABELS[verdict],
        labelAr: cleanText(c.label_ar, 40),
        reasons: (Array.isArray(c.reasons) ? c.reasons : []).map((r) => cleanText(r, 400)).filter(Boolean).slice(0, 4),
        evidenceIds: (Array.isArray(c.evidence_ids) ? c.evidence_ids : [])
          .map((x) => String(x))
          .filter((x) => /^E\d{1,3}$/.test(x))
          .slice(0, 12),
      }
    })
}

/** The answer text without the code-written "Claim checks" block (the card shows it); copy and export keep it. */
export function stripClaimsBlock(md) {
  const text = String(md ?? '')
  const at = text.search(/\n\n\*\*(?:Claim checks|فحص الادعاءات)\*\*/)
  return at >= 0 ? text.slice(0, at) : text
}

function ingestStep(state, raw) {
  const step = normalizeStep(raw)
  if (!step) return state
  if (step.runId) {
    if (!state.agentRunId) state = { ...state, agentRunId: step.runId }
    else if (step.runId !== state.agentRunId) return { ...state, ignored: state.ignored + 1 }
  }
  const key = stepKey(step)
  const prev = state.steps[key]
  const arrival = state.arrival + 1
  const order = prev ? prev.order : step.seq != null ? step.seq : state.maxSeq + 0.5
  const merged = prev ? mergeStep(prev, step) : { ...step, order, arrival }
  merged.order = order
  merged.arrival = prev ? prev.arrival : arrival

  const steps = { ...state.steps, [key]: merged }
  // Bound memory against a runaway stream: drop the oldest rows beyond the cap.
  const keys = Object.keys(steps)
  if (keys.length > MAX_STEPS_KEPT) {
    const oldest = keys.sort((a, b) => steps[a].order - steps[b].order)[0]
    delete steps[oldest]
  }

  let next = {
    ...state,
    steps,
    arrival,
    stepsSeen: prev ? state.stepsSeen : state.stepsSeen + 1,
    maxSeq: step.seq != null ? Math.max(state.maxSeq, step.seq) : state.maxSeq,
    model: step.model || state.model,
  }
  const seqForBudget = step.seq ?? -0.5
  if (step.budget && seqForBudget >= next.budgetSeq) next = { ...next, budget: step.budget, budgetSeq: seqForBudget }
  if (step.phase === 'fallback') {
    next = { ...next, fallback: { reason: next.fallback?.reason ?? '', summary: step.summary || next.fallback?.summary || '' }, mode: next.mode ?? 'fallback' }
  }
  if (step.phase === 'budget') next = { ...next, budgetHit: step.summary || 'Budget limit reached' }
  return withTimeline(next)
}

function ingestStage(state, data) {
  const step = cleanText(data?.step, 24)
  if (!step) return state
  const status = data.status === 'done' ? 'ok' : 'running'
  const label = cleanText(data.label, 140) || step
  const arrival = state.arrival + 1
  const at = state.stages.findIndex((g) => g.step === step)
  // The classic pipeline never closes some stages explicitly (orchestrate has no "done"):
  // a stage that starts means every earlier stage has finished.
  const stages = state.stages.map((g, i) => (i !== at && g.status === 'running' && (at === -1 || i < at) ? { ...g, status: 'ok' } : g))
  if (at === -1) stages.push({ step, status, label, order: state.maxSeq + 0.5, arrival })
  else stages[at] = { ...stages[at], status, label }
  return withTimeline({ ...state, stages, arrival })
}

function ingestStories(state, data) {
  const parsed = parseStoriesEvent(data, `e${state.arrival}`)
  if (!parsed) return state
  const storiesPayload = mergeStories(state.storiesPayload, parsed)
  return { ...state, storiesPayload, briefing: state.briefingRaw ? parseBriefing(state.briefingRaw, storiesPayload) : state.briefing }
}

function ingestBriefing(state, data) {
  if (!data || typeof data !== 'object') return state
  return { ...state, briefingRaw: data, briefing: parseBriefing(data, state.storiesPayload) }
}

function ingestError(state, data) {
  const message = cleanText(data?.message, 240) || 'The backend reported an error.'
  const step = cleanText(data?.step, 32)
  // The GET streams signal rate limits as an error frame; honour that here too.
  if (step === 'rate_limit' || step === 'busy') {
    const ra = nonNeg(data?.retry_after)
    return {
      ...state,
      error: { kind: step === 'busy' ? 'busy' : 'rate_limit', message, retryAfter: ra == null ? null : Math.max(1, Math.ceil(ra)), status: null, detail: '' },
    }
  }
  if (state.errors.some((e) => e.step === step && e.message === message)) return state
  return { ...state, errors: [...state.errors, { step, message }].slice(-MAX_ERRORS) }
}

function normalizeAnswer(data) {
  const agent = data?.agent && typeof data.agent === 'object' ? data.agent : null
  const md = typeof agent?.answer_md === 'string' && agent.answer_md.trim() ? agent.answer_md : typeof data?.answer === 'string' ? data.answer : ''
  const evidenceRows = (Array.isArray(agent?.evidence) ? agent.evidence : []).map(normalizeEvidence).filter(Boolean)
  const byId = {}
  const order = []
  for (const e of evidenceRows) {
    if (byId[e.id]) continue
    byId[e.id] = e
    order.push(e.id)
  }
  const mode = ['agent', 'fast_lane', 'fallback'].includes(agent?.mode) ? agent.mode : null
  const stepsCount = finite(agent?.steps)
  return {
    md: md.slice(0, 12000),
    claims: normalizeClaims(agent?.claims),
    suggestions: (Array.isArray(agent?.suggestions) ? agent.suggestions : [])
      .map((x) => cleanText(x, 120))
      .filter(Boolean)
      .slice(0, 4),
    toolsUsed: [...new Set((Array.isArray(agent?.tools_used) ? agent.tools_used : []).map(toolName).filter(Boolean))].slice(0, 12),
    evidence: { order, byId },
    confidence: normalizeConfidence(agent?.confidence),
    entities: Array.isArray(agent?.entities) ? sanitizeEntities(agent.entities) : null,
    budget: normalizeBudget(agent?.budget),
    steps: stepsCount == null ? null : Math.max(0, Math.round(stepsCount)),
    partial: agent?.partial === true,
    cached: agent?.cached === true,
    cacheAgeS: nonNeg(agent?.cache_age_s),
    tokens: nonNeg(agent?.tokens),
    fallbackReason: cleanText(agent?.fallback, 64),
    mode,
    model: cleanText(agent?.model, 60),
    ok: data?.ok !== false,
    warnings: (Array.isArray(data?.warnings) ? data.warnings : []).map((w) => cleanText(w, 300)).filter(Boolean).slice(0, 6),
    didYouMean: (Array.isArray(data?.suggestions) ? data.suggestions : [])
      .filter((x) => x && typeof x === 'object' && typeof x.contract_address === 'string')
      .slice(0, 6),
    durationMs: nonNeg(data?.duration_ms),
    hasAgentBlock: Boolean(agent),
    legacyStories: Array.isArray(data?.stories) ? data.stories : null,
    legacyBriefing: data?.briefing && typeof data.briefing === 'object' ? data.briefing : null,
  }
}

function finish(state, data, at) {
  const answer = normalizeAnswer(data)
  // The final candidate list wins when the server sent one; otherwise keep what streamed in.
  let candidates = state.candidates
  if (Array.isArray(data?.candidates) && data.candidates.length > 0) {
    const labels = new Map(state.candidates.map((c) => [c.key, c]))
    candidates = data.candidates
      .reduce((list, c) => addCandidate(list, { candidate: c, label: '' }), [])
      .map((c) => ({ ...c, label: labels.get(c.key)?.label ?? c.label, afterSeq: labels.get(c.key)?.afterSeq ?? c.afterSeq }))
  }

  let storiesPayload = state.storiesPayload
  if (!storiesPayload?.stories?.length && answer.legacyStories) storiesPayload = parseStoriesEvent(answer.legacyStories, 'done')
  let briefing = state.briefing
  if (!briefing && answer.legacyBriefing && storiesPayload) briefing = parseBriefing(answer.legacyBriefing, storiesPayload)

  const mode = answer.mode ?? (answer.fallbackReason || state.fallback ? 'fallback' : state.mode ?? 'agent')
  const fallback =
    mode === 'fallback' || answer.fallbackReason || state.fallback
      ? { reason: answer.fallbackReason || state.fallback?.reason || '', summary: state.fallback?.summary || '' }
      : null

  const stages = state.stages.map((g) => (g.status === 'running' ? { ...g, status: 'ok' } : g))
  const claimChecks = Array.isArray(data?.claim_checks) ? normalizeClaimChecks(data.claim_checks) : state.claimChecks
  const next = {
    ...withTimeline({ ...state, stages }),
    candidates,
    claimChecks,
    storiesPayload,
    briefing,
    answer,
    mode,
    fallback,
    partial: answer.partial,
    budget: answer.budget ?? state.budget,
    model: answer.model || state.model,
    endedAt: at ?? state.endedAt,
  }
  const failedHard = !answer.ok && !answer.md.trim()
  if (failedHard) {
    const last = state.errors[state.errors.length - 1]
    return {
      ...next,
      status: 'error',
      interrupted: hasContent({ ...state, candidates }),
      error: state.error ?? {
        kind: 'failed',
        message: last?.message || answer.warnings[0] || 'The agent could not finish this request.',
        status: null,
        retryAfter: null,
        detail: '',
      },
    }
  }
  return { ...next, status: 'done' }
}

function connectionLost(state, data, at) {
  const status = finite(data?.status)
  const retryAfter = nonNeg(data?.retryAfter)
  const message = cleanText(data?.message, 240) || 'The connection to Seethru was lost.'
  let kind = data?.kind === 'rate_limit' || status === 429 ? 'rate_limit' : data?.kind === 'busy' || status === 503 ? 'busy' : null
  if (!kind && (status === 404 || status === 405 || status === 501 || data?.kind === 'unexpected')) kind = 'unavailable'
  const content = hasContent(state)
  if (!kind) kind = 'connection'
  const lastError = state.errors[state.errors.length - 1]
  return {
    ...state,
    status: 'error',
    endedAt: at ?? state.endedAt,
    interrupted: content,
    error: {
      kind,
      // A backend error frame that preceded the drop explains it better than "connection closed".
      message: kind === 'connection' && !content && lastError ? lastError.message : message,
      status,
      retryAfter: retryAfter == null ? null : Math.max(1, Math.ceil(retryAfter)),
      detail: cleanText(data?.detail, 240),
    },
  }
}

const TERMINAL = new Set(['done', 'error', 'aborted'])

function reduceEvent(state, name, data, at) {
  if (TERMINAL.has(state.status)) return state // late / duplicate frames never change a finished run
  let s = state.status === 'idle' ? { ...state, status: 'running', startedAt: at ?? null } : state
  switch (name) {
    case 'agent_step':
      s = ingestStep(s, data)
      break
    case 'stage':
      s = ingestStage(s, data)
      break
    case 'candidate':
      s = { ...s, candidates: addCandidate(s.candidates, data, s.maxSeq) }
      break
    case 'stories':
      s = ingestStories(s, data)
      break
    case 'briefing':
      s = ingestBriefing(s, data)
      break
    case 'claims':
      s = { ...s, claimChecks: normalizeClaimChecks(data?.claims) }
      break
    case 'error':
      s = ingestError(s, data)
      if (s.error) s = { ...s, status: 'error', endedAt: at ?? s.endedAt }
      break
    case 'done':
      s = finish(s, data, at)
      break
    case 'connection-error':
      s = connectionLost(s, data, at)
      break
    default:
      return s
  }
  return { ...s, hasContent: hasContent(s) }
}

export function agentReducer(state, action) {
  switch (action?.type) {
    case 'start':
      return { ...initialAgentState, status: 'running', runId: action.runId ?? 0, query: String(action.query ?? ''), startedAt: action.at ?? null, limits: action.limits ?? null }
    case 'sse':
      return reduceEvent(state, action.name, action.data, action.at)
    case 'abort':
      return state.status === 'running' ? { ...state, status: 'aborted', endedAt: action.at ?? state.endedAt } : state
    case 'reset':
      return initialAgentState
    default:
      return state
  }
}

/** Fold a list of { name, data } events into a state (tests, replays). */
export function reduceEvents(events, { query = '', limits = null, at = 0 } = {}) {
  let state = agentReducer(initialAgentState, { type: 'start', runId: 1, query, at, limits })
  events.forEach((ev, i) => {
    state = agentReducer(state, { type: 'sse', name: ev.name, data: ev.data, at: at + (ev.at ?? (i + 1) * 100) })
  })
  return state
}

// ---------------------------------------------------------------------------
// Selectors
// ---------------------------------------------------------------------------

export const isLive = (state) => state.status === 'running'

/** Elapsed seconds: server-reported when finished, else the wall clock. */
export function elapsedSeconds(state, now) {
  if (state.answer?.durationMs != null) return state.answer.durationMs / 1000
  if (state.status === 'done' && state.budget?.seconds != null) return state.budget.seconds
  if (state.startedAt == null) return null
  const end = state.endedAt ?? now
  return end == null ? null : Math.max(0, (end - state.startedAt) / 1000)
}

export function selectSummary(state, now = null) {
  const calls = state.timeline.filter((i) => i.kind === 'call')
  const toolNames = state.answer?.toolsUsed?.length ? state.answer.toolsUsed : [...new Set(calls.map((c) => c.tool).filter(Boolean))]
  const steps = state.answer?.steps ?? (state.stepsSeen || state.timeline.length)
  const seconds = elapsedSeconds(state, now)
  const evidence = state.answer ? state.answer.evidence.order.length : new Set(state.timeline.flatMap((i) => i.evidence)).size
  const parts = [
    `${steps} ${steps === 1 ? 'step' : 'steps'}`,
    `${toolNames.length} ${toolNames.length === 1 ? 'tool' : 'tools'}`,
    seconds == null ? null : `${seconds.toFixed(1)} s`,
    `${evidence} evidence`,
  ].filter(Boolean)
  return { steps, tools: toolNames.length, seconds, evidence, line: parts.join(' · ') }
}

/** One meter per budget dimension that has a number to show. `limits` come from GET /agent/tools. */
export function selectMeters(state, now = null) {
  const b = state.budget
  const l = state.limits
  const calls = state.timeline.filter((i) => i.kind === 'call').length
  // Live: the wall clock ticks; once finished the server's own elapsed time is the better number.
  const seconds = state.status === 'running' ? elapsedSeconds(state, now) : b?.seconds ?? elapsedSeconds(state, now)
  const defs = [
    { id: 'steps', label: 'Planner steps', used: b?.steps ?? null, max: b?.maxSteps ?? l?.maxSteps ?? null, unit: '' },
    { id: 'tool_calls', label: 'Tool calls', used: b?.toolCalls ?? (state.stepsSeen ? calls : null), max: b?.maxToolCalls ?? l?.maxToolCalls ?? null, unit: '' },
    { id: 'tokens', label: 'Tokens', used: b?.tokens ?? state.answer?.tokens ?? null, max: b?.maxTokens ?? l?.maxTokens ?? null, unit: '' },
    { id: 'seconds', label: 'Seconds', used: seconds, max: b?.maxSeconds ?? l?.maxSeconds ?? null, unit: 's' },
  ]
  return defs
    .filter((d) => d.used != null)
    .map((d) => {
      const pct = d.max ? Math.min(100, Math.round((d.used / d.max) * 100)) : null
      return { ...d, pct, near: pct != null && pct >= 90 }
    })
}

/** The words for the live status line. */
export function selectActivity(state) {
  if (state.status === 'idle') return ''
  const items = state.timeline
  const running = [...items].reverse().find((i) => i.status === 'running')
  const last = items[items.length - 1]
  const item = running ?? last
  if (!item) return state.status === 'running' ? 'Starting the agent' : ''
  if (item.kind === 'call') return TOOL_ACTIVITY[item.tool] ?? (item.tool ? `Running ${item.tool}` : 'Running a tool')
  if (item.kind === 'stage') return item.summary
  if (item.phase === 'plan') return item.summary || 'Planning'
  if (item.phase === 'answer') return 'Writing the answer'
  if (item.phase === 'fallback') return 'Switching to the rule-based pipeline'
  if (item.phase === 'reflect') return 'Double-checking the findings'
  if (item.phase === 'budget') return 'Wrapping up within budget'
  return item.summary || 'Working'
}

/** For every evidence id: which timeline items produced it and which claims cite it. */
export function evidenceRefs(state) {
  const refs = {}
  const ensure = (id) => (refs[id] ??= { steps: [], claims: [] })
  for (const item of state.timeline) for (const id of item.evidence) ensure(id).steps.push(item.id)
  state.answer?.claims.forEach((c, i) => c.evidenceIds.forEach((id) => ensure(id).claims.push(i)))
  return refs
}

/** Evidence rows in display order (empty until the run's `done`). */
export function selectEvidence(state) {
  const a = state.answer
  if (!a) return []
  return a.evidence.order.map((id) => a.evidence.byId[id])
}

/**
 * Which on-screen things an evidence row backs: a story (matched by URL) or a
 * candidate (matched by address / ticker in the row's facts). Best effort.
 */
export function evidenceTargets(evidence, state) {
  const out = { storyId: null, candidateKey: null }
  if (!evidence) return out
  if (evidence.url && state.storiesPayload) {
    const story = state.storiesPayload.stories.find((s) => s.url === evidence.url || s.outlets.some((o) => o.url === evidence.url))
    if (story) out.storyId = story.id
  }
  const hay = `${evidence.source} ${evidence.text}`.toLowerCase()
  const hit = state.candidates.find((c) => {
    const tr = c.candidate?.tool_results
    const t = String(c.candidate?.ticker || (tr?.market?.status === 'ok' ? tr.market : tr?.dexscreener)?.data?.base_token_symbol || '')
      .toLowerCase()
      .replace(/[^a-z0-9]/g, '')
    const a = String(c.candidate?.contract_address || '').toLowerCase()
    return (a && hay.includes(a)) || (t.length >= 2 && new RegExp(`(^|[^a-z0-9])\\$?${t}([^a-z0-9]|$)`).test(hay))
  })
  if (hit) out.candidateKey = hit.key
  return out
}

function groupArgs(chips) {
  const out = {}
  for (const c of chips) (out[c.key] ??= []).push(c.text)
  return out
}

/** The whole trace as a plain object, for "Copy trace as JSON" (no keys, nothing hidden). */
export function traceToJson(state) {
  const s = selectSummary(state)
  return {
    query: state.query,
    status: state.status,
    mode: state.mode,
    model: state.model || undefined,
    summary: s.line,
    partial: state.partial,
    fallback: state.fallback ?? undefined,
    budget: state.budget ?? undefined,
    steps: state.timeline.map((i) => ({
      seq: i.seq,
      role: i.role,
      kind: i.kind,
      phase: i.phase,
      status: i.status,
      tool: i.tool || undefined,
      args: i.args.length ? groupArgs(i.args) : undefined,
      model_stated_reason: i.why || undefined,
      summary: i.summary || undefined,
      evidence: i.evidence.length ? i.evidence : undefined,
      ms: i.ms ?? undefined,
      attempts: i.attempts ?? undefined,
      subcalls: i.subcalls.length ? i.subcalls : undefined,
    })),
    evidence: selectEvidence(state).map((e) => ({ id: e.id, kind: e.kind, source: e.source, text: e.text, url: e.url ?? undefined })),
    claims: state.answer?.claims,
    confidence: state.answer?.confidence ?? undefined,
    errors: state.errors.length ? state.errors : undefined,
    error: state.error ? { kind: state.error.kind, message: state.error.message } : undefined,
  }
}
