import { useCallback, useEffect, useRef, useState } from 'react'
import QueryPanel from './components/QueryPanel'
import NewsView from './news/NewsView'
import WatchView from './watch/WatchView'
import { useWatch } from './watch/watchStore'
import { PipelinePanel, SourcesPanel } from './components/SidebarInfo'
import Logo, { LogoMark } from './components/Logo'
import Icon from './components/Icon'
import ThemeToggle from './components/ThemeToggle'
import TickerTape from './components/TickerTape'
import './app.css'

const MODES = [
  { id: 'general', slug: 'ask', label: 'Ask', icon: 'chat', blurb: 'Ask anything, answered with sources' },
  { id: 'token', slug: 'token', label: 'Token check', icon: 'shield-check', blurb: 'Verify a contract address or ticker' },
  { id: 'news', slug: 'news', label: 'News briefing', icon: 'newspaper', blurb: 'Headlines cross-checked across outlets' },
  { id: 'watch', slug: 'watchlist', label: 'Watchlist', icon: 'bell', blurb: 'Saved tokens, re-checked for you' },
]

const MOBILE_QUERY = '(max-width: 800px)'

function modeFromHash() {
  const slug = window.location.hash.replace(/^#\/?/, '')
  return MODES.find((m) => m.slug === slug)?.id ?? 'general'
}

function useIsMobile() {
  const [isMobile, setIsMobile] = useState(() => window.matchMedia(MOBILE_QUERY).matches)
  useEffect(() => {
    const mq = window.matchMedia(MOBILE_QUERY)
    const onChange = (e) => setIsMobile(e.matches)
    mq.addEventListener('change', onChange)
    return () => mq.removeEventListener('change', onChange)
  }, [])
  return isMobile
}

export default function App() {
  const [mode, setMode] = useState(modeFromHash)
  // Ask / Token panels stay mounted once visited, so switching modes keeps
  // their results (and any query still streaming).
  const [visited, setVisited] = useState(() => new Set([modeFromHash()]))
  const [navOpen, setNavOpen] = useState(false)
  const [handoff, setHandoff] = useState(null) // an address sent from the watchlist to Token check
  const isMobile = useIsMobile()
  const { unread } = useWatch()
  const menuBtnRef = useRef(null)
  const closeBtnRef = useRef(null)

  const current = MODES.find((m) => m.id === mode) ?? MODES[0]
  const drawerOpen = isMobile && navOpen

  const selectMode = useCallback((id) => {
    setMode(id)
    setVisited((prev) => (prev.has(id) ? prev : new Set(prev).add(id)))
    const slug = MODES.find((m) => m.id === id)?.slug
    if (slug && window.location.hash !== `#${slug}`) window.history.replaceState(null, '', `#${slug}`)
    setNavOpen(false)
    window.scrollTo({ top: 0 })
  }, [])

  // Back/forward + manual hash edits.
  useEffect(() => {
    const onHash = () => {
      const id = modeFromHash()
      setMode(id)
      setVisited((prev) => (prev.has(id) ? prev : new Set(prev).add(id)))
    }
    window.addEventListener('hashchange', onHash)
    return () => window.removeEventListener('hashchange', onHash)
  }, [])

  useEffect(() => {
    document.title = `${current.label} · Sentinel`
  }, [current.label])

  // Drawer: Esc closes, focus moves in on open and back to the menu button.
  useEffect(() => {
    if (!drawerOpen) return undefined
    closeBtnRef.current?.focus()
    const onKey = (e) => {
      if (e.key === 'Escape') setNavOpen(false)
    }
    document.addEventListener('keydown', onKey)
    document.body.style.overflow = 'hidden'
    return () => {
      document.removeEventListener('keydown', onKey)
      document.body.style.overflow = ''
    }
  }, [drawerOpen])

  // Return focus to the menu button once the drawer has closed. (Doing it in
  // the handler would fail: the top bar is still `inert` until the re-render.)
  const wasOpen = useRef(false)
  useEffect(() => {
    if (wasOpen.current && !drawerOpen) menuBtnRef.current?.focus()
    wasOpen.current = drawerOpen
  }, [drawerOpen])

  const closeDrawer = () => setNavOpen(false)

  return (
    <div className="shell">
      <a className="skip-link" href="#main">
        Skip to content
      </a>

      <header className="topbar" inert={drawerOpen}>
        <button
          type="button"
          ref={menuBtnRef}
          className="icon-btn topbar-menu"
          aria-label="Open menu"
          aria-expanded={drawerOpen}
          aria-controls="sidebar"
          onClick={() => setNavOpen(true)}
        >
          <Icon name="menu" size={22} />
        </button>
        <span className="topbar-brand">
          <LogoMark size={26} />
          <span className="topbar-brand-name">Sentinel</span>
        </span>
        <div className="topbar-context">
          <span className="topbar-crumb">Sentinel</span>
          <Icon name="chevron-right" size={14} className="topbar-sep" />
          <span className="topbar-title" aria-current="page">{current.label}</span>
          <span className="topbar-blurb">{current.blurb}</span>
        </div>
        <span className="topbar-pill">
          <Icon name="shield-check" size={14} />
          Verified or unverified, never “safe”
        </span>
        <ThemeToggle />
      </header>

      <TickerTape inert={drawerOpen} />

      <div
        className={`scrim ${drawerOpen ? 'scrim--open' : ''}`}
        onClick={closeDrawer}
        aria-hidden="true"
      />

      <aside
        id="sidebar"
        className={`sidebar ${drawerOpen ? 'sidebar--open' : ''}`}
        aria-label="Sentinel navigation"
        inert={isMobile && !navOpen}
      >
        <div className="sidebar-top">
          <Logo size={32} />
          <button
            type="button"
            ref={closeBtnRef}
            className="icon-btn sidebar-close"
            aria-label="Close menu"
            onClick={closeDrawer}
          >
            <Icon name="close" size={22} />
          </button>
        </div>
        <p className="sidebar-tagline">
          Cross-checks crypto news across 20+ outlets and verifies tokens on-chain. Every claim shows its sources.
        </p>

        <nav aria-label="Modes">
          <ul className="sidebar-nav">
            {MODES.map((m) => (
              <li key={m.id}>
                <button
                  type="button"
                  className={`sidebar-link ${mode === m.id ? 'sidebar-link--active' : ''}`}
                  onClick={() => selectMode(m.id)}
                  aria-current={mode === m.id ? 'page' : undefined}
                >
                  <Icon name={m.icon} size={18} />
                  {m.label}
                  {m.id === 'watch' && unread > 0 && (
                    <span className="sidebar-badge">
                      {unread}
                      <span className="sr-only"> new alerts</span>
                    </span>
                  )}
                </button>
              </li>
            ))}
          </ul>
        </nav>

        <div className="sidebar-panels">
          <PipelinePanel />
          <SourcesPanel />
        </div>

        <p className="sidebar-footer">
          Sentinel never calls anything “safe”. Results are verified, partially verified or unverified, and a risk score
          counts signals, not certainty.
        </p>
      </aside>

      <main id="main" className="workspace" tabIndex={-1} inert={drawerOpen}>
        {['general', 'token'].map((id) =>
          visited.has(id) ? (
            <div key={id} className="workspace-inner" hidden={mode !== id}>
              <QueryPanel mode={id} active={mode === id} handoff={id === 'token' ? handoff : null} />
            </div>
          ) : null,
        )}
        {mode === 'news' && (
          <div className="workspace-inner workspace-inner--wide">
            <NewsView />
          </div>
        )}
        {mode === 'watch' && (
          <div className="workspace-inner">
            <WatchView
              onCheck={(address) => {
                if (address) setHandoff({ text: address, at: Date.now() })
                selectMode('token')
              }}
            />
          </div>
        )}
      </main>
    </div>
  )
}
