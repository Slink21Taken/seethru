// Is the API awake? The host puts it to sleep after 15 minutes without visitors, and the first request wakes it, so asking
// as soon as any page opens is also what starts the wake-up. Says nothing while the server answers normally.
//
//   quiet   nothing to report
//   waking  asked, no answer yet: counting down to the usual wake-up time
//   down    the request failed: counting down to the next try
//   awake   it came back after one of those (shown briefly, then quiet)

import { useEffect, useState } from 'react'
import { pingServer } from '../api'

const PATIENCE_MS = 3000 // an awake server answers in well under a second
const WAKE_MS = 40_000 // measured at 34 s on 29 Dec 2026, plus a little so it tends to be early rather than late
const GIVE_UP_MS = 90_000
const RETRY_MS = [5000, 10_000, 20_000, 30_000]
const AWAKE_MS = 2800
const STALE_MS = 10 * 60 * 1000 // back on a tab after this long: ask again

const QUIET = { phase: 'quiet', until: 0, total: 1 }

export function useServer() {
  const [state, setState] = useState(QUIET)

  useEffect(() => {
    let stopped = false
    let shown = false // something has been said since the last quiet moment
    let ctl = null // the request in flight
    let next = 0 // timer: the next try, or back to quiet
    let tries = 0
    let answeredAt = 0

    const say = (phase, ms) => {
      shown = true
      setState({ phase, until: Date.now() + ms, total: ms })
    }

    const ask = async () => {
      if (ctl || stopped) return
      clearTimeout(next)
      ctl = new AbortController()
      const { signal } = ctl
      const slow = setTimeout(() => say('waking', WAKE_MS - PATIENCE_MS), PATIENCE_MS)
      const giveUp = setTimeout(() => ctl?.abort(), GIVE_UP_MS)
      const up = await pingServer(signal).catch(() => false)
      clearTimeout(slow)
      clearTimeout(giveUp)
      ctl = null
      if (stopped) return
      if (up) {
        answeredAt = Date.now()
        tries = 0
        if (!shown) return
        say('awake', AWAKE_MS)
        next = setTimeout(() => {
          shown = false
          setState(QUIET)
        }, AWAKE_MS)
      } else {
        const wait = RETRY_MS[Math.min(tries, RETRY_MS.length - 1)]
        tries += 1
        say('down', wait)
        next = setTimeout(ask, wait)
      }
    }

    const onVisible = () => {
      if (document.visibilityState === 'visible' && answeredAt && Date.now() - answeredAt > STALE_MS) ask()
    }
    ask()
    document.addEventListener('visibilitychange', onVisible)
    window.addEventListener('online', ask)
    return () => {
      stopped = true
      ctl?.abort()
      clearTimeout(next)
      document.removeEventListener('visibilitychange', onVisible)
      window.removeEventListener('online', ask)
    }
  }, [])

  return state
}
