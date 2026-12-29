import { Children, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import Develop from '../components/Develop'
import { AlertIcon, CheckIcon, CopyIcon, RefreshIcon, SparkIcon } from './icons'
import { briefingToMarkdown, safeUrl, splitCitations } from './newsModel'
import { RelTime } from './common'

const GFM = [[remarkGfm, { singleTilde: false }]] // "~$73 M ... ~$105 M" means "about", not crossed out

/** Clickable citation chip that scrolls to + highlights the story it cites. */
function CiteChip({ story, onCite }) {
  return (
    <button
      type="button"
      className="nv-cite"
      onClick={() => onCite(story.id)}
      title={story.headline}
      aria-label={`Go to story ${story.index}: ${story.headline}`}
    >
      {story.index}
    </button>
  )
}

/** Replace "[1]" / "[2, 3]" markers inside plain-text nodes with chips. */
function withCitations(children, stories, onCite) {
  return Children.map(children, (child) => {
    if (typeof child !== 'string') return child
    return splitCitations(child, stories.length).map((part, i) =>
      typeof part === 'string' ? (
        part
      ) : (
        <CiteChip key={`${i}-${part.cite}`} story={stories[part.cite - 1]} onCite={onCite} />
      ),
    )
  })
}

function BriefingMarkdown({ markdown, stories, onCite }) {
  // react-markdown never renders raw HTML (no rehype-raw) and its default
  // URL transform drops javascript: links; we additionally restrict hrefs to
  // http(s), open them safely and never load remote images.
  const components = useMemo(() => {
    const wrap = (Tag) =>
      function Wrapped({ children }) {
        return <Tag>{withCitations(children, stories, onCite)}</Tag>
      }
    return {
      p: wrap('p'),
      li: wrap('li'),
      strong: wrap('strong'),
      em: wrap('em'),
      td: wrap('td'),
      th: wrap('th'),
      blockquote: wrap('blockquote'),
      h1: wrap('h4'),
      h2: wrap('h4'),
      h3: wrap('h4'),
      h4: wrap('h4'),
      h5: wrap('h4'),
      h6: wrap('h4'),
      a({ href, children }) {
        const safe = safeUrl(href)
        return safe ? (
          <a href={safe} target="_blank" rel="noopener noreferrer">
            {children}
          </a>
        ) : (
          <span>{children}</span>
        )
      },
      img: () => null,
    }
  }, [stories, onCite])

  return (
    <div className="nv-md">
      <ReactMarkdown remarkPlugins={GFM} components={components}>
        {markdown}
      </ReactMarkdown>
    </div>
  )
}

// The model sometimes ends a key point with its own "[1]" markers. When the
// point already carries source chips those are redundant; otherwise they become chips.
const TRAILING_CITES = /\s*\[\d{1,3}(?:\s*,\s*\d{1,3})*\]/g

function KeyPoints({ points, stories, storyById, onCite }) {
  return (
    <ul className="nv-keypoints">
      {points.map((k, i) => (
        <li key={i} className="nv-keypoint">
          <span className="nv-keypoint-text">
            {k.storyIds.length > 0 ? k.text.replace(TRAILING_CITES, '').trim() : withCitations(k.text, stories, onCite)}
          </span>
          {k.storyIds.length > 0 && (
            <span className="nv-keypoint-src" role="group" aria-label="Sources for this point">
              {k.storyIds.map((id) => {
                const s = storyById.get(id)
                if (!s) return null
                const outlet = s.outlets[0]?.source
                return (
                  <button
                    key={id}
                    type="button"
                    className="nv-srcchip"
                    onClick={() => onCite(id)}
                    title={s.headline}
                    aria-label={`Go to story ${s.index}${outlet ? ` from ${outlet}` : ''}: ${s.headline}`}
                  >
                    <span className="nv-srcchip-n">{s.index}</span>
                    <span className="nv-srcchip-name">{outlet || 'source'}</span>
                    {s.outletCount > 1 && <span className="nv-srcchip-more">+{s.outletCount - 1}</span>}
                  </button>
                )
              })}
            </span>
          )}
        </li>
      ))}
    </ul>
  )
}

function Skeleton({ label }) {
  return (
    <div className="nv-skel-block" aria-hidden="true">
      <div className="nv-skel nv-skel--title" />
      <div className="nv-skel nv-skel--line" />
      <div className="nv-skel nv-skel--line" />
      <div className="nv-skel nv-skel--line nv-skel--short" />
      <div className="nv-skel-row">
        <div className="nv-skel nv-skel--chip" />
        <div className="nv-skel nv-skel--chip" />
        <div className="nv-skel nv-skel--chip" />
      </div>
      <span className="nv-sr-only">{label}</span>
    </div>
  )
}

export default function BriefingPanel({ state, stories, query, hours, onCite, onRetry, announce }) {
  const { briefing, briefingState, briefingMessage, refreshing } = state
  const [copied, setCopied] = useState(false)
  const timerRef = useRef(null)
  const storyById = useMemo(() => new Map(stories.map((s) => [s.id, s])), [stories])

  useEffect(() => () => clearTimeout(timerRef.current), [])

  const copy = useCallback(async () => {
    if (!briefing) return
    const text = briefingToMarkdown({ briefing, stories, query, hours })
    let ok = false
    try {
      await navigator.clipboard.writeText(text)
      ok = true
    } catch {
      // Fallback for insecure contexts (plain http on a LAN address).
      const ta = document.createElement('textarea')
      ta.value = text
      ta.setAttribute('readonly', '')
      ta.style.position = 'fixed'
      ta.style.opacity = '0'
      document.body.appendChild(ta)
      ta.select()
      try {
        ok = document.execCommand('copy')
      } catch {
        ok = false
      }
      document.body.removeChild(ta)
    }
    announce(ok ? 'Briefing copied as Markdown' : 'Could not copy the briefing')
    if (ok) {
      setCopied(true)
      clearTimeout(timerRef.current)
      timerRef.current = setTimeout(() => setCopied(false), 2000)
    }
  }, [briefing, stories, query, hours, announce])

  const pending = briefingState === 'pending' || briefingState === 'idle'

  return (
    <section className={`nv-card nv-briefing${pending && !briefing ? ' nv-briefing--pending' : ''}`} aria-labelledby="nv-briefing-title" aria-busy={pending || refreshing}>
      <div className="nv-briefing-top">
        <span className="nv-eyebrow" id="nv-briefing-title">
          <SparkIcon width={14} height={14} />
          {briefing && !briefing.byAi ? 'Headlines' : 'AI briefing'}
        </span>
        {briefing?.generatedAt && (
          <span className="nv-quiet">
            <RelTime ms={briefing.generatedAt} />
          </span>
        )}
        {briefing && (
          <button type="button" className="nv-btn nv-btn--ghost nv-btn--sm nv-briefing-copy" onClick={copy}>
            {copied ? <CheckIcon width={14} height={14} /> : <CopyIcon width={14} height={14} />}
            {copied ? 'Copied' : 'Copy briefing as Markdown'}
          </button>
        )}
      </div>

      {(pending || briefing) && (
        <Develop
          ready={Boolean(briefing)}
          placeholder={<Skeleton label="Writing the AI briefing from the stories below" />}
          className={refreshing ? 'nv-dim' : ''}
        >
          {briefing && (
            <>
              {briefing.headline && <h2 className="nv-briefing-headline">{briefing.headline}</h2>}
              {briefing.summaryMd.trim() && <BriefingMarkdown markdown={briefing.summaryMd} stories={stories} onCite={onCite} />}
              {briefing.keyPoints.length > 0 && (
                <>
                  <h3 className="nv-subhead">Key points</h3>
                  <KeyPoints points={briefing.keyPoints} stories={stories} storyById={storyById} onCite={onCite} />
                </>
              )}
              <p className="nv-briefing-disclaimer">
                {briefing.byAi ? 'Summarised by AI from the stories below.' : 'The top stories, listed without AI.'} The numbers link to the stories.
                Seethru shows who reports a story, not whether it is true.
              </p>
            </>
          )}
        </Develop>
      )}

      {(briefingState === 'error' || briefingState === 'unavailable') && !briefing && (
        <div className="nv-notice" role="status">
          <AlertIcon width={16} height={16} />
          <div className="nv-notice-body">
            <strong>AI briefing unavailable.</strong> {briefingMessage}{' '}
            <span className="nv-muted">The stories below are unaffected.</span>
          </div>
          <button type="button" className="nv-btn nv-btn--ghost nv-btn--sm" onClick={onRetry}>
            <RefreshIcon width={14} height={14} />
            Retry
          </button>
        </div>
      )}
    </section>
  )
}
