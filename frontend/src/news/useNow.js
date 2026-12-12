// One shared 30-second ticker so every relative timestamp ("5m ago") stays
// fresh without each component owning an interval.

import { useSyncExternalStore } from 'react'

let now = Date.now()
let timer = null
const listeners = new Set()

function subscribe(listener) {
  listeners.add(listener)
  if (!timer) {
    now = Date.now()
    timer = setInterval(() => {
      now = Date.now()
      listeners.forEach((l) => l())
    }, 30_000)
  }
  return () => {
    listeners.delete(listener)
    if (listeners.size === 0) {
      clearInterval(timer)
      timer = null
    }
  }
}

const getSnapshot = () => now

export function useNow() {
  return useSyncExternalStore(subscribe, getSnapshot, getSnapshot)
}
