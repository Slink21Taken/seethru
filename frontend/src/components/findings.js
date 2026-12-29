// Turns one scored token into the rows of its report: a fixed list of plain questions, each with an answer, where the
// answer came from, and the points it added to the score.
//
// Nothing the backend says is dropped. Every entry of score.reasons is attached to the question it belongs to; reasons
// that fit no question become rows of their own when they added points, and "not counted" notes when they did not.
//
// `points` in QUESTIONS mirrors the weights in score.py and app.py (tests/test_qa_frontend.py keeps them in step).

import { fmtInt, fmtUsdCompact, parseReason } from './format.js'

export const POINTS = {
  unsellableFloor: 90,
  mint: 30,
  freeze: 15,
  owner: 25,
  liquidity: 25,
  nearZero: 15,
  staged: 60,
  pool: 15,
  holders: 15,
  copy: 35,
  copyShared: 25,
  mismatch: 15,
  trading: 20,
}

export const QUESTIONS = [
  { id: 'sell', q: 'Can holders sell it?', how: 'Simulated sales by real holders, GoPlus', stake: `At least ${POINTS.unsellableFloor} if they can’t` },
  { id: 'mint', q: 'Can more be minted?', how: 'Helius on Solana, GoPlus elsewhere', stake: `Up to ${POINTS.mint}` },
  { id: 'freeze', q: 'Can wallets be frozen?', how: 'Helius on Solana, GoPlus elsewhere', stake: `Up to ${POINTS.freeze}` },
  { id: 'owner', q: 'What else can the owner do?', how: 'GoPlus', stake: `Up to ${POINTS.owner} each` },
  { id: 'liquidity', q: 'Is there enough liquidity?', how: 'DexScreener, or GeckoTerminal and Birdeye', stake: `Up to ${POINTS.liquidity + POINTS.nearZero}, or ${POINTS.staged} if it looks staged` },
  { id: 'pool', q: 'Can someone pull the pool?', how: 'GoPlus', stake: `Up to ${POINTS.pool}` },
  { id: 'holders', q: 'Who holds it?', how: 'GoPlus', stake: `Up to ${POINTS.holders}` },
  { id: 'copy', q: 'Is it a copy?', how: 'Ticker search on DexScreener', stake: `${POINTS.mismatch} to ${POINTS.copy + POINTS.copyShared}` },
  { id: 'trading', q: 'How is it trading?', how: 'DexScreener', stake: `Up to ${POINTS.trading} each` },
]

// First match wins, so the order matters: "one wallet can withdraw ... of the pool's liquidity" is about the pool.
const BELONGS = [
  ['copy', /ticker on this chain|share this ticker|^recognised|presents itself as|impersonat|\bclones?\b|bridged or third-party/i],
  ['pool', /can withdraw|LP tokens/i],
  ['holders', /^top wallets hold|^holder, LP-lock/i],
  ['mint', /^mint( and freeze|\/freeze)? authority/i],
  ['freeze', /^freeze authority/i],
  ['owner', /^owner powers|source code|an authority can/i],
  ['creator', /creator|deploying address/i],
  ['liquidity', /^(very |extremely )?low liquidity|^(near-zero )?liquidity|reported liquidity|functionally unsellable|no liquidity figure|^not found on|idle pools|no live market/i],
  ['sell', /honeypot|sell test|(sell|buy) tax|cannot (be )?(sell|sold|transfer)|unable to sell|transfer fee|frozen by default|non-transferable/i],
  ['trading', /\bpairs?\b|\btrades?\b|sell-?off|price|profile|social|volume/i],
]

/** The question a reason belongs to, or null. */
export const questionOf = (text) => BELONGS.find(([, re]) => re.test(text))?.[0] ?? null

export function okData(result) {
  return result?.status === 'ok' && result.data && typeof result.data === 'object' ? result.data : null
}

/** GoPlus answers for both chains under two tool names (EVM / Solana). */
export function securityOf(candidate) {
  const d = okData(candidate?.tool_results?.goplus_solana) ?? okData(candidate?.tool_results?.goplus)
  return d?.found ? d : null
}

const taxPct = (v) => {
  const n = v == null || v === '' ? NaN : Number(v)
  return Number.isFinite(n) ? Math.round(n * 1000) / 10 : null
}

const sentence = (s) => (s ? s.charAt(0).toUpperCase() + s.slice(1) : s)

const stop = (s) => (/[.!?…)]$/.test(s) ? s : `${s}.`)

/** "X – context only: because Y" -> ["X", "Because Y"]: the points column already says that it was not counted. */
function split(text) {
  const [head, ...rest] = text.split(/\s+–\s+context only\b[:;,]?\s*/i)
  return [head, sentence(rest.join(' ').trim())]
}

const tidy = (text) => split(text).filter(Boolean).map(stop).join(' ')

// Reasons that only repeat the answer of their own row.
const REPEATS = {
  mint: /^mint authority not renounced$/i,
  freeze: /^freeze authority not renounced$/i,
  liquidity: /^low liquidity \([^)]*\)$/i,
  pool: /^one wallet can withdraw \d+% of the pool.s liquidity|^\d+% of the pool.s LP tokens are burned or locked$/i,
  holders: /^top wallets hold \d+% of supply \([^)]*\)$/i,
  sell: /^sell test: simulated sales by \d+ of \d+ sampled holders succeed today/i,
}

const unknown = (answer = 'Not known') => ({ status: 'unavailable', answer })

function answers(candidate, dex) {
  const tools = candidate?.tool_results ?? {}
  const score = candidate?.score ?? {}
  const sec = securityOf(candidate)
  const sale = okData(tools.sell_test)?.found ? okData(tools.sell_test) : null
  const chainTool = tools.helius ?? tools.goplus
  const chain = okData(chainTool)?.found ? okData(chainTool) : null
  // Name the source that WOULD answer for this chain, even when it was not called (no key, outage).
  const isSolana = !candidate?.chain || String(candidate.chain).toLowerCase() === 'solana'
  const chainSource = tools.helius ? 'Helius' : tools.goplus ? 'GoPlus' : isSolana ? 'Helius' : 'GoPlus'
  const marketSource = dex?.fallback ? 'GeckoTerminal, Birdeye' : 'DexScreener'

  const sell = () => {
    const passed = sale ? sale.tested - sale.rejected : 0
    const base = sale
      ? {
          status: sale.verdict === 'blocked' ? 'flag' : sale.verdict === 'sellable' ? 'good' : 'info',
          answer: `${passed} of ${sale.tested} sampled holders can sell today`,
          source: 'Seethru sell test',
        }
      : chain?.is_honeypot === true
        ? { status: 'flag', answer: 'Flagged as a likely honeypot', source: 'GoPlus' }
        : chain?.is_honeypot === false
          ? { status: 'info', answer: 'No honeypot flag, but no sale was simulated', source: 'GoPlus' }
          : sec?.non_transferable === false
            ? { status: 'info', answer: 'Transfers are open. Sales are not simulated on Solana.', source: 'GoPlus' }
            : { ...unknown('Not tested'), source: 'Seethru sell test' }
    const tax = Math.max(taxPct(sec?.sell_tax) ?? -1, sec?.transfer_fee_percent ?? -1)
    const notes = []
    if (tax >= 0) notes.push(tax === 0 ? 'No sell tax.' : `Sell tax ${tax}%.`)
    if (sale && chain?.is_honeypot === false) notes.push('GoPlus has no honeypot flag on it.')
    if (tax > 10 && base.status !== 'flag') base.status = 'bad'
    if (score.unsellable) return { ...base, status: 'flag', answer: 'Holders may be unable to sell', notes: sale ? [`${base.answer}.`, ...notes] : notes }
    return { ...base, notes }
  }

  const authority = (key, held, gone) => {
    const v = chain && key in chain ? chain[key] : null
    if (v == null) return { ...unknown(), source: chainSource }
    return v ? { status: 'good', answer: gone, source: chainSource } : { status: 'bad', answer: held, source: chainSource }
  }

  const owner = () => {
    const powers = [
      [sec?.hidden_owner, 'a hidden owner'],
      [sec?.can_take_back_ownership, 'ownership can be taken back'],
      [sec?.owner_change_balance, 'balances can be changed'],
      [sec?.transfer_pausable, 'transfers can be paused'],
    ]
    if (!sec) return { ...unknown(), source: 'GoPlus' }
    if (sec.permanent_delegate) return { status: 'bad', answer: 'An authority can move holder balances', source: 'GoPlus' }
    // As in score.py: with nobody in control, the powers left in the contract cannot be used. A hidden owner or a way to
    // take ownership back means somebody still is.
    const nobody = sec.owner_renounced === true && !sec.hidden_owner && !sec.can_take_back_ownership
    const held = nobody ? [] : powers.filter(([v]) => v === true).map(([, label]) => label)
    if (held.length) return { status: 'bad', answer: sentence(held.join(', ')), source: 'GoPlus' }
    if (sec.is_open_source === false) return { status: 'bad', answer: 'Source code is not published', source: 'GoPlus' }
    if (nobody) {
      const idle = [sec.owner_change_balance && 'change balances', sec.transfer_pausable && 'pause transfers'].filter(Boolean)
      const notes = idle.length > 0 ? [`The contract can ${idle.join(' and ')}, but only an owner could do it.`] : []
      return { status: 'good', answer: 'Nothing found: ownership is renounced', notes, source: 'GoPlus' }
    }
    if (powers.every(([v]) => v === false)) return { status: 'info', answer: 'It has an owner, with no special powers found', source: 'GoPlus' }
    if (sec.permanent_delegate === false) return { status: 'good', answer: 'No authority can move holder balances', source: 'GoPlus' }
    return { ...unknown(), source: 'GoPlus' }
  }

  const liquidity = () => {
    const v = dex?.liquidity_usd
    if (v == null) return { ...unknown(), source: marketSource }
    return v >= 50000
      ? { status: 'good', answer: `${fmtUsdCompact(v)} in the pools`, source: marketSource }
      : { status: 'bad', answer: `Only ${fmtUsdCompact(v)} in the pools`, source: marketSource }
  }

  const pool = () => {
    const free = sec?.lp_top_unlocked_percent
    const locked = sec?.lp_locked_percent
    if (locked != null && locked >= 50) return { status: 'good', answer: `${Math.round(locked)}% is burned or locked`, source: 'GoPlus' }
    if (free != null && Math.round(free) > 0) return { status: 'info', answer: `One wallet can withdraw ${Math.round(free)}%`, source: 'GoPlus' }
    if (free != null) return { status: 'info', answer: 'No single wallet holds a share worth 1% or more', source: 'GoPlus' }
    if (locked != null) return { status: 'info', answer: `${Math.round(locked)}% is burned or locked`, source: 'GoPlus' }
    return { ...unknown(), source: 'GoPlus' }
  }

  const holders = () => {
    if (!sec || (!sec.holder_count && sec.top10_holder_percent == null)) return { ...unknown(), source: 'GoPlus' }
    const parts = []
    if (sec.holder_count) parts.push(`${fmtInt(sec.holder_count)} ${sec.holder_count === 1 ? 'wallet' : 'wallets'}`)
    if (sec.top10_holder_percent != null) parts.push(`the largest hold ${Math.round(sec.top10_holder_percent)}%`)
    return { status: 'info', answer: sentence(parts.join(', ')), source: 'GoPlus' }
  }

  const copy = () => {
    const known = score.recognised_asset
    if (known) return { status: 'info', answer: `Recognised ${known.symbol}, issued by ${known.issuer}`, source: 'Seethru asset list' }
    const n = score.impersonation_cluster_size
    if (!(n > 1)) return { status: 'info', answer: 'No other token found under this ticker here', source: marketSource }
    return score.ticker_dominant
      ? { status: 'info', answer: `Most traded of ${n} tokens with this ticker`, source: marketSource }
      : { status: 'flag', answer: `One of ${n} contracts using this ticker`, source: marketSource }
  }

  return {
    sell: sell(),
    mint: authority('mint_authority_renounced', 'Yes, the mint authority is still held', 'No, the mint authority is renounced'),
    freeze: authority('freeze_authority_renounced', 'Yes, the freeze authority is still held', 'No, the freeze authority is renounced'),
    owner: owner(),
    liquidity: liquidity(),
    pool: pool(),
    holders: holders(),
    copy: copy(),
    trading: { status: 'info', answer: 'Nothing unusual found', source: marketSource },
  }
}

/**
 * -> { rows: [{ id, q, status, answer, notes, source, points }], segments: [{ id, points }], loose: [text] }
 * `segments` feeds the ruler in the same order as the rows; `loose` holds uncounted remarks that fit no question.
 */
export function buildReport(candidate, dex) {
  const reasons = (Array.isArray(candidate?.score?.reasons) ? candidate.score.reasons : []).map(parseReason)
  const byQuestion = {}
  const extra = []
  const loose = []
  for (const r of reasons) {
    const id = questionOf(r.text)
    if (id && id !== 'creator') (byQuestion[id] ??= []).push(r)
    else if (r.points > 0 || id === 'creator') extra.push({ ...r, creator: id === 'creator' })
    else loose.push(tidy(r.text))
  }

  const found = answers(candidate, dex)
  const rows = QUESTIONS.flatMap(({ id, q }) => {
    const mine = byQuestion[id] ?? []
    const a = found[id]
    if (id === 'trading' && !dex && mine.length === 0) return [] // no market data: the liquidity row already says so
    const points = mine.reduce((n, r) => n + r.points, 0)
    let { status, answer } = a
    let texts = mine
    if (mine.length > 0 && (id === 'trading' || a.status === 'unavailable')) {
      // No single fact answers this one, or the source is silent: lead with the heaviest remark, or say it was quiet.
      const lead = [...mine].sort((x, y) => y.points - x.points)[0]
      if (lead.points > 0) {
        answer = split(lead.text)[0]
        texts = mine.filter((r) => r !== lead)
      } else if (id === 'trading' && mine.every((r) => r.kind === 'unknown')) {
        status = 'unavailable'
        answer = 'Too little trading to judge'
      }
    }
    if (points > 0 && (status === 'good' || status === 'info' || status === 'unavailable')) status = 'bad'
    const said = texts.map((r) => {
      const [head, tail] = split(r.text)
      return REPEATS[id]?.test(head) ? tail && stop(tail) : tidy(r.text)
    })
    const notes = [...(a.notes ?? []), ...said.filter(Boolean)]
    return [{ id, q, status, answer, notes, source: a.source, points }]
  })

  extra.forEach((r, i) =>
    rows.push({
      id: `extra-${i}`,
      q: r.creator ? 'Who launched it?' : 'Also found',
      status: r.points > 0 ? 'bad' : r.kind === 'unknown' ? 'unavailable' : 'info',
      answer: tidy(r.text),
      notes: [],
      source: null,
      points: r.points,
    }),
  )

  const segments = rows.filter((r) => r.points > 0).map((r) => ({ id: r.id, points: r.points }))
  return { rows, segments, loose }
}
