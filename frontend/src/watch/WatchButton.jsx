// "Watch" toggle on a token card: Sentinel keeps re-checking the token and raises an alert when something gets worse.

import Icon from '../components/Icon'
import { addToken, isWatched, removeToken, tokenId, useWatch } from './watchStore'
import './watch.css'

const CHAINS = new Set(['solana', 'ethereum', 'bsc', 'polygon', 'arbitrum', 'optimism', 'base', 'avalanche'])

export default function WatchButton({ chain, address }) {
  const { status, items, busy } = useWatch()
  const c = String(chain ?? '').toLowerCase()
  if (status !== 'on' || !address || !CHAINS.has(c)) return null
  const on = isWatched(items, address)
  const working = busy === tokenId(c, address)
  return (
    <button
      type="button"
      className={`btn btn-sm ${on ? 'btn-secondary' : 'btn-ghost'} wt-btn`}
      aria-pressed={on}
      disabled={working}
      onClick={() => (on ? removeToken(c, address) : addToken(c, address))}
      title={on ? 'Stop watching this token' : 'Re-check this token automatically and alert me if it gets worse'}
    >
      <Icon name={on ? 'check' : 'bell'} size={14} />
      {working ? 'Saving…' : on ? 'Watching' : 'Watch'}
    </button>
  )
}
