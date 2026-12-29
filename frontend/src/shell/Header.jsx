import { useEffect, useRef, useState } from 'react'
import Logo from '../components/Logo'
import Icon from '../components/Icon'
import ThemeToggle from '../components/ThemeToggle'
import { useWatch } from '../watch/watchStore'
import { hrefOf, NAV } from './routes'
import ServerNote from './ServerNote'
import { useMarket } from './useMarket'
import { useServer } from './useServer'

const NARROW = '(max-width: 860px)'

function useNarrow() {
  const [narrow, setNarrow] = useState(() => window.matchMedia(NARROW).matches)
  useEffect(() => {
    const mq = window.matchMedia(NARROW)
    const onChange = (e) => setNarrow(e.matches)
    mq.addEventListener('change', onChange)
    return () => mq.removeEventListener('change', onChange)
  }, [])
  return narrow
}

function MarketReadout({ hidden }) {
  const prices = useMarket()
  if (prices.length === 0) return null
  return (
    <ul className="market" hidden={hidden} aria-label="Market prices, 24 hour change">
      {prices.map(({ sym, usd, change }) => (
        <li key={sym}>
          <span className="market-sym">{sym}</span>
          <span className="market-px">${usd.toLocaleString('en-US', { maximumFractionDigits: usd < 1000 ? 2 : 0 })}</span>
          {change != null && (
            <span className={change < 0 ? 'market-down' : 'market-up'}>
              {change > 0 ? '+' : ''}
              {change.toFixed(1)}%
            </span>
          )}
        </li>
      ))}
    </ul>
  )
}

export default function Header({ route, onNavigate, menuOpen, setMenuOpen }) {
  const narrow = useNarrow()
  const { unread } = useWatch()
  const server = useServer()
  const menuRef = useRef(null)
  const navRef = useRef(null)
  const open = narrow && menuOpen

  // The menu covers the page on phones: Esc closes it, focus moves into it and comes back to the button.
  useEffect(() => {
    if (!open) return undefined
    const button = menuRef.current
    navRef.current?.querySelector('a')?.focus()
    const onKey = (e) => {
      if (e.key === 'Escape') setMenuOpen(false)
    }
    document.addEventListener('keydown', onKey)
    document.body.style.overflow = 'hidden'
    return () => {
      document.removeEventListener('keydown', onKey)
      document.body.style.overflow = ''
      button?.focus()
    }
  }, [open, setMenuOpen])

  // Widening the window past the breakpoint removes the menu, so it must not stay "open" (the page behind it is inert).
  useEffect(() => {
    if (!narrow && menuOpen) setMenuOpen(false)
  }, [narrow, menuOpen, setMenuOpen])

  return (
    <header className="site-header">
      <div className="site-header-row">
        <a className="site-brand" href={hrefOf('home')} aria-label="Seethru home" onClick={(e) => onNavigate('home', e)}>
          <Logo size={28} />
        </a>

        <nav ref={navRef} id="site-nav" className={`site-nav ${open ? 'site-nav--open' : ''}`} aria-label="Main" inert={narrow && !open}>
          <ul>
            {NAV.map((r) => (
              <li key={r.id}>
                <a href={hrefOf(r.id)} aria-current={route === r.id ? 'page' : undefined} onClick={(e) => onNavigate(r.id, e)}>
                  {r.label}
                  {r.id === 'watch' && unread > 0 && (
                    <span className="count-badge">
                      {unread}
                      <span className="sr-only"> new alerts</span>
                    </span>
                  )}
                  {route === r.id && <span className="site-nav-mark" aria-hidden="true" />}
                </a>
              </li>
            ))}
          </ul>
        </nav>

        <div className="site-header-end">
          <MarketReadout hidden={server.phase !== 'quiet'} />
          <ServerNote server={server} />
          <ThemeToggle />
          <button
            type="button"
            ref={menuRef}
            className="icon-btn site-menu-btn"
            aria-label={open ? 'Close menu' : 'Open menu'}
            aria-expanded={open}
            aria-controls="site-nav"
            onClick={() => setMenuOpen(!menuOpen)}
          >
            <Icon name={open ? 'close' : 'menu'} size={22} />
          </button>
        </div>
      </div>
    </header>
  )
}
