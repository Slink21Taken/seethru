import { Tip } from './common'
import { TrustIcon } from './icons'
import { TRUST_META } from './newsModel'

/**
 * Corroboration badge. The level is carried by text AND icon shape (1/2/3
 * circles, dashed for single source) so it never relies on colour alone.
 * Wording is deliberately about coverage, never about truth.
 */
export default function TrustBadge({ level, count, note, align = 'end' }) {
  const meta = TRUST_META[level] || TRUST_META.single_source
  const countText = `${count} outlet${count === 1 ? '' : 's'}`
  return (
    <Tip
      className={`nv-trust nv-trust--${level}`}
      align={align}
      tip={
        <>
          <strong className="nv-tip-title">
            {meta.label} · {countText}
          </strong>
          <span className="nv-tip-body">{meta.explain}</span>
          {note && <span className="nv-tip-note">Backend note: {note}</span>}
        </>
      }
    >
      <TrustIcon level={level} />
      <span className="nv-trust-label">{meta.label}</span>
      <span className="nv-trust-count">{countText}</span>
    </Tip>
  )
}
