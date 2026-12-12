// Scroll to an element and flash it (via a data attribute the CSS styles), the
// way the news view does for citation chips. DOM-only: no React state changes.

const timers = new WeakMap()

export const prefersReducedMotion = () => typeof window !== 'undefined' && window.matchMedia?.('(prefers-reduced-motion: reduce)').matches

export function flashElement(el, { ms = 2400, focus = false, scroll = true } = {}) {
  if (!el) return false
  if (scroll) el.scrollIntoView({ behavior: prefersReducedMotion() ? 'auto' : 'smooth', block: 'center' })
  if (focus) el.focus({ preventScroll: true })
  clearTimeout(timers.get(el))
  el.dataset.flash = 'true'
  timers.set(
    el,
    setTimeout(() => {
      delete el.dataset.flash
    }, ms),
  )
  return true
}
