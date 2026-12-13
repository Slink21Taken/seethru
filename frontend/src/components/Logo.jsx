// Seethru brand mark: a lens with an open eye through it (seeing through the hype).
// Flat fills, no gradient. Fixed colours: it reads on both themes.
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
      <circle cx="16" cy="16" r="13.5" fill="#8b66ff" />
      <path d="M16 2.5a13.5 13.5 0 0 0 0 27V2.5Z" fill="#fff" opacity="0.12" />
      <path
        d="M9.2 16c1.9-3.3 4.1-4.9 6.8-4.9s4.9 1.6 6.8 4.9c-1.9 3.3-4.1 4.9-6.8 4.9s-4.9-1.6-6.8-4.9Z"
        fill="#0a0b14"
        opacity="0.94"
      />
      <circle cx="16" cy="16" r="2.7" fill="#eeeffa" />
      <circle cx="16" cy="16" r="1" fill="#0a0b14" />
    </svg>
  )
}

export default function Logo({ size = 28 }) {
  return (
    <span className="logo">
      <LogoMark size={size} />
      <span className="logo-word">Seethru</span>
    </span>
  )
}
