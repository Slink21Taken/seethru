// The lit sheet at the top of a token report: which contract this is, what the verdict is, and what the score is made
// of. Presentational only: CandidateCard feeds it live results, the home page feeds it one invented example.

import { useState } from 'react'
import Icon from './Icon'
import Rosette from './Rosette'
import Ruler from './Ruler'
import { riskTextVar } from './riskBand'
import './report.css'

/** A contract address in groups of four, like the serial number on a banknote. Selecting it still copies it unbroken. */
export function Serial({ address }) {
  const groups = String(address).match(/^0x|.{1,4}/g) ?? []
  return (
    <code className="serial" title={address}>
      {groups.map((g, i) => (
        <span key={i}>{g}</span>
      ))}
    </code>
  )
}

function CopyAddress({ address }) {
  const [copied, setCopied] = useState(false)
  const copy = async () => {
    try {
      await navigator.clipboard?.writeText(address)
      setCopied(true)
      setTimeout(() => setCopied(false), 1600)
    } catch {
      /* clipboard unavailable (insecure context): the address stays selectable */
    }
  }
  return (
    <>
      <button type="button" className="sheet-tool" onClick={copy}>
        <Icon name={copied ? 'check' : 'copy'} size={15} />
        {copied ? 'Copied' : 'Copy address'}
      </button>
      <span className="sr-only" role="status">
        {copied ? 'Contract address copied to clipboard' : ''}
      </span>
    </>
  )
}

export default function ReportSheet({
  titleId,
  as: Heading = 'h3',
  name,
  symbol,
  chain,
  address,
  seed = address,
  link,
  tools,
  verdict,
  score,
  segments,
  active,
  onActive,
  children,
}) {
  return (
    <header className="sheet lit">
      <div className="sheet-top">
        {seed && <Rosette seed={seed} size={220} className="sheet-rosette" draw />}
        <div className="sheet-id">
          <Heading className="sheet-name" id={titleId}>
            {name}
            {symbol && <span className="sheet-symbol"> ${symbol}</span>}
          </Heading>
          {chain && <p className="sheet-chain">{chain}</p>}
          {address && <Serial address={address} />}
          <div className="sheet-tools">
            {address && <CopyAddress address={address} />}
            {link && (
              <a className="sheet-tool" href={link.href} target="_blank" rel="noopener noreferrer">
                <Icon name="external" size={15} />
                {link.label}
                <span className="sr-only"> (opens in a new tab)</span>
              </a>
            )}
            {tools}
          </div>
        </div>
        <div className="sheet-verdict">
          {score != null && (
            <p className="sheet-score">
              {score}
              <span className="sheet-of">/100</span>
            </p>
          )}
          <p className="sheet-band" style={{ color: riskTextVar(verdict.band) }}>
            {verdict.title}
          </p>
        </div>
      </div>
      <Ruler score={score} segments={segments} active={active} onActive={onActive} />
      <div className="sheet-foot">
        <p>{verdict.sub}</p>
        {children}
      </div>
    </header>
  )
}
