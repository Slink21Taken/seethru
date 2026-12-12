// Markdown renderer with Sentinel typography. Use anywhere LLM / backend
// markdown is shown (answers, briefing summaries). Links open in a new tab and
// only http(s) hrefs are rendered as links; tables scroll instead of
// overflowing the layout.

import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { safeHttpUrl, textDir } from './format'
import './prose.css'

const COMPONENTS = {
  a({ href, children }) {
    const safe = safeHttpUrl(href)
    if (!safe) return <span>{children}</span>
    return (
      <a href={safe} target="_blank" rel="noopener noreferrer">
        {children}
      </a>
    )
  },
  table({ children }) {
    return (
      <div className="prose-table" tabIndex={0} role="region" aria-label="Table, scrollable">
        <table>{children}</table>
      </div>
    )
  },
}

export default function Prose({ children, className = '' }) {
  return (
    <div className={`prose ${className}`.trim()} dir={textDir(children)}>
      <ReactMarkdown remarkPlugins={[remarkGfm]} components={COMPONENTS}>
        {String(children ?? '')}
      </ReactMarkdown>
    </div>
  )
}
