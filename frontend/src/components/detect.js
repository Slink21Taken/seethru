// What did the visitor type? Used for the hint under the search box, for the live rosette, and to decide which page
// answers a query typed on the home page. The backend does its own, stricter detection (address_detect.py): nothing
// here decides what gets checked.

const LINK = /dexscreener\.com\/[a-z0-9-]+\/([A-Za-z0-9]+)/i
const EVM = /(?<![A-Za-z0-9])0x[0-9a-fA-F]{40}(?![A-Za-z0-9])/
const SOLANA = /(?<![A-Za-z0-9])[1-9A-HJ-NP-Za-km-z]{32,44}(?![A-Za-z0-9])/
const TICKER = /^\$?[A-Za-z0-9]{2,12}$/

/** -> { kind: 'empty' | 'link' | 'evm' | 'solana' | 'ticker' | 'text', address?: string } */
export function detectInput(raw) {
  const text = String(raw ?? '').trim()
  if (!text) return { kind: 'empty' }
  if (LINK.test(text)) return { kind: 'link' }
  // A sentence around an address is a question ("is 0x... listed on Coinbase?"), not a plain address check.
  const bare = !/\s/.test(text)
  const evm = text.match(EVM)
  if (evm) return bare ? { kind: 'evm', address: evm[0] } : { kind: 'text', address: evm[0] }
  const sol = text.match(SOLANA)
  if (sol) return bare ? { kind: 'solana', address: sol[0] } : { kind: 'text', address: sol[0] }
  if (TICKER.test(text)) return { kind: 'ticker' }
  return { kind: 'text' }
}
