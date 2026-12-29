// One scored candidate (a token, or a news claim) as a report.
//
// A lit sheet (identity, verdict, score ruler), then the findings: one row per question, each with its answer, its
// source and the points it added. Then market figures, holders, news and the raw data.
//
// Shape notes (real to_dict() output, see orchestrate.py / score.py):
//  - a candidate found via pasted address has NO `name`/`ticker`; the display
//    name comes from tool_results.dexscreener.data.base_token_name/symbol.
//  - every read is defensive: a missing field degrades to an honest "not
//    known" state, never a crash.

import { Fragment, useEffect, useId, useMemo, useState } from 'react'
import StatusChip from './StatusChip'
import DataCompletenessIndicator from './DataCompletenessIndicator'
import Develop from './Develop'
import Findings from './Findings'
import Icon from './Icon'
import ReportSheet from './ReportSheet'
import Rosette from './Rosette'
import WatchButton from '../watch/WatchButton'
import { buildReport, okData, securityOf } from './findings'
import { bandOf, RISK_LABELS } from './riskBand'
import { useLateNews } from './useLateNews'
import { useNow } from '../news/useNow'
import { reportHref, reportUrl } from '../shell/routes'
import {
  fmtAge,
  fmtInt,
  fmtPct,
  fmtPrice,
  fmtRelative,
  fmtSpan,
  fmtUsdCompact,
  hostOf,
  parseReason,
  pluralize,
  safeHttpUrl,
  truncateMiddle,
} from './format'
import { candidateScore, chainLabel, displayName, isTokenCandidate, marketOf, symbolOf } from './candidate'
import './report.css'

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

const PROVIDERS = { dexscreener: 'DexScreener', geckoterminal: 'GeckoTerminal', birdeye: 'Birdeye' }

const toolName = (k) => TOOL_NAMES[k] ?? k.replace(/_/g, ' ')

/** "GeckoTerminal and Birdeye" for a fallback record, "DexScreener" otherwise. */
function marketSource(dex) {
  if (!dex?.fallback) return 'DexScreener'
  return String(dex.source || '')
    .split('+')
    .map((p) => PROVIDERS[p] ?? p)
    .join(' and ')
}

/**
 * `onRecheck`: asks the sources again (Token check). Without it the card links to the token's own report instead.
 * `beside`: addresses already on the page next to this one, so the list of namesakes does not repeat them.
 */
export default function CandidateCard({ candidate, settled = true, onRecheck, beside }) {
  const titleId = useId()
  const [active, setActive] = useState(null) // the finding under the pointer, highlighted on the ruler (and back)
  const news = useLateNews(candidate, settled)
  const score = candidate?.score ?? {}
  const isToken = isTokenCandidate(candidate)
  const dex = marketOf(candidate)
  const report = useMemo(() => (isToken ? buildReport(candidate, dex) : null), [candidate, dex, isToken])
  const verdict = verdictFor(score, report)
  const shown = candidateScore(candidate)
  const address = candidate?.contract_address
  const pairUrl = safeHttpUrl(dex?.pair_url)
  const symbol = symbolOf(candidate, dex)
  const name = displayName(candidate, dex)

  return (
    <article className="rep" aria-labelledby={titleId}>
      <ReportSheet
        titleId={titleId}
        name={name}
        symbol={isToken && symbol !== name ? symbol : null}
        chain={isToken ? chainLabel(candidate?.chain, address) : 'News claim'}
        address={isToken ? address : null}
        link={pairUrl ? { href: pairUrl, label: marketSource(dex).split(' and ')[0] } : null}
        share={isToken && address ? reportUrl(candidate?.chain, address) : null}
        tools={isToken ? <WatchButton chain={candidate?.chain} address={address} /> : null}
        verdict={verdict}
        score={shown}
        segments={shown == null ? [] : report?.segments}
        active={active}
        onActive={setActive}
      >
        <SourcesLine candidate={candidate} score={score} />
        {isToken && address && <CheckedAt candidate={candidate} onRecheck={onRecheck} settled={settled} />}
      </ReportSheet>

      {isToken ? (
        <div className="rep-body">
          <div className="rep-main">
            <Findings rows={report.rows} loose={report.loose} active={active} onActive={setActive} scored={shown != null} />
          </div>
          <div className="rep-side">
            <Market dex={dex} />
            <Holders candidate={candidate} />
            <Namesakes candidate={candidate} symbol={symbol} beside={beside} />
            {news && <NewsContext news={news} late={Boolean(candidate?.news_pending)} />}
          </div>
        </div>
      ) : (
        <div className="rep-body rep-body--single">
          {candidate?.summary && <p className="rep-claim">{candidate.summary}</p>}
          <NewsSources candidate={candidate} />
          <Reasons reasons={score.reasons} />
        </div>
      )}
      <RawSources candidate={candidate} />
    </article>
  )
}

/* ----------------------------------------------------------------- verdict */

const OPEN = { sell: 'holders can sell it', mint: 'more can be minted', freeze: 'wallets can be frozen', owner: 'the owner has other powers', holders: 'a few holders control the supply' }

const listed = (items, word = 'or') => (items.length < 2 ? items.join('') : `${items.slice(0, -1).join(', ')} ${word} ${items.at(-1)}`)

function verdictFor(score, report) {
  const bucket = score.bucket
  const completeness = score.data_completeness
  const value = score.risk_score
  const reasons = Array.isArray(score.reasons) ? score.reasons.map(parseReason) : []
  // On a token report: the warning icons a reader can count. News claims have no rows, so there it is the reasons.
  const signals = report ? report.warnings : reasons.filter((r) => r.kind === 'signal').length
  const incident = score.incident ?? null

  if (score.no_market) {
    return {
      band: 'unscored',
      incident,
      title: 'No live market found',
      sub: 'This token is not trading on any exchange Seethru tracks, so there may be nowhere to sell it. There is no score, and “no score” is not “no risk”.',
    }
  }
  if (value == null || bucket === 'unscored' || bucket === 'informational') {
    return {
      band: 'unscored',
      incident,
      title: bucket === 'informational' ? 'News item, not a token risk assessment' : 'Not scored',
      sub: 'Seethru only scores claims it can verify against data.',
    }
  }
  if (completeness === 'none') {
    return {
      band: 'unscored',
      incident,
      title: 'Nothing found',
      sub: 'No source knows this address. It may not be a token, may not trade yet, or may be on a chain Seethru cannot check. There is no score, and “no data” is not “no risk”.',
    }
  }
  const band = bandOf(score, value)
  if (band === 'incomplete') {
    const open = (score.verdict?.open ?? []).map((q) => OPEN[q]).filter(Boolean)
    return {
      band,
      incident,
      title: RISK_LABELS[band],
      sub: `No source could say whether ${listed(open)}. The answers could add points, so ${value} is the least this token would score.`,
    }
  }
  const sub =
    signals > 0
      ? `${pluralize(signals, 'warning sign')} below, each with its reason.`
      : 'No warning signs in what could be checked. This is a snapshot, not a guarantee.'
  return { band, incident, title: RISK_LABELS[band], sub }
}

const RECHECK_AFTER_S = 20 // as in orchestrate.py: younger answers are not asked for again

/** False while a re-check would only bring back the same answers. A source that failed can be asked again at once. */
function useCanRecheck(candidate) {
  const from = candidate?.data_from ?? 0
  const failed = Object.values(candidate?.tool_results ?? {}).some((r) => r?.status !== 'ok')
  const [freshFrom, setFreshFrom] = useState(null)
  useEffect(() => {
    const left = (from + RECHECK_AFTER_S) * 1000 - Date.now()
    if (left <= 0) return undefined
    const start = setTimeout(() => setFreshFrom(from), 0)
    const end = setTimeout(() => setFreshFrom(null), left)
    return () => {
      clearTimeout(start)
      clearTimeout(end)
    }
  }, [from])
  return failed || freshFrom !== from
}

/** "Checked 20:34, data 40 s old" and a way to ask the sources again. */
function CheckedAt({ candidate, onRecheck, settled }) {
  const now = useNow() / 1000
  const ready = useCanRecheck(candidate)
  const at = candidate?.checked_at
  if (!at) return null
  const age = Math.max(now, at) - (candidate.data_from ?? at)
  const time = new Date(at * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
  return (
    <p className="sheet-checked">
      <span>
        Checked {time}, data {age < 5 ? 'just fetched' : `${fmtSpan(age)} old`}
      </span>
      {onRecheck ? (
        <button type="button" className="sheet-tool" onClick={onRecheck} disabled={!settled || !ready} title={ready ? undefined : 'The data was fetched a moment ago'}>
          <Icon name="refresh" size={15} />
          Re-check
        </button>
      ) : (
        <a className="sheet-tool" href={reportHref(candidate.chain, candidate.contract_address)}>
          Open in Token check
        </a>
      )}
    </p>
  )
}

/** "8 of 9 questions answered", then who was asked, with the silent ones marked as such. */
function SourcesLine({ candidate, score }) {
  const completeness = score.data_completeness
  const tools = Object.entries(candidate?.tool_results ?? {}).filter(([name]) => name !== 'market')
  if (!completeness && tools.length === 0) return null
  const okCount = tools.filter(([, r]) => r?.status === 'ok').length
  const detail = `${okCount} of ${pluralize(tools.length, 'source')} answered`
  return (
    <div className="sheet-sources">
      <DataCompletenessIndicator completeness={completeness} questions={score.questions} />
      {tools.length > 0 && (
        <>
          <span>{detail}</span>
          <ul aria-label="Sources checked">
            {tools.map(([name, result]) => {
              const state = result?.status !== 'ok' ? 'silent' : okData(result)?.found === false ? 'empty' : 'ok'
              const note = { ok: '', empty: 'no record', silent: result?.status === 'unavailable' ? 'no answer' : 'not called' }[state]
              return (
                <li key={name} className={`sheet-source sheet-source--${state}`}>
                  {toolName(name)}
                  {note && <span> ({note})</span>}
                </li>
              )
            })}
          </ul>
        </>
      )}
    </div>
  )
}

/* ------------------------------------------------------------------ market */

function Market({ dex }) {
  if (!dex) return null
  const change = dex.price_change_h24
  const facts = [
    { k: 'Price', v: fmtPrice(dex.price_usd), sub: change != null ? `${fmtPct(change)} today` : null, tone: change == null ? null : change < 0 ? 'down' : 'up' },
    { k: 'Liquidity', v: fmtUsdCompact(dex.liquidity_usd) },
    { k: 'Market cap', v: fmtUsdCompact(dex.market_cap ?? dex.fdv) },
    { k: '24 hour volume', v: fmtUsdCompact(dex.volume_h24) },
    {
      k: 'Buys and sells, last hour',
      v: dex.buys_h1 != null && dex.sells_h1 != null ? `${fmtInt(dex.buys_h1)} / ${fmtInt(dex.sells_h1)}` : '—',
    },
    // Providers list 30 pairs at most, so for a big token the real first pair is probably not among them.
    { k: dex.pairs_truncated ? 'Oldest pair in this list' : 'Oldest pair', v: fmtAge(dex.oldest_pair_created_at ?? dex.pair_created_at) },
    {
      k: 'Pairs',
      v: dex.pair_count != null ? `${fmtInt(dex.pair_count)}${dex.pairs_truncated ? '+' : ''}` : '—',
      sub: dex.dead_pair_count ? `${dex.dead_pair_count} look dead` : null,
    },
    dex.holder_count != null && !dex.dex_id
      ? { k: 'Holders', v: fmtInt(dex.holder_count) }
      : { k: 'Main exchange', v: dex.dex_id ? String(dex.dex_id).replace(/^./, (c) => c.toUpperCase()) : '—' },
  ]
  const disagreements = Object.entries(dex.disagreements ?? {})
  return (
    <section aria-label="Market">
      <h4 className="rep-h">Market</h4>
      {dex.fallback && (
        <p className="rep-note">
          From {marketSource(dex)}, because DexScreener could not be reached. Figures can differ between providers.
          {disagreements.map(([key, values]) => (
            <span key={key} className="rep-note-strong">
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
      <dl className="facts">
        {facts.map((f) => (
          <div key={f.k}>
            <dt>{f.k}</dt>
            <dd>
              {f.sub && <span className={`facts-sub ${f.tone ? `facts-sub--${f.tone}` : ''}`}>{f.sub}</span>}
              {f.v}
            </dd>
          </div>
        ))}
      </dl>
    </section>
  )
}

function Holders({ candidate }) {
  const sec = securityOf(candidate)
  const top = Array.isArray(sec?.top_holders) ? sec.top_holders.filter((h) => h?.address && Number.isFinite(h.percent)) : []
  if (top.length === 0) return null
  const max = Math.max(...top.map((h) => h.percent), 1)
  return (
    <section aria-label="Largest wallets">
      <h4 className="rep-h">Largest wallets</h4>
      <ul className="wallets">
        {top.map((h) => (
          <li key={h.address}>
            {h.label ? (
              <span className="wallets-label" title={h.address}>
                {h.label}
              </span>
            ) : (
              <code title={h.address}>{truncateMiddle(h.address, 5, 4)}</code>
            )}
            <span className="wallets-bar" aria-hidden="true">
              <span style={{ width: `${(h.percent / max) * 100}%` }} />
            </span>
            <span className="wallets-n">{h.percent}%</span>
          </li>
        ))}
      </ul>
      <p className="rep-foot">
        Pools, locked balances and burn addresses are left out. A name means the exchange published the wallet itself. Nobody has
        published who owns the others.
      </p>
    </section>
  )
}

const NAMESAKES_SHOWN = 4

/** The other tokens with this ticker, one tap from their own report. Named, not checked. */
function Namesakes({ candidate, symbol, beside }) {
  const [all, setAll] = useState(false)
  const others = (Array.isArray(candidate?.other_matches) ? candidate.other_matches : []).filter(
    (m) => m?.contract_address && !beside?.has(m.contract_address),
  )
  if (others.length === 0) return null
  const shown = all ? others : others.slice(0, NAMESAKES_SHOWN)
  return (
    <section aria-label={`Other tokens called ${symbol}`}>
      <h4 className="rep-h">
        {pluralize(others.length, 'other token')} called {symbol}
      </h4>
      <ul className="namesakes">
        {shown.map((m) => (
          <li key={`${m.chain}-${m.contract_address}`}>
            <a href={reportHref(m.chain, m.contract_address)}>
              <Rosette seed={m.contract_address} size={30} />
              <span>
                {chainLabel(m.chain, m.contract_address)} <code>{truncateMiddle(m.contract_address, 6, 4)}</code>
              </span>
              <span className="namesakes-n">{fmtUsdCompact(m.volume_h24)}</span>
            </a>
          </li>
        ))}
      </ul>
      <p className="rep-foot">
        Amounts are 24 hour trading.{' '}
        {others.length > shown.length && (
          <button type="button" className="sheet-tool" onClick={() => setAll(true)}>
            Show all {others.length}
          </button>
        )}
      </p>
    </section>
  )
}

/* -------------------------------------------------------------------- news */

function ExternalLinkRow({ href, title, meta = [] }) {
  const safe = safeHttpUrl(href)
  const metaText = meta.filter(Boolean).join(', ')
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
          <span className="sr-only"> (opens in a new tab)</span>
        </a>
      ) : (
        <span className="link-row">{body}</span>
      )}
    </li>
  )
}

function NewsSources({ candidate }) {
  const tr = candidate?.tool_results ?? {}
  const result = tr.cryptopanic ?? tr.news_corroboration
  const news = result?.data ?? result
  const titles = Array.isArray(news?.sample_titles) ? news.sample_titles : []
  const outlets = Array.isArray(news?.sources) ? news.sources.filter(Boolean) : []
  const articles = Array.isArray(news?.articles) ? news.articles : []
  const count = news?.corroborating_post_count ?? titles.length
  const empty = !titles.length && !articles.length

  return (
    <section aria-label="Who else reports it">
      <h4 className="rep-h">Who else reports it</h4>
      {empty ? (
        <p className="rep-note">No corroborating sources found for this claim.</p>
      ) : (
        <>
          <p className="rep-note">
            {pluralize(count, 'corroborating post')}
            {outlets.length > 0 && ` across ${pluralize(outlets.length, 'outlet')}: ${outlets.join(', ')}`}
          </p>
          <ul className="link-list">
            {articles.length > 0
              ? articles.slice(0, 5).map((a, i) => (
                  <ExternalLinkRow key={`${a.url}-${i}`} href={a.url} title={a.title} meta={[a.source, fmtRelative(a.published_at)]} />
                ))
              : titles.slice(0, 4).map((t, i) => <ExternalLinkRow key={i} title={t} />)}
          </ul>
        </>
      )}
    </section>
  )
}

/** Plain list of reasons, for news claims (token reasons live in the findings table). */
function Reasons({ reasons }) {
  if (!Array.isArray(reasons) || reasons.length === 0) return null
  return (
    <section aria-label="Why this score">
      <h4 className="rep-h">Why this score</h4>
      <ul className="finds">
        {reasons.map(parseReason).map((r, i) => (
          <li key={i} className="find find--plain">
            <div className="find-a">{r.text}</div>
            <span className={`find-points ${r.points > 0 ? 'find-points--on' : ''}`}>{r.points > 0 ? `+${r.points}` : '0'}</span>
          </li>
        ))}
      </ul>
    </section>
  )
}

/** "Decrypt, The Block and 2 more": the outlets themselves, since the link may go through Google News. */
function outletsOf(s) {
  const names = Array.isArray(s.outlets) ? s.outlets.filter(Boolean).slice(0, 2) : []
  if (names.length === 0) return s.source_count != null ? pluralize(s.source_count, 'outlet') : null
  const more = (s.source_count ?? names.length) - names.length
  return names.join(', ') + (more > 0 ? ` and ${more} more` : '') + (s.via_google ? ' (link opens through Google News)' : '')
}

function sentimentOf(s) {
  if (s?.confident === false) return null
  const label = typeof s === 'string' ? s : s?.label
  return ['bullish', 'bearish', 'neutral'].includes(label) ? label : null
}

function NewsContext({ news, late }) {
  const { context, waiting, failed } = news
  if (!late) return <Headlines context={context} titled />
  return (
    <section aria-label="In the news" aria-busy={Boolean(waiting)}>
      <h4 className="rep-h">In the news</h4>
      <Develop
        ready={!waiting}
        placeholder={
          <div className="news-waiting">
            <p className="rep-note">Looking for headlines</p>
            <span className="skeleton" style={{ width: '92%' }} />
            <span className="skeleton" style={{ width: '70%' }} />
          </div>
        }
      >
        {context?.stories?.length > 0 ? (
          <Headlines context={context} />
        ) : (
          <p className="rep-note">{failed ? 'The headlines did not load.' : 'No recent headlines found.'}</p>
        )}
      </Develop>
    </section>
  )
}

function Headlines({ context, titled }) {
  const stories = Array.isArray(context?.stories) ? context.stories : []
  if (!context || (stories.length === 0 && !context.story_count)) return null
  const outlets = context.outlet_count
  const storyCount = context.story_count ?? stories.length
  const body = (
    <>
      <p className="rep-note">
        {pluralize(storyCount, 'story', 'stories')}
        {outlets != null && ` from ${pluralize(outlets, 'independent outlet')}`}
      </p>
      {stories.length > 0 && (
        <ul className="link-list">
          {stories.slice(0, 3).map((s, i) => (
            <ExternalLinkRow
              key={s.id ?? i}
              href={s.url}
              title={s.headline}
              meta={[outletsOf(s), fmtRelative(s.published_at), sentimentOf(s.sentiment)]}
            />
          ))}
        </ul>
      )}
    </>
  )
  if (!titled) return body
  return (
    <section aria-label="In the news">
      <h4 className="rep-h">In the news</h4>
      {body}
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
    <section className="raw">
      <button type="button" className="raw-toggle" aria-expanded={open} aria-controls={panelId} onClick={() => setOpen((o) => !o)}>
        <Icon name="chevron-right" size={16} className="raw-chevron" />
        Raw data from {pluralize(entries.length, 'source')}
      </button>
      <div className={`fold ${open ? 'fold--open' : ''}`} id={panelId} inert={!open}>
        <div className="fold-inner">
          {entries.map(([name, result]) => (
            <ToolCard key={name} name={name} result={result} />
          ))}
        </div>
      </div>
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
    return `Liquidity ${fmtUsdCompact(d.liquidity_usd)}${d.holder_count ? `, ${fmtInt(d.holder_count)} holders` : ''}`
  }
  if (name === 'dexscreener') {
    const pairs = d.pairs_truncated ? `, ${d.pair_count}+ pairs` : d.pair_count != null ? `, ${pluralize(d.pair_count, 'pair')}` : ''
    return `Liquidity ${fmtUsdCompact(d.liquidity_usd)}${pairs}`
  }
  if (name === 'helius' || name === 'goplus') {
    const state = (v) => (v === true ? 'renounced' : v === false ? 'held' : 'unknown')
    return `mint ${state(d.mint_authority_renounced)}, freeze ${state(d.freeze_authority_renounced)}`
  }
  if (name === 'sell_test') {
    if (d.verdict === 'no_route') return 'No route to sell it'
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
    <div className="tool">
      <button type="button" className="tool-head" aria-expanded={open} aria-controls={bodyId} onClick={() => setOpen((o) => !o)}>
        <Icon name="chevron-right" size={14} className="raw-chevron" />
        <span className="tool-name">{toolName(name)}</span>
        <span className="tool-summary">{summarizeTool(name, result)}</span>
        {status !== 'ok' && <StatusChip status="unavailable" label={status === 'unavailable' ? 'Unavailable' : 'Not called'} />}
      </button>
      {open && (
        <div id={bodyId} className="tool-body">
          {hasBody ? (
            <dl>
              {Object.entries(data).map(([k, v]) => (
                <Fragment key={k}>
                  <dt>{k}</dt>
                  <dd>{formatToolValue(v)}</dd>
                </Fragment>
              ))}
            </dl>
          ) : (
            <p>{result?.error ? `Error: ${result.error}` : 'No data returned.'}</p>
          )}
        </div>
      )}
    </div>
  )
}
