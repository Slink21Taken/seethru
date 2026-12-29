import { useCallback, useEffect, useRef, useState } from 'react'
import QueryPanel from './components/QueryPanel'
import { detectInput } from './components/detect'
import NewsView from './news/NewsView'
import About from './pages/About'
import Home from './pages/Home'
import Footer from './shell/Footer'
import Header from './shell/Header'
import { hrefOf, routeFromHash, ROUTES } from './shell/routes'
import { lensTransition, originOf } from './shell/transition'
import WatchView from './watch/WatchView'
import './shell/shell.css'

const HOME_TITLE = document.title
const PANELS = ['general', 'token']

export default function App() {
  const [route, setRoute] = useState(() => routeFromHash() ?? 'home')
  // Ask and Token check stay mounted once visited, so switching pages keeps
  // their results (and any query still streaming).
  const [visited, setVisited] = useState(() => new Set([routeFromHash() ?? 'home']))
  const [handoff, setHandoff] = useState(null) // { to, text, at }: a query sent from another page to Ask or Token check
  const [menuOpen, setMenuOpen] = useState(false)
  const mainRef = useRef(null)
  const routeRef = useRef(route)
  const scrolls = useRef({}) // where each page was left, for back / forward

  const show = useCallback((id, { origin, top = 0, still = false } = {}) => {
    const update = () => {
      setRoute(id)
      setVisited((prev) => (prev.has(id) ? prev : new Set(prev).add(id)))
      setMenuOpen(false)
    }
    scrolls.current[routeRef.current] = window.scrollY
    const changed = routeRef.current !== id
    routeRef.current = id
    const run = () => {
      update()
      window.scrollTo({ top, behavior: 'instant' })
    }
    if (still || !changed) run()
    else lensTransition(run, origin)
  }, [])

  /** Link clicks and in-page buttons. Modified clicks fall through, so "open in new tab" works. */
  const navigate = useCallback(
    (id, event) => {
      if (event?.metaKey || event?.ctrlKey || event?.shiftKey || event?.button > 0) return
      const origin = originOf(event)
      event?.preventDefault?.()
      if (routeRef.current !== id) window.history.pushState(null, '', `${window.location.pathname}${hrefOf(id)}`)
      show(id, { origin })
      mainRef.current?.focus({ preventScroll: true })
    },
    [show],
  )

  /** Send a query to the page that answers it: addresses, links and tickers to Token check, the rest to Ask. */
  const check = useCallback(
    (text, event, to) => {
      const target = to ?? (detectInput(text).kind === 'text' ? 'general' : 'token')
      setHandoff({ to: target, text, at: Date.now() })
      navigate(target, event)
    },
    [navigate],
  )

  // Back / forward and hand-edited hashes. An unknown hash leaves the page alone.
  useEffect(() => {
    window.history.scrollRestoration = 'manual'
    const onPop = (e) => {
      const id = routeFromHash()
      if (id && id !== routeRef.current) show(id, { top: scrolls.current[id] ?? 0, still: Boolean(e.hasUAVisualTransition) })
    }
    window.addEventListener('popstate', onPop)
    return () => window.removeEventListener('popstate', onPop)
  }, [show])

  useEffect(() => {
    document.title = route === 'home' ? HOME_TITLE : `${ROUTES.find((r) => r.id === route)?.label} · Seethru`
  }, [route])

  return (
    <div className="site">
      <a
        className="skip-link"
        href="#main"
        onClick={(e) => {
          e.preventDefault()
          mainRef.current?.focus()
        }}
      >
        Skip to content
      </a>

      <Header route={route} onNavigate={navigate} menuOpen={menuOpen} setMenuOpen={setMenuOpen} />

      <main id="main" ref={mainRef} className="site-main" tabIndex={-1} inert={menuOpen}>
        {route === 'home' && <Home onCheck={check} onNavigate={navigate} />}
        {PANELS.map((id) =>
          visited.has(id) ? (
            <div key={id} className="page" hidden={route !== id}>
              <QueryPanel mode={id} active={route === id} handoff={handoff?.to === id ? handoff : null} />
            </div>
          ) : null,
        )}
        {route === 'news' && (
          <div className="page page--wide">
            <NewsView />
          </div>
        )}
        {route === 'watch' && (
          <div className="page">
            <WatchView onCheck={(address, event) => (address ? check(address, event, 'token') : navigate('token', event))} />
          </div>
        )}
        {route === 'about' && <About onNavigate={navigate} />}
      </main>

      <Footer onNavigate={navigate} />
    </div>
  )
}
