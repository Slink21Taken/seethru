// Live, multi-source news briefing. Rendered by App.jsx with no props.
// See API_CONTRACT.md for the /news/briefing(/stream) and /sources shapes.

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import Develop from '../components/Develop'
import BriefingPanel from './BriefingPanel'
import CoverageCard from './CoverageCard'
import { summarizeCoverage } from './coverage'
import { CloseIcon, LayersIcon } from './icons'
import MarketStrip, { MarketStripSkeleton } from './MarketStrip'
import { CATEGORY_LABELS, filterStories, formatDuration, regionCounts, REGION_FILTERS, SORT_OPTIONS, sortStories, storyDomId } from './newsModel'
import { DEFAULT_FILTERS, useNewsFilters } from './newsState'
import QueryBar from './QueryBar'
import SourcesDrawer from './SourcesDrawer'
import StatusBar from './StatusBar'
import StoryCard from './StoryCard'
import { EmptyState, ErrorPanel, FeedSkeleton } from './States'
import { useNewsBriefing } from './useNewsBriefing'
import { useSources } from './useSources'
import './news.css'

const formatWindow = (hours) => (hours % 24 === 0 && hours >= 48 ? `${hours / 24} days` : `${hours} hours`)
const prefersReducedMotion = () => window.matchMedia?.('(prefers-reduced-motion: reduce)').matches

export default function NewsView() {
  const [filters, update] = useNewsFilters()
  const { state, run } = useNewsBriefing()
  const sources = useSources()
  const [tick, setTick] = useState(0)
  const [drawerOpen, setDrawerOpen] = useState(false)
  const [notice, setNotice] = useState('')
  const refreshRef = useRef(false)
  const flashTimer = useRef(null)

  // (Re)run the briefing whenever a server-side parameter changes, or on demand.
  // run() cancels any request still in flight, so rapid changes never stack.
  const { q, h, cat } = filters
  useEffect(() => {
    const refresh = refreshRef.current
    refreshRef.current = false
    run({ query: q, hours: h, category: cat, refresh }, { keepPrev: refresh })
  }, [q, h, cat, tick, run])

  const refresh = useCallback(() => {
    refreshRef.current = true
    setTick((t) => t + 1)
  }, [])
  const retry = useCallback(() => setTick((t) => t + 1), [])

  // Source statuses change as a side effect of a briefing; re-read them afterwards.
  const { reload: reloadSources } = sources
  useEffect(() => {
    if (state.done) reloadSources()
  }, [state.done, reloadSources])

  useEffect(() => () => clearTimeout(flashTimer.current), [])

  const stories = useMemo(() => state.data?.stories ?? [], [state.data])
  const counts = useMemo(() => regionCounts(stories), [stories])
  const visible = useMemo(
    () => sortStories(filterStories(stories, { region: filters.region, ticker: filters.ticker }), filters.sort),
    [stories, filters.region, filters.ticker, filters.sort],
  )
  const coverage = useMemo(() => summarizeCoverage(state.data?.stats ?? null, sources.sources), [state.data, sources.sources])

  // --- citation chips: scroll to + highlight a story ---------------------------------
  // The highlight is applied to the DOM node directly (a data attribute) so no
  // React state has to change in an effect.
  const pendingFocusRef = useRef(null)
  const flashEl = useRef(null)
  const revealStory = useCallback((id) => {
    const el = document.getElementById(storyDomId(id))
    if (!el) return false
    el.scrollIntoView({ behavior: prefersReducedMotion() ? 'auto' : 'smooth', block: 'center' })
    el.focus({ preventScroll: true })
    if (flashEl.current) delete flashEl.current.dataset.flash
    clearTimeout(flashTimer.current)
    el.dataset.flash = 'true'
    flashEl.current = el
    flashTimer.current = setTimeout(() => {
      delete el.dataset.flash
      flashEl.current = null
    }, 2600)
    return true
  }, [])

  const focusStory = useCallback(
    (id) => {
      if (revealStory(id)) return
      // Hidden by the client-side region/ticker filters? Clear them, then scroll once the list re-renders.
      if (stories.some((s) => s.id === id)) {
        pendingFocusRef.current = id
        update({ region: 'all', ticker: '' })
      }
    },
    [revealStory, stories, update],
  )
  useEffect(() => {
    const id = pendingFocusRef.current
    if (!id) return
    pendingFocusRef.current = null
    revealStory(id)
  }, [visible, revealStory])

  const clearAll = useCallback(() => update({ ...DEFAULT_FILTERS, q: '' }), [update])
  const setTicker = useCallback((t) => update({ ticker: t }), [update])

  // --- derived display state ---------------------------------------------------------
  const loadingFirst = state.phase === 'loading' && !state.data
  const failed = state.phase === 'error'
  const hasStories = stories.length > 0
  const showBriefing = !failed && (loadingFirst || hasStories)
  const topicsStale = state.streaming && !state.data
  const regionLabel = REGION_FILTERS.find((r) => r.id === filters.region)?.label

  const liveMsg = failed
    ? 'Could not load the news briefing.'
    : loadingFirst
      ? 'Loading the news briefing.'
      : state.data
        ? `${visible.length} ${visible.length === 1 ? 'story' : 'stories'} shown${
            state.briefingState === 'ready' ? '. AI briefing ready.' : state.briefingState === 'pending' ? '. Writing the AI briefing.' : '.'
          }`
        : ''

  const sourceTotal = coverage.checked ?? (sources.sources.filter((s) => s.enabled).length || null)

  return (
    <section className="nv-root" aria-labelledby="nv-title">
      <header className="nv-header">
        <div className="nv-header-text">
          <h1 className="nv-title" id="nv-title">
            News briefing
          </h1>
          <p className="nv-subtitle">
            Crypto and market news from {sourceTotal ? `${sourceTotal} ` : 'many '}independent outlets across global media, UAE &amp; MENA
            press, regulators and community. Every story shows its sources.
          </p>
        </div>
        <button type="button" className="nv-btn nv-btn--outline nv-header-btn" onClick={() => setDrawerOpen(true)}>
          <LayersIcon width={16} height={16} />
          Sources &amp; coverage
          {coverage.checked != null && coverage.ok != null && (
            <span className="nv-badge-count nv-badge-count--ok">
              {coverage.ok}/{coverage.checked}
            </span>
          )}
        </button>
      </header>

      <QueryBar filters={filters} update={update} topics={state.topics} counts={hasStories ? counts : null} topicsStale={topicsStale} topicsLoading={loadingFirst} />

      <StatusBar state={state} onRefresh={refresh} />

      <div className="nv-layout">
        {!failed && (loadingFirst || state.market) && (
          <Develop ready={!loadingFirst} placeholder={<MarketStripSkeleton />} className="nv-market-slot">
            <MarketStrip market={state.market} />
          </Develop>
        )}

        <div className="nv-main" aria-busy={state.streaming}>
          {showBriefing && (
            <BriefingPanel
              state={state}
              stories={stories}
              query={q}
              hours={h}
              onCite={focusStory}
              onRetry={retry}
              announce={setNotice}
            />
          )}

          {state.notices.length > 0 && (
            <div className="nv-notice" role="status">
              <div className="nv-notice-body">{state.notices.join(' ')}</div>
            </div>
          )}

          {failed ? (
            <ErrorPanel error={state.error} onRetry={retry} />
          ) : (
            <Develop ready={!loadingFirst} placeholder={<FeedSkeleton />}>
              <section className={`nv-feedwrap${state.refreshing ? ' nv-dim' : ''}`} aria-labelledby="nv-feed-title">
                <div className="nv-feedhead">
                  <h2 className="nv-feedtitle" id="nv-feed-title">
                    Stories
                    {q && <span className="nv-feedquery"> on “{q}”</span>}
                    {cat && <span className="nv-feedquery"> · {CATEGORY_LABELS[cat]}</span>}
                  </h2>
                  <span className="nv-quiet">
                    {visible.length === stories.length ? `${stories.length}` : `${visible.length} of ${stories.length}`}
                  </span>
                  {visible.length > 1 && (
                  <div className="nv-sortbox">
                    <label className="nv-label" htmlFor="nv-sort">
                      Sort
                    </label>
                    <select id="nv-sort" className="nv-select" value={filters.sort} onChange={(e) => update({ sort: e.target.value })}>
                      {SORT_OPTIONS.map((o) => (
                        <option key={o.id} value={o.id}>
                          {o.label}
                        </option>
                      ))}
                    </select>
                  </div>
                  )}
                  <div className="nv-active">
                    {filters.region !== 'all' && (
                      <button type="button" className="nv-tag" onClick={() => update({ region: 'all' })} aria-label={`Remove region filter: ${regionLabel}`}>
                        {regionLabel}
                        <CloseIcon width={12} height={12} />
                      </button>
                    )}
                    {filters.ticker && (
                      <button type="button" className="nv-tag" onClick={() => update({ ticker: '' })} aria-label={`Remove ticker filter: ${filters.ticker}`}>
                        ${filters.ticker}
                        <CloseIcon width={12} height={12} />
                      </button>
                    )}
                  </div>
                </div>

                {state.data?.stats?.windowWidened && state.data.windowHours > h && (
                  <p className="nv-quiet nv-widened" role="status">
                    Only a few stories matched in the last {formatWindow(h)}, so Seethru widened this search to the last{' '}
                    {formatWindow(state.data.windowHours)}.
                  </p>
                )}
                {state.data?.stats?.stale && (
                  <p className="nv-quiet nv-widened" role="status">
                    No news source answered just now, so this is the last good result
                    {state.data.stats.staleAgeS != null ? ` (about ${Math.max(1, Math.round(state.data.stats.staleAgeS / 60))} min old)` : ''}.
                  </p>
                )}

                {visible.length > 0 ? (
                  <div className="nv-feed">
                    {visible.map((s) => (
                      <StoryCard key={s.id} story={s} onTickerClick={setTicker} activeTicker={filters.ticker} />
                    ))}
                  </div>
                ) : (
                  <EmptyState
                    query={q}
                    hours={h}
                    category={cat ? CATEGORY_LABELS[cat] : ''}
                    region={filters.region}
                    ticker={filters.ticker}
                    hasStories={hasStories}
                    topics={state.topics}
                    onChange={update}
                    onClearAll={clearAll}
                  />
                )}
              </section>
            </Develop>
          )}

          {!failed && !loadingFirst && coverage.hasStats && (
            <footer className="nv-footer">
              <span>
                Checked {coverage.ok ?? '?'} of {coverage.checked ?? '?'} sources
                {coverage.durationMs != null ? ` in ${formatDuration(coverage.durationMs)}` : ''}
                {coverage.cached ? ' · cached' : ''}
                {coverage.failed.length > 0 ? ` · ${coverage.failed.length} unavailable` : ''}
                {coverage.pending.length > 0 ? ` · ${coverage.pending.length} still loading` : ''}
              </span>
              <button type="button" className="nv-linkbtn" onClick={() => setDrawerOpen(true)}>
                Source details
              </button>
            </footer>
          )}
        </div>

        <aside className="nv-rail" aria-label="Coverage and UAE desk">
          <CoverageCard
            coverage={coverage}
            sources={sources.sources}
            sourcesStatus={sources.status}
            loading={sources.status === 'loading' || loadingFirst}
            onOpen={() => setDrawerOpen(true)}
            onLens={() => update({ region: 'uae-mena' })}
            uaeCount={hasStories ? counts['uae-mena'] : null}
          />
        </aside>
      </div>

      <SourcesDrawer
        open={drawerOpen}
        onClose={() => setDrawerOpen(false)}
        coverage={coverage}
        sources={sources.sources}
        status={sources.status}
        error={sources.error}
        onReload={reloadSources}
      />

      <div className="nv-sr-only" role="status" aria-live="polite" aria-atomic="true">
        {liveMsg}
      </div>
      <div className="nv-sr-only" role="status" aria-live="polite" aria-atomic="true">
        {notice}
      </div>
    </section>
  )
}
