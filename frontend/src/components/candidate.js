// Small readers for one scored candidate, shared by the report and the lineup.

import { okData } from './findings.js'
import { truncateMiddle } from './format.js'

export function isTokenCandidate(candidate) {
  if (candidate?.claim_type) return candidate.claim_type === 'contract_address'
  return Boolean(candidate?.contract_address)
}

/**
 * The market record behind a candidate, or null: DexScreener's, or the merged GeckoTerminal/Birdeye record when
 * DexScreener failed (see score.market_result).
 */
export function marketOf(candidate) {
  const tools = candidate?.tool_results
  const dex = okData(tools?.market?.status === 'ok' ? tools.market : tools?.dexscreener)
  return dex?.found ? dex : null
}

export const symbolOf = (candidate, dex) =>
  String(candidate?.ticker || dex?.base_token_symbol || '').replace(/^\$+/, '') || null

export function displayName(candidate, dex) {
  return (
    candidate?.name ||
    dex?.base_token_name ||
    candidate?.ticker ||
    dex?.base_token_symbol ||
    (candidate?.contract_address ? truncateMiddle(candidate.contract_address, 6, 4) : null) ||
    candidate?.summary?.slice(0, 60) ||
    'Untitled claim'
  )
}

const CHAIN_NAMES = { eth: 'Ethereum', bsc: 'BNB Chain' }

export function chainLabel(chain, address) {
  if (!chain) return String(address ?? '').startsWith('0x') ? 'Chain unknown' : 'Solana'
  const c = String(chain).toLowerCase()
  return CHAIN_NAMES[c] ?? c.charAt(0).toUpperCase() + c.slice(1)
}

/** The score to show, or null when a number would mislead (unscored, news item, no data, no market). */
export function candidateScore(candidate) {
  const s = candidate?.score ?? {}
  if (s.risk_score == null || s.no_market || s.bucket === 'unscored' || s.bucket === 'informational' || s.data_completeness === 'none') return null
  return Math.max(0, Math.min(100, s.risk_score))
}
