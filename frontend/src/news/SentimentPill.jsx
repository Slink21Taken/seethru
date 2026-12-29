import { ArrowDownIcon, ArrowUpIcon, DashIcon } from './icons'

const META = {
  bullish: { label: 'Bullish', Icon: ArrowUpIcon },
  bearish: { label: 'Bearish', Icon: ArrowDownIcon },
  neutral: { label: 'Neutral', Icon: DashIcon },
}

/** Sentiment of the coverage (automated). Label + arrow, so it is not colour-only. A guess the backend is unsure of is not shown. */
export default function SentimentPill({ sentiment }) {
  if (!sentiment.confident) return null
  const meta = META[sentiment.label] || META.neutral
  const score = sentiment.score == null ? '' : ` (score ${sentiment.score > 0 ? '+' : ''}${sentiment.score.toFixed(2)})`
  return (
    <span
      className={`nv-sentiment nv-sentiment--${sentiment.label}`}
      title={`Automated sentiment of the coverage${score}. Not a recommendation.`}
    >
      <meta.Icon width={12} height={12} />
      {meta.label}
    </span>
  )
}
