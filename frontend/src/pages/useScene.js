// Ties a picture to the scroll position: writes --p on the element, from 0 (just coming into view) to 1 (in place).
// The CSS decides what moves. Nothing runs while the element is off screen, and with reduced motion --p is simply 1.

import { useEffect } from 'react'

/** `start` and `end`: where the element's middle is, as a share of the window height, when --p is 0 and 1. */
export function useScene(ref, start = 1.05, end = 0.55) {
  useEffect(() => {
    const el = ref.current
    if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
      el.style.setProperty('--p', '1')
      return undefined
    }
    let frame = 0
    const paint = () => {
      frame = 0
      const box = el.getBoundingClientRect()
      const at = (box.top + box.height / 2) / window.innerHeight
      el.style.setProperty('--p', Math.max(0, Math.min(1, (start - at) / (start - end))).toFixed(4))
    }
    const wake = () => {
      frame ||= requestAnimationFrame(paint)
    }
    const watch = new IntersectionObserver(
      ([entry]) => {
        window.removeEventListener('scroll', wake)
        if (entry.isIntersecting) window.addEventListener('scroll', wake, { passive: true })
        wake()
      },
      { rootMargin: '25% 0px' },
    )
    paint()
    watch.observe(el)
    window.addEventListener('resize', wake)
    return () => {
      cancelAnimationFrame(frame)
      watch.disconnect()
      window.removeEventListener('scroll', wake)
      window.removeEventListener('resize', wake)
    }
  }, [ref, start, end])
}
