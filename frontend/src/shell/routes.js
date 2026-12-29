// Every page and its URL hash. Slugs are public (people link to them): add, never rename.
export const ROUTES = [
  { id: 'home', slug: '', label: 'Home' },
  { id: 'general', slug: 'ask', label: 'Ask' },
  { id: 'token', slug: 'token', label: 'Token check' },
  { id: 'news', slug: 'news', label: 'News' },
  { id: 'watch', slug: 'watchlist', label: 'Watchlist' },
  { id: 'about', slug: 'about', label: 'About' },
]

export const NAV = ROUTES.filter((r) => r.id !== 'home')

/** The route for the current hash, or null when the hash is not one of ours. */
export function routeFromHash(hash = window.location.hash) {
  const slug = hash.replace(/^#\/?/, '')
  return ROUTES.find((r) => r.slug === slug)?.id ?? null
}

export const hrefOf = (id) => `#${ROUTES.find((r) => r.id === id)?.slug ?? ''}`
