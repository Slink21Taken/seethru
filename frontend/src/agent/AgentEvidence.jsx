// The evidence the run collected: every fact the answer is allowed to cite,
// with its source and (http/https only) link. Rows are highlighted when an
// evidence chip anywhere in the UI is activated.

import { useId } from 'react'
import AgentIcon from './AgentIcon'
import Icon from '../components/Icon'
import { evidenceDomId, evidenceKindLabel } from './agentModel'
import { hostOf } from '../components/format'

function EvidenceRow({ item, refs }) {
  const claims = refs?.claims?.length ?? 0
  return (
    <li className="ag-evrow" id={evidenceDomId(item.id)} tabIndex={-1}>
      <span className="ag-eid">{item.id}</span>
      <div className="ag-evrow-body">
        <div className="ag-evrow-meta">
          <span className="ag-kind">{evidenceKindLabel(item.kind)}</span>
          {item.source && <span className="ag-src">{item.source}</span>}
          {claims > 0 && <span className="ag-cited">cited by {claims} {claims === 1 ? 'claim' : 'claims'}</span>}
        </div>
        {item.text && <p className="ag-evrow-text">{item.text}</p>}
        {item.facts.length > 0 && (
          <ul className="ag-facts" aria-label="Facts extracted by code">
            {item.facts.map((f) => (
              <li key={f.key} className="ag-fact">
                <span className="ag-fact-k">{f.key}</span>
                <span className="ag-fact-v tnum">{f.value}</span>
              </li>
            ))}
          </ul>
        )}
        {item.url && (
          <a className="ag-evlink" href={item.url} target="_blank" rel="noopener noreferrer">
            {hostOf(item.url) || 'Open source'}
            <Icon name="external" size={12} />
            <span className="sr-only"> (opens in a new tab)</span>
          </a>
        )}
      </div>
    </li>
  )
}

export default function AgentEvidence({ evidence, refs, open, onToggle }) {
  const listId = useId()
  if (evidence.length === 0) return null
  return (
    <section className="ag-evidence card" aria-label="Evidence">
      <button type="button" className="ag-evidence-head" aria-expanded={open} aria-controls={listId} onClick={() => onToggle(!open)}>
        <AgentIcon name="database" size={16} />
        <span className="ag-evidence-title">Evidence</span>
        <span className="ag-count tnum">{evidence.length}</span>
        <span className="ag-evidence-hint">What the answer is allowed to cite</span>
        <Icon name="chevron-down" size={16} className="ag-chev" />
      </button>
      <ul className="ag-evlist" id={listId} hidden={!open} aria-label="Evidence list">
        {evidence.map((e) => (
          <EvidenceRow key={e.id} item={e} refs={refs[e.id]} />
        ))}
      </ul>
    </section>
  )
}
