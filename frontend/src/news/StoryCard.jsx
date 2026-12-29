import { memo, useId, useState } from 'react'
import { Avatar, ExtLink, RegionBadge, RelTime } from './common'
import { ChevronIcon } from './icons'
import { CATEGORY_LABELS, hostOf, storyDomId } from './newsModel'
import SentimentPill from './SentimentPill'
import TrustBadge from './TrustBadge'

function SourceList({ story, id }) {
  return (
    <ul className="nv-outlets" id={id} aria-label={`Outlets reporting: ${story.headline}`}>
      {story.outlets.map((a) => {
        const isPrimary = story.url && a.url === story.url
        return (
          <li className="nv-outlet" key={a.sourceId}>
            <Avatar name={a.source} id={a.sourceId} />
            <div className="nv-outlet-body">
              <div className="nv-outlet-head">
                <span className="nv-outlet-name">{a.source}</span>
                <RegionBadge region={a.region} />
                {isPrimary && <span className="nv-primary">Primary link</span>}
                {!a.counted && <span className="nv-muted">not counted</span>}
                <RelTime ms={a.publishedAt} />
              </div>
              {a.title && (
                <ExtLink href={a.url} className="nv-outlet-title">
                  {a.title}
                </ExtLink>
              )}
              {!a.url && !a.title && <span className="nv-outlet-title nv-muted">No article link provided</span>}
              {a.url && <span className="nv-outlet-host">{a.viaGoogle ? `${a.source}, through Google News` : hostOf(a.url)}</span>}
            </div>
          </li>
        )
      })}
    </ul>
  )
}

function StoryCard({ story, onTickerClick, activeTicker }) {
  const [open, setOpen] = useState(false)
  const listId = useId()
  const domId = storyDomId(story.id)
  const titleId = `${domId}-title`
  const outletTotal = story.outlets.length || story.outletCount
  const preview = story.outlets.slice(0, 4)

  return (
    <article
      id={domId}
      className={`nv-story nv-story--${story.trust.level}`}
      aria-labelledby={titleId}
      tabIndex={-1}
    >
      <div className="nv-story-meta">
        <span className="nv-cite-num" title={`Cited as [${story.index}] in the briefing`}>
          {story.index}
        </span>
        <span className={`nv-cat nv-cat--${story.category}`}>{CATEGORY_LABELS[story.category]}</span>
        {story.isUae && <span className="nv-uae-flag">UAE &amp; MENA</span>}
        <RelTime ms={story.publishedAt} showAbsolute />
        <span className="nv-story-trust">
          <TrustBadge level={story.trust.level} count={story.outletCount} copies={story.copyCount} note={story.trust.note} />
        </span>
      </div>

      <h3 className="nv-story-title" id={titleId}>
        {story.url ? (
          <ExtLink href={story.url} className="nv-story-link">
            {story.headline}
          </ExtLink>
        ) : (
          story.headline
        )}
      </h3>

      {story.summary && <p className="nv-story-summary">{story.summary}</p>}

      <div className="nv-story-chips">
        <SentimentPill sentiment={story.sentiment} />
        {story.tickers.map((t) => (
          <button
            key={t}
            type="button"
            className="nv-ticker"
            aria-pressed={activeTicker === t}
            title={activeTicker === t ? `Clear the ${t} filter` : `Show only stories about ${t}`}
            onClick={() => onTickerClick(activeTicker === t ? '' : t)}
          >
            ${t}
          </button>
        ))}
      </div>

      {story.outlets.length > 0 && (
        <div className="nv-story-foot">
          <button
            type="button"
            className="nv-sources-toggle"
            aria-expanded={open}
            aria-controls={open ? listId : undefined}
            onClick={() => setOpen((v) => !v)}
          >
            <span className="nv-avatar-stack" aria-hidden="true">
              {preview.map((a) => (
                <Avatar key={a.sourceId} name={a.source} id={a.sourceId} size="sm" />
              ))}
            </span>
            <span>Sources ({outletTotal})</span>
            <ChevronIcon className="nv-chevron" width={14} height={14} />
          </button>
        </div>
      )}

      {open && <SourceList story={story} id={listId} />}
    </article>
  )
}

export default memo(StoryCard)
