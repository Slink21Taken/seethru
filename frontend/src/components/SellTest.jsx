// The sell test, drawn. One lane per holder whose sale was simulated: the coin runs to the token's contract, and either the
// gate opens and it lands in the light, or it stays shut. The coins carry the token's own pattern. The picture plays once,
// when it comes into view, and its last frame is the result.
//
// Honesty rules: a lane is one real result, never decoration. A holder who could not be tested does not move, and a tax is
// cut out of the coin at its true size. When it takes half or more, getting through is no success, so there is no tick.

import { useEffect, useRef, useState } from 'react'
import Rosette from './Rosette'
import './sellTest.css'

const SAID = { ok: 'can sell', no: 'cannot sell', unknown: 'could not be tested' }

const Tick = () => (
  <svg className="sale-mark" viewBox="-18 -18 36 36">
    <circle r="17" fill="#0b5f3e" />
    <path d="M-8 0l6 6 10-12" fill="none" stroke="#fff" strokeWidth="4.5" />
  </svg>
)

const Padlock = () => (
  <svg className="sale-mark" viewBox="-22 -28 44 54">
    <path d="M-11 -4v-9a11 11 0 0 1 22 0v9" fill="none" stroke="#12122a" strokeWidth="6" />
    <rect x="-18" y="-5" width="36" height="28" rx="5" fill="#12122a" />
    <circle cy="8" r="4" fill="#fff" />
  </svg>
)

/** `sales`: [{ name, address, state: 'ok' | 'no' | 'unknown' }], `seed`: the token's address, `tax`: percent taken from a sale. */
export default function SellTest({ sales, seed, tax = 0 }) {
  const ref = useRef(null)
  const [seen, setSeen] = useState(false)
  const [round, setRound] = useState(0)

  useEffect(() => {
    const watch = new IntersectionObserver(([e]) => e.isIntersecting && setSeen(true), { threshold: 0.6 })
    watch.observe(ref.current)
    return () => watch.disconnect()
  }, [])

  const cut = tax >= 1 ? Math.min(tax, 100) : 0
  return (
    <figure className={`sale ${seen ? '' : 'sale--waiting'}`} style={{ '--cut': cut }}>
      <div ref={ref} className="sale-scene">
        <div className="sale-exit lit" aria-hidden="true">
          Can sell
        </div>
        <ul key={round}>
          {sales.map((s, i) => (
            <li key={i} className={`sale-lane sale-lane--${s.state}`} style={{ '--i': i }}>
              <span className={s.named ? 'sale-who sale-who--named' : 'sale-who'} title={s.address}>
                {s.name}
              </span>
              <span className="sr-only"> {SAID[s.state]}</span>
              <span className="sale-track" aria-hidden="true">
                <span className="sale-gate" />
                <span className="sale-run">
                  <span className="sale-coin lit">
                    <Rosette seed={seed} size={34} />
                  </span>
                  {s.state === 'ok' && cut < 50 && <Tick />}
                  {s.state === 'no' && <Padlock />}
                </span>
                {s.state === 'unknown' && <span className="sale-silent">no answer</span>}
              </span>
            </li>
          ))}
        </ul>
      </div>
      <figcaption>
        <span>
          A simulation with real holders. Nothing was signed or sent.
          {cut > 0 && ` The missing slice is the ${tax}% sell tax.`}
        </span>
        <button type="button" className="sale-again" onClick={() => setRound(round + 1)}>
          Play again
        </button>
      </figcaption>
    </figure>
  )
}
