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

const TYPE_LABEL = {
  exchange_listing: 'Exchange listing',
  liquidity_locked: 'Liquidity lock',
  ownership_renounced: 'Ownership',
  sellable: 'Can it be sold',
  news_event: 'News',
  uae_licence: 'VARA licence',
}

function arabicText(text) {
  const t = String(text ?? '').replace(/https?:\/\/\S+|0x[0-9a-fA-F]+|\$\w+|\b[A-Z][A-Z0-9]{1,11}\b/g, ' ')
  const ar = (t.match(/[ؠ-يٱ-ۓ]/g) || []).length
  return ar >= 2 && ar > (t.match(/[A-Za-z]/g) || []).length
}

export default function ClaimChecks({ checks, known, onEvidence, query }) {
  if (!checks?.length) return null
  const arabic = arabicText(query)
  const counts = checks.reduce((m, c) => ({ ...m, [c.verdict]: (m[c.verdict] ?? 0) + 1 }), {})
  const tally = ['contradicted', 'supported', 'reported', 'insufficient', 'unavailable']
    .filter((v) => counts[v])
    .map((v) => `${counts[v]} ${checks.find((c) => c.verdict === v).label.toLowerCase()}`)
    .join(' · ')
  return (
    <section className="ag-checks" aria-label="Claim checks">
      <header className="ag-checks-head">
        <h3 className="ag-checks-title">{arabic ? 'فحص الادعاءات' : 'Claim check'}</h3>
        <span className="ag-checks-tally tnum">{tally}</span>
        <p className="ag-checks-note">
          Verdicts are set by Seethru’s fixed rules from direct sources, not by the AI. “Reported” means news carries it; it is not proof.
        </p>
      </header>
      <ol className="ag-checks-list">
        {checks.map((c) => (
          <li key={c.id} className={`ag-check ag-check--${c.verdict}`}>
            <div className="ag-check-top">
              <StatusChip status={CHIP[c.verdict]} label={arabic && c.labelAr ? c.labelAr : c.label} />
              <span className="ag-check-type">{TYPE_LABEL[c.type] ?? 'Claim'}</span>
            </div>
            <p className="ag-check-as" dir="auto">
              {c.checkedAs}
            </p>
            {c.text && c.text.toLowerCase() !== c.checkedAs.toLowerCase() && (
              <p className="ag-check-said" dir="auto">
                <span className="ag-check-said-label">Claimed:</span> “{c.text}”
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
