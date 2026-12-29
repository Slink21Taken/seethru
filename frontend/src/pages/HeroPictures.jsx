// The four pictures in the hero's magnifier, one per finding. Drawn on a 400 x 400 lit surface; the lens crops them to a circle.

const INK = '#12122a'
const LINE = '#b4b7cf'
const PAPER = '#ffffff'

function Token({ id, x, y, r }) {
  if (id === 'orbyx') {
    return (
      <g transform={`translate(${x} ${y}) scale(${r / 50})`}>
        <circle r="50" fill="#3a1fa0" />
        <circle r="43" fill="#6d45ee" />
        <circle r="16" fill="#fff" />
        <ellipse rx="32" ry="9.5" fill="none" stroke="#fff" strokeWidth="4.5" transform="rotate(-24)" />
      </g>
    )
  }
  return (
    <g>
      <circle cx={x} cy={y} r={r} fill={INK} />
      <image href={`/coins/${id}.svg`} x={x - r * 0.9} y={y - r * 0.9} width={r * 1.8} height={r * 1.8} clipPath="inset(0 round 50%)" />
    </g>
  )
}

const padlock = (x, y, s = 1) => (
  <g transform={`translate(${x} ${y}) scale(${s})`}>
    <path d="M-11 -4v-9a11 11 0 0 1 22 0v9" fill="none" stroke={INK} strokeWidth="6" />
    <rect x="-18" y="-5" width="36" height="28" rx="5" fill={INK} />
    <circle cy="8" r="4" fill={PAPER} />
  </g>
)

/** An exchange's list of markets: the big coins are on it, Orbyx is not. */
function Market() {
  const rows = [
    ['btc', 'M0 14l14-8 12 6 16-14 14 5 14-12'],
    ['eth', 'M0 4l14 6 12-9 16 8 14-10 14 6'],
    ['sol', 'M0 12l14-3 12 5 16-9 14 2 14-13'],
  ]
  return (
    <>
      <rect x="78" y="58" width="244" height="284" rx="10" fill={PAPER} stroke={LINE} strokeWidth="2" />
      {rows.map(([id, d], i) => (
        <g key={id} transform={`translate(0 ${98 + i * 64})`}>
          <Token id={id} x={116} y={0} r={21} />
          <rect x="150" y="-10" width="58" height="8" rx="4" fill={INK} />
          <rect x="150" y="5" width="36" height="6" rx="3" fill={LINE} />
          <path d={d} transform="translate(228 -2)" fill="none" stroke="#0b6f85" strokeWidth="4" strokeLinejoin="round" />
        </g>
      ))}
      <circle cx="116" cy="294" r="20" fill="none" stroke="#a81c37" strokeWidth="3" strokeDasharray="7 6" />
      <path d="M150 294h148" stroke="#a81c37" strokeWidth="3" strokeDasharray="7 6" />
      <g className="pic-leave">
        <Token id="orbyx" x={300} y={300} r={46} />
      </g>
    </>
  )
}

/** The pool everyone trades from, with one wallet plugged into it. */
function Pool() {
  return (
    <>
      <path d="M92 96v158a22 22 0 0 0 22 22h112a22 22 0 0 0 22-22V96" fill={PAPER} />
      <clipPath id="pic-tank">
        <path d="M95 96v155a22 22 0 0 0 22 22h106a22 22 0 0 0 22-22V96z" />
      </clipPath>
      <g clipPath="url(#pic-tank)">
        <g className="pic-drain">
          <rect x="90" y="122" width="160" height="170" fill="#8fb9ee" />
          <path d="M90 122q20-12 40 0t40 0 40 0 40 0v12H90z" fill="#1f5fbf" />
          <Token id="usdc" x={128} y={168} r={21} />
          <Token id="usdc" x={184} y={156} r={21} />
          <Token id="usdc" x={156} y={208} r={21} />
          <Token id="usdc" x={212} y={204} r={21} />
        </g>
      </g>
      <path d="M92 96v158a22 22 0 0 0 22 22h112a22 22 0 0 0 22-22V96" fill="none" stroke={INK} strokeWidth="6" strokeLinecap="round" />
      <path d="M248 236h36a14 14 0 0 1 14 14v20" fill="none" stroke={INK} strokeWidth="14" />
      <path d="M248 236h36a14 14 0 0 1 14 14v20" fill="none" stroke="#8fb9ee" strokeWidth="6" />
      <g transform="translate(236 268)">
        <rect width="116" height="78" rx="10" fill="#5a38d6" />
        <path d="M0 18h116" stroke="#3a1fa0" strokeWidth="5" />
        <rect x="76" y="32" width="46" height="26" rx="13" fill="#3a1fa0" />
        <circle cx="90" cy="45" r="5" fill={PAPER} />
      </g>
      <Token id="usdc" x={262} y={262} r={17} />
    </>
  )
}

/** A press that keeps minting. */
function Press() {
  return (
    <>
      {[0, 1, 2, 3, 4].map((i) => (
        <g key={i} className="pic-mint" style={{ '--n': i }}>
          <Token id="orbyx" x={104 + i * 48} y={288 - (i % 2) * 14} r={36} />
        </g>
      ))}
      <rect x="112" y="76" width="176" height="126" rx="12" fill={INK} />
      <rect x="130" y="94" width="96" height="46" rx="5" fill="#c9bcff" />
      <circle cx="178" cy="117" r="15" fill="#6d45ee" />
      <circle cx="258" cy="106" r="10" fill="#a81c37" />
      <path d="M246 132h24" stroke={LINE} strokeWidth="5" />
      <rect x="130" y="164" width="140" height="14" rx="7" fill={LINE} />
      <path d="M288 128h26v-40" fill="none" stroke={INK} strokeWidth="9" />
      <circle cx="314" cy="82" r="13" fill="#a81c37" />
      <path d="M126 202h148l14 24H112z" fill="#41415e" />
    </>
  )
}

/** Six holders try to sell. One gets out. */
function Holders() {
  const at = [
    [106, 142], [200, 102], [294, 142], [106, 252], [200, 292], [294, 252],
  ]
  return at.map(([x, y], i) => (
    <g key={i} className="pic-lock" style={{ '--n': i }}>
      <Token id="orbyx" x={x} y={y} r={47} />
      {i === 1 ? (
        <g transform={`translate(${x + 32} ${y + 32})`}>
          <circle r="17" fill="#0b5f3e" />
          <path d="M-8 0l6 6 10-12" fill="none" stroke={PAPER} strokeWidth="4.5" />
        </g>
      ) : (
        <g className="pic-shut">
          <circle cx={x} cy={y} r="47" fill="#eceef6" opacity="0.7" />
          {padlock(x, y - 2, 1.45)}
        </g>
      )}
    </g>
  ))
}

const PICTURES = [Market, Pool, Press, Holders]

export default function HeroPicture({ at }) {
  const Picture = PICTURES[at]
  return (
    <svg key={at} className="hype-picture" viewBox="0 0 400 400" aria-hidden="true" focusable="false">
      <Picture />
    </svg>
  )
}
