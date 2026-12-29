import { useMemo } from 'react'
import { rosetteBands } from './guilloche'
import './report.css'

/** The engraved pattern for one contract address (see guilloche.js). Decorative for assistive tech: the address is read out instead. */
export default function Rosette({ seed, size = 48, className = '', draw = false }) {
  const fine = size > 90
  const bands = useMemo(() => rosetteBands(seed, fine), [seed, fine])
  return (
    <svg
      className={`rosette ${draw ? 'rosette--draw' : ''} ${className}`}
      width={size}
      height={size}
      viewBox="0 0 200 200"
      fill="none"
      strokeWidth={fine ? 0.7 : 1.7}
      aria-hidden="true"
      focusable="false"
    >
      {bands.map((b, i) => (
        <path key={i} d={b.d} stroke={`var(--ink-${b.ink})`} pathLength="1" />
      ))}
    </svg>
  )
}
