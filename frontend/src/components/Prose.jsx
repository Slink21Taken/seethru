// Markdown renderer with Seethru typography. Use anywhere LLM / backend
// markdown is shown (answers, briefing summaries). Links open in a new tab and
// only http(s) hrefs are rendered as links; tables scroll instead of
// overflowing the layout.

import { Children, Fragment } from 'react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { safeHttpUrl, textDir } from './format'
import './prose.css'

// Models put "<br>" inside table cells (a GFM cell cannot hold a newline). Raw HTML stays off, so the tag would show as
// text: turn it into a real line break inside cells only, without ever rendering HTML.
const BR = /<br\s*\/?>/i

function withBreaks(children) {
  return Children.map(children, (child) => {
    if (typeof child !== 'string' || !BR.test(child)) return child
    return child.split(new RegExp(BR.source, 'gi')).map((part, i) => (
      <Fragment key={i}>
        {i > 0 && <br />}
        {part}
      </Fragment>
    ))
  })
}

// One tilde means "about" here ("~$73.8 M ... ~$105 M"); with GitHub's default the text between two of them was crossed out.
const GFM = [[remarkGfm, { singleTilde: false }]]

const COMPONENTS = {
  td({ children, style }) {
    return <td style={style}>{withBreaks(children)}</td>
  },
  th({ children, style }) {
    return <th style={style}>{withBreaks(children)}</th>
  },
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

// Models separate numbers and units with a narrow no-break space, which Geist draws almost without width.
export default function Prose({ children, className = '' }) {
  return (
    <div className={`prose ${className}`.trim()} dir={textDir(children)}>
      <ReactMarkdown remarkPlugins={GFM} components={COMPONENTS}>
        {String(children ?? '').replace(/\u202f/g, '\u00a0')}
      </ReactMarkdown>
    </div>
  )
}
