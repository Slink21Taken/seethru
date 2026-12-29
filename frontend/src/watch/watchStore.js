// The watchlist, shared by the token cards, the sidebar badge and the Watchlist page.
//
// A plain external store (no context, no dependency): every consumer calls useWatch(). There are no accounts: the first
// saved token creates a random key in this browser, and that key IS the list. It is sent as a header and only its hash
// is stored on the server.

import { useSyncExternalStore } from 'react'
import { watchRequest } from '../api'

const KEY_NAME = 'sentinel.watch.key.v1'
const NOTIFY_NAME = 'sentinel.watch.notify.v1'
const POLL_MS = 60_000
const UNDO_MS = 6_000
const EMPTY = { items: [], alerts: [], unread: 0, limits: { max_items: 10, interval_minutes: 15 }, telegram: { available: false, linked: false } }

// status: 'unknown' | 'on' | 'off' (this backend has no watchlist)
// items: the watched tokens. removed: tokens taken off a moment ago, still on the server until the time for Undo is over.
let state = { status: 'unknown', busy: '', error: '', notify: false, loaded: false, removed: [], ...EMPTY }
let saved = [] // what the server has, in its order
const leaving = new Map() // token id -> timer
const listeners = new Set()
let timer = null
let lastAlertId = null

function set(patch) {
  state = { ...state, ...patch }
  listeners.forEach((l) => l())
}

function readStored(name) {
  try {
    return localStorage.getItem(name)
  } catch {
    return null // storage blocked (private mode): the list then lasts as long as the page
  }
}

function store(name, value) {
  try {
    if (value == null) localStorage.removeItem(name)
    else localStorage.setItem(name, value)
  } catch {
    /* see readStored */
  }
}

let key = readStored(KEY_NAME)

function ensureKey() {
  if (!key) {
    const bytes = crypto.getRandomValues(new Uint8Array(24))
    key = Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('')
    store(KEY_NAME, key)
  }
  return key
}

/** Keep only what the UI renders, with the types it expects. */
export function normalizeWatch(raw) {
  const items = (Array.isArray(raw?.items) ? raw.items : []).filter((i) => typeof i?.address === 'string' && typeof i?.chain === 'string')
  const alerts = (Array.isArray(raw?.alerts) ? raw.alerts : []).filter((a) => Number.isFinite(a?.id) && typeof a?.message === 'string')
  return {
    items,
    alerts,
    unread: Number.isFinite(raw?.unread) ? raw.unread : 0,
    limits: { ...EMPTY.limits, ...(raw?.limits ?? {}) },
    telegram: { available: Boolean(raw?.telegram?.available), linked: Boolean(raw?.telegram?.linked) },
  }
}

function notifyNew(alerts) {
  const newest = alerts[0]?.id ?? 0
  const fresh = lastAlertId == null ? [] : alerts.filter((a) => a.id > lastAlertId && !a.read)
  lastAlertId = newest
  if (!state.notify || typeof Notification === 'undefined' || Notification.permission !== 'granted') return
  for (const a of fresh.slice(0, 3)) {
    try {
      new Notification(`Seethru: ${a.label}`, { body: a.message, tag: `sentinel-${a.id}` })
    } catch {
      return // some mobile browsers only allow notifications from a service worker
    }
  }
}

/** Splits the server's list into the tokens on it and those waiting for Undo. */
function sorted() {
  const isLeaving = (i) => leaving.has(tokenId(i.chain, i.address))
  return { items: saved.filter((i) => !isLeaving(i)), removed: saved.filter(isLeaving) }
}

function accept(raw) {
  const next = normalizeWatch(raw)
  notifyNew(next.alerts)
  saved = next.items
  set({ ...next, ...sorted(), status: 'on', loaded: true, error: '' })
}

export async function refresh() {
  try {
    accept(await watchRequest('/watch', key))
  } catch (err) {
    if (err.status === 404) set({ status: 'off' })
    else if (err.status === 401) set({ status: 'on', loaded: true }) // the feature exists, this browser has no list yet
    else set({ error: err.message })
  }
}

async function act(busy, path, body) {
  set({ busy, error: '' })
  try {
    accept(await watchRequest(path, ensureKey(), { method: 'POST', body }))
    return true
  } catch (err) {
    if (err.status === 404) set({ status: 'off' })
    set({ error: err.message })
    return false
  } finally {
    set({ busy: '' })
  }
}

const same = (a, b) => (a.startsWith('0x') ? a.toLowerCase() === b.toLowerCase() : a === b)
export const tokenId = (chain, address) => `${chain}:${address}`
export const isWatched = (items, address) => items.some((i) => same(i.address, address))

/** Really take a token off the list, on the server. */
async function dropNow(item) {
  const id = tokenId(item.chain, item.address)
  clearTimeout(leaving.get(id))
  const ok = await act('', '/watch/remove', { chain: item.chain, address: item.address })
  leaving.delete(id)
  set(sorted()) // when the server could not be reached, the token is back on the list, next to the error
  return ok
}

/** Takes the token off the page at once and off the server a few seconds later, so that Undo keeps what it was compared with. */
export function removeToken(chain, address) {
  const item = saved.find((i) => i.chain === chain && same(i.address, address))
  if (!item) return
  const id = tokenId(item.chain, item.address)
  clearTimeout(leaving.get(id))
  leaving.set(id, setTimeout(() => dropNow(item), UNDO_MS))
  set(sorted())
}

/** True when the token was waiting to be removed and is now back. */
export function undoRemove(chain, address) {
  const item = saved.find((i) => i.chain === chain && same(i.address, address))
  const id = item && tokenId(item.chain, item.address)
  if (!leaving.has(id)) return false
  clearTimeout(leaving.get(id))
  leaving.delete(id)
  set(sorted())
  return true
}

export async function addToken(chain, address) {
  if (undoRemove(chain, address)) return true
  for (const item of state.removed) await dropNow(item) // a full list must have room for the new token
  return act(tokenId(chain, address), '/watch', { chain, address })
}
export const markRead = () => act('read', '/watch/read')
export const unlinkTelegram = () => act('telegram', '/watch/telegram/unlink')

/** Opens the bot. The tab is opened inside the click so popup blockers allow it, and pointed at the link once it arrives. */
export async function linkTelegram() {
  const tab = window.open('', '_blank')
  if (tab) tab.opener = null
  set({ busy: 'telegram', error: '' })
  try {
    const { url } = await watchRequest('/watch/telegram', ensureKey(), { method: 'POST' })
    if (!/^https:\/\/t\.me\//.test(url)) throw new Error('Unexpected Telegram link.')
    if (tab) tab.location.href = url
    else window.location.href = url
    for (const s of [5, 12, 25, 45]) setTimeout(refresh, s * 1000) // the chat is linked when the user presses Start there
  } catch (err) {
    tab?.close()
    set({ error: err.message })
  } finally {
    set({ busy: '' })
  }
}

export async function setNotify(on) {
  if (!on) {
    store(NOTIFY_NAME, null)
    set({ notify: false })
    return
  }
  const permission = typeof Notification === 'undefined' ? 'denied' : await Notification.requestPermission()
  const ok = permission === 'granted'
  store(NOTIFY_NAME, ok ? '1' : null)
  set({ notify: ok, error: ok ? '' : 'Notifications are blocked for this site in your browser settings.' })
}

function subscribe(listener) {
  listeners.add(listener)
  if (!timer) {
    set({ notify: readStored(NOTIFY_NAME) === '1' && typeof Notification !== 'undefined' && Notification.permission === 'granted' })
    refresh()
    timer = setInterval(() => {
      if (key && state.status !== 'off' && (document.visibilityState === 'visible' || state.notify)) refresh()
    }, POLL_MS)
  }
  return () => {
    listeners.delete(listener)
    if (listeners.size === 0) {
      clearInterval(timer)
      timer = null
    }
  }
}

export function useWatch() {
  return useSyncExternalStore(subscribe, () => state)
}
