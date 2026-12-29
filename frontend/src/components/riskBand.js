// Shared risk-score -> band / label / colour logic. Every colour is a theme-aware CSS variable from tokens.css.
//
// Wording rule (product principle): a score is a count of risk SIGNALS, never
// a statement of safety. Nothing here says "safe".

// `from` and `to` are the first and last score in the band.
export const RISK_RANGES = [
  { band: 'low', from: 0, to: 15, short: 'Low' },
  { band: 'caution', from: 16, to: 35, short: 'Some caution' },
  { band: 'elevated', from: 36, to: 60, short: 'Elevated' },
  { band: 'high', from: 61, to: 85, short: 'High' },
  { band: 'severe', from: 86, to: 100, short: 'Severe' },
]

export function riskBand(score) {
  if (score == null) return 'unscored'
  return RISK_RANGES.find((r) => score <= r.to)?.band ?? 'severe'
}

export const RISK_LABELS = {
  unscored: null, // caller decides what to show (e.g. "News item")
  incomplete: 'Incomplete', // a low number that a missing answer could turn into a high one (verdict.py)
  low: 'Low risk signals',
  caution: 'Some caution',
  elevated: 'Elevated risk',
  high: 'High risk',
  severe: 'Severe risk',
}

/** The band to show for a scored token: the backend's verdict, or the plain band of the number for older payloads. */
export const bandOf = (score, value = score?.risk_score) => (value == null ? 'unscored' : (score?.verdict?.band ?? riskBand(value)))

// Theme-aware text colour for a band (AA on --surface-raised and on .lit in both themes).
export function riskTextVar(band) {
  return band && band !== 'unscored' && band !== 'incomplete' ? `var(--risk-${band}-fg)` : 'var(--text-tertiary)'
}
