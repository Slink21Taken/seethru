// Sentinel brand mark: a faceted shield (verification) holding an aperture / eye
// (the watching agent). Flat fills, no gradient. Fixed colours: it reads on both themes.
export function LogoMark({ size = 28, className }) {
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
      <path
        d="M16 2.2 27.2 6.5v8.9c0 6.6-4.7 11.9-11.2 14.4C9.5 27.3 4.8 22 4.8 15.4V6.5L16 2.2Z"
        fill="#8b66ff"
      />
      <path d="M16 2.2 4.8 6.5v8.9c0 6.6 4.7 11.9 11.2 14.4V2.2Z" fill="#fff" opacity="0.12" />
      <path
        d="M9.2 15.7c1.9-3.3 4.1-4.9 6.8-4.9s4.9 1.6 6.8 4.9c-1.9 3.3-4.1 4.9-6.8 4.9s-4.9-1.6-6.8-4.9Z"
        fill="#0a0b14"
        opacity="0.94"
      />
      <circle cx="16" cy="15.7" r="2.7" fill="#eeeffa" />
      <circle cx="16" cy="15.7" r="1" fill="#0a0b14" />
    </svg>
  )
}

export default function Logo({ size = 28 }) {
  return (
    <span className="logo">
      <LogoMark size={size} />
      <span className="logo-word">Sentinel</span>
    </span>
  )
}
