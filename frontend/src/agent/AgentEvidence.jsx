// The evidence the run collected: every fact the answer is allowed to cite,
// with its source and (http/https only) link. Rows are highlighted when an
// evidence chip anywhere in the UI is activated.

import { useId } from 'react'
import Icon from '../components/Icon'
import { evidenceDomId, evidenceKindLabel } from './agentModel'
import { hostOf } from '../components/format'

function EvidenceRow({ item, refs, words }) {
  const claims = refs?.claims?.length ?? 0
  return (
    <li className="ag-evrow" id={evidenceDomId(item.id)} tabIndex={-1}>
      <span className="ag-eid">{item.id}</span>
      <div className="ag-evrow-body">
        <div className="ag-evrow-meta">
          <span className="ag-kind">{evidenceKindLabel(item.kind)}</span>
          {item.source && <span className="ag-src">{item.source}</span>}
          {claims > 0 && <span className="ag-cited">{words.citedBy(claims)}</span>}
        </div>
        {item.text && <p className="ag-evrow-text">{item.text}</p>}
        {item.url && (
          <a className="ag-evlink" href={item.url} target="_blank" rel="noopener noreferrer">
            {/(^|\.)news\.google\.com$/.test(hostOf(item.url)) ? words.open : hostOf(item.url) || words.open}
            <Icon name="external" size={12} />
            <span className="sr-only"> (opens in a new tab)</span>
          </a>
        )}
      </div>
    </li>
  )
}

export default function AgentEvidence({ evidence, refs, open, onToggle, words }) {
  const listId = useId()
  if (evidence.length === 0) return null
  return (
    <section className="ag-evidence card" dir={words.dir} aria-label={words.evidence}>
      <button type="button" className="ag-evidence-head" aria-expanded={open} aria-controls={listId} onClick={() => onToggle(!open)}>
        <span className="ag-evidence-title">{words.evidence}</span>
        <span className="ag-count tnum">{evidence.length}</span>
        <span className="ag-evidence-hint">{words.evidenceHint}</span>
        <Icon name="chevron-down" size={16} className="ag-chev" />
      </button>
      <ul className="ag-evlist" id={listId} hidden={!open} aria-label={words.evidence} dir="ltr">
        {evidence.map((e) => (
          <EvidenceRow key={e.id} item={e} refs={refs[e.id]} words={words} />
        ))}
      </ul>
    </section>
  )
}
