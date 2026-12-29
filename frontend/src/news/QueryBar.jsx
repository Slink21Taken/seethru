import { useId, useState } from 'react'
import Develop from '../components/Develop'
import { ChevronIcon, CloseIcon, SearchIcon } from './icons'
import { CATEGORY_LABELS, FILTER_CATEGORIES, HOURS_OPTIONS, REGION_FILTERS } from './newsModel'
import { DEFAULT_FILTERS } from './newsState'

const UAE_QUICK = ['VARA', 'ADGM', 'CBUAE', 'DFSA', 'Dubai', 'Abu Dhabi', 'AED stablecoin']
const PLACEHOLDER = 'Search a topic or ticker'

export default function QueryBar({ filters, update, topics, counts, topicsStale, topicsLoading }) {
  const inputId = useId()
  const panelId = useId()
  const [draft, setDraft] = useState(filters.q)
  const [open, setOpen] = useState(false)

  // Keep the box in step when the query is changed from elsewhere (trending chip, reset…).
  const [syncedQ, setSyncedQ] = useState(filters.q)
  if (filters.q !== syncedQ) {
    setSyncedQ(filters.q)
    setDraft(filters.q)
  }

  const activeCount =
    (filters.cat ? 1 : 0) +
    (filters.region !== 'all' ? 1 : 0) +
    (filters.ticker ? 1 : 0) +
    (filters.h !== DEFAULT_FILTERS.h ? 1 : 0)

  const submit = (e) => {
    e.preventDefault()
    update({ q: draft.trim() })
  }
  const clear = () => {
    setDraft('')
    update({ q: '' })
    document.getElementById(inputId)?.focus()
  }
  const lens = filters.region === 'uae-mena'

  return (
    <div className="nv-querybar">
      <form className="nv-search" role="search" onSubmit={submit}>
        <label htmlFor={inputId} className="nv-sr-only">
          Search news by topic
        </label>
        <div className="nv-search-field">
          <SearchIcon className="nv-search-icon" width={18} height={18} />
          <input
            id={inputId}
            className="nv-input"
            type="text"
            inputMode="search"
            autoComplete="off"
            spellCheck="false"
            maxLength={120}
            placeholder={PLACEHOLDER}
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
          />
          {draft && (
            <button type="button" className="nv-search-clear" onClick={clear} aria-label="Clear search">
              <CloseIcon width={14} height={14} />
            </button>
          )}
        </div>
        <button type="submit" className="nv-btn nv-btn--primary nv-search-go">
          Search
        </button>
      </form>

      <button
        type="button"
        className="nv-filters-toggle"
        aria-expanded={open}
        aria-controls={panelId}
        onClick={() => setOpen((v) => !v)}
      >
        Filters
        {activeCount > 0 && <span className="nv-badge-count">{activeCount}</span>}
        <ChevronIcon className="nv-chevron" width={14} height={14} />
      </button>

      <div className="nv-filters" id={panelId} data-open={open}>
        <div className="nv-filter-row">
          <div className="nv-filter-group">
            <span className="nv-label" id="nv-lbl-region">
              Region
            </span>
            <div className="nv-chips" role="group" aria-labelledby="nv-lbl-region">
              {REGION_FILTERS.map((r) => {
                const active = filters.region === r.id
                const isUae = r.id === 'uae-mena'
                const n = counts?.[r.id]
                return (
                  <button
                    key={r.id}
                    type="button"
                    className={`nv-chip${isUae ? ' nv-chip--lens' : ''}`}
                    aria-pressed={active}
                    onClick={() => update({ region: r.id })}
                  >
                    {r.label}
                    {n != null && <span className="nv-chip-n">{n}</span>}
                  </button>
                )
              })}
            </div>
          </div>

          <div className="nv-filter-group">
            <span className="nv-label" id="nv-lbl-hours">
              Time window
            </span>
            <div className="nv-segmented" role="group" aria-labelledby="nv-lbl-hours">
              {HOURS_OPTIONS.map((o) => (
                <button
                  key={o.value}
                  type="button"
                  className="nv-seg"
                  aria-pressed={filters.h === o.value}
                  onClick={() => update({ h: o.value })}
                >
                  {o.label}
                </button>
              ))}
            </div>
          </div>

        </div>

        {lens && (
          <div className="nv-lens" role="note">
            <div className="nv-lens-text">
              <strong>UAE &amp; MENA lens.</strong> Stories carried by Gulf and regional outlets, plus UAE regulators. Try a regulator
              watch:
            </div>
            <div className="nv-chips">
              {UAE_QUICK.map((t) => (
                <button key={t} type="button" className="nv-chip nv-chip--sm" onClick={() => update({ q: t })}>
                  {t}
                </button>
              ))}
            </div>
          </div>
        )}

        <div className="nv-filter-group nv-filter-group--wide">
          <span className="nv-label" id="nv-lbl-cat">
            Category
          </span>
          <div className="nv-chips" role="group" aria-labelledby="nv-lbl-cat">
            {FILTER_CATEGORIES.map((c) => (
              <button
                key={c}
                type="button"
                className="nv-chip"
                aria-pressed={filters.cat === c}
                onClick={() => update({ cat: filters.cat === c ? '' : c })}
              >
                {CATEGORY_LABELS[c]}
              </button>
            ))}
          </div>
        </div>
      </div>

      {(topics.length > 0 || topicsLoading) && (
        <Develop
          ready={topics.length > 0}
          placeholder={
            <div className="nv-topics" aria-hidden="true">
              <span className="nv-label">Trending</span>
              <div className="nv-skel-row">
                {[64, 72, 80, 60, 88].map((w) => (
                  <div className="nv-skel nv-skel--chip" style={{ width: w }} key={w} />
                ))}
              </div>
            </div>
          }
        >
          <div className={`nv-topics${topicsStale ? ' nv-dim' : ''}`}>
            <span className="nv-label" id="nv-lbl-topics">
              Trending
            </span>
            <div className="nv-chips nv-chips--scroll" role="group" aria-labelledby="nv-lbl-topics">
              {topics.map((t) => {
                const active = filters.q.toLowerCase() === t.name.toLowerCase()
                return (
                  <button
                    key={`${t.kind}-${t.name}`}
                    type="button"
                    className={`nv-chip nv-chip--topic${t.kind === 'ticker' ? ' nv-chip--mono' : ''}`}
                    aria-pressed={active}
                    onClick={() => update({ q: active ? '' : t.name })}
                    title={`Search ${t.name}${t.count != null ? ` (${t.count} mentions)` : ''}`}
                  >
                    {t.kind === 'ticker' ? `$${t.name}` : t.name}
                    {t.count != null && <span className="nv-chip-n">{t.count}</span>}
                  </button>
                )
              })}
            </div>
          </div>
        </Develop>
      )}
    </div>
  )
}
