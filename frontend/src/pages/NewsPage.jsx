// A small newspaper page. Reposts are drawn from the same page as their source on purpose: that is how they look.

const INK = '#191930'
const GREY = '#b9bccd'

const LINES = {
  source: ['Exchange halts', 'withdrawals'],
  copy: ['Exchange halts', 'withdrawals'],
  users: ['What customers', 'saw at 9:05'],
  court: ['Regulator opens', 'an inquiry'],
  farm: ['10 coins to', 'buy NOW!!'],
  price: ['Bitcoin price', 'today, live'],
}

function Picture({ kind }) {
  if (kind === 'users') {
    return (
      <>
        <rect width="104" height="52" fill="#cfe0f7" />
        <rect x="37" y="5" width="30" height="50" rx="5" fill={INK} />
        <rect x="40" y="10" width="24" height="42" fill="#fff" />
        <circle cx="52" cy="25" r="7" fill="#a81c37" />
        <path d="M49 22l6 6m0-6l-6 6" stroke="#fff" strokeWidth="2" />
        <path d="M44 38h16M46 43h12" stroke={GREY} strokeWidth="2.5" />
      </>
    )
  }
  if (kind === 'court') {
    return (
      <>
        <rect width="104" height="52" fill="#dcd6f7" />
        <path d="M24 20L52 6l28 14z" fill={INK} />
        <path d="M31 22v20M41 22v20M52 22v20M63 22v20M73 22v20" stroke={INK} strokeWidth="5" />
        <path d="M22 45h60M18 50h68" stroke={INK} strokeWidth="4" />
      </>
    )
  }
  if (kind === 'farm') {
    return (
      <>
        <rect width="104" height="52" fill="#ffe08a" />
        <path d="M52 5c9 7 12 17 9 30H43c-3-13 0-23 9-30z" fill="#dd4a28" />
        <circle cx="52" cy="20" r="4.5" fill="#fff" />
        <path d="M43 26l-9 13 10-3M61 26l9 13-10-3" fill={INK} />
        <path d="M47 37l5 13 5-13z" fill="#ec7a17" />
      </>
    )
  }
  if (kind === 'price') {
    return (
      <>
        <rect width="104" height="52" fill="#e3f0ea" />
        <path d="M4 40l14-9 12 6 14-18 12 8 14-14 12 5 18-12" fill="none" stroke="#0b5f3e" strokeWidth="3.5" strokeLinejoin="round" />
      </>
    )
  }
  return (
    <>
      <rect width="104" height="52" fill="#fbdcb0" />
      <image href="/coins/btc.svg" x="33" y="6" width="40" height="40" clipPath="inset(0 round 50%)" />
      <circle cx="53" cy="26" r="20.5" fill="none" stroke="#a85c06" strokeWidth="3" />
      <path d="M8 46L98 8" stroke="#a81c37" strokeWidth="6" />
    </>
  )
}

export default function NewsPage({ kind }) {
  return (
    <svg className="news-page" viewBox="0 0 120 150" aria-hidden="true" focusable="false">
      <rect width="120" height="150" fill="#fbfbfe" />
      <path d="M8 13h104" stroke={INK} strokeWidth="1" />
      <rect x="34" y="5" width="52" height="5" fill={INK} />
      {LINES[kind].map((t, i) => (
        <text key={t} x="8" y={28 + i * 14} fill={INK} fontFamily="var(--font-serif)" fontSize="14.5" fontWeight="650" letterSpacing="-0.4">
          {t}
        </text>
      ))}
      <clipPath id={`np-${kind}`}>
        <rect width="104" height="52" />
      </clipPath>
      <g transform="translate(8 50)" clipPath={`url(#np-${kind})`}>
        <Picture kind={kind} />
      </g>
      <path d="M8 111h48M8 118h48M8 125h42M8 132h48M8 139h30M64 111h48M64 118h44M64 125h48M64 132h48M64 139h38" stroke={GREY} strokeWidth="3" />
    </svg>
  )
}
