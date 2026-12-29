// The checked candidates. One token: its report. Several (a ticker is only a name, and anyone can reuse it): a lineup
// to compare them side by side, and the report of the one that is picked.

import { useState } from 'react'
import CandidateCard from './CandidateCard'
import CandidateSkeleton from './CandidateSkeleton'
import Rosette from './Rosette'
import Ruler from './Ruler'
import { candidateScore, chainLabel, displayName, isTokenCandidate, marketOf, symbolOf } from './candidate'
import { fmtUsdCompact, pluralize, truncateMiddle } from './format'
import { riskBand, riskTextVar, RISK_LABELS } from './riskBand'
import './report.css'

const keyOf = (c, i) => (c?.contract_address ? `${c.chain}:${c.contract_address}` : `row-${i}`)

function Lineup({ candidates, picked, onPick, expected, running }) {
  const symbols = new Set(candidates.map((c) => symbolOf(c, marketOf(c))?.toUpperCase()).filter(Boolean))
  const shared = symbols.size === 1 ? [...symbols][0] : null
  const total = Math.max(expected ?? 0, candidates.length)
  return (
    <section className="lineup" aria-label="Tokens checked">
      <h2 className="lineup-title">{shared ? `${total} different tokens call themselves ${shared}` : `${pluralize(total, 'token')} checked`}</h2>
      <p className="lineup-note">
        Each pattern is drawn from the contract address, which makes a different contract easy to spot. Compare the full address with
        the one the project publishes.
      </p>
      <ol className="lineup-rows">
        {candidates.map((c, i) => {
          const key = keyOf(c, i)
          const dex = marketOf(c)
          const score = candidateScore(c)
          const band = riskBand(score)
          return (
            <li key={key}>
              <button type="button" className="lineup-row" aria-pressed={picked === key} onClick={() => onPick(key)}>
                <Rosette seed={c.contract_address ?? key} size={56} />
                <span className="lineup-id">
                  <span className="lineup-name">{displayName(c, dex)}</span>
                  <span className="lineup-sub">
                    {chainLabel(c.chain)} <code>{truncateMiddle(c.contract_address, 6, 4)}</code>
                  </span>
                </span>
                <span className="lineup-fact">
                  <span className="lineup-k">Liquidity</span>
                  {fmtUsdCompact(dex?.liquidity_usd)}
                </span>
                <span className="lineup-fact">
                  <span className="lineup-k">24 hour volume</span>
                  {fmtUsdCompact(dex?.volume_h24)}
                </span>
                <span className="lineup-score">
                  <span style={{ color: riskTextVar(band) }}>{score == null ? 'No score' : `${score}, ${RISK_LABELS[band].toLowerCase()}`}</span>
                  <Ruler score={score} compact />
                </span>
              </button>
            </li>
          )
        })}
        {running && candidates.length < total && (
          <li className="lineup-waiting">Checking {pluralize(total - candidates.length, 'more token')}…</li>
        )}
      </ol>
    </section>
  )
}

export default function TokenResults({ candidates, pending, expected, running, seed }) {
  const [choice, setChoice] = useState(null)
  const keys = candidates.map(keyOf)
  const picked = keys.includes(choice) ? choice : keys[0]
  const many = candidates.every(isTokenCandidate) && Math.max(expected ?? 0, candidates.length) > 1

  if (candidates.length === 0) return pending > 0 ? <CandidateSkeleton seed={seed} /> : null

  if (many) {
    return (
      <div className="token-results">
        <Lineup candidates={candidates} picked={picked} onPick={setChoice} expected={expected} running={running} />
        {candidates.map((c, i) => (keys[i] === picked ? <CandidateCard key={keys[i]} candidate={c} /> : null))}
      </div>
    )
  }
  return (
    <div className="token-results">
      {candidates.map((c, i) => (
        <CandidateCard key={keys[i]} candidate={c} />
      ))}
    </div>
  )
}
