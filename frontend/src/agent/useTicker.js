import { useEffect, useState } from 'react'

/** A wall-clock reading that refreshes every `ms` while `active` (for live timers). */
export function useTicker(active, ms = 250) {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    if (!active) return undefined
    const tick = () => setNow(Date.now())
    tick()
    const id = setInterval(tick, ms)
    return () => clearInterval(id)
  }, [active, ms])
  return now
}
