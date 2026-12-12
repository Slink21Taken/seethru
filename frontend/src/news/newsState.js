// URL + localStorage persistence for the news view's settings.
//
//   ?q=<topic>&cat=<category>&h=<hours>   (+ region, sort, ticker)
//
// URL parameters win over remembered settings; the search text itself is
// deliberately not remembered between visits (a fresh visit opens the
// general top-stories briefing).

import { useCallback, useEffect, useState } from 'react'
import { DEFAULT_HOURS, FILTER_CATEGORIES, HOURS_OPTIONS, REGION_FILTERS, SORT_OPTIONS } from './newsModel'

const LS_KEY = 'sentinel.news.prefs.v1'
export const NEWS_URL_KEYS = ['q', 'cat', 'h', 'region', 'sort', 'ticker']

export const DEFAULT_FILTERS = { q: '', cat: '', h: DEFAULT_HOURS, region: 'all', sort: 'top', ticker: '' }

/** True when the current URL carries news deep-link parameters (for App.jsx to open the News view). */
export function hasNewsDeepLink() {
  try {
    const p = new URLSearchParams(window.location.search)
    return ['q', 'cat', 'h'].some((k) => p.has(k))
  } catch {
    return false
  }
}

function sanitize(raw) {
  const out = { ...DEFAULT_FILTERS }
  if (!raw || typeof raw !== 'object') return out
  if (typeof raw.q === 'string') out.q = raw.q.trim().slice(0, 120)
  if (FILTER_CATEGORIES.includes(raw.cat)) out.cat = raw.cat
  const h = Number(raw.h)
  if (HOURS_OPTIONS.some((o) => o.value === h)) out.h = h
  if (REGION_FILTERS.some((r) => r.id === raw.region)) out.region = raw.region
  if (SORT_OPTIONS.some((s) => s.id === raw.sort)) out.sort = raw.sort
  if (typeof raw.ticker === 'string' && /^[A-Za-z0-9.]{1,12}$/.test(raw.ticker)) out.ticker = raw.ticker.toUpperCase()
  return out
}

function readStored() {
  try {
    const parsed = JSON.parse(window.localStorage.getItem(LS_KEY) || 'null')
    // The search text and ticker are per-session, not remembered.
    return parsed && typeof parsed === 'object' ? { ...parsed, q: '', ticker: '' } : null
  } catch {
    return null
  }
}

function readUrl() {
  try {
    const p = new URLSearchParams(window.location.search)
    const out = {}
    for (const k of NEWS_URL_KEYS) if (p.has(k)) out[k] = p.get(k)
    return out
  } catch {
    return {}
  }
}

function readInitial() {
  return sanitize({ ...readStored(), ...readUrl() })
}

function writeUrl(filters) {
  try {
    const url = new URL(window.location.href)
    for (const k of NEWS_URL_KEYS) url.searchParams.delete(k)
    for (const k of NEWS_URL_KEYS) {
      if (filters[k] !== DEFAULT_FILTERS[k] && filters[k] !== '') url.searchParams.set(k, String(filters[k]))
    }
    window.history.replaceState(window.history.state, '', `${url.pathname}${url.search}${url.hash}`)
  } catch {
    /* non-browser or sandboxed history: ignore */
  }
}

function clearUrl() {
  try {
    const url = new URL(window.location.href)
    NEWS_URL_KEYS.forEach((k) => url.searchParams.delete(k))
    window.history.replaceState(window.history.state, '', `${url.pathname}${url.search}${url.hash}`)
  } catch {
    /* ignore */
  }
}

function writeStored(filters) {
  try {
    const { cat, h, region, sort } = filters
    window.localStorage.setItem(LS_KEY, JSON.stringify({ cat, h, region, sort }))
  } catch {
    /* storage disabled or full: settings just aren't remembered */
  }
}

export function useNewsFilters() {
  const [filters, setFilters] = useState(readInitial)

  const update = useCallback((patch) => {
    setFilters((prev) => {
      const next = sanitize({ ...prev, ...patch })
      return Object.keys(next).every((k) => next[k] === prev[k]) ? prev : next
    })
  }, [])

  useEffect(() => {
    writeUrl(filters)
    writeStored(filters)
  }, [filters])

  // Leave the URL clean when the user switches to another mode.
  useEffect(() => clearUrl, [])

  return [filters, update]
}
