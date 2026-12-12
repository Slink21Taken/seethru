// Static sidebar panels explaining what Sentinel actually does. Not navigation:
// they fill the sidebar with the real pitch and the real data sources.
import Icon from './Icon'

const PIPELINE_STEPS = [
  { icon: 'globe', label: 'Aggregate', detail: '20+ outlets, clustered into stories' },
  { icon: 'layers', label: 'Cross-check', detail: 'Every story lists its outlets' },
  { icon: 'shield-check', label: 'Verify on-chain', detail: 'Liquidity, authorities, history' },
  { icon: 'gauge', label: 'Score', detail: 'Rule-based, no LLM in the number' },
]

// Only sources the pipeline really calls (Helius also serves the creator-history check; Solscan is not used).
const SOURCES = ['DexScreener', 'Helius', 'GoPlus', 'Birdeye']

export function PipelinePanel() {
  return (
    <section className="sidebar-panel" aria-labelledby="how-it-works">
      <h2 className="sidebar-panel-title" id="how-it-works">
        How it works
      </h2>
      <ol className="sidebar-pipeline">
        {PIPELINE_STEPS.map((step) => (
          <li className="sidebar-pipeline-step" key={step.label}>
            <span className="sidebar-pipeline-icon">
              <Icon name={step.icon} size={14} />
            </span>
            <span className="sidebar-pipeline-text">
              <span className="sidebar-pipeline-label">{step.label}</span>
              <span className="sidebar-pipeline-detail">{step.detail}</span>
            </span>
          </li>
        ))}
      </ol>
    </section>
  )
}

export function SourcesPanel() {
  return (
    <section className="sidebar-panel" aria-labelledby="data-sources">
      <h2 className="sidebar-panel-title" id="data-sources">
        Data sources
      </h2>
      <ul className="sidebar-sources">
        <li className="sidebar-source-badge sidebar-source-badge--accent">20+ news outlets</li>
        {SOURCES.map((s) => (
          <li className="sidebar-source-badge" key={s}>
            {s}
          </li>
        ))}
      </ul>
    </section>
  )
}
