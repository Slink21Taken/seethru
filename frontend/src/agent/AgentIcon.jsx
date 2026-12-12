// Icons the agent trace needs that the shared Icon set does not have. Same
// grid and stroke as components/Icon.jsx (24px, 1.75, round joins); names
// that exist there are delegated to it so there is one source of truth.

import Icon from '../components/Icon'

const PATHS = {
  // roles
  planner: (
    <>
      <circle cx="12" cy="12" r="8.5" />
      <path d="m15.4 8.6-2 5-5 2 2-5 5-2Z" />
    </>
  ),
  verifier: (
    <>
      <path d="M12 3 4.5 6v5.6c0 4.4 3.1 8.1 7.5 9.4 4.4-1.3 7.5-5 7.5-9.4V6L12 3Z" />
      <path d="m8.8 12 2.4 2.4 4.2-4.6" />
    </>
  ),
  skeptic: (
    <>
      <path d="M2.8 12S6.2 5.8 12 5.8 21.2 12 21.2 12 17.8 18.2 12 18.2 2.8 12 2.8 12Z" />
      <circle cx="12" cy="12" r="2.8" />
    </>
  ),
  writer: (
    <>
      <path d="M4 20h4l10.2-10.2a2.1 2.1 0 0 0-3-3L5 17v3Z" />
      <path d="m13.8 8.2 3 3" />
    </>
  ),
  router: (
    <>
      <circle cx="6" cy="6" r="2.2" />
      <circle cx="18" cy="6" r="2.2" />
      <circle cx="12" cy="19" r="2.2" />
      <path d="M6 8.2c0 4 6 4 6 8.6M18 8.2c0 4-6 4-6 8.6" />
    </>
  ),
  agent: (
    <>
      <rect x="5" y="7" width="14" height="11" rx="3" />
      <path d="M12 4v3M9.5 12.2v.1M14.5 12.2v.1M9.5 15h5" />
    </>
  ),
  // statuses / misc
  minus: <path d="M6 12h12" />,
  stop: <rect x="7.5" y="7.5" width="9" height="9" rx="1.5" />,
  dot: <circle cx="12" cy="12" r="2.4" />,
  bolt: <path d="M13 3 5 13.5h6L10 21l8-10.5h-6L13 3Z" />,
  quote: (
    <>
      <path d="M9.5 7.5C7 8 5.5 10 5.5 12.5V16h4.2v-4H7.6c.1-1.5.9-2.4 2.2-2.9l-.3-1.6Z" />
      <path d="M18.5 7.5C16 8 14.5 10 14.5 12.5V16h4.2v-4h-2.1c.1-1.5.9-2.4 2.2-2.9l-.3-1.6Z" />
    </>
  ),
  tool: <path d="M14.5 6.2a4 4 0 0 0-5 5.2L4 17l3 3 5.6-5.5a4 4 0 0 0 5.2-5l-2.6 2.6-2.4-.6-.6-2.4 2.6-2.5-.3-.4Z" />,
  list: <path d="M8.5 7h11M8.5 12h11M8.5 17h11M4.5 7h.1M4.5 12h.1M4.5 17h.1" />,
  reply: <path d="M10 6 4.5 11.5 10 17M4.5 11.5H14a5.5 5.5 0 0 1 5.5 5.5v1" />,
  timer: (
    <>
      <circle cx="12" cy="13.5" r="7" />
      <path d="M12 10v4l2.4 1.4M9.5 3h5" />
    </>
  ),
}

export default function AgentIcon({ name, size = 16, className, strokeWidth = 1.75 }) {
  const path = PATHS[name]
  if (!path) return <Icon name={name} size={size} className={className} strokeWidth={strokeWidth} />
  return (
    <svg
      className={className}
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={strokeWidth}
      strokeLinecap="round"
      strokeLinejoin="round"
      focusable="false"
      aria-hidden="true"
    >
      {path}
    </svg>
  )
}
