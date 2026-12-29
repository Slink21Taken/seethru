// The checked candidates. One token: its report. Several (a ticker is only a name, and anyone can reuse it): a lineup
// to compare them side by side, and the report of the one that is picked.

import { useEffect, useMemo, useState } from 'react'
import CandidateCard from './CandidateCard'
import CandidateSkeleton from './CandidateSkeleton'
import Develop from './Develop'
import Rosette from './Rosette'
import Ruler from './Ruler'
import { candidateScore, chainLabel, displayName, isTokenCandidate, marketOf, symbolOf } from './candidate'
import { fmtUsdCompact, pluralize, truncateMiddle } from './format'
import { bandOf, riskTextVar, RISK_LABELS } from './riskBand'
import './report.css'

const keyOf = (c, i) => (c?.contract_address ? `${c.chain}:${c.contract_address}` : `row-${i}`)

function Lineup({ slots, picked, onPick }) {
  const candidates = slots.filter(Boolean)
  const symbols = new Set(candidates.map((c) => symbolOf(c, marketOf(c))?.toUpperCase()).filter(Boolean))
  const shared = symbols.size === 1 ? [...symbols][0] : null
  const total = slots.length
  const left = total - candidates.length
  return (
    <section className="lineup" aria-label="Tokens checked">
      <h2 className="lineup-title">{shared ? `${total} different tokens call themselves ${shared}` : `${pluralize(total, 'token')} checked`}</h2>
      <p className="lineup-note">
        Each pattern is drawn from the contract address, which makes a different contract easy to spot. Compare the full address with
        the one the project publishes.
      </p>
      <ol className="lineup-rows">
        {slots.map((c, i) => {
          if (!c) return <WaitingRow key={`waiting-${i}`} />
          const key = keyOf(c, i)
          const dex = marketOf(c)
          const score = candidateScore(c)
          const band = bandOf(c.score, score)
          return (
            <li key={key}>
              <button type="button" className="lineup-row" aria-pressed={picked === i} onClick={() => onPick(key)}>
                <Rosette seed={c.contract_address ?? key} size={56} />
                <span className="lineup-id">
                  <span className="lineup-name">{displayName(c, dex)}</span>
                  <span className="lineup-sub">
                    {chainLabel(c.chain, c.contract_address)} <code>{truncateMiddle(c.contract_address, 6, 4)}</code>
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
                  <Ruler score={score} band={band} compact />
                </span>
              </button>
            </li>
          )
        })}
      </ol>
      {left > 0 && <p className="sr-only">Checking {pluralize(left, 'more token')}…</p>}
    </section>
  )
}

/** A token still being checked. It already has its place, so nothing moves when it arrives. */
function WaitingRow() {
  return (
    <li className="lineup-row lineup-row--waiting" aria-hidden="true">
      <span className="skeleton lineup-blank" />
      <span className="lineup-id">
        <span className="skeleton" style={{ width: 120, height: 16 }} />
        <span className="skeleton" style={{ width: 170, height: 14, marginTop: 10 }} />
      </span>
    </li>
  )
}

/** `slots`: the tokens in ranked order, null for the ones still being checked. */
export default function TokenResults({ slots, running, seed, onRecheck, onShown }) {
  const [choice, setChoice] = useState(null)
  const candidates = slots.filter(Boolean)
  const ready = candidates.length > 0
  const many = ready && slots.length > 1 && candidates.every(isTokenCandidate)
  // Until someone picks another, the report is the top-ranked token's, even if a lesser one is checked sooner.
  const picked = Math.max(0, slots.findIndex((c, i) => c && keyOf(c, i) === choice))
  const known = Boolean(seed) && !many
  const beside = useMemo(() => new Set(slots.map((c) => c?.contract_address).filter(Boolean)), [slots])

  // The address bar names the report on the screen, so that it can be copied, reloaded and shared (App.jsx).
  const shown = slots[many ? picked : 0]
  useEffect(() => {
    if (!running && shown?.contract_address && isTokenCandidate(shown)) onShown?.({ chain: shown.chain, address: shown.contract_address })
  }, [running, shown, onShown])

  if (!ready && !running) return null
  return (
    <Develop ready={ready} placeholder={<CandidateSkeleton seed={seed} />} lead={many ? undefined : '.sheet'}>
      <div className={`token-results ${known ? 'token-results--known' : ''}`}>
        {many ? (
          <>
            <Lineup slots={slots} picked={picked} onPick={setChoice} />
            <Develop key={picked} ready={Boolean(slots[picked])} placeholder={<CandidateSkeleton />} lead=".sheet">
              {slots[picked] && <CandidateCard candidate={slots[picked]} settled={!running} onRecheck={onRecheck} beside={beside} />}
            </Develop>
          </>
        ) : (
          slots.map((c, i) => c && <CandidateCard key={keyOf(c, i)} candidate={c} settled={!running} onRecheck={onRecheck} />)
        )}
      </div>
    </Develop>
  )
}
