import { Tip } from './common'
import { TrustIcon } from './icons'
import { TRUST_META } from './newsModel'

/**
 * Corroboration badge. The level is carried by text AND icon shape (1/2/3
 * circles, dashed for single source) so it never relies on colour alone.
 * Wording is deliberately about coverage, never about truth.
 */
export default function TrustBadge({ level, count, copies = 0, note, align = 'end' }) {
  const meta = count === 0 ? { label: 'Reposts only', explain: 'Nobody Seethru counts as an outlet reports this.' } : TRUST_META[level] || TRUST_META.single_source
  const copyText = copies > 0 ? `${copies} ${copies === 1 ? 'copy' : 'copies'}` : ''
  const outletText = `${count} outlet${count === 1 ? '' : 's'}`
  const countText = count === 0 ? copyText : outletText + (copyText && ` + ${copyText}`)
  return (
    <Tip
      className={`nv-trust nv-trust--${level}`}
      align={align}
      tip={
        <>
          <strong className="nv-tip-title">
            {meta.label} · {countText}
          </strong>
          {note && <span className="nv-tip-body">{note}</span>}
          <span className="nv-tip-note">{meta.explain}</span>
        </>
      }
    >
      <TrustIcon level={level} />
      <span className="nv-trust-label">{meta.label}</span>
      <span className="nv-trust-count">{countText}</span>
    </Tip>
  )
}
