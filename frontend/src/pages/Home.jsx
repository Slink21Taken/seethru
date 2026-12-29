import { useId, useRef, useState } from 'react'
import Findings from '../components/Findings'
import Icon from '../components/Icon'
import ReportSheet from '../components/ReportSheet'
import Rosette from '../components/Rosette'
import { chainLabel } from '../components/candidate'
import { detectInput } from '../components/detect'
import { truncateMiddle } from '../components/format'
import { riskBand, RISK_LABELS } from '../components/riskBand'
import { hrefOf } from '../shell/routes'
import { useWatch } from '../watch/watchStore'
import Coin, { TurningCoin } from './Coin'
import HypeLens from './HypeLens'
import Ledge from './Ledge'
import NewsPage from './NewsPage'
import Skyline from './Skyline'
import { useScene } from './useScene'
import './home.css'

const MAX_QUERY_CHARS = 500 // safety.MAX_QUERY_CHARS on the backend

// Real contracts whose name is "Pepe" and whose ticker is PEPE (DexScreener search, 29 December 2026). `listed`: CoinGecko
// names this contract as Pepe on that chain (read the same day). The report of each says which it is, from a live lookup.
const PEPES = [
  { chain: 'ethereum', address: '0x6982508145454Ce325dDbE47a25d4ec3d2311933', listed: true },
  { chain: 'solana', address: 'FapHHLT2Log3nX1RQynuYbTWPx5kwxswaJuYLxiwy8ir' },
  { chain: 'bsc', address: '0x25d887Ce7a35172C62FeBFD67a1856F20FaEbB00', listed: true },
  { chain: 'arbitrum', address: '0xDEE46BE9D0b207e5d88D2Efd84a045E725A242F7' },
  { chain: 'solana', address: 'PEPEqnuuCDbBC89p1u9vpnP1KQ2oj1xTcQBsjt9X55m', listed: true },
]

// The hero's invented token, as its report would look. The points are the real weights from score.py: 40 for failed
// sales, lifted to the floor of 90 that applies when holders cannot sell, 30 for a held mint authority, 15 for the pool.
const SAMPLE_ROWS = [
  {
    id: 'sell',
    q: 'Can holders sell it?',
    status: 'flag',
    answer: 'Holders may be unable to sell',
    notes: ['1 of 6 sampled holders can sell today.', 'When holders can’t sell, the score never goes below 90.'],
    source: 'Seethru sell test',
    points: 45,
  },
  { id: 'mint', q: 'Can more be minted?', status: 'bad', answer: 'Yes, the mint authority is still held', notes: [], source: 'GoPlus', points: 30 },
  { id: 'pool', q: 'Can someone pull the pool?', status: 'bad', answer: 'One wallet can withdraw 100%', notes: [], source: 'GoPlus', points: 15 },
]
const SAMPLE_SCORE = 90

// Twelve articles about one event. Only the ones with their own reporting count.
const ARTICLES = ['source', 'copy', 'copy', 'farm', 'copy', 'users', 'copy', 'price', 'copy', 'copy', 'court', 'copy']
const OWN_REPORTING = new Set(['source', 'users', 'court'])
const PILE_TURN = [-9, 6, -3, 11, 4, -12, 8, -5, 13, -7, 3, 10]

const QUESTIONS = [
  { text: 'Compare $PEPE and $SHIB and any UAE regulation news', show: ['pepe', 'shib', 'uae'] },
  { text: 'What is the latest on the Bitcoin ETF?', show: ['btc', 'news'] },
  { text: 'ما آخر أخبار تنظيم العملات الرقمية في الإمارات؟', show: ['uae'] },
]

function CheckForm({ onCheck }) {
  const [text, setText] = useState('')
  const id = useId()
  const inputRef = useRef(null)
  const [error, setError] = useState(null)
  const typed = detectInput(text)
  return (
    <form
      className="home-form"
      role="search"
      onSubmit={(e) => {
        e.preventDefault()
        const value = text.trim()
        const problem = value ? typed.problem && `${typed.problem} Copy it again.` : 'Enter an address, a ticker or a claim.'
        if (problem) {
          setError(problem)
          inputRef.current?.focus()
        } else onCheck(value, { currentTarget: e.nativeEvent.submitter ?? e.currentTarget })
      }}
    >
      <label htmlFor={id}>Paste a contract address, a ticker or a claim</label>
      <div className="searchbox">
        <span className="searchbox-mark" aria-hidden="true">
          {typed.address ? <Rosette key={typed.address} seed={typed.address} size={44} draw /> : <Icon name="search" size={22} />}
        </span>
        <input
          id={id}
          ref={inputRef}
          className="searchbox-input"
          type="text"
          dir="auto"
          value={text}
          maxLength={MAX_QUERY_CHARS}
          onChange={(e) => {
            setText(e.target.value)
            setError(null)
          }}
          aria-invalid={error ? 'true' : undefined}
          aria-describedby={error ? `${id}-err` : undefined}
          autoComplete="off"
          autoCapitalize="off"
          spellCheck={false}
          enterKeyHint="go"
        />
        <button type="submit" className="btn btn-primary searchbox-btn">
          Check it
        </button>
      </div>
      {error && (
        <p className="home-error" id={`${id}-err`} role="alert">
          {error}
        </p>
      )}
    </form>
  )
}

/** Five coins with one face. Scrolling turns them over; pointing at one turns it back. */
function Pepes({ onCheck }) {
  const ref = useRef(null)
  useScene(ref, 0.92, 0.42)
  return (
    <ul ref={ref} className="pepes">
      {PEPES.map((t, i) => (
        <li key={t.address} style={{ '--i': i }}>
          <button type="button" onClick={(e) => onCheck(t.address, e, 'token')} aria-label={`Check Pepe on ${chainLabel(t.chain)}, ${t.address}`}>
            <span className="pepes-coin">
              <TurningCoin id="pepe" seed={t.address} />
            </span>
            <span className="pepes-chain">{chainLabel(t.chain)}</span>
            <code>{truncateMiddle(t.address, 6, 4)}</code>
            <span className={`pepes-listed ${t.listed ? 'pepes-listed--yes' : ''}`}>
              <Icon name={t.listed ? 'check' : 'close'} size={14} />
              {t.listed ? 'Listed' : 'Not listed'}
            </span>
          </button>
        </li>
      ))}
    </ul>
  )
}

/** The lens rolls after the invented coin, catches it, and shows its pattern. */
function Catch() {
  return (
    <span className="ledge-item ledge-lens" style={{ '--size': 168, '--at': '50%', '--run': 980 }}>
      <span className="ledge-lens-view lit">
        <Rosette seed="orbyx" size={150} />
      </span>
    </span>
  )
}

/** One pile of articles that spreads out until only the outlets with their own reporting are still lit. */
function NewsPile() {
  const ref = useRef(null)
  useScene(ref, 0.98, 0.5)
  return (
    <figure className="pile" ref={ref}>
      <div className="pile-pages" aria-hidden="true">
        {ARTICLES.map((kind, i) => (
          <span
            key={i}
            className={`pile-page ${OWN_REPORTING.has(kind) ? 'pile-page--own' : ''}`}
            style={{ '--turn': `${PILE_TURN[i]}deg`, '--col': i % 6, '--row': Math.floor(i / 6), '--mcol': i % 4, '--mrow': Math.floor(i / 4), zIndex: OWN_REPORTING.has(kind) ? 2 : 1 }}
          >
            <NewsPage kind={kind} />
          </span>
        ))}
      </div>
      <figcaption>Twelve articles about one invented event. The three that stay lit did their own reporting.</figcaption>
    </figure>
  )
}

function Show({ items }) {
  return (
    <span className="show" aria-hidden="true">
      {items.map((id) => (
        <span key={id} className={`show-item show-item--${id}`}>
          {id === 'uae' ? <Skyline /> : id === 'news' ? <NewsPage kind="source" /> : <Coin id={id} />}
        </span>
      ))}
    </span>
  )
}

/** One coin per token tested. Seeing them all is the honest way to show both what was caught and what was wrong. */
function Tray({ of, on, kind, children }) {
  const ref = useRef(null)
  useScene(ref, 1.02, 0.66)
  return (
    <figure ref={ref} className={`tray tray--${kind}`}>
      <div className="tray-coins" aria-hidden="true">
        {Array.from({ length: of }, (_, i) => (
          <span key={i} className={i < on ? 'is-on' : ''} style={{ '--i': 1 - (i + 1) / of }} />
        ))}
      </div>
      <figcaption>{children}</figcaption>
    </figure>
  )
}

export default function Home({ onCheck, onNavigate }) {
  const [active, setActive] = useState(null)
  const watch = useWatch()
  const band = riskBand(SAMPLE_SCORE)

  return (
    <div className="home">
      <HypeLens />

      <section className="home-lead">
        <div>
          <h1>See through the hype.</h1>
          <p>
            Seethru checks a token’s contract, market and holders, and traces crypto headlines back to the outlets that reported them.
            You get the evidence, and you decide.
          </p>
        </div>
        <CheckForm onCheck={onCheck} />
      </section>

      <Ledge
        items={[
          { id: 'btc', size: 172, at: 6, run: 620 },
          { id: 'eth', size: 96, at: 22, run: 760, wide: true },
          { id: 'usdc', size: 64, at: 31, run: 880, wide: true },
          { id: 'sol', size: 118, at: 62, run: -820 },
          { id: 'shib', size: 84, at: 74, run: -720, wide: true },
          { id: 'pepe', size: 148, at: 84, run: -600 },
        ]}
      />

      <section className="home-part" aria-labelledby="home-copies">
        <div className="home-text">
          <h2 id="home-copies">Anyone can copy the frog</h2>
          <p>
            These five contracts all call themselves Pepe. CoinGecko lists three as the real coin, each on its own chain. The other
            two only share the name and the picture. Every contract has its own address, and the pattern is drawn from it.
          </p>
        </div>
        <Pepes onCheck={onCheck} />
      </section>

      <Ledge items={[{ id: 'orbyx', size: 128, at: 50, run: 620 }]}>
        <Catch />
      </Ledge>

      <section className="home-part" aria-labelledby="home-score">
        <div className="home-text">
          <h2 id="home-score">Every point has a reason</h2>
          <p>
            Fixed rules add up the score from what the checks find. The AI picks the checks and writes the summary, but it cannot
            change a number. Point at a finding to see its share of the score.
          </p>
        </div>
        <div className="home-sample rep">
          <ReportSheet
            as="h3"
            name="Orbyx"
            symbol="ORBYX"
            chain="An invented token, scored with the real rules"
            seed="orbyx"
            verdict={{ band, title: RISK_LABELS[band], sub: '3 warning signs below, each with its reason.' }}
            score={SAMPLE_SCORE}
            segments={SAMPLE_ROWS}
            active={active}
            onActive={setActive}
          />
          <div className="rep-main">
            <Findings rows={SAMPLE_ROWS} active={active} onActive={setActive} scored footnote={false} />
          </div>
        </div>
      </section>

      <section className="home-part" aria-labelledby="home-news">
        <div className="home-text">
          <h2 id="home-news">Twelve articles can be three sources</h2>
          <div>
            <p>
              Seethru reads about 60 outlets and regulators, groups the articles about one event, and counts only the outlets that did their
              own reporting. News alone can make a claim “reported”, never “confirmed”.
            </p>
            <a className="btn btn-secondary" href={hrefOf('news')} onClick={(e) => onNavigate('news', e)}>
              Open the news
            </a>
          </div>
        </div>
        <NewsPile />
      </section>

      <Ledge
        items={[
          { page: 'users', size: 92, at: 10, run: 420 },
          { id: 'shib', size: 104, at: 68, run: -760, wide: true },
          { id: 'pepe', size: 136, at: 77, run: -660 },
          { id: 'btc', size: 88, at: 89, run: -560, wide: true },
        ]}
      />

      <section className="home-part home-part--split" aria-labelledby="home-ask">
        <div className="home-text">
          <h2 id="home-ask">Ask in your own words</h2>
          <p>
            One question can need several checks. Seethru plans them, runs them and numbers the evidence, in English or Arabic.
            {watch.status === 'on' &&
              ` Save a token to your watchlist and it is re-checked about every ${watch.limits.interval_minutes} minutes.`}
          </p>
        </div>
        <div className="asks home-asks">
          <ul>
            {QUESTIONS.map((q) => (
              <li key={q.text}>
                <button type="button" onClick={(e) => onCheck(q.text, e, 'general')}>
                  <Show items={q.show} />
                  <span className="asks-q" dir="auto">
                    {q.text}
                  </span>
                </button>
              </li>
            ))}
          </ul>
        </div>
      </section>

      <section className="home-record" aria-labelledby="home-record">
        <div>
          <h2 id="home-record">Tested on 124 tokens it was not tuned on</h2>
          <p>
            It catches most reported scams, and it also flags about half of the established tokens. Measured on 29 December 2026.{' '}
            <a href={hrefOf('about')} onClick={(e) => onNavigate('about', e)}>
              See how it was measured
            </a>
          </p>
        </div>
        <Tray of={44} on={38} kind="hit">
          <strong>38 of 44</strong> reported scams flagged
        </Tray>
        <Tray of={60} on={31} kind="miss">
          <strong>31 of 60</strong> established tokens flagged by mistake
        </Tray>
      </section>
    </div>
  )
}
