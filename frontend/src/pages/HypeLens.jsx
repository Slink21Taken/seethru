// The hero: an invented token's pitch in the dark. A lit reading window frames one line at a time and shows, in full,
// what a check finds instead; the magnifier beside it shows the same finding as a picture. Point at a line, tap it or
// tab to it. On load the window visits each line once and stops on the last.
//
// The lit layer repeats the lines at the same positions and is clipped to the window, so the claim is read "through".

import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import HeroPicture from './HeroPictures'

const LINES = [
  { claim: 'Listed on Binance', found: 'No Binance market', why: 'Orbyx is missing from Binance’s own list of markets.' },
  { claim: 'Liquidity locked', found: 'One wallet can pull it', why: 'A single wallet owns the whole pool, so it can take the money out.' },
  { claim: 'Ownership renounced', found: 'Owner can print more', why: 'The contract still lets its owner create new coins.' },
  { claim: '0% tax, can’t rug', found: '5 in 6 can’t sell', why: 'In a simulated sale, five of six holders were blocked.' },
]

const STEP_MS = 1450 // the whole visit takes under five seconds

export default function HypeLens() {
  const stageRef = useRef(null)
  const foundRefs = useRef([])
  const claimRefs = useRef([])
  const [at, setAt] = useState(0)
  const [all, setAll] = useState(false)
  const touring = useRef(true)

  const frame = useCallback(() => {
    const stage = stageRef.current
    const line = foundRefs.current[at]
    const size = parseFloat(getComputedStyle(line).fontSize)
    const x = size * 0.3
    const y = size * -0.02
    const top = line.offsetTop - y
    const left = line.offsetLeft - x
    const width = Math.max(line.offsetWidth, claimRefs.current[at].offsetWidth) // wide enough to cover the whole claim
    const right = stage.clientWidth - line.offsetLeft - width - x
    const bottom = stage.clientHeight - line.offsetTop - line.offsetHeight - y
    for (const [k, v] of Object.entries({ top, left, right, bottom })) stage.style.setProperty(`--w-${k}`, `${v.toFixed(1)}px`)
  }, [at])

  useLayoutEffect(() => {
    frame()
    const resize = new ResizeObserver(frame)
    resize.observe(stageRef.current)
    foundRefs.current.forEach((el) => resize.observe(el)) // the web font changes their width
    return () => resize.disconnect()
  }, [frame])

  useEffect(() => {
    if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return undefined
    const timers = LINES.slice(1).map((_, i) => setTimeout(() => touring.current && setAt(i + 1), STEP_MS * (i + 1)))
    return () => timers.forEach(clearTimeout)
  }, [])

  const pick = (i) => {
    touring.current = false
    setAt(i)
  }

  return (
    <section className="hype" aria-label="Example: what a check finds behind a token’s pitch">
      <div ref={stageRef} className={`hype-stage ${all ? 'hype-stage--all lit' : ''}`}>
        <ul className="hype-lines">
          {LINES.map((l, i) => (
            <li key={l.claim}>
              <button type="button" aria-pressed={all || i === at} onPointerEnter={() => pick(i)} onFocus={() => pick(i)} onClick={() => pick(i)}>
                <span ref={(el) => (claimRefs.current[i] = el)} className="hype-claim">
                  {l.claim}
                </span>
                <span className="sr-only">
                  . The check finds: {l.found}. {l.why}
                </span>
              </button>
            </li>
          ))}
        </ul>
        <div className="hype-found lit" aria-hidden="true">
          {LINES.map((l, i) => (
            <p key={l.found}>
              <span ref={(el) => (foundRefs.current[i] = el)}>{l.found}</span>
            </p>
          ))}
        </div>
        <span className="hype-window" aria-hidden="true" />

        <div className="hype-glass" aria-hidden="true">
          <span className="hype-handle" />
          <div className="hype-lens lit">
            <HeroPicture at={at} />
          </div>
        </div>

        <div className="hype-say">
          <p aria-hidden="true">
            <strong>“{LINES[at].claim}”?</strong> {LINES[at].why}
          </p>
          <div>
            <button
              type="button"
              aria-pressed={all}
              onClick={() => {
                touring.current = false
                setAll(!all)
              }}
            >
              {all ? 'Back to one line' : 'Light every line'}
            </button>
            <span>Orbyx is an invented token.</span>
          </div>
        </div>
      </div>
    </section>
  )
}
