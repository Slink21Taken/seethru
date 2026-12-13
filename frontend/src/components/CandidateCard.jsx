// One scored candidate (a token or a news claim) as a verification dossier.
//
// Hierarchy: identity -> verdict (gauge + chip + completeness + sources
// checked) -> market snapshot -> on-chain checks -> why this score ->
// in the news (candidate.news_context, optional) -> raw data by source.
//
// Shape notes (real to_dict() output, see orchestrate.py / score.py):
//  - a candidate found via pasted address has NO `name`/`ticker`; the display
//    name comes from tool_results.dexscreener.data.base_token_name/symbol.
//  - every read is defensive: a missing field degrades to an honest "not
//    available" state, never a crash.
//  - pickPresent() distinguishes a present-but-null value (e.g. a renounced
//    authority is really `null` on some chains) from an absent key.

import { Fragment, useId, useState } from 'react'
import StatusChip from './StatusChip'
import RiskScoreDisplay from './RiskScoreDisplay'
import DataCompletenessIndicator from './DataCompletenessIndicator'
import Icon from './Icon'
import WatchButton from '../watch/WatchButton'
import { riskBand, RISK_LABELS, riskTextVar } from './riskBand'
import {
  fmtAge,
  fmtInt,
  fmtPct,
  fmtPrice,
  fmtRelative,
  fmtUsdCompact,
  hostOf,
  parseReason,
  pluralize,
  safeHttpUrl,
  truncateMiddle,
} from './format'
import './candidate.css'

const TOOL_NAMES = {
  dexscreener: 'DexScreener',
  geckoterminal: 'GeckoTerminal',
  birdeye_market: 'Birdeye',
  market: 'Merged market record',
  helius: 'Helius',
  goplus: 'GoPlus',
  goplus_solana: 'GoPlus',
  sell_test: 'Sell test',
  birdeye: 'Birdeye',
  birdeye_meme_info: 'Birdeye',
  solscan_creator_history: 'Creator history',
  cryptopanic: 'News corroboration',
  news_corroboration: 'News corroboration',
}

const TOOL_ROLES = {
  dexscreener: 'Market data',
  geckoterminal: 'Market data (used because DexScreener was unavailable)',
  birdeye_market: 'Market data (used because DexScreener was unavailable)',
  helius: 'On-chain authorities',
  goplus: 'Contract security',
  goplus_solana: 'Holders and liquidity lock',
  sell_test: 'Sentinel simulates a sale with real holders',
  birdeye_meme_info: 'Launch info',
  solscan_creator_history: 'Deployer history',
  cryptopanic: 'Outlet cross-check',
  news_corroboration: 'Outlet cross-check',
}

const toolName = (k) => TOOL_NAMES[k] ?? k.replace(/_/g, ' ')

function isTokenCandidate(candidate) {
  if (candidate?.claim_type) return candidate.claim_type === 'contract_address'
  return Boolean(candidate?.contract_address)
}

function pickPresent(obj, key) {
  if (obj && key in obj) return obj[key]
  return undefined
}

function okData(result) {
  return result?.status === 'ok' && result.data && typeof result.data === 'object' ? result.data : null
}

/** DexScreener's record, or the merged GeckoTerminal/Birdeye record when DexScreener failed (see score.market_result). */
function marketResult(toolResults) {
  const fallback = toolResults?.market
  return fallback?.status === 'ok' ? fallback : toolResults?.dexscreener
}

const PROVIDERS = { dexscreener: 'DexScreener', geckoterminal: 'GeckoTerminal', birdeye: 'Birdeye' }

/** "GeckoTerminal and Birdeye" for a fallback record, "DexScreener" otherwise. */
function marketSource(dex) {
  if (!dex?.fallback) return 'DexScreener'
  return String(dex.source || '')
    .split('+')
    .map((p) => PROVIDERS[p] ?? p)
    .join(' and ')
}

function displayName(candidate, dex) {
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

function chainLabel(chain) {
  if (!chain) return 'Solana'
  const c = String(chain).toLowerCase()
  if (c === 'eth' || c === 'ethereum') return 'Ethereum'
  return c.charAt(0).toUpperCase() + c.slice(1)
}

export default function CandidateCard({ candidate }) {
  const titleId = useId()
  const score = candidate?.score ?? {}
  const isToken = isTokenCandidate(candidate)
  const dex = okData(marketResult(candidate?.tool_results))
  const dexFound = dex?.found ? dex : null

  return (
    <article className="card cand" aria-labelledby={titleId}>
      <IdentityHeader candidate={candidate} dex={dexFound} isToken={isToken} titleId={titleId} />
      <VerdictBlock candidate={candidate} score={score} />
      {isToken ? (
        <>
          <MarketSnapshot dex={dexFound} />
          <TokenChecks candidate={candidate} dex={dexFound} />
          <Holders candidate={candidate} />
        </>
      ) : (
        <NewsSources candidate={candidate} />
      )}
      <Reasons reasons={score.reasons} />
      <NewsContext context={candidate?.news_context} />
      <RawSources candidate={candidate} />
    </article>
  )
}

/* ---------------------------------------------------------------- identity */

function IdentityHeader({ candidate, dex, isToken, titleId }) {
  const [copied, setCopied] = useState(false)
  const address = candidate?.contract_address
  const name = displayName(candidate, dex)
  const symbol = String(candidate?.ticker || dex?.base_token_symbol || '').replace(/^\$+/, '') || null
  const pairUrl = safeHttpUrl(dex?.pair_url)
  const initials = (symbol || name || '?').replace(/[^A-Za-z0-9]/g, '').slice(0, 2).toUpperCase() || '?'

  const handleCopy = async () => {
    if (!address) return
    try {
      await navigator.clipboard?.writeText(address)
      setCopied(true)
      setTimeout(() => setCopied(false), 1600)
    } catch {
      /* clipboard unavailable (insecure context): leave the address selectable */
    }
  }

  return (
    <header className="cand-head">
      <span className="cand-avatar" aria-hidden="true">
        {isToken ? initials : <Icon name="newspaper" size={20} />}
      </span>
      <div className="cand-id">
        <h3 className="cand-name" id={titleId}>
          <span className="cand-name-text">{name}</span>
          {symbol && symbol !== name && <span className="cand-symbol">${symbol}</span>}
        </h3>
        <div className="cand-meta">
          {isToken ? (
            <span className="cand-chain">{chainLabel(candidate?.chain)}</span>
          ) : (
            <span className="cand-chain">News claim</span>
          )}
          {address && (
            <>
              <code className="cand-address" title={address}>
                {truncateMiddle(address, 6, 6)}
              </code>
              <button
                type="button"
                className="icon-btn cand-icon-btn"
                onClick={handleCopy}
                aria-label={copied ? 'Address copied' : 'Copy contract address'}
                title={copied ? 'Copied' : 'Copy address'}
              >
                <Icon name={copied ? 'check' : 'copy'} size={15} />
              </button>
              {pairUrl && (
                <a
                  className="icon-btn cand-icon-btn"
                  href={pairUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                  aria-label={`Open on ${dex?.fallback ? PROVIDERS[String(dex.source).split('+')[0]] : 'DexScreener'} (new tab)`}
                  title={`Open on ${dex?.fallback ? PROVIDERS[String(dex.source).split('+')[0]] : 'DexScreener'}`}
                >
                  <Icon name="external" size={15} />
                </a>
              )}
            </>
          )}
        </div>
        {!isToken && candidate?.summary && <p className="cand-claim">{candidate.summary}</p>}
      </div>
      {isToken && <WatchButton chain={candidate?.chain} address={address} />}
      <span className="sr-only" role="status">
        {copied ? 'Contract address copied to clipboard' : ''}
      </span>
    </header>
  )
}

/* ----------------------------------------------------------------- verdict */

function verdictFor(score) {
  const bucket = score.bucket
  const completeness = score.data_completeness
  const value = score.risk_score
  const reasons = Array.isArray(score.reasons) ? score.reasons.map(parseReason) : []
  const signals = reasons.filter((r) => r.kind === 'signal').length

  if (score.no_market) {
    return {
      band: 'unscored',
      title: 'No live market found',
      sub: 'This token is not trading on any exchange Sentinel tracks, so there may be nowhere to sell it. There is no score, and “no score” is not “no risk”.',
    }
  }
  if (value == null || bucket === 'unscored' || bucket === 'informational') {
    return {
      band: 'unscored',
      title: bucket === 'informational' ? 'News item, not a token risk assessment' : 'Not scored',
      sub: 'Sentinel only scores claims it can verify against data.',
    }
  }
  if (completeness === 'none') {
    return {
      band: 'unscored',
      title: 'Unverified',
      sub: 'No source returned data about this token (no DEX listing found). It may not exist, may not trade yet, or may be on a chain Sentinel cannot check. There is no score, and “no data” is not “no risk”.',
    }
  }
  const band = riskBand(value)
  const scope = completeness === 'partial' ? ' in the partial data we could check' : ' in the data we could check'
  const sub =
    signals > 0
      ? `${pluralize(signals, 'risk signal')} found${scope}.`
      : `No risk signals found${scope}. This is a snapshot, not a guarantee.`
  return { band, title: RISK_LABELS[band], sub }
}

function VerdictBlock({ candidate, score }) {
  const verdict = verdictFor(score)
  const tools = Object.entries(candidate?.tool_results ?? {}).filter(([name]) => name !== 'market')
  const okCount = tools.filter(([, r]) => r?.status === 'ok').length
  const detail = tools.length ? `${okCount} of ${tools.length} sources responded` : undefined

  return (
    <section className="cand-verdict" aria-label="Verdict">
      <RiskScoreDisplay
        score={score.risk_score ?? null}
        bucket={score.bucket}
        completeness={score.data_completeness}
        showLabel={false}
      />
      <div className="cand-verdict-body">
        <p className="cand-verdict-title" style={{ color: riskTextVar(verdict.band) }}>
          {verdict.title}
        </p>
        <p className="cand-verdict-sub">{verdict.sub}</p>
        {score.data_completeness && (
          <div className="cand-verdict-row">
            <DataCompletenessIndicator completeness={score.data_completeness} detail={detail} />
            {detail && <span className="cand-verdict-detail">{detail}</span>}
          </div>
        )}
        {tools.length > 0 && (
          <ul className="cand-sources" aria-label="Sources checked">
            {tools.map(([name, result]) => (
              <li key={name}>
                <SourcePill name={name} result={result} />
              </li>
            ))}
          </ul>
        )}
      </div>
    </section>
  )
}

function SourcePill({ name, result }) {
  const status = result?.status
  const data = okData(result)
  let state = 'unavailable'
  let note = 'unavailable'
  if (status === 'ok') {
    if (data && data.found === false) {
      state = 'empty'
      note = 'no record'
    } else {
      state = 'ok'
      note = 'ok'
    }
  } else if (status === 'not_called' || status == null) {
    note = 'not called'
  }
  return (
    <span className={`source-pill source-pill--${state}`} title={TOOL_ROLES[name] ?? ''}>
      <span className="source-pill-dot" aria-hidden="true" />
      {toolName(name)}
      <span className="sr-only"> {note}</span>
    </span>
  )
}

/* --------------------------------------------------------------- snapshot */

function MarketSnapshot({ dex }) {
  if (!dex) return null
  const change = dex.price_change_h24
  const facts = [
    { k: 'Liquidity', v: fmtUsdCompact(dex.liquidity_usd) },
    { k: 'Market cap', v: fmtUsdCompact(dex.market_cap ?? dex.fdv) },
    { k: '24h volume', v: fmtUsdCompact(dex.volume_h24) },
    { k: 'Price', v: fmtPrice(dex.price_usd), sub: change != null ? `${fmtPct(change)} 24h` : null, tone: change == null ? null : change < 0 ? 'down' : 'up' },
    { k: 'Pair age', v: fmtAge(dex.pair_created_at) },
    {
      k: '1h buys / sells',
      v: dex.buys_h1 != null && dex.sells_h1 != null ? `${fmtInt(dex.buys_h1)} / ${fmtInt(dex.sells_h1)}` : '—',
    },
    {
      k: 'Pairs',
      v: dex.pair_count != null ? `${fmtInt(dex.pair_count)}${dex.pairs_truncated ? '+' : ''}` : '—',
      sub: dex.dead_pair_count ? `${dex.dead_pair_count} look dead` : null,
    },
    dex.holder_count != null && !dex.dex_id
      ? { k: 'Holders', v: fmtInt(dex.holder_count) }
      : { k: 'DEX', v: dex.dex_id ? String(dex.dex_id).replace(/^./, (c) => c.toUpperCase()) : '—' },
  ]
  const disagreements = Object.entries(dex.disagreements ?? {})
  return (
    <section className="cand-section" aria-label="Market snapshot">
      <h4 className="cand-h">Market snapshot</h4>
      {dex.fallback && (
        <p className="cand-market-source">
          From {marketSource(dex)}, because DexScreener could not be reached. Figures can differ between providers.
          {disagreements.map(([key, values]) => (
            <span key={key} className="cand-market-disagree">
              {' '}
              {key === 'liquidity_usd' ? 'Liquidity' : key === 'volume_h24' ? '24h volume' : key === 'market_cap' ? 'Market cap' : 'Price'}:{' '}
              {Object.entries(values)
                .filter(([, v]) => v != null)
                .map(([p, v]) => `${key === 'price_usd' ? fmtPrice(v) : fmtUsdCompact(v)} (${PROVIDERS[p] ?? p})`)
                .join(' vs ')}
              .
            </span>
          ))}
        </p>
      )}
      <div className="cand-facts-wrap">
        <dl className="cand-facts">
          {facts.map((f) => (
            <div className="cand-fact" key={f.k}>
              <dt>{f.k}</dt>
              <dd className="tnum">
                {f.v}
                {f.sub && <span className={`cand-fact-sub ${f.tone ? `cand-fact-sub--${f.tone}` : ''}`}>{f.sub}</span>}
              </dd>
            </div>
          ))}
        </dl>
      </div>
    </section>
  )
}

/** GoPlus answers for both chains under two tool names (EVM / Solana). */
function securityOf(candidate) {
  const d = okData(candidate?.tool_results?.goplus_solana) ?? okData(candidate?.tool_results?.goplus)
  return d?.found ? d : null
}

const taxPct = (v) => {
  const n = v == null || v === '' ? NaN : Number(v)
  return Number.isFinite(n) ? Math.round(n * 1000) / 10 : null
}

function Holders({ candidate }) {
  const sec = securityOf(candidate)
  const top = Array.isArray(sec?.top_holders) ? sec.top_holders.filter((h) => h?.address && Number.isFinite(h.percent)) : []
  if (!sec || (!sec.holder_count && top.length === 0 && sec.lp_locked_percent == null)) return null
  const max = Math.max(...top.map((h) => h.percent), 1)
  return (
    <section className="cand-section" aria-label="Holders and liquidity lock">
      <h4 className="cand-h">Holders and liquidity lock</h4>
      <div className="cand-facts-wrap">
        <dl className="cand-facts">
          <div className="cand-fact"><dt>Holders</dt><dd className="tnum">{sec.holder_count ? fmtInt(sec.holder_count) : '—'}</dd></div>
          <div className="cand-fact"><dt>Top wallets hold</dt><dd className="tnum">{sec.top10_holder_percent != null ? `${sec.top10_holder_percent}%` : '—'}</dd></div>
          <div className="cand-fact"><dt>LP burned or locked</dt><dd className="tnum">{sec.lp_locked_percent != null ? `${sec.lp_locked_percent}%` : 'Unknown'}</dd></div>
          <div className="cand-fact"><dt>One wallet can withdraw</dt><dd className="tnum">{sec.lp_top_unlocked_percent != null ? `${sec.lp_top_unlocked_percent}% of LP` : 'Unknown'}</dd></div>
        </dl>
      </div>
      {top.length > 0 && (
        <ul className="cand-holders" aria-label="Largest wallets">
          {top.map((h) => (
            <li key={h.address} className="cand-holder">
              <code title={h.address}>{truncateMiddle(h.address, 6, 4)}</code>
              <span className="cand-holder-bar" aria-hidden="true"><span style={{ width: `${(h.percent / max) * 100}%` }} /></span>
              <span className="tnum">{h.percent}%</span>
            </li>
          ))}
        </ul>
      )}
      <p className="cand-footnote">
        Pools, locked balances and burn addresses are left out. Large wallets are often exchanges holding tokens for many users.
      </p>
    </section>
  )
}

function TokenChecks({ candidate, dex }) {
  const chainTool = candidate?.tool_results?.helius ?? candidate?.tool_results?.goplus
  // Name the source that WOULD answer for this chain, even when it was not called (no key, outage).
  const isSolana = !candidate?.chain || String(candidate.chain).toLowerCase() === 'solana'
  const chainName = candidate?.tool_results?.helius ? 'Helius' : candidate?.tool_results?.goplus ? 'GoPlus' : isSolana ? 'Helius' : 'GoPlus'
  const chainData = okData(chainTool)?.found ? okData(chainTool) : null
  const mintRenounced = chainData ? pickPresent(chainData, 'mint_authority_renounced') : undefined
  const freezeRenounced = chainData ? pickPresent(chainData, 'freeze_authority_renounced') : undefined
  const honeypot = chainData ? pickPresent(chainData, 'is_honeypot') : undefined
  const liquidity = dex ? dex.liquidity_usd : null
  const clusterSize = candidate?.score?.impersonation_cluster_size

  const tri = (v, yes, no, unknown) =>
    v == null ? { status: 'unavailable', label: unknown } : v ? { status: 'good', label: yes } : { status: 'bad', label: no }

  const checks = [
    tri(mintRenounced, 'Mint authority renounced', 'Mint authority not renounced', `Mint authority unknown (${chainName})`),
    tri(freezeRenounced, 'Freeze authority renounced', 'Freeze authority not renounced', `Freeze authority unknown (${chainName})`),
    liquidity == null
      ? { status: 'unavailable', label: 'Liquidity unknown' }
      : liquidity >= 50000
        ? { status: 'good', label: `Liquidity ${fmtUsdCompact(liquidity)}` }
        : { status: 'bad', label: `Thin liquidity ${fmtUsdCompact(liquidity)}` },
  ]
  const sale = okData(candidate?.tool_results?.sell_test)
  if (sale?.found) {
    const ok = sale.tested - sale.rejected
    checks.push({
      status: sale.verdict === 'blocked' ? 'flag' : sale.verdict === 'sellable' ? 'good' : 'info',
      label: `Sell test: ${ok} of ${sale.tested} holders can sell`,
    })
  }
  if (honeypot != null) {
    checks.push(honeypot ? { status: sale?.verdict === 'sellable' ? 'bad' : 'flag', label: 'Honeypot flagged (GoPlus)' } : { status: 'good', label: 'No honeypot flag (GoPlus)' })
  }
  const sec = securityOf(candidate)
  if (candidate?.score?.unsellable) checks.unshift({ status: 'flag', label: 'Holders may be unable to sell' })
  const sellTax = Math.max(taxPct(sec?.sell_tax) ?? -1, sec?.transfer_fee_percent ?? -1)
  if (sellTax >= 0) checks.push({ status: sellTax > 10 ? 'bad' : sellTax > 5 ? 'info' : 'good', label: `Sell tax ${sellTax}%` })
  if (sec?.is_open_source === false) checks.push({ status: 'bad', label: 'Source code not published' })
  if (sec?.permanent_delegate) checks.push({ status: 'bad', label: 'An authority can move holder balances' })
  if (clusterSize > 1) {
    checks.push(
      candidate?.score?.ticker_dominant
        ? { status: 'info', label: `Most-traded of ${clusterSize} tokens with this ticker` }
        : { status: 'flag', label: `${clusterSize} contracts under this ticker` },
    )
  }
  if (candidate?.score?.recognised_asset) {
    const a = candidate.score.recognised_asset
    checks.push({ status: 'info', label: `Recognised ${a.symbol} (${a.issuer}), issuer-held authority` })
  }

  return (
    <section className="cand-section" aria-label="On-chain checks">
      <h4 className="cand-h">On-chain checks</h4>
      <ul className="cand-checks">
        {checks.map((c) => (
          <li key={c.label}>
            <StatusChip status={c.status} label={c.label} />
          </li>
        ))}
      </ul>
    </section>
  )
}

/* ---------------------------------------------------------- news-claim body */

function NewsSources({ candidate }) {
  const tr = candidate?.tool_results ?? {}
  const result = tr.cryptopanic ?? tr.news_corroboration
  const news = result?.data ?? result
  const titles = Array.isArray(news?.sample_titles) ? news.sample_titles : []
  const outlets = Array.isArray(news?.sources) ? news.sources.filter(Boolean) : []
  const articles = Array.isArray(news?.articles) ? news.articles : []
  const count = news?.corroborating_post_count ?? titles.length

  if (!titles.length && !articles.length) {
    return (
      <section className="cand-section" aria-label="Corroboration">
        <h4 className="cand-h">Corroboration</h4>
        <p className="cand-empty">No corroborating sources found for this claim.</p>
      </section>
    )
  }

  return (
    <section className="cand-section" aria-label="Corroboration">
      <h4 className="cand-h">Corroboration</h4>
      <p className="cand-corro-count">
        <strong className="tnum">{count}</strong> corroborating {count === 1 ? 'post' : 'posts'}
        {outlets.length > 0 && <> across <strong className="tnum">{outlets.length}</strong> {outlets.length === 1 ? 'outlet' : 'outlets'}</>}
      </p>
      {outlets.length > 0 && (
        <ul className="chip-row" aria-label="Outlets">
          {outlets.map((o) => (
            <li key={o} className="outlet-chip">{o}</li>
          ))}
        </ul>
      )}
      {articles.length > 0 ? (
        <ul className="link-list">
          {articles.slice(0, 5).map((a, i) => (
            <ExternalLinkRow key={`${a.url}-${i}`} href={a.url} title={a.title} meta={[a.source, fmtRelative(a.published_at)]} />
          ))}
        </ul>
      ) : (
        <ul className="plain-list">
          {titles.slice(0, 4).map((t, i) => (
            <li key={i}>{t}</li>
          ))}
        </ul>
      )}
    </section>
  )
}

function ExternalLinkRow({ href, title, meta = [] }) {
  const safe = safeHttpUrl(href)
  const metaText = meta.filter(Boolean).join(' · ')
  const body = (
    <>
      <span className="link-row-title">{title || hostOf(safe) || 'Untitled'}</span>
      {metaText && <span className="link-row-meta">{metaText}</span>}
    </>
  )
  return (
    <li>
      {safe ? (
        <a className="link-row" href={safe} target="_blank" rel="noopener noreferrer">
          {body}
          <Icon name="external" size={14} className="link-row-icon" />
          <span className="sr-only"> (opens in a new tab)</span>
        </a>
      ) : (
        <span className="link-row link-row--static">{body}</span>
      )}
    </li>
  )
}

/* ------------------------------------------------------------------ reasons */

function Reasons({ reasons }) {
  if (!Array.isArray(reasons) || reasons.length === 0) return null
  const parsed = reasons
    .map(parseReason)
    .sort((a, b) => (b.kind === 'signal') - (a.kind === 'signal') || b.points - a.points)

  return (
    <section className="cand-section" aria-label="Why this score">
      <h4 className="cand-h">Why this score</h4>
      <ul className="reasons">
        {parsed.map((r, i) => (
          <li key={i} className={`reason reason--${r.kind}`}>
            <span className="reason-mark" aria-hidden="true" />
            <span className="reason-text">{r.text}</span>
            {r.points > 0 ? (
              <span className="reason-points tnum">
                +{r.points}
                <span className="sr-only"> risk points</span>
              </span>
            ) : (
              <span className="reason-tag">{r.kind === 'unknown' ? 'unknown' : 'context'}</span>
            )}
          </li>
        ))}
      </ul>
      <p className="cand-footnote">
        The score is a transparent sum of weighted factors, computed without an LLM. It is not a probability of fraud.
      </p>
    </section>
  )
}

/* -------------------------------------------------------------- in the news */

function sentimentOf(s) {
  const label = typeof s === 'string' ? s : s?.label
  return ['bullish', 'bearish', 'neutral'].includes(label) ? label : null
}

function NewsContext({ context }) {
  const stories = Array.isArray(context?.stories) ? context.stories : []
  if (!context || (stories.length === 0 && !context.story_count)) return null
  const outlets = context.outlet_count
  const storyCount = context.story_count ?? stories.length

  return (
    <section className="cand-section cand-news" aria-label="In the news">
      <h4 className="cand-h">In the news</h4>
      <p className="cand-corro-count">
        <strong className="tnum">{storyCount}</strong> {storyCount === 1 ? 'story' : 'stories'}
        {outlets != null && (
          <>
            {' '}from <strong className="tnum">{outlets}</strong> independent {outlets === 1 ? 'outlet' : 'outlets'}
          </>
        )}
      </p>
      {stories.length > 0 && (
        <ul className="link-list">
          {stories.slice(0, 3).map((s, i) => {
            const sentiment = sentimentOf(s.sentiment)
            const meta = [
              s.source_count != null ? pluralize(s.source_count, 'outlet') : null,
              fmtRelative(s.published_at),
              sentiment,
            ]
            return <ExternalLinkRow key={s.id ?? i} href={s.url} title={s.headline} meta={meta} />
          })}
        </ul>
      )}
    </section>
  )
}

/* ------------------------------------------------------------ raw details */

function RawSources({ candidate }) {
  const entries = Object.entries(candidate?.tool_results ?? {})
  const [open, setOpen] = useState(false)
  const panelId = useId()
  if (entries.length === 0) return null

  return (
    <section className="cand-section cand-raw">
      <button
        type="button"
        className="cand-raw-toggle"
        aria-expanded={open}
        aria-controls={panelId}
        onClick={() => setOpen((o) => !o)}
      >
        <Icon name="chevron-right" size={16} className={`cand-raw-chevron ${open ? 'is-open' : ''}`} />
        Raw data by source
        <span className="cand-raw-count">{entries.length}</span>
      </button>
      {open && (
        <div className="tool-accordion" id={panelId}>
          {entries.map(([name, result]) => (
            <ToolCard key={name} name={name} result={result} />
          ))}
        </div>
      )}
    </section>
  )
}

function summarizeTool(name, result) {
  const status = result?.status ?? 'not_called'
  if (status !== 'ok') return status === 'unavailable' ? 'Data unavailable' : 'Not called'
  const d = result?.data
  if (!d || typeof d !== 'object') return 'No data'
  if (d.found === false) return 'No record for this token'
  if (name === 'geckoterminal' || name === 'birdeye_market' || name === 'market') {
    return `Liquidity ${fmtUsdCompact(d.liquidity_usd)}${d.holder_count ? ` · ${fmtInt(d.holder_count)} holders` : ''}`
  }
  if (name === 'dexscreener') {
    const pairs = d.pairs_truncated ? ` · ${d.pair_count}+ pairs` : d.pair_count != null ? ` · ${d.pair_count} pairs` : ''
    return `Liquidity ${fmtUsdCompact(d.liquidity_usd)}${pairs}`
  }
  if (name === 'helius' || name === 'goplus') {
    const mint = d.mint_authority_renounced ? 'mint renounced' : 'mint held'
    const freeze = d.freeze_authority_renounced ? 'freeze renounced' : 'freeze held'
    return `${mint}, ${freeze}`
  }
  if (name === 'sell_test') {
    return d.found ? `${d.tested - d.rejected} of ${d.tested} holders can sell` : 'Not enough data'
  }
  if (name === 'goplus_solana') {
    return d.holder_count ? `${fmtInt(d.holder_count)} holders` : 'Holder data'
  }
  if (name === 'cryptopanic' || name === 'news_corroboration') {
    return `${d.corroborating_post_count ?? 0} corroborating posts`
  }
  return `${Object.keys(d).length} fields`
}

function formatToolValue(v) {
  if (v == null) return '—'
  if (typeof v === 'boolean') return v ? 'true' : 'false'
  if (typeof v === 'object') return JSON.stringify(v)
  return String(v)
}

function ToolCard({ name, result }) {
  const [open, setOpen] = useState(false)
  const bodyId = useId()
  const status = result?.status ?? 'not_called'
  const data = result?.data
  const hasBody = data && typeof data === 'object' && Object.keys(data).length > 0

  return (
    <div className={`tool-card ${open ? 'tool-card--open' : ''}`}>
      <button
        type="button"
        className="tool-card-header"
        aria-expanded={open}
        aria-controls={bodyId}
        onClick={() => setOpen((o) => !o)}
      >
        <span className="tool-card-name">{toolName(name)}</span>
        <span className="tool-card-summary">{summarizeTool(name, result)}</span>
        {status !== 'ok' && <StatusChip status="unavailable" label={status === 'unavailable' ? 'Unavailable' : 'Not called'} />}
        <Icon name="chevron-right" size={14} className="tool-card-chevron" />
      </button>
      {open && (
        <div id={bodyId}>
          {hasBody ? (
            <dl className="tool-card-body">
              {Object.entries(data).map(([k, v]) => (
                <Fragment key={k}>
                  <dt>{k}</dt>
                  <dd>{formatToolValue(v)}</dd>
                </Fragment>
              ))}
            </dl>
          ) : (
            <p className="tool-card-empty">{result?.error ? `Error: ${result.error}` : 'No data returned.'}</p>
          )}
        </div>
      )}
    </div>
  )
}
