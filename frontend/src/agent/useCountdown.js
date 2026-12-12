import { useTicker } from './useTicker'

/** Whole seconds left until `deadline` (ms epoch, or null); re-checks twice a second while mounted. */
export function useCountdown(deadline) {
  const now = useTicker(deadline != null, 500)
  if (deadline == null) return 0
  return Math.max(0, Math.ceil((deadline - now) / 1000))
}
