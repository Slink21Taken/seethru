// Is the API awake? The host puts it to sleep after 15 minutes without visitors, and the first request wakes it, so asking
// as soon as any page opens is also what starts the wake-up. Says nothing while the server answers normally, and an answer to
// anything the page asked counts: one slow or blocked request must not call a working server offline.
//
//   quiet   nothing to report
//   waking  asked, no answer yet: counting down to the usual wake-up time
//   down    the request failed: counting down to the next try
//   awake   it came back after one of those (shown briefly, then quiet)

import { useEffect, useState } from 'react'
import { onServerAnswer, pingServer } from '../api'

const PATIENCE_MS = 6000 // an awake server answers in 0.2 s, or in 2 s while it is loading news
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
    let phase = 'quiet'
    let ctl = null // the request in flight
    let timers = [] // for the request in flight, or up to the next step
    let tries = 0
    let answeredAt = 0

    const say = (name, ms) => {
      phase = name
      setState(name === 'quiet' ? QUIET : { phase: name, until: Date.now() + ms, total: ms })
    }
    const later = (fn, ms) => timers.push(setTimeout(fn, ms))
    const settle = () => {
      timers.forEach(clearTimeout)
      timers = []
      ctl?.abort()
      ctl = null
    }

    const ask = async () => {
      if (ctl || stopped) return
      settle()
      const mine = new AbortController()
      ctl = mine
      const startedAt = Date.now()
      later(() => say('waking', WAKE_MS - PATIENCE_MS), PATIENCE_MS)
      later(() => mine.abort(), GIVE_UP_MS)
      const up = await pingServer(mine.signal)
      if (up || stopped || ctl !== mine) return // answered: `onAnswer` has dealt with it
      settle()
      const wait = RETRY_MS[Math.min(tries, RETRY_MS.length - 1)]
      tries += 1
      // The first bad news waits a moment: something else the page asked may still be answered.
      const patience = phase === 'quiet' && navigator.onLine ? PATIENCE_MS - (Date.now() - startedAt) : 0
      later(() => {
        say('down', wait)
        later(ask, wait)
      }, Math.max(0, patience))
    }

    const onAnswer = () => {
      answeredAt = Date.now()
      tries = 0
      if (phase === 'awake' && !ctl) return
      settle()
      if (phase === 'quiet') return
      say('awake', AWAKE_MS)
      later(() => say('quiet'), AWAKE_MS)
    }

    const onVisible = () => {
      if (document.visibilityState === 'visible' && answeredAt && Date.now() - answeredAt > STALE_MS) ask()
    }
    const stopListening = onServerAnswer(onAnswer)
    ask()
    document.addEventListener('visibilitychange', onVisible)
    window.addEventListener('online', ask)
    return () => {
      stopped = true
      settle()
      stopListening()
      document.removeEventListener('visibilitychange', onVisible)
      window.removeEventListener('online', ask)
    }
  }, [])

  return state
}
