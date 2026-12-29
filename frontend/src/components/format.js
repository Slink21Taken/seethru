// Small, dependency-free formatting + safety helpers shared by the result UI.

export function fmtUsdCompact(n) {
  if (n == null || Number.isNaN(Number(n))) return '—'
  const v = Number(n)
  const abs = Math.abs(v)
  if (abs >= 1e9) return `$${(v / 1e9).toFixed(abs >= 1e10 ? 1 : 2)}B`
  if (abs >= 1e6) return `$${(v / 1e6).toFixed(abs >= 1e7 ? 1 : 2)}M`
  if (abs >= 1e4) return `$${(v / 1e3).toFixed(1)}K`
  if (abs >= 1) return `$${Math.round(v).toLocaleString('en-US')}`
  return `$${v.toFixed(2)}`
}

// Token prices span many orders of magnitude; keep ~3 significant digits.
export function fmtPrice(p) {
  const v = Number(p)
  if (p == null || Number.isNaN(v)) return '—'
  if (v === 0) return '$0'
  if (v >= 1) return `$${v.toLocaleString('en-US', { maximumFractionDigits: 2 })}`
  if (v >= 0.01) return `$${v.toFixed(4)}`
  const digits = Math.min(12, Math.max(4, 2 - Math.floor(Math.log10(v))))
  return `$${v.toFixed(digits)}`
}

export function fmtPct(n) {
  if (n == null || Number.isNaN(Number(n))) return '—'
  const v = Number(n)
  return `${v > 0 ? '+' : ''}${v.toFixed(Math.abs(v) >= 100 ? 0 : 2)}%`
}

export function fmtInt(n) {
  if (n == null || Number.isNaN(Number(n))) return '—'
  return Number(n).toLocaleString('en-US')
}

// "15 min", "3 h", "12 d", "3.9 y" from a millisecond epoch timestamp.
export function fmtAge(ms) {
  if (!ms) return '—'
  const secs = Math.max(0, (Date.now() - Number(ms)) / 1000)
  if (secs < 90) return 'under 2 min'
  if (secs < 3600) return `${Math.round(secs / 60)} min`
  if (secs < 86400) return `${Math.round(secs / 3600)} h`
  if (secs < 86400 * 60) return `${Math.round(secs / 86400)} d`
  if (secs < 86400 * 365) return `${Math.round(secs / (86400 * 30))} mo`
  return `${(secs / (86400 * 365)).toFixed(1)} y`
}

// "40 s", "3 min", "2 h" from a number of seconds: how old a figure is.
export function fmtSpan(secs) {
  const s = Math.max(0, Number(secs) || 0)
  if (s < 90) return `${Math.round(s)} s`
  if (s < 5400) return `${Math.round(s / 60)} min`
  return s < 86400 * 2 ? `${Math.round(s / 3600)} h` : `${Math.round(s / 86400)} days`
}

// "5m ago", "3h ago", "2d ago" from an ISO string.
export function fmtRelative(iso) {
  if (!iso) return ''
  const t = Date.parse(iso)
  if (Number.isNaN(t)) return ''
  const secs = Math.max(0, (Date.now() - t) / 1000)
  if (secs < 60) return 'just now'
  if (secs < 3600) return `${Math.round(secs / 60)}m ago`
  if (secs < 86400) return `${Math.round(secs / 3600)}h ago`
  if (secs < 86400 * 30) return `${Math.round(secs / 86400)}d ago`
  return new Date(t).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' })
}

export function truncateMiddle(s, head = 6, tail = 6) {
  if (!s || s.length <= head + tail + 1) return s
  return `${s.slice(0, head)}…${s.slice(-tail)}`
}

// Only ever render http/https links that came from the network.
export function safeHttpUrl(u) {
  if (typeof u !== 'string') return null
  try {
    const parsed = new URL(u)
    return parsed.protocol === 'http:' || parsed.protocol === 'https:' ? parsed.href : null
  } catch {
    return null
  }
}

export function hostOf(u) {
  const safe = safeHttpUrl(u)
  if (!safe) return ''
  return new URL(safe).hostname.replace(/^www\./, '')
}

export function pluralize(n, one, many) {
  return `${n} ${n === 1 ? one : many ?? `${one}s`}`
}

// The reasons strings from score.py end in "(+N)" when they added risk points
// and in "(neutral)" / "(unknown, neutral)" when the data was missing.
export function parseReason(raw) {
  const text = String(raw ?? '').trim()
  // "(+15)", "(weak signal, +5)" and the combined "(+35+25)" (clone + shared social handle) all end a reason.
  const m = text.match(/\s*\((?:[^()]*?,\s*)?((?:\+\d+(?:\.\d+)?)+)\)\s*$/)
  const points = m ? [...m[1].matchAll(/\+(\d+(?:\.\d+)?)/g)].reduce((sum, x) => sum + Number(x[1]), 0) : 0
  const body = (m ? text.slice(0, m.index) : text)
    .replace(/\s+--\s+neutral\)\s*$/i, ')')
    .replace(/\s*\((?:unknown, )?neutral\)\s*$/i, '')
    .replace(/\s--\s/g, ' \u2013 ')
    .trim()
  const unknown = /\b(unknown|unavailable|not called|missing|no data|neutral)\b/i.test(text)
  return {
    text: body.charAt(0).toUpperCase() + body.slice(1),
    points,
    kind: points > 0 ? 'signal' : unknown ? 'unknown' : 'info',
  }
}

/**
 * Reading direction of a text block. `dir="auto"` looks only at the first strong letter, so an Arabic answer that opens
 * with a ticker ("$BONK ...") would be laid out left-to-right; count letters instead.
 */
export function textDir(text) {
  const s = String(text ?? '')
  const arabic = (s.match(/[\u0620-\u064A\u0671-\u06D3]/g) ?? []).length
  return arabic >= 2 && arabic * 2 > (s.match(/[A-Za-z]/g) ?? []).length ? 'rtl' : 'ltr'
}
