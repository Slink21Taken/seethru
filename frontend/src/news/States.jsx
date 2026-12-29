import { AlertIcon, InboxIcon, RefreshIcon, WifiOffIcon } from './icons'
import { HOURS_OPTIONS } from './newsModel'

export function FeedSkeleton({ count = 5 }) {
  return (
    <div className="nv-feed" aria-hidden="true">
      {Array.from({ length: count }, (_, i) => (
        <div className="nv-story nv-story--skeleton" key={i}>
          <div className="nv-skel-row">
            <div className="nv-skel nv-skel--tag" />
            <div className="nv-skel nv-skel--tag" />
            <div className="nv-skel nv-skel--badge" />
          </div>
          <div className="nv-skel nv-skel--title" />
          <div className="nv-skel nv-skel--line" />
          <div className="nv-skel nv-skel--line nv-skel--short" />
          <div className="nv-skel-row">
            <div className="nv-skel nv-skel--chip" />
            <div className="nv-skel nv-skel--chip" />
          </div>
        </div>
      ))}
    </div>
  )
}

/** Nothing came back. Suggest ways to widen the search rather than just saying "no results". */
export function EmptyState({ query, hours, category, region, ticker, hasStories, topics, coverage, onChange, onClearAll }) {
  const nextWindow = HOURS_OPTIONS.find((o) => o.value > hours)
  const filteredOut = hasStories // stories exist but client-side filters hid them
  const hoursLabel = HOURS_OPTIONS.find((o) => o.value === hours)?.label || `${hours}h`
  const { ok, checked } = coverage ?? {}
  const asked = ok != null && checked != null && ok < checked ? `${ok} of ${checked} sources` : checked != null ? `${checked} sources` : 'our sources'
  return (
    <div className="nv-empty" role="status">
      <InboxIcon width={28} height={28} className="nv-empty-icon" />
      <h3 className="nv-empty-title">
        {filteredOut ? 'No stories match these filters' : query ? `No stories found for “${query}”` : 'No stories in this window'}
      </h3>
      <p className="nv-empty-text">
        {filteredOut
          ? 'The current result set has stories, but none for the region or ticker you picked.'
          : `We checked ${asked} for the last ${hoursLabel}${category ? ` in ${category}` : ''} and found nothing. Try broader terms, a longer window, or fewer filters.`}
      </p>
      <div className="nv-empty-actions">
        {filteredOut && (region !== 'all' || ticker) && (
          <button type="button" className="nv-btn nv-btn--primary nv-btn--sm" onClick={() => onChange({ region: 'all', ticker: '' })}>
            Show all regions and tickers
          </button>
        )}
        {!filteredOut && nextWindow && (
          <button type="button" className="nv-btn nv-btn--primary nv-btn--sm" onClick={() => onChange({ h: nextWindow.value })}>
            Look back {nextWindow.label}
          </button>
        )}
        {!filteredOut && category && (
          <button type="button" className="nv-btn nv-btn--ghost nv-btn--sm" onClick={() => onChange({ cat: '' })}>
            Remove category filter
          </button>
        )}
        {!filteredOut && query && (
          <button type="button" className="nv-btn nv-btn--ghost nv-btn--sm" onClick={() => onChange({ q: '' })}>
            Clear search
          </button>
        )}
        <button type="button" className="nv-btn nv-btn--ghost nv-btn--sm" onClick={onClearAll}>
          Reset all filters
        </button>
      </div>
      {!filteredOut && topics.length > 0 && (
        <div className="nv-empty-suggest">
          <span className="nv-label">Or try</span>
          <div className="nv-chips">
            {topics.slice(0, 6).map((t) => (
              <button key={t.name} type="button" className="nv-chip nv-chip--sm" onClick={() => onChange({ q: t.name })}>
                {t.name}
              </button>
            ))}
          </div>
        </div>
      )}
    </div>
  )
}

/** Hard failure: the request itself failed. */
export function ErrorPanel({ error, onRetry }) {
  const offline = !error?.status
  return (
    <div className="nv-error" role="alert">
      {offline ? <WifiOffIcon width={28} height={28} className="nv-error-icon" /> : <AlertIcon width={28} height={28} className="nv-error-icon" />}
      <h3 className="nv-empty-title">{offline ? 'Couldn’t reach Seethru' : 'The news did not load'}</h3>
      <p className="nv-empty-text">
        {error?.message || 'Something went wrong while loading the briefing.'} Try again in a moment.
      </p>
      <div className="nv-empty-actions">
        <button type="button" className="nv-btn nv-btn--primary nv-btn--sm" onClick={onRetry}>
          <RefreshIcon width={14} height={14} />
          Try again
        </button>
      </div>
    </div>
  )
}
