// Coins. Real tokens carry their own logo (public/coins, see LICENSE.txt there); Orbyx is the invented token of the home page.

import Rosette from '../components/Rosette'
import './coin.css'

const RIM = { btc: '#a85c06', eth: '#3a3f66', sol: '#2b2b45', pepe: '#2c6a33', shib: '#a34c0b', usdc: '#083a87', orbyx: '#3a1fa0' }

export function Face({ id }) {
  if (id !== 'orbyx') return <img src={`/coins/${id}.svg`} alt="" draggable="false" loading="lazy" />
  return (
    <svg viewBox="0 0 100 100" aria-hidden="true" focusable="false">
      <rect width="100" height="100" fill="#6d45ee" />
      <circle cx="50" cy="50" r="19" fill="#fff" />
      <ellipse cx="50" cy="50" rx="37" ry="11" fill="none" stroke="#fff" strokeWidth="5" transform="rotate(-24 50 50)" />
      <path d="M31.6 45.2a19 19 0 0 1 36.8 0" fill="#fff" />
    </svg>
  )
}

/** A flat coin, for rolling along a line. */
export default function Coin({ id, className = '' }) {
  return (
    <span className={`coin ${className}`} style={{ '--rim': RIM[id] }}>
      <Face id={id} />
    </span>
  )
}

const EDGE = [-4, -3, -2, -1, 0, 1, 2, 3, 4]

/** A coin with thickness and two sides: the logo in front, the pattern of the contract address on the back. */
export function TurningCoin({ id, seed }) {
  return (
    <span className="coin3d" style={{ '--rim': RIM[id] }}>
      {EDGE.map((z) => (
        <span key={z} className="coin3d-edge" style={{ '--z': z }} />
      ))}
      <Coin id={id} className="coin3d-front" />
      <span className="coin coin3d-back lit">
        <Rosette seed={seed} size={200} />
      </span>
    </span>
  )
}
