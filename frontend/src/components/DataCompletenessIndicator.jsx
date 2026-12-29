// Data completeness: did every expected source answer?
// Deliberately uses a neutral blue-grey palette plus a shape code (filled /
// half / empty circle) so it can never be mistaken for a risk level.
//
// completeness: 'complete' | 'partial' | 'none'
// detail (optional): e.g. "3 of 4 sources responded", shown as a tooltip.

const LABELS = {
  complete: 'Data verified',
  partial: 'Data partially verified',
  none: 'Data unverified',
}

function Icon({ completeness }) {
  const common = {
    className: 'completeness-badge-icon',
    viewBox: '0 0 24 24',
    'aria-hidden': true,
    focusable: 'false',
  }
  if (completeness === 'complete') {
    return (
      <svg {...common} fill="currentColor">
        <circle cx="12" cy="12" r="10" />
      </svg>
    )
  }
  if (completeness === 'partial') {
    return (
      <svg {...common} fill="none" stroke="currentColor" strokeWidth="2.5">
        <path d="M12 2a10 10 0 0 1 0 20z" fill="currentColor" stroke="none" />
        <circle cx="12" cy="12" r="9" />
      </svg>
    )
  }
  return (
    <svg {...common} fill="none" stroke="currentColor" strokeWidth="2.5">
      <circle cx="12" cy="12" r="9" />
    </svg>
  )
}

export default function DataCompletenessIndicator({ completeness, detail }) {
  if (!completeness) return null
  const resolved = LABELS[completeness] ? completeness : 'none'

  return (
    <span className="completeness-badge" title={detail}>
      <Icon completeness={resolved} />
      {LABELS[resolved]}
    </span>
  )
}
