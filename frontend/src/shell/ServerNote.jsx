// A small note in the header while the server is asleep or unreachable: the Seethru eye, closed, inside a ring that empties
// as the seconds run down. The eye opens when the server answers, and the note leaves by itself. It sits where the market
// prices go, which are missing exactly then, so it never covers anything.

import { useEffect, useState } from 'react'

function useSecondsLeft(until, ticking) {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    if (!ticking) return undefined
    const tick = () => setNow(Date.now())
    tick()
    const id = setInterval(tick, 250)
    return () => clearInterval(id)
  }, [until, ticking])
  return Math.max(0, Math.ceil((until - now) / 1000))
}

function Eye({ share }) {
  return (
    <svg className="server-eye" viewBox="0 0 32 32" fill="none" aria-hidden="true" focusable="false">
      <circle className="server-eye-track" cx="16" cy="16" r="14" />
      <circle className="server-eye-left" cx="16" cy="16" r="14" pathLength="1" strokeDasharray="1" strokeDashoffset={1 - share} />
      <path className="server-eye-shut" d="M9.6 14.8c1.8 2.7 3.9 4 6.4 4s4.6-1.3 6.4-4M11 17.6l-1.5 1.9M16 18.8v2.5M21 17.6l1.5 1.9" />
      <g className="server-eye-open">
        <circle cx="16" cy="16" r="15" fill="#8b66ff" />
        <g className="server-eye-lids">
          <path d="M8.4 16c2.1-3.7 4.6-5.5 7.6-5.5s5.5 1.8 7.6 5.5c-2.1 3.7-4.6 5.5-7.6 5.5S10.5 19.7 8.4 16Z" fill="#0a0b14" />
          <circle cx="16" cy="16" r="3" fill="#eeeffa" />
        </g>
      </g>
    </svg>
  )
}

/** What to say in each phase: in full, and in the few words that fit beside the logo on a phone. */
function wording(phase, left, noInternet) {
  const count = left > 0 ? `${left}\u00a0s` : ''
  if (noInternet) return { title: 'You are offline', detail: 'Waiting for your connection', brief: 'No internet', said: 'You are offline.' }
  if (phase === 'waking') {
    return {
      title: 'Server is offline',
      detail: count ? `Waking up, about ${count}` : 'Taking a little longer',
      brief: 'Offline',
      count,
      said: 'The server is offline and waking up. This usually takes under a minute.',
    }
  }
  if (phase === 'down') {
    return {
      title: 'Server is offline',
      detail: count ? `Trying again in ${count}` : 'Trying again now',
      brief: 'Offline',
      count,
      said: 'The server is offline. Seethru keeps trying to reach it.',
    }
  }
  return { title: 'Server is online', detail: 'Ready to check', brief: 'Online', said: 'The server is online.' }
}

export default function ServerNote({ server: { phase, until, total } }) {
  const counting = phase === 'waking' || phase === 'down'
  const left = useSecondsLeft(until, counting)
  const noInternet = phase === 'down' && !navigator.onLine
  const { title, detail, brief, count, said } = wording(phase, left, noInternet)

  return (
    <div className="server-slot">
      {/* Said once per change; the seconds are not read out. */}
      <p className="sr-only" role="status">
        {phase === 'quiet' ? '' : said}
      </p>
      <div className={`server-note ${phase === 'quiet' ? '' : 'server-note--open'} ${counting ? '' : 'server-note--awake'}`} aria-hidden="true">
        <Eye share={noInternet ? 0 : Math.min(1, (left * 1000) / total)} />
        <p className="server-note-full">
          <span className="server-note-title">{title}</span>
          <span className="server-note-detail tnum">{detail}</span>
        </p>
        <p className="server-note-brief">
          <span className="server-note-title">{brief}</span>
          {count && <span className="server-note-detail tnum">{count}</span>}
        </p>
      </div>
    </div>
  )
}
