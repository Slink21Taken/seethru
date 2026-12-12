// Small shared building blocks for the news view.

import { useEffect, useId, useRef, useState } from 'react'
import { ExternalIcon } from './icons'
import { absoluteFull, absoluteShort, hueFor, monogram, REGION_LABELS, relativeTime } from './newsModel'
import { useNow } from './useNow'

/** Relative time that re-renders itself, with the absolute time in title + (optionally) inline. */
export function RelTime({ ms, iso, showAbsolute = false }) {
  const now = useNow()
  if (ms == null) return <span className="nv-time nv-time--unknown">time unknown</span>
  return (
    <span className="nv-time">
      <time dateTime={iso || new Date(ms).toISOString()} title={absoluteFull(ms)}>
        {relativeTime(ms, now)}
      </time>
      {showAbsolute && <span className="nv-time-abs"> · {absoluteShort(ms)}</span>}
    </span>
  )
}

/** External link: http/https only (callers pass already-sanitised URLs), new tab, no opener. */
export function ExtLink({ href, className, children, icon = true, ...rest }) {
  if (!href) return <span className={className}>{children}</span>
  return (
    <a href={href} target="_blank" rel="noopener noreferrer" className={className} {...rest}>
      {children}
      {icon && <ExternalIcon className="nv-ext-icon" width={12} height={12} />}
      <span className="nv-sr-only"> (opens in a new tab)</span>
    </a>
  )
}

/** Outlet monogram avatar with a stable per-outlet hue. */
export function Avatar({ name, id, size = 'md' }) {
  return (
    <span className={`nv-avatar nv-avatar--${size}`} style={{ '--nv-hue': hueFor(id || name) }} aria-hidden="true">
      {monogram(name)}
    </span>
  )
}

export function RegionBadge({ region }) {
  return <span className={`nv-region nv-region--${region}`}>{REGION_LABELS[region] || 'Global'}</span>
}

/**
 * Accessible hover/focus tooltip on a real button. Dismissible with Escape,
 * stays open while hovered, and closes on outside tap.
 */
export function Tip({ tip, className, children, align = 'start', label }) {
  const [open, setOpen] = useState(false)
  const wrapRef = useRef(null)
  const tipId = useId()

  useEffect(() => {
    if (!open) return undefined
    const onDown = (e) => {
      if (!wrapRef.current?.contains(e.target)) setOpen(false)
    }
    document.addEventListener('pointerdown', onDown)
    return () => document.removeEventListener('pointerdown', onDown)
  }, [open])

  return (
    <span className="nv-tipwrap" ref={wrapRef} onMouseEnter={() => setOpen(true)} onMouseLeave={() => setOpen(false)}>
      <button
        type="button"
        className={className}
        aria-describedby={tipId}
        aria-label={label}
        onFocus={() => setOpen(true)}
        onBlur={() => setOpen(false)}
        onKeyDown={(e) => {
          if (e.key === 'Escape' && open) {
            e.stopPropagation()
            setOpen(false)
          }
        }}
      >
        {children}
      </button>
      <span role="tooltip" id={tipId} className={`nv-tip nv-tip--${align}`} hidden={!open}>
        {tip}
      </span>
    </span>
  )
}
