import { SOURCE_ROLES } from '../components/sources'
import { hrefOf } from '../shell/routes'
import './about.css'

// Benchmark figures: bench/RESULTS_test.md (29 December 2026) and bench/RESULTS_claims.md (14 December 2026).
const RECORD = [
  { on: 38, of: 44, kind: 'hit', title: '38 of 44 reported scams were flagged', text: 'Ethereum and BNB Chain tokens that published research lists as scams. Most no longer trade. Judged on the contract alone, it was 37 of 38.' },
  { on: 0, of: 64, kind: 'hit', title: 'None of 64 bad tokens was shown as low risk', text: 'The scams plus 20 Solana tokens whose pools were drained. Ten of those 20 were flagged. The other ten have no market left, so they get no score.' },
  { on: 31, of: 60, kind: 'miss', title: '31 of 60 established tokens were flagged by mistake', text: 'Mostly tokens whose issuer keeps strong control, or that a few wallets hold. Seethru reports that on every token, however large or trusted. It was 20 before the largest wallets counted this much.' },
]

const STEPS = [
  { who: 'AI', title: 'Plan', text: 'The AI reads your question and picks checks from a fixed list.' },
  { who: 'Code', title: 'Check', text: 'Each check asks its source directly. Every result becomes a numbered piece of evidence.' },
  { who: 'Code', title: 'Score', text: 'Fixed rules turn the findings into points and count independent outlets.' },
  { who: 'AI, then code', title: 'Answer', text: 'The AI writes from the evidence. Code rejects a draft that invents a number, cites a source that does not exist or calls a token safe.' },
]

function Dots({ on, of, kind }) {
  return (
    <span className={`dots dots--${kind}`} aria-hidden="true">
      {Array.from({ length: of }, (_, i) => (
        <span key={i} className={i < on ? 'is-on' : ''} />
      ))}
    </span>
  )
}

export default function About({ onNavigate }) {
  return (
    <article className="page about">
      <header className="about-head">
        <h1>A second opinion before you trust a token or a headline</h1>
        <p>
          Anyone can launch a token in minutes, copy a famous ticker and pay for a headline. Checking takes much longer: the contract,
          the market, the holders and the original source are all in different places. Seethru looks in those places for you and shows
          what it found, including what it could not find out.
        </p>
      </header>

      <section aria-labelledby="about-how">
        <h2 id="about-how">The AI never sets the score</h2>
        <div className="about-body">
          <p>
            Language models write well and make things up. So the AI only plans and writes. Everything you might act on, meaning scores,
            labels and outlet counts, comes from code that gives the same answer for the same data. If the AI is unavailable, the
            checks still run and code writes the summary.
          </p>
          <ol className="steps">
            {STEPS.map((s) => (
              <li key={s.title}>
                <h3>{s.title}</h3>
                <p className="steps-who">{s.who}</p>
                <p>{s.text}</p>
              </li>
            ))}
          </ol>
        </div>
      </section>

      <section aria-labelledby="about-record">
        <h2 id="about-record">How often it is right</h2>
        <div className="about-body">
          <p>
            Measured with live data on 29 December 2026, on 124 tokens that were not used to tune the rules. “Flagged” means a score
            above 35.
          </p>
          <ul className="record">
            {RECORD.map((r) => (
              <li key={r.title}>
                <Dots {...r} />
                <h3>{r.title}</h3>
                <p>{r.text}</p>
              </li>
            ))}
          </ul>
          <p>
            Claims such as “listed on Coinbase” or “ownership renounced” were tested separately on 14 December 2026. Of 118 token claims,
            74 got a direct verdict and 65 of those were right. All 9 mistakes went the same way: a false claim was called supported. For
            most of the rest, Seethru said there was not enough evidence.
          </p>
        </div>
      </section>

      <section aria-labelledby="about-sources">
        <h2 id="about-sources">Where the answers come from</h2>
        <div className="about-body">
          <dl className="roles">
            {SOURCE_ROLES.map((s) => (
              <div key={s.who}>
                <dt>{s.who}</dt>
                <dd>{s.what}</dd>
              </div>
            ))}
          </dl>
        </div>
      </section>

      <section aria-labelledby="about-limits">
        <h2 id="about-limits">What it cannot tell you</h2>
        <div className="about-body">
          <ul className="limits">
            <li>Whether a token is safe. A check describes today, and an owner can change the rules tomorrow.</li>
            <li>Whether to buy or sell. Seethru refuses to give trading advice.</li>
            <li>Anything a source did not answer. Missing data is shown as unknown and is never counted as good news.</li>
            <li>Whether a company holds a UAE licence. For that, use the regulators’ own registers, which Seethru links to.</li>
          </ul>
        </div>
      </section>

      <section aria-labelledby="about-data">
        <h2 id="about-data">What happens to your question</h2>
        <div className="about-body">
          <p>
            Your question goes to Groq, which runs the AI model. The addresses and tickers in it go to the data sources above. Server
            logs keep your IP address, the page requested and the time it took, not what you asked.
          </p>
          <p>
            There are no accounts. The last two questions are remembered for a follow-up until you start a new check or reload the page, and a
            watchlist belongs to the browser that made it. Page visits are counted with Vercel Web Analytics.
          </p>
        </div>
      </section>

      <section aria-labelledby="about-who">
        <h2 id="about-who">Why it exists</h2>
        <div className="about-body">
          <p>
            Seethru was built for the Create AI Agents Championship in Dubai. It is a prototype, and nothing it says is financial advice.
          </p>
          <p className="about-go">
            <a className="btn btn-primary" href={hrefOf('token')} onClick={(e) => onNavigate('token', e)}>
              Check a token
            </a>
            <a className="btn btn-secondary" href={hrefOf('general')} onClick={(e) => onNavigate('general', e)}>
              Ask a question
            </a>
          </p>
        </div>
      </section>
    </article>
  )
}
