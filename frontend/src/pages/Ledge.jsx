// The line between two sections, used as a ledge: coins roll along it as the page scrolls and come to rest upright.
// Each turns exactly as far as it travels.

import { useRef } from 'react'
import Coin from './Coin'
import NewsPage from './NewsPage'
import { useScene } from './useScene'

/**
 * items: [{ id | page, size, at, run, wide }] - size in px, `at` where it stops (% of the width), `run` px travelled (negative: from
 * the right), `wide` to leave it out on phones.
 */
export default function Ledge({ items, children }) {
  const ref = useRef(null)
  useScene(ref, 1.05, 0.62)
  return (
    <div ref={ref} className="ledge" aria-hidden="true">
      <div className="ledge-run">
        {items.map(({ id, page, size, at, run, wide }) => (
          <span
            key={`${id ?? page}-${at}`}
            className={`ledge-item ${page ? 'ledge-item--page' : ''} ${wide ? 'ledge-item--wide' : ''}`}
            style={{ '--size': size, '--at': `${at}%`, '--run': run }}
          >
            {page ? <NewsPage kind={page} /> : <Coin id={id} />}
          </span>
        ))}
        {children}
      </div>
    </div>
  )
}
