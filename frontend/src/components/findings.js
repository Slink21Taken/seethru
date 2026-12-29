// Turns one scored token into the rows of its report: a fixed list of plain questions, each with an answer, where the
// answer came from, and the points it added to the score.
//
// Nothing the backend says is dropped. Every entry of score.reasons is attached to the question it belongs to; reasons
// that fit no question become rows of their own when they added points, and "not counted" notes when they did not.
//
// `points` in QUESTIONS mirrors the weights in score.py and app.py (tests/test_qa_frontend.py keeps them in step).

import { fmtInt, fmtUsdCompact, parseReason, truncateMiddle } from './format.js'

export const POINTS = {
  unsellableFloor: 90,
  mint: 30,
  freeze: 15,
  owner: 25,
  liquidity: 25,
  nearZero: 15,
  staged: 60,
  pool: 15,
  holders: 20,
  oneWallet: 15,
  noRoute: 10,
  copy: 35,
  copyShared: 25,
  fakeStablecoin: 50,
  mismatch: 15,
  trading: 20,
  noTrading: 10,
  incidentFloor: 90,
  cap: 100,
}

export const QUESTIONS = [
  { id: 'sell', q: 'Can holders sell it?', how: 'Simulated sales by real holders, GoPlus', stake: `Score at least ${POINTS.unsellableFloor} if they can’t` },
  { id: 'mint', q: 'Can more be minted?', how: 'Helius on Solana, GoPlus elsewhere', stake: `Up to ${POINTS.mint}` },
  { id: 'freeze', q: 'Can wallets be frozen?', how: 'Helius on Solana, GoPlus elsewhere', stake: `Up to ${POINTS.freeze}` },
  { id: 'owner', q: 'What else can the owner do?', how: 'GoPlus', stake: `Up to ${POINTS.owner} each` },
  { id: 'liquidity', q: 'Is there enough liquidity?', how: 'DexScreener, or GeckoTerminal and Birdeye', stake: `Up to ${POINTS.liquidity + POINTS.nearZero}, or ${POINTS.staged} if it looks staged` },
  { id: 'pool', q: 'Can someone pull the pool?', how: 'GoPlus', stake: `Up to ${POINTS.pool}` },
  { id: 'holders', q: 'Who holds it?', how: 'GoPlus, published exchange wallets', stake: `Up to ${POINTS.holders + POINTS.oneWallet}` },
  { id: 'copy', q: 'Is it a copy?', how: 'Ticker search on DexScreener, CoinGecko', stake: `${POINTS.mismatch} to ${POINTS.copy + POINTS.copyShared}` },
  { id: 'trading', q: 'How is it trading?', how: 'DexScreener', stake: `Up to ${POINTS.trading} each` },
]

// What changes the sum: the same table on Token check shows it (M3 of the December review: none of it was written down).
export const ADJUSTMENTS = [
  {
    id: 'established',
    when: 'An old, widely held token with deep trading',
    then: 'Owner powers and an unlocked pool count a third. People have watched how they are used for years.',
  },
  { id: 'stablecoin', when: 'A recognised stablecoin', then: 'The issuer’s own powers count 0. It needs them to run the coin.' },
  { id: 'exchange', when: 'A wallet on an exchange’s published list', then: 'Its share is left out: it belongs to many customers.' },
  { id: 'blocked', when: 'Holders cannot sell, or a documented fraud', then: `The score is at least ${POINTS.unsellableFloor}.` },
  {
    id: 'incomplete',
    when: 'Nobody could check selling, minting, freezing, the owner or the largest holders',
    then: 'A low score reads “Incomplete”, never “low”.',
  },
  { id: 'cap', when: `The points add up to more than ${POINTS.cap}`, then: `The score stops at ${POINTS.cap}.` },
]

// First match wins, so the order matters: "one wallet can withdraw ... of the pool's liquidity" is about the pool.
const BELONGS = [
  ['incident', /^known incident/i],
  ['copy', /ticker on this chain|share this ticker|token with (the same|this) ticker|listed version of the same coin|^recognised|presents itself as|impersonat|\bclones?\b|bridged or third-party/i],
  ['pool', /can withdraw|LP tokens|pool.s liquidity is locked/i],
  ['holders', /^top wallets hold|^another \d+% of supply|^one wallet holds|^contracts hold|^holder, LP-lock/i],
  ['mint', /^mint( and freeze|\/freeze)? authority/i],
  ['freeze', /^freeze authority/i],
  ['owner', /^owner powers|source code|an authority can|token.s name and picture/i],
  ['creator', /creator|deploying address/i],
  ['liquidity', /^(very |extremely )?low liquidity|^(near-zero )?liquidity|reported liquidity|functionally unsellable|no liquidity figure|^not found on|idle pools|no live market/i],
  ['sell', /honeypot|sell test|(sell|buy) tax|cannot (be )?(sell|sold|transfer)|unable to sell|transfer fee|frozen by default|non-transferable/i],
  ['trading', /\bpairs?\b|\btrades?\b|\btrading\b|sell-?off|price|profile|social|volume/i],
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

const CHAIN = { bsc: 'BNB Chain' }
const chainName = (c) => CHAIN[c] ?? sentence(String(c ?? 'another chain'))

// Remarks written for the log rather than for a reader. An empty text drops the remark: its row already says so.
const PLAINLY = [
  [/^(?:mint|freeze) authority status unknown$/i, ''],
  [/^only one pair total\b.*$/i, ''],
  [/^holder, LP-lock and contract-trap checks unavailable$/i, 'GoPlus did not answer, so the holders, the pool and the contract’s traps are unchecked'],
  [/^(\d+)\/(\d+) pairs look dead\/abandoned \(near-zero liquidity\)/i, '$1 of $2 pairs look dead, with almost no liquidity'],
  [/^(\d+) different contracts share this ticker, AND two or more share the exact same social handle.*$/i, '$1 contracts share this ticker, and at least two of them link to the same social account'],
  [/^mint\/freeze authority source had no data for this token$/i, ''],
  [/\bon (solana|ethereum|bsc|polygon|arbitrum|optimism|base|avalanche)(?= \()/g, (_, c) => `on ${chainName(c)}`],
]
const plainly = (text) => PLAINLY.reduce((t, [from, to]) => t.replace(from, to), text)

const tidy = (text) => split(plainly(text)).filter(Boolean).map(stop).join(' ')

// Reasons that only repeat the answer of their own row.
const REPEATS = {
  mint: /^mint authority not renounced$/i,
  freeze: /^freeze authority not renounced$/i,
  liquidity: /^low liquidity \([^)]*\)$/i,
  pool: /^one wallet can withdraw \d+% of the pool.s liquidity|^\d+% of the pool.s LP tokens are burned or locked$|^none of the pool.s liquidity/i,
  holders: /^top wallets hold \d+% of supply \([^)]*\)$/i,
  sell: /^sell test: (simulated sales by \d+ of \d+ sampled holders succeed today|Jupiter, the main Solana exchange router)/i,
  trading: /^almost nobody trades it: .* of trading in 24 hours$/i,
}

const unknown = (answer = 'Not known') => ({ status: 'unavailable', answer })

/** A Solana token, going by the chain, or by the address when no source could name the chain. */
const onSolana = (candidate) =>
  candidate?.chain ? String(candidate.chain).toLowerCase() === 'solana' : !String(candidate?.contract_address ?? '').startsWith('0x')

/** What SellTest.jsx draws: the holders whose sale was simulated, each with their own result. Null for reports without them. */
function saleScene(sale, sec, seed, tax) {
  const sales = (Array.isArray(sale.sales) ? sale.sales : []).filter((s) => typeof s?.holder === 'string')
  if (!seed || sales.filter((s) => s.ok != null).length !== sale.tested) return null // the picture and the count must agree
  const label = (a) => (sec?.top_holders ?? []).find((h) => h?.address === a)?.label
  return {
    seed,
    tax: Math.max(tax, 0),
    sales: sales.map(({ holder, ok }) => ({
      address: holder,
      name: label(holder) ?? truncateMiddle(holder, 5, 4),
      named: Boolean(label(holder)),
      state: ok == null ? 'unknown' : ok ? 'ok' : 'no',
    })),
  }
}

function answers(candidate, dex) {
  const tools = candidate?.tool_results ?? {}
  const score = candidate?.score ?? {}
  const sec = securityOf(candidate)
  const sale = okData(tools.sell_test)?.found ? okData(tools.sell_test) : null
  const chainTool = tools.helius ?? tools.goplus
  const chain = okData(chainTool)?.found ? okData(chainTool) : null
  // Name the source that WOULD answer for this chain, even when it was not called (no key, outage).
  const isSolana = onSolana(candidate)
  const issuer = score.recognised_asset // a stablecoin's own issuer: its powers are how the coin works, not warning signs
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
      : okData(tools.sell_test)?.verdict === 'no_route'
        ? { status: 'bad', answer: 'The main exchange router finds no way to sell it', source: 'Seethru sell test, Jupiter' }
      : chain?.is_honeypot === true
        ? { status: 'flag', answer: 'Flagged as a likely honeypot', source: 'GoPlus' }
        : chain?.is_honeypot === false
          ? { status: 'unavailable', answer: 'No honeypot flag, but no sale could be tested', source: 'GoPlus' }
          : sec?.non_transferable === false
            ? { status: 'unavailable', answer: 'Transfers are open, but no sale could be tested', source: 'GoPlus' }
            : { ...unknown('Not tested'), source: 'Seethru sell test' }
    const tax = Math.max(taxPct(sec?.sell_tax) ?? -1, sec?.transfer_fee_percent ?? -1)
    const notes = []
    if (tax >= 0) notes.push(tax === 0 ? 'No sell tax.' : `Sell tax ${tax}%.`)
    if (sale && chain?.is_honeypot === false) notes.push('GoPlus has no honeypot flag on it.')
    if (tax > 10 && base.status !== 'flag') base.status = 'bad'
    if (sale) base.picture = saleScene(sale, sec, candidate?.contract_address, tax)
    if (score.unsellable) return { ...base, status: 'flag', answer: 'Holders may be unable to sell', notes: sale ? [`${base.answer}.`, ...notes] : notes }
    return { ...base, notes }
  }

  const authority = (key, held, gone) => {
    const v = chain && key in chain ? chain[key] : null
    if (v == null) return { ...unknown(), source: chainSource }
    if (!v && issuer) return { status: 'info', answer: `${held.replace(' is still held', '')} belongs to ${issuer.issuer}, by design`, source: chainSource }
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
    if (sec.is_proxy === true) held.push('the contract’s code can be replaced')
    if (issuer) {
      const what = held.length > 0 ? sentence(held.join(', ')) : 'No special powers found'
      return { status: 'info', answer: held.length > 0 ? `${what}. ${issuer.issuer} runs it this way by design` : what, source: 'GoPlus' }
    }
    if (held.length) return { status: 'bad', answer: sentence(held.join(', ')), source: 'GoPlus' }
    if (sec.is_open_source === false) return { status: 'bad', answer: 'Source code is not published', source: 'GoPlus' }
    if (nobody) {
      const idle = [sec.owner_change_balance && 'change balances', sec.transfer_pausable && 'pause transfers'].filter(Boolean)
      const notes = idle.length > 0 ? [`The contract can ${idle.join(' and ')}, but only an owner could do it.`] : []
      return { status: 'good', answer: 'Nothing found: ownership is renounced', notes, source: 'GoPlus' }
    }
    if (powers.every(([v]) => v === false))
      return { status: 'info', answer: sec.owner_renounced === false ? 'It has an owner, with no special powers found' : 'No special powers found', source: 'GoPlus' }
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
    if (locked != null) return { status: 'info', answer: Math.round(locked) === 0 ? 'None of it is locked or burned' : `${Math.round(locked)}% is burned or locked`, source: 'GoPlus' }
    return { ...unknown(), source: 'GoPlus' }
  }

  const holders = () => {
    if (!sec || (!sec.holder_count && sec.top10_holder_percent == null)) return { ...unknown(), source: 'GoPlus' }
    const parts = []
    if (sec.holder_count === 1 && sec.top10_holder_percent >= 0.5) {
      return { status: 'info', answer: `One wallet holds ${Math.round(sec.top10_holder_percent)}%`, source: 'GoPlus' }
    }
    if (sec.holder_count) parts.push(`${fmtInt(sec.holder_count)} ${sec.holder_count === 1 ? 'wallet' : 'wallets'}`)
    if (sec.top10_holder_percent != null) {
      const exchanges = sec.exchange_holder_percent ?? 0
      const rest = Math.max(0, sec.top10_holder_percent - exchanges)
      if (rest >= 0.5) parts.push(`the largest hold ${Math.round(rest)}%`)
      else if (exchanges < 1) parts.push('the largest hold under 1%')
      if (exchanges >= 1) parts.push(`exchanges ${rest >= 0.5 ? 'another ' : ''}${Math.round(exchanges)}%`)
    }
    const notes = sec.top10_holder_percent == null ? ['How much the largest wallets hold is not known.'] : []
    return { status: 'info', answer: sentence(parts.join(', ')), notes, source: 'GoPlus' }
  }

  const copy = () => {
    const known = score.recognised_asset
    if (known) return { status: 'good', answer: `The real ${known.symbol}, issued by ${known.issuer}`, source: 'Seethru asset list' }
    const fake = score.imitates
    if (fake) return { status: 'flag', answer: `Not the ${fake.symbol} that ${fake.issuer} issues`, source: 'Seethru asset list' }
    if (score.version_of) return { status: 'good', answer: `A listed version of the coin on ${chainName(score.version_of.chain)}`, source: 'CoinGecko' }
    if (score.copy_of) return { status: 'flag', answer: `Likely a copy of the token on ${chainName(score.copy_of.chain)}`, source: `${marketSource}, CoinGecko` }
    if (score.impersonates) return { status: 'flag', answer: 'Likely a copy of a much bigger token', source: marketSource }
    if (score.namesake) return { status: 'info', answer: `A bigger token on ${chainName(score.namesake.chain)} has the same ticker`, source: marketSource }
    const n = score.impersonation_cluster_size
    if (n > 1) {
      if (score.ticker_dominant) return { status: 'info', answer: `The most traded of ${n} tokens with this ticker`, source: marketSource }
      return { status: score.ticker_undecided ? 'info' : 'flag', answer: `One of ${n} tokens with this ticker`, source: marketSource }
    }
    if (!dex?.found) return { ...unknown('Not known: there is no ticker to compare'), source: marketSource }
    if (score.copy_checked === false) return { ...unknown('Not known: the ticker search did not answer'), source: marketSource }
    return { status: 'info', answer: 'No bigger token uses this ticker', source: marketSource }
  }

  const trading = () => {
    const v = dex?.volume_h24
    if (v == null) return { ...unknown(), source: marketSource }
    return { status: 'info', answer: `${fmtUsdCompact(v)} traded in 24 hours`, source: marketSource }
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
    trading: trading(),
  }
}

/**
 * -> { rows: [{ id, q, status, answer, notes, source, points }], segments: [{ id, points }], loose: [text], warnings }
 * `warnings` counts the rows that show a warning icon, so the sentence under the score says what a reader can count.
 * `segments` feeds the ruler in the same order as the rows; `loose` holds uncounted remarks that fit no question.
 */
export function buildReport(candidate, dex) {
  const reasons = (Array.isArray(candidate?.score?.reasons) ? candidate.score.reasons : []).map(parseReason)
  const byQuestion = {}
  const extra = []
  const loose = []
  for (const r of reasons) {
    const id = questionOf(r.text)
    if (id && id !== 'creator' && id !== 'incident') (byQuestion[id] ??= []).push(r)
    else if (r.points > 0 || id) extra.push({ ...r, about: id })
    else loose.push(tidy(r.text))
  }

  const found = answers(candidate, dex)
  const missing = new Set(candidate?.score?.questions?.missing ?? [])
  const rows = QUESTIONS.map(({ id, q }) => {
    const mine = byQuestion[id] ?? []
    const a = found[id]
    const points = mine.reduce((n, r) => n + r.points, 0)
    let { status, answer } = a
    let texts = mine
    if (mine.length > 0 && a.status === 'unavailable' && a.answer === 'Not known') {
      // The source is silent, but something else is known: lead with the heaviest remark.
      const lead = [...mine].sort((x, y) => y.points - x.points)[0]
      if (lead.points > 0) {
        answer = split(lead.text)[0]
        texts = mine.filter((r) => r !== lead)
      }
    }
    if (missing.has(id) && (status === 'good' || status === 'info')) status = 'unavailable'
    if (points > 0 && (status === 'good' || status === 'info' || status === 'unavailable')) status = 'bad'
    const said = texts.map((r) => {
      const [head, tail] = split(r.text)
      return REPEATS[id]?.test(head) ? tail && stop(tail) : tidy(r.text)
    })
    const notes = [...(a.notes ?? []), ...said.filter(Boolean)]
    // A power was found, but who the owner is and what else they can do was not: the row says why it is counted as open.
    if (id === 'owner' && missing.has(id) && status === 'bad') notes.push('Whether there is an owner with more powers is not known.')
    return { id, q, status, answer, notes, source: a.source, points, picture: a.picture ?? null }
  })

  extra.forEach((r, i) =>
    rows.push({
      id: `extra-${i}`,
      q: { creator: 'Who launched it?', incident: 'What happened to it?' }[r.about] ?? 'Also found',
      status: r.points > 0 ? 'bad' : r.kind === 'unknown' ? 'unavailable' : 'info',
      answer: tidy(r.text),
      notes: [],
      source: null,
      points: r.points,
    }),
  )

  const segments = rows.filter((r) => r.points > 0).map((r) => ({ id: r.id, points: r.points }))
  const warnings = rows.filter((r) => r.status === 'bad' || r.status === 'flag').length
  return { rows, segments, loose, warnings }
}
