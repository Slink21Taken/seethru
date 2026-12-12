// The Watchlist page: saved tokens, the alerts Sentinel raised about them, and where alerts are delivered.

import { useEffect } from 'react'
import Icon from '../components/Icon'
import { fmtRelative, fmtUsdCompact, truncateMiddle } from '../components/format'
import { riskBand, riskTextVar } from '../components/riskBand'
import { linkTelegram, markRead, refresh, removeToken, setNotify, tokenId, unlinkTelegram, useWatch } from './watchStore'
import './watch.css'

const SEVERITY = { critical: 'Critical', warning: 'Warning', info: 'Notice' }

function Delivery({ w }) {
  const canNotify = typeof Notification !== 'undefined'
  return (
    <section className="card wt-card" aria-labelledby="wt-delivery">
      <h2 className="qp-section-title" id="wt-delivery">Where alerts go</h2>
      <p className="wt-note">Alerts always appear here. Telegram also works when this page is closed.</p>
      <div className="wt-actions">
        {w.telegram.available &&
          (w.telegram.linked ? (
            <button type="button" className="btn btn-secondary btn-sm" onClick={unlinkTelegram} disabled={w.busy === 'telegram'}>
              <Icon name="check" size={14} /> Telegram connected · Disconnect
            </button>
          ) : (
            <button type="button" className="btn btn-primary btn-sm" onClick={linkTelegram} disabled={w.busy === 'telegram'}>
              <Icon name="external" size={14} /> Connect Telegram
            </button>
          ))}
        {canNotify && (
          <button type="button" className="btn btn-secondary btn-sm" aria-pressed={w.notify} onClick={() => setNotify(!w.notify)}>
            <Icon name="bell" size={14} /> {w.notify ? 'Browser notifications on' : 'Notify me while this page is open'}
          </button>
        )}
      </div>
    </section>
  )
}

function Alerts({ w }) {
  if (w.items.length === 0 && w.alerts.length === 0) return null
  return (
    <section className="card wt-card" aria-labelledby="wt-alerts">
      <div className="wt-head">
        <h2 className="qp-section-title" id="wt-alerts">
          Alerts {w.unread > 0 && <span className="wt-badge">{w.unread} new</span>}
        </h2>
        {w.unread > 0 && (
          <button type="button" className="btn btn-ghost btn-sm" onClick={markRead} disabled={w.busy === 'read'}>
            Mark all read
          </button>
        )}
      </div>
      {w.alerts.length === 0 ? (
        <p className="wt-note">Nothing has got worse since you saved these tokens. No alert is not a safety verdict.</p>
      ) : (
        <ul className="wt-alerts" aria-live="polite">
          {w.alerts.map((a) => (
            <li key={a.id} className={`wt-alert wt-alert--${SEVERITY[a.severity] ? a.severity : 'info'} ${a.read ? '' : 'wt-alert--new'}`}>
              <Icon name={a.severity === 'info' ? 'info' : 'alert'} size={18} />
              <div>
                <p className="wt-alert-msg">
                  <strong>{a.label}</strong> <span className="wt-sev">{SEVERITY[a.severity] ?? 'Notice'}</span>
                </p>
                <p>{a.message}</p>
                <p className="wt-meta">{a.chain} · {truncateMiddle(a.address, 6, 4)} · {fmtRelative(a.created_at)}</p>
              </div>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}

function Items({ w, onCheck }) {
  return (
    <section className="card wt-card" aria-labelledby="wt-items">
      <h2 className="qp-section-title" id="wt-items">
        Saved tokens <span className="wt-count tnum">{w.items.length} of {w.limits.max_items}</span>
      </h2>
      <ul className="wt-items">
        {w.items.map((i) => (
          <li key={tokenId(i.chain, i.address)} className="wt-item">
            <div className="wt-item-id">
              <strong>{i.label}</strong>
              <span className="wt-meta">
                {i.chain} · <code title={i.address}>{truncateMiddle(i.address, 6, 4)}</code>
              </span>
            </div>
            <div className="wt-item-facts">
              <span className="tnum" style={{ color: riskTextVar(riskBand(i.risk_score)) }}>
                {i.risk_score == null ? 'Not scored' : `Risk ${i.risk_score}/100`}
              </span>
              <span className="wt-meta tnum">Liquidity {fmtUsdCompact(i.liquidity_usd)}</span>
              <span className="wt-meta">
                {i.failures > 0 ? 'Last check got no data' : i.confirming ? 'Change seen, confirming' : `Checked ${fmtRelative(i.checked_at) || 'just now'}`}
              </span>
            </div>
            <div className="wt-item-actions">
              <button type="button" className="btn btn-secondary btn-sm" onClick={() => onCheck(i.address)}>
                Full check
              </button>
              <button
                type="button"
                className="icon-btn"
                aria-label={`Stop watching ${i.label}`}
                disabled={w.busy === tokenId(i.chain, i.address)}
                onClick={() => removeToken(i.chain, i.address)}
              >
                <Icon name="close" size={18} />
              </button>
            </div>
          </li>
        ))}
      </ul>
    </section>
  )
}

export default function WatchView({ onCheck }) {
  const w = useWatch()
  useEffect(() => {
    refresh()
  }, [])

  return (
    <div className="wt">
      <header>
        <p className="eyebrow">Watchlist</p>
        <h1 className="qp-title-compact">Sentinel keeps checking, so you do not have to.</h1>
        <p className="wt-note">
          Saved tokens are re-checked about every {w.limits.interval_minutes} minutes. You get an alert when liquidity drains, the
          risk score jumps, an authority comes back or selling may be blocked. Each change is confirmed by a second check first.
        </p>
      </header>

      {w.error && (
        <div className="banner banner--error" role="alert">
          <Icon name="alert" />
          <div className="banner-body">{w.error}</div>
        </div>
      )}

      {w.status === 'off' ? (
        <div className="zero-result">
          <Icon name="bell" size={28} />
          <p className="zero-result-title">The watchlist is switched off on this server</p>
        </div>
      ) : (
        <>
          <Alerts w={w} />
          {w.items.length > 0 ? (
            <>
              <Items w={w} onCheck={onCheck} />
              <Delivery w={w} />
            </>
          ) : (
            <div className="zero-result">
              <Icon name="bell" size={28} />
              <p className="zero-result-title">No saved tokens yet</p>
              <p className="zero-result-text">Check a token, then choose Watch on its card.</p>
              <button type="button" className="btn btn-primary" onClick={() => onCheck('')}>
                Check a token
              </button>
            </div>
          )}
          <p className="wt-foot">
            The list belongs to this browser: there is no account, and clearing site data loses it. Lists nobody opens for 30 days are
            deleted unless Telegram is connected. Not financial advice.
          </p>
        </>
      )}
    </div>
  )
}
