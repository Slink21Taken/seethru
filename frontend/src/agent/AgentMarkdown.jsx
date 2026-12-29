// Markdown for the agent's answer, with "[E1]" citations turned into chips that
// highlight the evidence row. Same safety rules as components/Prose.jsx: no raw
// HTML, only http(s) links, no remote images, tables scroll instead of overflowing.

import { Children, useMemo } from 'react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { splitEvidenceCites } from './agentModel'
import { safeHttpUrl, textDir } from '../components/format'
import '../components/prose.css'

const GFM = [[remarkGfm, { singleTilde: false }]] // as in Prose.jsx: one tilde means "about"

function withCites(children, known, onEvidence) {
  return Children.map(children, (child) => {
    if (typeof child !== 'string') return child
    return splitEvidenceCites(child, known).map((part, i) =>
      typeof part === 'string' ? (
        part
      ) : (
        <button
          key={`${i}-${part.cite}`}
          type="button"
          className="ag-cite"
          onClick={() => onEvidence(part.cite)}
          aria-label={`Show evidence ${part.cite}`}
          title={`Show evidence ${part.cite}`}
        >
          {part.cite}
        </button>
      ),
    )
  })
}

export default function AgentMarkdown({ markdown, known, onEvidence }) {
  const components = useMemo(() => {
    const wrap = (Tag, As = Tag) =>
      function Wrapped({ children }) {
        return <As>{withCites(children, known, onEvidence)}</As>
      }
    return {
      p: wrap('p'),
      li: wrap('li'),
      strong: wrap('strong'),
      em: wrap('em'),
      td: wrap('td'),
      th: wrap('th'),
      blockquote: wrap('blockquote'),
      h1: wrap('h1', 'h3'),
      h2: wrap('h2', 'h3'),
      h3: wrap('h3', 'h4'),
      h4: wrap('h4'),
      h5: wrap('h5', 'h4'),
      h6: wrap('h6', 'h4'),
      a({ href, children }) {
        const safe = safeHttpUrl(href)
        return safe ? (
          <a href={safe} target="_blank" rel="noopener noreferrer">
            {children}
          </a>
        ) : (
          <span>{children}</span>
        )
      },
      img: () => null,
      table({ children }) {
        return (
          <div className="prose-table" tabIndex={0} role="region" aria-label="Table, scrollable">
            <table>{children}</table>
          </div>
        )
      },
    }
  }, [known, onEvidence])

  return (
    <div className="prose ag-prose" dir={textDir(markdown)}>
      <ReactMarkdown remarkPlugins={GFM} components={components}>
        {String(markdown ?? '')}
      </ReactMarkdown>
    </div>
  )
}
