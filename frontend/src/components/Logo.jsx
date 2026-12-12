import { useId } from 'react'

// Sentinel brand mark: a faceted shield (verification) holding an aperture / eye
// (the watching agent), violet to cyan. Fixed colours: it reads on both themes.
export function LogoMark({ size = 28, className }) {
  const uid = useId().replace(/:/g, '')
  return (
    <svg
      className={className}
      width={size}
      height={size}
      viewBox="0 0 32 32"
      fill="none"
      aria-hidden="true"
      focusable="false"
    >
      <defs>
        <linearGradient id={`lg-${uid}`} x1="5" y1="2" x2="27" y2="30" gradientUnits="userSpaceOnUse">
          <stop offset="0" stopColor="#c3adff" />
          <stop offset="0.5" stopColor="#8b66ff" />
          <stop offset="1" stopColor="#25c3e0" />
        </linearGradient>
      </defs>
      <path
        d="M16 2.2 27.2 6.5v8.9c0 6.6-4.7 11.9-11.2 14.4C9.5 27.3 4.8 22 4.8 15.4V6.5L16 2.2Z"
        fill={`url(#lg-${uid})`}
      />
      <path d="M16 2.2 4.8 6.5v8.9c0 6.6 4.7 11.9 11.2 14.4V2.2Z" fill="#fff" opacity="0.14" />
      <path
        d="M9.2 15.7c1.9-3.3 4.1-4.9 6.8-4.9s4.9 1.6 6.8 4.9c-1.9 3.3-4.1 4.9-6.8 4.9s-4.9-1.6-6.8-4.9Z"
        fill="#0a0b14"
        opacity="0.94"
      />
      <circle cx="16" cy="15.7" r="2.7" fill="#5ee1f5" />
      <circle cx="16" cy="15.7" r="1" fill="#0a0b14" />
    </svg>
  )
}

export default function Logo({ size = 28 }) {
  return (
    <span className="logo">
      <LogoMark size={size} />
      <span className="logo-word">
        Sentinel
        <span className="logo-sub">Verification agent</span>
      </span>
    </span>
  )
}
