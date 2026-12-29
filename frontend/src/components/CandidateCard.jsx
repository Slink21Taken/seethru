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

import { Fragment, useId, useMemo, useState } from 'react'
import StatusChip from './StatusChip'
import DataCompletenessIndicator from './DataCompletenessIndicator'
import Develop from './Develop'
import Findings from './Findings'
import Icon from './Icon'
import ReportSheet from './ReportSheet'
import WatchButton from '../watch/WatchButton'
import { buildReport, okData, securityOf } from './findings'
import { riskBand, RISK_LABELS } from './riskBand'
import { useLateNews } from './useLateNews'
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

export default function CandidateCard({ candidate, settled = true }) {
  const titleId = useId()
  const [active, setActive] = useState(null) // the finding under the pointer, highlighted on the ruler (and back)
  const news = useLateNews(candidate, settled)
  const score = candidate?.score ?? {}
  const isToken = isTokenCandidate(candidate)
  const dex = marketOf(candidate)
  const report = useMemo(() => (isToken ? buildReport(candidate, dex) : null), [candidate, dex, isToken])
  const verdict = verdictFor(score)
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
        chain={isToken ? chainLabel(candidate?.chain) : 'News claim'}
        address={isToken ? address : null}
        link={pairUrl ? { href: pairUrl, label: marketSource(dex).split(' and ')[0] } : null}
        tools={isToken ? <WatchButton chain={candidate?.chain} address={address} /> : null}
        verdict={verdict}
        score={shown}
        segments={shown == null ? [] : report?.segments}
        active={active}
        onActive={setActive}
      >
        <SourcesLine candidate={candidate} completeness={score.data_completeness} />
      </ReportSheet>

      {isToken ? (
        <div className="rep-body">
          <div className="rep-main">
            <Findings rows={report.rows} loose={report.loose} active={active} onActive={setActive} scored={shown != null} />
          </div>
          <div className="rep-side">
            <Market dex={dex} />
            <Holders candidate={candidate} />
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
      sub: 'This token is not trading on any exchange Seethru tracks, so there may be nowhere to sell it. There is no score, and “no score” is not “no risk”.',
    }
  }
  if (value == null || bucket === 'unscored' || bucket === 'informational') {
    return {
      band: 'unscored',
      title: bucket === 'informational' ? 'News item, not a token risk assessment' : 'Not scored',
      sub: 'Seethru only scores claims it can verify against data.',
    }
  }
  if (completeness === 'none') {
    return {
      band: 'unscored',
      title: 'Unverified',
      sub: 'No source returned data about this token (no DEX listing found). It may not exist, may not trade yet, or may be on a chain Seethru cannot check. There is no score, and “no data” is not “no risk”.',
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

/** "Data verified. 3 of 3 sources answered: DexScreener, Helius, GoPlus", with the silent ones marked as such. */
function SourcesLine({ candidate, completeness }) {
  const tools = Object.entries(candidate?.tool_results ?? {}).filter(([name]) => name !== 'market')
  if (!completeness && tools.length === 0) return null
  const okCount = tools.filter(([, r]) => r?.status === 'ok').length
  const detail = `${okCount} of ${pluralize(tools.length, 'source')} answered`
  return (
    <div className="sheet-sources">
      {completeness && <DataCompletenessIndicator completeness={completeness} detail={detail} />}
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
    { k: 'Oldest pair', v: fmtAge(dex.pair_created_at) },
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
            <code title={h.address}>{truncateMiddle(h.address, 5, 4)}</code>
            <span className="wallets-bar" aria-hidden="true">
              <span style={{ width: `${(h.percent / max) * 100}%` }} />
            </span>
            <span className="wallets-n">{h.percent}%</span>
          </li>
        ))}
      </ul>
      <p className="rep-foot">
        Pools, locked balances and burn addresses are left out. Large wallets are often exchanges holding tokens for many users.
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

function sentimentOf(s) {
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
              meta={[s.source_count != null ? pluralize(s.source_count, 'outlet') : null, fmtRelative(s.published_at), sentimentOf(s.sentiment)]}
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
