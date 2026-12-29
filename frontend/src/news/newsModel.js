// Pure helpers for the news view: sanitising untrusted feed text and URLs,
// normalising backend payloads into a defensive internal shape, filtering,
// sorting, citation parsing and Markdown export. No React in here.

export const CATEGORY_LABELS = {
  markets: 'Markets',
  regulation: 'Regulation',
  defi: 'DeFi',
  nft: 'NFTs',
  security: 'Security',
  tech: 'Tech',
  uae: 'UAE',
  macro: 'Macro',
  other: 'Other',
}
export const FILTER_CATEGORIES = ['markets', 'regulation', 'defi', 'nft', 'security', 'tech', 'uae', 'macro']

export const HOURS_OPTIONS = [
  { value: 6, label: '6h' },
  { value: 24, label: '24h' },
  { value: 72, label: '72h' },
  { value: 168, label: '7d' },
]
export const DEFAULT_HOURS = 72

export const SORT_OPTIONS = [
  { id: 'top', label: 'Top' },
  { id: 'newest', label: 'Newest' },
  { id: 'corroborated', label: 'Most corroborated' },
]

export const REGION_FILTERS = [
  { id: 'all', label: 'All' },
  { id: 'global', label: 'Global' },
  { id: 'uae-mena', label: 'UAE & MENA' },
  { id: 'community', label: 'Community' },
]

export const REGION_LABELS = { global: 'Global', uae: 'UAE', mena: 'MENA', community: 'Community' }

export const TRUST_META = {
  single_source: {
    label: 'Single source',
    short: 'Unconfirmed',
    explain:
      'Only one outlet we checked is reporting this. Treat it as unconfirmed until other independent outlets or the primary source back it up.',
  },
  corroborated: {
    label: 'Corroborated',
    short: 'Two outlets',
    explain:
      'Two independent outlets report this. That is a useful signal, but outlets sometimes repeat each other, so read the sources.',
  },
  widely_reported: {
    label: 'Widely reported',
    short: 'Three or more outlets',
    explain:
      'Three or more independent outlets report this. Wide coverage means many outlets carry the story. It does not guarantee the claim is true.',
  },
}

const SENTIMENTS = new Set(['bullish', 'bearish', 'neutral'])
const REGIONS = new Set(['global', 'uae', 'mena', 'community'])

// ---------------------------------------------------------------------------
// Text and URL safety
// ---------------------------------------------------------------------------

const NAMED_ENTITIES = { amp: '&', lt: '<', gt: '>', quot: '"', apos: "'", nbsp: ' ' }

function decodeEntities(s) {
  if (!s.includes('&')) return s
  return s.replace(/&(#\d{1,7}|#x[0-9a-f]{1,6}|[a-z]{2,6});/gi, (m, body) => {
    if (body[0] === '#') {
      const code = body[1] === 'x' || body[1] === 'X' ? parseInt(body.slice(2), 16) : parseInt(body.slice(1), 10)
      if (!Number.isFinite(code) || code < 32 || code > 0x10ffff) return ' '
      try {
        return String.fromCodePoint(code)
      } catch {
        return ' '
      }
    }
    return NAMED_ENTITIES[body.toLowerCase()] ?? m
  })
}

// Drop control characters and bidi-override characters (used to spoof text
// direction); keep ordinary whitespace so it can be collapsed below.
function stripUnsafeChars(s) {
  let out = ''
  for (const ch of s) {
    const c = ch.codePointAt(0)
    if (c === 9 || c === 10 || c === 13) out += ' '
    else if (c < 32 || c === 127) continue
    else if ((c >= 0x200b && c <= 0x200f) || (c >= 0x202a && c <= 0x202e) || (c >= 0x2066 && c <= 0x2069)) continue
    else out += ch
  }
  return out
}

/**
 * Coerce an untrusted value into one line of plain text of at most `max`
 * characters. React escapes text on render; this additionally strips markup
 * remnants from scraped feeds, control characters and runaway lengths.
 */
export function cleanText(value, max = 400) {
  if (typeof value !== 'string' && typeof value !== 'number') return ''
  let s = stripUnsafeChars(decodeEntities(String(value)))
  s = s.replace(/<[^>]{0,200}>/g, ' ').replace(/\s+/g, ' ').trim()
  if (s.length > max) s = `${s.slice(0, max - 1).trimEnd()}…`
  return s
}

/** Returns a normalised http(s) URL string, or null for anything else. */
export function safeUrl(value) {
  if (typeof value !== 'string') return null
  const v = value.trim()
  if (!v || v.length > 2048) return null
  try {
    const u = new URL(v)
    if (u.protocol !== 'https:' && u.protocol !== 'http:') return null
    if (u.username || u.password) return null
    return u.href
  } catch {
    return null
  }
}

export function hostOf(url) {
  try {
    return new URL(url).hostname.replace(/^www\./, '')
  } catch {
    return ''
  }
}

/** DOM id for a story card, safe even if the backend id contains odd chars. */
export function storyDomId(id) {
  return `nv-story-${String(id).replace(/[^A-Za-z0-9_-]/g, '_')}`
}

// ---------------------------------------------------------------------------
// Time
// ---------------------------------------------------------------------------

export function parseTime(value) {
  if (typeof value !== 'string' || !value) return null
  const t = Date.parse(value)
  return Number.isFinite(t) ? t : null
}

export function relativeTime(ms, now = Date.now()) {
  if (ms == null) return ''
  const diff = Math.max(0, now - ms)
  const s = Math.floor(diff / 1000)
  if (s < 45) return 'just now'
  const m = Math.floor(s / 60)
  if (m < 60) return `${Math.max(1, m)}m ago`
  const h = Math.floor(m / 60)
  if (h < 48) return `${h}h ago`
  const d = Math.floor(h / 24)
  return `${d}d ago`
}

const shortFmt = new Intl.DateTimeFormat(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' })
const fullFmt = new Intl.DateTimeFormat(undefined, {
  year: 'numeric',
  month: 'short',
  day: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
  timeZoneName: 'short',
})

export const absoluteShort = (ms) => (ms == null ? '' : shortFmt.format(ms))
export const absoluteFull = (ms) => (ms == null ? '' : fullFmt.format(ms))

// ---------------------------------------------------------------------------
// Normalisation (defensive: the payload is built from scraped third parties)
// ---------------------------------------------------------------------------

const num = (v) => (typeof v === 'number' && Number.isFinite(v) ? v : null)

function levelFromCount(n) {
  if (n >= 3) return 'widely_reported'
  if (n === 2) return 'corroborated'
  return 'single_source'
}

function normalizeArticle(raw) {
  if (!raw || typeof raw !== 'object') return null
  const name = cleanText(raw.source, 80) || cleanText(raw.source_id, 80)
  const title = cleanText(raw.title, 240)
  if (!name && !title) return null
  const publishedAt = parseTime(raw.published_at)
  return {
    source: name || 'Unknown outlet',
    sourceId: cleanText(raw.source_id, 80) || name.toLowerCase(),
    region: REGIONS.has(raw.region) ? raw.region : 'global',
    title,
    url: safeUrl(raw.url),
    publishedAt,
    snippet: cleanText(raw.snippet, 280),
    counted: raw.counted !== false, // false: a repost, a reprint or a community post, shown but not counted
    viaGoogle: raw.via_google === true, // the link opens through Google News, which hides the outlet's own address
  }
}

export function normalizeStory(raw, i) {
  if (!raw || typeof raw !== 'object') return null
  const articles = (Array.isArray(raw.articles) ? raw.articles : []).map(normalizeArticle).filter(Boolean)

  // One entry per distinct outlet (first article wins) -- the "Sources (n)" list.
  const seen = new Set()
  const outlets = []
  for (const a of articles) {
    if (seen.has(a.sourceId)) continue
    seen.add(a.sourceId)
    outlets.push(a)
  }

  // Primary article first, then newest first (unknown times last).
  const primaryUrl = safeUrl(raw.url)
  outlets.sort((a, b) => {
    const pa = primaryUrl && a.url === primaryUrl ? 1 : 0
    const pb = primaryUrl && b.url === primaryUrl ? 1 : 0
    return pb - pa || (b.publishedAt ?? -Infinity) - (a.publishedAt ?? -Infinity)
  })

  // Outlets with their own reporting, as counted by the backend. Everything else in the list is a copy.
  const declared = num(raw.independent_count) ?? num(raw.source_count)
  const outletCount = declared != null && declared >= 0 ? Math.round(declared) : outlets.filter((a) => a.counted).length
  const copyCount = Math.max(0, outlets.length - outletCount)
  const trustLevel = TRUST_META[raw.trust?.level] ? raw.trust.level : levelFromCount(outletCount)
  const sentimentLabel = SENTIMENTS.has(raw.sentiment?.label) ? raw.sentiment.label : 'neutral'
  const url = safeUrl(raw.url) || outlets.find((a) => a.url)?.url || null
  const tickers = [...new Set((Array.isArray(raw.tickers) ? raw.tickers : []).map((t) => cleanText(t, 12).replace(/^\$/, '').toUpperCase()).filter(Boolean))].slice(0, 8)

  // Where the story happens. Older payloads do not say, so there it is where the outlets are.
  const regions = new Set(
    'region' in raw
      ? [REGIONS.has(raw.region) ? raw.region : 'global', ...(outlets.some((a) => a.region === 'community') ? ['community'] : [])]
      : outlets.map((a) => a.region),
  )
  const category = CATEGORY_LABELS[raw.category] ? raw.category : 'other'
  const publishedAt = parseTime(raw.published_at) ?? outlets.reduce((best, a) => (a.publishedAt && (!best || a.publishedAt > best) ? a.publishedAt : best), null)

  return {
    id: cleanText(raw.id, 64) || `story-${i}`,
    index: i + 1, // 1-based position in the payload == the [n] used in the briefing
    headline: cleanText(raw.headline, 240) || outlets[0]?.title || 'Untitled story',
    summary: cleanText(raw.summary, 320),
    url,
    publishedAt,
    category,
    tickers,
    sentiment: { label: sentimentLabel, score: num(raw.sentiment?.score), confident: raw.sentiment?.confident !== false },
    outletCount,
    copyCount,
    outlets,
    trust: { level: trustLevel, note: cleanText(raw.trust?.note, 240) },
    regions,
    isUae: regions.has('uae') || regions.has('mena') || category === 'uae',
  }
}

function normalizeMarket(raw) {
  if (!raw || typeof raw !== 'object') return null
  const fg = raw.fear_greed
  const value = num(fg?.value)
  const fearGreed = value == null ? null : { value: Math.min(100, Math.max(0, Math.round(value))), label: cleanText(fg.label, 32) }
  const prices = []
  if (raw.prices && typeof raw.prices === 'object') {
    for (const [symbol, p] of Object.entries(raw.prices).slice(0, 8)) {
      const usd = num(p?.usd)
      if (usd == null) continue
      prices.push({ symbol: cleanText(symbol, 10).toUpperCase(), usd, change: num(p?.change_24h_pct) })
    }
  }
  if (!fearGreed && prices.length === 0) return null
  return { fearGreed, prices }
}

function normalizeTopics(raw) {
  if (!Array.isArray(raw)) return []
  return raw
    .map((t) => ({ name: cleanText(t?.name, 40), kind: t?.kind === 'ticker' ? 'ticker' : 'theme', count: num(t?.count) }))
    .filter((t) => t.name)
    .slice(0, 14)
}

function normalizeStats(raw) {
  if (!raw || typeof raw !== 'object') return null
  const failed = (Array.isArray(raw.sources_failed) ? raw.sources_failed : [])
    .map((f) => ({ source: cleanText(f?.name, 80) || cleanText(f?.source, 80), error: cleanText(f?.problem, 160) || cleanText(f?.error, 160) }))
    .filter((f) => f.source)
  return {
    checked: num(raw.sources_checked),
    ok: num(raw.sources_ok),
    failed,
    // still being fetched when the briefing was built: not a failure, they are in the next one
    pending: (Array.isArray(raw.sources_pending) ? raw.sources_pending : []).map((s) => cleanText(s, 80)).filter(Boolean),
    articlesFetched: num(raw.articles_fetched),
    stories: num(raw.stories),
    durationMs: num(raw.duration_ms),
    cached: Boolean(raw.cached),
    // additive: the backend widens a thin query window (72 h -> 14 days) and can serve an older result when every source failed
    windowWidened: Boolean(raw.window_widened),
    stale: Boolean(raw.stale),
    staleAgeS: num(raw.stale_age_s),
  }
}

/** Turn the aggregate_news payload into the internal view model. */
export function normalizeNewsPayload(raw) {
  if (!raw || typeof raw !== 'object') return null
  const stories = (Array.isArray(raw.stories) ? raw.stories : []).map(normalizeStory).filter(Boolean)
  // Re-number after dropping malformed entries so [n] stays aligned with what we render.
  stories.forEach((s, i) => {
    s.index = i + 1
  })
  return {
    query: cleanText(raw.query, 200),
    generatedAt: parseTime(raw.generated_at),
    windowHours: num(raw.window_hours),
    stats: normalizeStats(raw.stats),
    market: normalizeMarket(raw.market),
    topics: normalizeTopics(raw.topics),
    stories,
    // The non-streaming endpoint embeds the briefing (null).
    embeddedBriefing: raw.briefing ?? null,
  }
}

export function normalizeBriefing(raw, stories) {
  if (!raw || typeof raw !== 'object') return null
  const ids = new Set(stories.map((s) => s.id))
  const headline = cleanText(raw.headline, 200)
  const summaryMd = typeof raw.summary_md === 'string' ? raw.summary_md.slice(0, 8000) : ''
  const keyPoints = (Array.isArray(raw.key_points) ? raw.key_points : [])
    .map((k) => ({
      text: cleanText(k?.text, 400),
      storyIds: [...new Set((Array.isArray(k?.story_ids) ? k.story_ids : []).map((x) => String(x)).filter((x) => ids.has(x)))].slice(0, 8),
    }))
    .filter((k) => k.text)
    .slice(0, 8)
  if (!headline && !summaryMd.trim() && keyPoints.length === 0) return null
  return {
    headline,
    summaryMd,
    keyPoints,
    model: cleanText(raw.model, 60),
    byAi: raw.source !== 'extractive' && raw.model !== 'extractive', // false: a list of headlines put together by code
    generatedAt: parseTime(raw.generated_at),
  }
}

export function normalizeSources(raw) {
  const list = Array.isArray(raw) ? raw : Array.isArray(raw?.sources) ? raw.sources : []
  return list
    .map((s) => {
      if (!s || typeof s !== 'object') return null
      const id = cleanText(s.id, 80)
      const name = cleanText(s.name, 80) || id
      if (!name) return null
      return {
        id: id || name,
        name,
        kind: ['rss', 'api', 'search'].includes(s.kind) ? s.kind : 'rss',
        region: REGIONS.has(s.region) ? s.region : 'global',
        url: safeUrl(s.url),
        enabled: s.enabled !== false,
        status: ['ok', 'error', 'never'].includes(s.last_status) ? s.last_status : 'never',
        lastOkAt: parseTime(s.last_ok_at),
        articleCount: num(s.last_article_count),
        error: cleanText(s.problem, 160) || cleanText(s.last_error, 160),
        publisher: cleanText(s.publisher, 80) || null, // null: a search, a community or a price service, not an outlet
        standby: s.standby === true, // only asked when another source fails
      }
    })
    .filter(Boolean)
}

// ---------------------------------------------------------------------------
// Filtering / sorting
// ---------------------------------------------------------------------------

export function matchesRegion(story, region) {
  switch (region) {
    case 'global':
      return story.regions.has('global')
    case 'community':
      return story.regions.has('community')
    case 'uae-mena':
      return story.isUae
    default:
      return true
  }
}

export function regionCounts(stories) {
  const counts = { all: stories.length, global: 0, 'uae-mena': 0, community: 0 }
  for (const s of stories) {
    if (matchesRegion(s, 'global')) counts.global++
    if (matchesRegion(s, 'uae-mena')) counts['uae-mena']++
    if (matchesRegion(s, 'community')) counts.community++
  }
  return counts
}

export function filterStories(stories, { region = 'all', ticker = '' } = {}) {
  return stories.filter((s) => matchesRegion(s, region) && (!ticker || s.tickers.includes(ticker)))
}

export function sortStories(stories, sort) {
  const list = [...stories]
  if (sort === 'newest') {
    list.sort((a, b) => (b.publishedAt ?? -Infinity) - (a.publishedAt ?? -Infinity) || a.index - b.index)
  } else if (sort === 'corroborated') {
    list.sort((a, b) => b.outletCount - a.outletCount || (b.publishedAt ?? -Infinity) - (a.publishedAt ?? -Infinity) || a.index - b.index)
  }
  return list
}

// ---------------------------------------------------------------------------
// Citations: "[1]" / "[2, 3]" markers in the briefing text
// ---------------------------------------------------------------------------

const CITE_RE = /\[(\d{1,3}(?:\s*,\s*\d{1,3})*)\]/g

/**
 * Split text into plain strings and { cite: n } markers. Markers that point
 * outside 1..maxIndex stay as literal text (never link to something that
 * doesn't exist).
 */
export function splitCitations(text, maxIndex) {
  const out = []
  let last = 0
  for (const m of text.matchAll(CITE_RE)) {
    const nums = m[1].split(',').map((x) => parseInt(x, 10))
    if (nums.some((n) => n < 1 || n > maxIndex)) continue
    if (m.index > last) out.push(text.slice(last, m.index))
    nums.forEach((n) => out.push({ cite: n }))
    last = m.index + m[0].length
  }
  if (last < text.length) out.push(text.slice(last))
  return out
}

// ---------------------------------------------------------------------------
// Display helpers
// ---------------------------------------------------------------------------

export function formatUsd(n) {
  if (n >= 1000) return `$${Math.round(n).toLocaleString('en-US')}`
  if (n >= 1) return `$${n.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`
  return `$${n.toLocaleString('en-US', { minimumFractionDigits: 4, maximumFractionDigits: 4 })}`
}

export function formatDuration(ms) {
  if (ms == null) return ''
  return ms < 1000 ? `${Math.round(ms)} ms` : `${(ms / 1000).toFixed(1)} s`
}

export function monogram(name) {
  const words = String(name).replace(/[^\p{L}\p{N}\s]/gu, ' ').split(/\s+/).filter(Boolean)
  if (words.length === 0) return '?'
  const skip = new Set(['the'])
  const meaningful = words.filter((w) => !skip.has(w.toLowerCase()))
  const w = meaningful.length ? meaningful : words
  if (w.length >= 2) return (w[0][0] + w[1][0]).toUpperCase()
  return w[0].slice(0, 2).toUpperCase()
}

export function hueFor(key) {
  let h = 0
  for (const ch of String(key)) h = (h * 31 + ch.codePointAt(0)) % 360
  return h
}

// ---------------------------------------------------------------------------
// Markdown export
// ---------------------------------------------------------------------------

const mdEscape = (s) => s.replace(/([[\]\\])/g, '\\$1')

export function briefingToMarkdown({ briefing, stories, query, hours }) {
  const lines = []
  lines.push(`# ${briefing.headline || 'News briefing'}`)
  const bits = ['Seethru news briefing']
  if (query) bits.push(`topic: ${query}`)
  if (hours) bits.push(`last ${hours >= 168 ? '7 days' : `${hours}h`}`)
  if (briefing.generatedAt) bits.push(new Date(briefing.generatedAt).toISOString())
  lines.push('', `_${bits.join(' · ')}_`)
  if (briefing.summaryMd.trim()) lines.push('', briefing.summaryMd.trim())

  const byId = new Map(stories.map((s) => [s.id, s]))
  if (briefing.keyPoints.length) {
    lines.push('', '## Key points', '')
    for (const k of briefing.keyPoints) {
      const refs = k.storyIds.map((id) => byId.get(id)).filter(Boolean).map((s) => `[${s.index}]`)
      lines.push(`- ${k.text}${refs.length ? ` ${refs.join(' ')}` : ''}`)
    }
  }

  const cited = new Set()
  const note = (text) => {
    for (const m of text.matchAll(CITE_RE)) m[1].split(',').forEach((n) => cited.add(parseInt(n, 10)))
  }
  note(briefing.summaryMd)
  briefing.keyPoints.forEach((k) => k.storyIds.forEach((id) => byId.get(id) && cited.add(byId.get(id).index)))
  const sources = stories.filter((s) => cited.has(s.index))
  if (sources.length) {
    lines.push('', '## Sources', '')
    for (const s of sources) {
      const outlets = s.outlets.map((o) => o.source).join(', ') || 'unknown outlet'
      const title = mdEscape(s.headline)
      lines.push(`${s.index}. ${s.url ? `[${title}](${s.url})` : title} — ${outlets} (${s.outletCount} outlet${s.outletCount === 1 ? '' : 's'}, ${TRUST_META[s.trust.level].label.toLowerCase()})`)
    }
  }
  lines.push('', '_Generated by Seethru from public outlets. Sources are shown, not verified. Cross-check before acting._', '')
  return lines.join('\n')
}
