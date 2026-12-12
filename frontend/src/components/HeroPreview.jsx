// Static, illustrative "what a result looks like" card for the empty state.
// Reuses the real gauge + chip components so it can never drift from the live
// UI. Decorative: hidden from assistive tech and clearly labelled as a sample.
import RiskScoreDisplay from './RiskScoreDisplay'
import StatusChip from './StatusChip'
import DataCompletenessIndicator from './DataCompletenessIndicator'
import { LogoMark } from './Logo'
import './query.css'

export default function HeroPreview() {
  return (
    <figure className="preview" aria-hidden="true">
      <div className="preview-card card">
        <header className="preview-head">
          <span className="cand-avatar">BO</span>
          <div className="preview-id">
            <span className="preview-name">
              Bonk <span className="cand-symbol">$BONK</span>
            </span>
            <span className="cand-chain">Solana</span>
          </div>
          <span className="preview-tag">Sample</span>
        </header>
        <div className="cand-verdict preview-verdict">
          <RiskScoreDisplay score={6} bucket="risk_scored" completeness="complete" showLabel={false} />
          <div className="cand-verdict-body">
            <p className="cand-verdict-title" style={{ color: 'var(--risk-low-fg)' }}>
              Low risk signals
            </p>
            <p className="cand-verdict-sub">One signal found in the data we could check.</p>
            <DataCompletenessIndicator completeness="complete" />
          </div>
        </div>
        <ul className="cand-checks">
          <li>
            <StatusChip status="good" label="Mint authority renounced" />
          </li>
          <li>
            <StatusChip status="good" label="Freeze authority renounced" />
          </li>
          <li>
            <StatusChip status="good" label="Liquidity $175K" />
          </li>
        </ul>
        <ul className="cand-sources">
          <li><span className="source-pill"><span className="source-pill-dot" />DexScreener</span></li>
          <li><span className="source-pill"><span className="source-pill-dot" />Helius</span></li>
        </ul>
      </div>
      <figcaption className="preview-caption">
        <LogoMark size={16} />
        Illustrative result. Live checks list every source they used.
      </figcaption>
    </figure>
  )
}
