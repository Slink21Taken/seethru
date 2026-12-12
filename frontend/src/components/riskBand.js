// Shared risk-score -> band / label / colour logic.
//
// Bands drive the TEXT label and tint (theme-aware CSS variables from
// tokens.css). The gauge FILL uses a continuous colour interpolated from the
// exact score, because bands and a smooth scale are two different jobs.
//
// Wording rule (product principle): a score is a count of risk SIGNALS, never
// a statement of safety. Nothing here says "safe".

export function riskBand(score) {
  if (score == null) return 'unscored'
  if (score <= 15) return 'low'
  if (score <= 35) return 'caution'
  if (score <= 60) return 'elevated'
  if (score <= 85) return 'high'
  return 'severe'
}

export const RISK_LABELS = {
  unscored: null, // caller decides what to show (e.g. "News item")
  low: 'Low risk signals',
  caution: 'Some caution',
  elevated: 'Elevated risk',
  high: 'High risk',
  severe: 'Severe risk',
}

// Class names kept from the previous design pass (text colour per band).
export const RISK_LABEL_CLASSES = {
  low: 'risk-label-low',
  caution: 'risk-label-caution',
  elevated: 'risk-label-elevated',
  high: 'risk-label-high',
  severe: 'risk-label-severe',
}

// Hex stops mirror --risk-* in tokens.css (dark theme values; they read on
// both themes because the gauge track is always a neutral surface).
const COLOR_STOPS = [
  { at: 0, hex: '#3ddc97' },
  { at: 30, hex: '#f5b93a' },
  { at: 55, hex: '#ff8f3d' },
  { at: 80, hex: '#ff6b57' },
  { at: 100, hex: '#ff4d6d' },
]

function hexToRgb(hex) {
  const n = parseInt(hex.slice(1), 16)
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255]
}

function rgbToHex([r, g, b]) {
  return '#' + [r, g, b].map((v) => Math.round(v).toString(16).padStart(2, '0')).join('')
}

export function riskColor(score) {
  if (score == null) return 'var(--text-tertiary)'
  const clamped = Math.max(0, Math.min(100, score))

  let lower = COLOR_STOPS[0]
  let upper = COLOR_STOPS[COLOR_STOPS.length - 1]
  for (let i = 0; i < COLOR_STOPS.length - 1; i++) {
    if (clamped >= COLOR_STOPS[i].at && clamped <= COLOR_STOPS[i + 1].at) {
      lower = COLOR_STOPS[i]
      upper = COLOR_STOPS[i + 1]
      break
    }
  }

  const span = upper.at - lower.at
  const t = span === 0 ? 0 : (clamped - lower.at) / span
  const [r1, g1, b1] = hexToRgb(lower.hex)
  const [r2, g2, b2] = hexToRgb(upper.hex)
  return rgbToHex([r1 + (r2 - r1) * t, g1 + (g2 - g1) * t, b1 + (b2 - b1) * t])
}

// Theme-aware text colour for a band (AA on --surface-raised in both themes).
export function riskTextVar(band) {
  return band && band !== 'unscored' ? `var(--risk-${band}-fg)` : 'var(--text-tertiary)'
}

export function riskTintVar(band) {
  return band && band !== 'unscored' ? `var(--risk-${band}-bg)` : 'var(--neutral-bg)'
}
