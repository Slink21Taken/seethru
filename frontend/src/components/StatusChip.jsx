// Status chip: one component for every binary / ternary check
// (mint authority, freeze authority, liquidity, honeypot flag ...).
//
// status: 'good' | 'bad' | 'flag' | 'info' | 'unavailable'
//   good        green tint + check      (e.g. "Mint renounced")
//   bad         orange tint + warning   (a risk factor, NOT a confirmed exploit)
//   flag        red tint + stop sign    (the one case that earns red)
//   info        brand tint + info       (neutral fact worth highlighting)
//   unavailable grey + question mark    (never a blank chip)
// Colour is never the only signal: every state has its own icon and a text label.

const ICON_PROPS = {
  className: 'status-chip-icon',
  viewBox: '0 0 24 24',
  fill: 'none',
  stroke: 'currentColor',
  strokeWidth: 2.25,
  strokeLinecap: 'round',
  strokeLinejoin: 'round',
  'aria-hidden': true,
  focusable: 'false',
}

const ICONS = {
  good: (
    <svg {...ICON_PROPS}>
      <circle cx="12" cy="12" r="9.5" />
      <path d="m8.5 12.3 2.4 2.4 4.6-5" />
    </svg>
  ),
  bad: (
    <svg {...ICON_PROPS}>
      <path d="M10.3 3.9 2.2 18a2 2 0 0 0 1.7 3h16.2a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0Z" />
      <path d="M12 9.5v4M12 17.2v.1" />
    </svg>
  ),
  flag: (
    <svg {...ICON_PROPS}>
      <path d="M7.9 2.5h8.2l5.4 5.4v8.2l-5.4 5.4H7.9l-5.4-5.4V7.9l5.4-5.4Z" />
      <path d="M12 8v4.5M12 16v.1" />
    </svg>
  ),
  info: (
    <svg {...ICON_PROPS}>
      <circle cx="12" cy="12" r="9.5" />
      <path d="M12 11v5M12 7.9v.1" />
    </svg>
  ),
  unavailable: (
    <svg {...ICON_PROPS}>
      <circle cx="12" cy="12" r="9.5" />
      <path d="M9.4 9.4a2.7 2.7 0 0 1 5.2.9c0 1.7-2.6 2.3-2.6 3.8M12 17v.1" />
    </svg>
  ),
}

const TEXT = { good: 'Fine', bad: 'Warning', flag: 'Serious warning', info: 'Note', unavailable: 'Not known' }

/** The state icon alone, for rows that already carry the text. Its meaning is still read out. */
export function StatusIcon({ status }) {
  const resolved = ICONS[status] ? status : 'unavailable'
  return (
    <span className={`status-icon status-icon--${resolved}`}>
      {ICONS[resolved]}
      <span className="sr-only">{TEXT[resolved]}: </span>
    </span>
  )
}

export default function StatusChip({ status, label, title }) {
  const resolved = ICONS[status] ? status : 'unavailable'
  return (
    <span className={`status-chip status-chip--${resolved}`} title={title}>
      {ICONS[resolved]}
      <span>{label}</span>
    </span>
  )
}
