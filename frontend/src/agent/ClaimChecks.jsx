// Claim Check card: one row per claim, with the verdict Seethru's RULES set (the AI never sets one).
// Supported / Contradicted come only from direct sources (blockchain, the exchange's own market list, VARA's register);
// news alone can at most make a claim "Reported". Colour is never the only signal: every verdict has its own icon and words.

import StatusChip from '../components/StatusChip'

const CHIP = {
  supported: 'good',
  contradicted: 'flag',
  reported: 'info',
  insufficient: 'unavailable',
  unavailable: 'unavailable',
}

export default function ClaimChecks({ checks, known, onEvidence, words }) {
  if (!checks?.length) return null
  const labelOf = (c) => (words.dir === 'rtl' && c.labelAr) || c.label
  const counts = checks.reduce((m, c) => ({ ...m, [c.verdict]: (m[c.verdict] ?? 0) + 1 }), {})
  const tally = ['contradicted', 'supported', 'reported', 'insufficient', 'unavailable']
    .filter((v) => counts[v])
    .map((v) => `${labelOf(checks.find((c) => c.verdict === v)).toLowerCase()}: ${counts[v]}`)
    .join(', ')
  return (
    <section className="ag-checks" aria-label={words.claims}>
      <header className="ag-checks-head">
        <h3 className="ag-checks-title">{words.claims}</h3>
        {checks.length > 1 && <span className="ag-checks-tally tnum">{tally}</span>}
        <p className="ag-checks-note">{words.claimsNote}</p>
      </header>
      <ol className="ag-checks-list">
        {checks.map((c) => (
          <li key={c.id} className={`ag-check ag-check--${c.verdict}`}>
            <div className="ag-check-top">
              <StatusChip status={CHIP[c.verdict]} label={labelOf(c)} />
              <span className="ag-check-type">{words.claimTypes[c.type] ?? words.claims}</span>
            </div>
            <p className="ag-check-as" dir="auto">
              {c.checkedAs}
            </p>
            {c.text && c.text.toLowerCase() !== c.checkedAs.toLowerCase() && (
              <p className="ag-check-said" dir="auto">
                <span className="ag-check-said-label">{words.claimed}</span> “{c.text}”
              </p>
            )}
            {c.reasons.length > 0 && (
              <ul className="ag-check-reasons">
                {c.reasons.map((r) => (
                  <li key={r}>{r}</li>
                ))}
              </ul>
            )}
            {c.evidenceIds.length > 0 && (
              <span className="ag-claim-ev" role="group" aria-label={`Evidence for claim ${c.id}`}>
                {c.evidenceIds.map((id) =>
                  known.has(id) ? (
                    <button key={id} type="button" className="ag-ev" onClick={() => onEvidence(id)} aria-label={`Show evidence ${id}`}>
                      {id}
                    </button>
                  ) : null,
                )}
              </span>
            )}
          </li>
        ))}
      </ol>
    </section>
  )
}
