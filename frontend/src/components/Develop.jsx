// How results arrive. Nothing swaps in one frame: a placeholder stays where it is while light passes down over it, and the
// finished version is left behind the light, like a print developing. The height eases along, so what is below never jumps.
//
//   <Develop ready={...} placeholder={...} lead=".sheet">result</Develop>
//   <Fold show={...}>a note or panel that comes and goes</Fold>
//
// Only the part on screen is animated, and nothing moves for people who prefer reduced motion or when the result is off screen.

import { useLayoutEffect, useRef, useState } from 'react'
import './develop.css'

const SOFT = 96 // px: the soft edge of the light

/**
 * `lead`: selector of a part at the top that has its own entrance (the verdict sheet lights up from its rosette). The light
 * starts below it, and the placeholder stays under it until it has opened.
 */
export default function Develop({ ready, placeholder, lead, className = '', children }) {
  const [phase, setPhase] = useState(ready ? 'still' : 'waiting') // waiting | on | still
  const box = useRef(null)
  if (ready && phase === 'waiting') setPhase('on')
  if (!ready && phase !== 'waiting') setPhase('waiting')

  useLayoutEffect(() => {
    if (phase !== 'on') return
    const el = box.current
    const [before, after] = el.children
    const top = el.getBoundingClientRect().top
    const heights = [before.offsetHeight, after.offsetHeight]
    const onScreen = window.innerHeight - top
    const still = window.matchMedia('(prefers-reduced-motion: reduce)').matches
    if (still || !heights[1] || onScreen <= 0 || top + Math.max(...heights) <= 0) {
      setPhase('still')
      return
    }
    const from = (lead && after.querySelector(lead)?.offsetHeight) || 0
    const to = Math.min(heights[1], Math.max(onScreen, from)) + SOFT
    const ms = Math.round(Math.min(900, 360 + (to - from) * 0.7))
    const vars = { h0: `${heights[0]}px`, h1: `${heights[1]}px`, from: `${from}px`, to: `${to}px`, ms: `${ms}ms`, wait: from ? '260ms' : '0ms' }
    for (const [k, v] of Object.entries(vars)) el.style.setProperty(`--dv-${k}`, v)
  }, [phase, lead])

  const onEnd = (e) => {
    if (e.target === box.current && e.animationName === 'develop-edge') setPhase('still')
  }

  return (
    <div ref={box} className={`develop develop--${phase} ${className}`} onAnimationEnd={onEnd}>
      {phase !== 'still' && (
        <div className="develop-before" aria-hidden="true">
          {placeholder}
        </div>
      )}
      {ready && <div className="develop-after">{children}</div>}
    </div>
  )
}

/** Unfolds when `show` turns true and folds away when it turns false. What is there from the start is simply there. */
export function Fold({ show, children }) {
  const [phase, setPhase] = useState(show ? 'still' : 'gone') // gone | in | still | out
  if (show && (phase === 'gone' || phase === 'out')) setPhase('in')
  if (!show && (phase === 'in' || phase === 'still')) setPhase('out')
  if (phase === 'gone') return null
  return (
    <div
      className={`unfold unfold--${phase}`}
      inert={phase === 'out'}
      onAnimationEnd={(e) => {
        if (e.target === e.currentTarget) setPhase(phase === 'out' ? 'gone' : 'still')
      }}
    >
      <div>{children}</div>
    </div>
  )
}
