// Every page and its URL hash. Slugs are public (people link to them): add, never rename.
//
//   #token                          the empty Token check page
//   #token/<chain>/<address>        one token's report; opening the link runs the check
//   #token/<ticker or address>      the same check, when no chain is known
export const ROUTES = [
  { id: 'home', slug: '', label: 'Home' },
  { id: 'general', slug: 'ask', label: 'Ask' },
  { id: 'token', slug: 'token', label: 'Token check' },
  { id: 'news', slug: 'news', label: 'News' },
  { id: 'watch', slug: 'watchlist', label: 'Watchlist' },
  { id: 'about', slug: 'about', label: 'About' },
]

export const NAV = ROUTES.filter((r) => r.id !== 'home')

const CHAINS = new Set(['solana', 'ethereum', 'bsc', 'polygon', 'arbitrum', 'optimism', 'base', 'avalanche'])
const ADDRESS = /^(0x[0-9a-fA-F]{40}|[1-9A-HJ-NP-Za-km-z]{32,44})$/
const TICKER = /^\$?[A-Za-z0-9]{1,12}$/

const parts = (hash) =>
  hash
    .replace(/^#\/?/, '')
    .replace(/\/+$/, '')
    .split('/')

/** The route for the current hash, or null when the hash is not one of ours. */
export function routeFromHash(hash = window.location.hash) {
  const [slug, ...rest] = parts(hash)
  const id = ROUTES.find((r) => r.slug === slug)?.id ?? null
  return rest.length === 0 || id === 'token' ? id : null
}

/** The token a link names: { text, chain, href }, or null for a page without one. Anything else after #token/ is ignored. */
export function reportFromHash(hash = window.location.hash) {
  const [slug, ...rest] = parts(hash)
  if (slug !== 'token' || rest.length === 0 || rest.length > 2) return null
  const text = rest.at(-1)
  const chain = rest.length === 2 ? rest[0].toLowerCase() : null
  if (chain && (!CHAINS.has(chain) || !ADDRESS.test(text))) return null
  if (!ADDRESS.test(text) && !TICKER.test(text)) return null
  return { text, chain, href: `#token/${chain ? `${chain}/` : ''}${text}` }
}

export const hrefOf = (id) => `#${ROUTES.find((r) => r.id === id)?.slug ?? ''}`

export function reportHref(chain, address) {
  const c = String(chain ?? '').toLowerCase()
  return `#token/${CHAINS.has(c) ? `${c}/` : ''}${address}`
}

/** The full link to a report, for sharing. */
export const reportUrl = (chain, address) => `${window.location.origin}${window.location.pathname}${reportHref(chain, address)}`
