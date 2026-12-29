// Page changes open like a lens: the new page is revealed through a circle that grows from the control that was used.
// Built on the View Transitions API, so there is nothing to download, and browsers without it simply switch pages.

import { flushSync } from 'react-dom'

const reducedMotion = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches

/** Centre of the element an event came from, in viewport pixels. */
export function originOf(event) {
  const box = event?.currentTarget?.getBoundingClientRect?.()
  return box ? { x: box.left + box.width / 2, y: box.top + box.height / 2 } : null
}

/** Run `update` (state setters) and reveal the result from `origin`. */
export function lensTransition(update, origin) {
  if (typeof document.startViewTransition !== 'function' || document.visibilityState !== 'visible' || reducedMotion()) {
    update()
    return
  }
  const x = origin?.x ?? window.innerWidth / 2
  const y = origin?.y ?? 0
  const reach = Math.hypot(Math.max(x, window.innerWidth - x), Math.max(y, window.innerHeight - y))
  const { style } = document.documentElement
  style.setProperty('--vt-x', `${x}px`)
  style.setProperty('--vt-y', `${y}px`)
  style.setProperty('--vt-r', `${reach}px`)
  const transition = document.startViewTransition(() => flushSync(update))
  // A transition that is cut short by the next one rejects these; the page change itself still happened.
  transition.ready.catch(() => {})
  transition.finished.catch(() => {})
}
