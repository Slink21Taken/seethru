// The Watchlist page: saved tokens, the alerts Seethru raised about them, and where alerts are delivered.

import { useEffect } from 'react'
import Icon from '../components/Icon'
import Rosette from '../components/Rosette'
import Ruler from '../components/Ruler'
import { chainLabel } from '../components/candidate'
import { fmtRelative, fmtUsdCompact, truncateMiddle } from '../components/format'
import { riskBand, riskTextVar, RISK_LABELS } from '../components/riskBand'
import { linkTelegram, markRead, refresh, removeToken, setNotify, tokenId, undoRemove, unlinkTelegram, useWatch } from './watchStore'
import './watch.css'

const SEVERITY = { critical: 'Critical', warning: 'Warning', info: 'Notice' }

function Delivery({ w }) {
  const canNotify = typeof Notification !== 'undefined'
  return (
    <section className="wt-part" aria-labelledby="wt-delivery">
      <h2 className="wt-h" id="wt-delivery">Where alerts go</h2>
      <p className="wt-note">
        Alerts always appear here.{w.telegram.available && ' Telegram also works when this page is closed.'}
      </p>
      <div className="wt-actions">
        {w.telegram.available &&
          (w.telegram.linked ? (
            <button type="button" className="btn btn-secondary btn-sm" onClick={unlinkTelegram} disabled={w.busy === 'telegram'}>
              <Icon name="close" size={14} /> Disconnect Telegram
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
    <section className="wt-part" aria-labelledby="wt-alerts">
      <div className="wt-head">
        <h2 className="wt-h" id="wt-alerts">
          {w.unread > 0 ? `${w.unread} new ${w.unread === 1 ? 'alert' : 'alerts'}` : 'Alerts'}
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
            <li key={a.id} className={`wt-alert wt-alert--${SEVERITY[a.severity] ? a.severity : 'info'} ${a.read ? '' : 'wt-alert--new lit'}`}>
              <Icon name={a.severity === 'info' ? 'info' : 'alert'} size={18} />
              <div>
                <p className="wt-alert-msg">
                  <strong>{a.label}</strong> <span className="wt-sev">{SEVERITY[a.severity] ?? 'Notice'}</span>
                </p>
                <p>{a.message}</p>
                <p className="wt-meta">
                  {chainLabel(a.chain, a.address)} <code>{truncateMiddle(a.address, 6, 4)}</code>
                </p>
              </div>
              <span className="wt-alert-when">{fmtRelative(a.created_at)}</span>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}

function Items({ w, onCheck }) {
  return (
    <section className="wt-part" aria-labelledby="wt-items">
      <div className="wt-head">
        <h2 className="wt-h" id="wt-items">Saved tokens</h2>
        <span className="wt-count tnum">
          {w.items.length} of {w.limits.max_items}
        </span>
      </div>
      <ul className="wt-items">
        {[...w.items, ...w.removed].sort((a, b) => String(b.added_at).localeCompare(String(a.added_at))).map((i) => w.removed.includes(i) ? (
          <li key={tokenId(i.chain, i.address)} className="wt-item wt-item--removed" role="status">
            <span>{i.label} removed</span>
            <button type="button" className="btn btn-secondary btn-sm" autoFocus onClick={() => undoRemove(i.chain, i.address)}>
              Undo
            </button>
          </li>
        ) : (
          <li key={tokenId(i.chain, i.address)} className="wt-item">
            <Rosette seed={i.address} size={56} />
            <div className="wt-item-id">
              <strong>{i.label}</strong>
              <span className="wt-meta">
                {chainLabel(i.chain, i.address)} <code title={i.address}>{truncateMiddle(i.address, 6, 4)}</code>
              </span>
            </div>
            <div className="wt-item-score" style={{ color: riskTextVar(riskBand(i.risk_score)) }}>
              {i.risk_score == null ? 'Not scored' : `${i.risk_score}, ${RISK_LABELS[riskBand(i.risk_score)].toLowerCase()}`}
              <Ruler score={i.risk_score} compact />
            </div>
            <div className="wt-item-fact">
              <span className="wt-meta">Liquidity</span>
              {fmtUsdCompact(i.liquidity_usd)}
            </div>
            <div className="wt-item-fact">
              <span className="wt-meta">Last check</span>
              {i.failures > 0 ? 'Got no data' : i.confirming ? 'Change seen, confirming' : fmtRelative(i.checked_at) || 'Just now'}
            </div>
            <div className="wt-item-actions">
              <button type="button" className="btn btn-secondary btn-sm" onClick={(e) => onCheck(i.address, e, i.chain)}>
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
        <h1 className="wt-title">Watchlist</h1>
        <p className="wt-lede">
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
          <p className="zero-result-title">The watchlist is switched off on this server</p>
        </div>
      ) : (
        <>
          <Alerts w={w} />
          {!w.loaded ? (
            !w.error && (
              <div className="wt-part wt-loading" role="status">
                <span className="sr-only">Opening your list</span>
                <span className="skeleton wt-loading-mark" aria-hidden="true" />
                <span className="skeleton wt-loading-line" aria-hidden="true" />
              </div>
            )
          ) : w.items.length + w.removed.length > 0 ? (
            <>
              <Items w={w} onCheck={onCheck} />
              <Delivery w={w} />
            </>
          ) : (
            <div className="zero-result">
              <p className="zero-result-title">No saved tokens yet</p>
              <p className="zero-result-text">Check a token, then choose Watch in its report.</p>
              <button type="button" className="btn btn-primary" onClick={(e) => onCheck('', e)}>
                Check a token
              </button>
            </div>
          )}
          <p className="wt-foot">
            The list belongs to this browser: there is no account, and clearing site data loses it. Lists nobody opens for 30 days are
            deleted{w.telegram.available && ' unless Telegram is connected'}. Not financial advice.
          </p>
        </>
      )}
    </div>
  )
}
