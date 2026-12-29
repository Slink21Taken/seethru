// How much of the report is answered, as a shape (filled / half / empty circle) and a count.
// Deliberately a neutral blue-grey, so it can never be mistaken for a risk level.
//
// questions: { answered, total } from the backend (verdict.py), or null for payloads without them
// completeness: 'complete' | 'partial' | 'none', the fallback when there is no count

const LABELS = {
  complete: 'Every source answered',
  partial: 'Some answers are missing',
  none: 'No source had an answer',
}

function Icon({ level }) {
  const common = {
    className: 'completeness-badge-icon',
    viewBox: '0 0 24 24',
    'aria-hidden': true,
    focusable: 'false',
  }
  if (level === 'complete') {
    return (
      <svg {...common} fill="currentColor">
        <circle cx="12" cy="12" r="10" />
      </svg>
    )
  }
  if (level === 'partial') {
    return (
      <svg {...common} fill="none" stroke="currentColor" strokeWidth="2.5">
        <path d="M12 2a10 10 0 0 1 0 20z" fill="currentColor" stroke="none" />
        <circle cx="12" cy="12" r="9" />
      </svg>
    )
  }
  return (
    <svg {...common} fill="none" stroke="currentColor" strokeWidth="2.5">
      <circle cx="12" cy="12" r="9" />
    </svg>
  )
}

export default function DataCompletenessIndicator({ completeness, questions }) {
  const counted = questions?.total > 0
  if (!counted && !completeness) return null
  const level = counted
    ? questions.answered === questions.total ? 'complete' : questions.answered === 0 ? 'none' : 'partial'
    : LABELS[completeness] ? completeness : 'none'

  return (
    <span className="completeness-badge">
      <Icon level={level} />
      {counted ? `${questions.answered} of ${questions.total} questions answered` : LABELS[level]}
    </span>
  )
}
