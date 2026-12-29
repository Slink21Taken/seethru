// Guilloche rosette: the engraved line pattern banks print on notes because it is easy to compare and hard to fake.
// Here the pattern is drawn from a contract address, so two tokens that share a name and a logo still look different.
// It is a visual aid for telling contracts apart, not a proof: the address is what counts.

const TAU = Math.PI * 2

/** Four 32-bit words from a string (cyrb128), so similar addresses still give unrelated patterns. */
function hash(str) {
  let a = 1779033703, b = 3144134277, c = 1013904242, d = 2773480762
  for (let i = 0; i < str.length; i++) {
    const k = str.charCodeAt(i)
    a = b ^ Math.imul(a ^ k, 597399067)
    b = c ^ Math.imul(b ^ k, 2869860233)
    c = d ^ Math.imul(c ^ k, 951274213)
    d = a ^ Math.imul(d ^ k, 2716044179)
  }
  return (a ^ b ^ c ^ d) >>> 0
}

function random(seed) {
  let s = seed
  return () => {
    s = (s + 0x6d2b79f5) | 0
    let t = Math.imul(s ^ (s >>> 15), 1 | s)
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296
  }
}

/** EVM addresses are case-insensitive (the capitals are a checksum); Solana addresses are not. */
const canonical = (seed) => (/^0x[0-9a-f]{40}$/i.test(seed) ? seed.toLowerCase() : seed)

/**
 * -> [{ d, ink }] in a 200 x 200 box. Each entry is one woven band: the same wave drawn several times with its phase
 * shifted, which is what gives a guilloche its mesh. `fine` false draws a lighter version for small sizes.
 */
export function rosetteBands(seed, fine = true) {
  const rnd = random(hash(canonical(String(seed || 'seethru'))))
  const between = (lo, hi) => lo + rnd() * (hi - lo)
  const whole = (lo, hi) => Math.floor(between(lo, hi + 1))
  const firstInk = whole(0, 3)
  const secondInk = (firstInk + whole(1, 3)) % 4

  const inner = between(17, 27)
  const middle = between(48, 57)
  const bands = [
    { radius: inner, swing: inner * between(0.42, 0.72), petals: whole(3, 9), fold: whole(1, 3), lines: fine ? 8 : 4, ink: secondInk },
    { radius: middle, swing: between(11, 19), petals: whole(5, 14), fold: whole(2, 6), lines: fine ? 10 : 5, ink: firstInk },
    { radius: between(80, 85), swing: between(6, 12), petals: whole(12, 30), fold: whole(3, 9), lines: fine ? 8 : 4, ink: secondInk },
  ]

  return bands.map(({ radius, swing, petals, fold, lines, ink }) => {
    const turn = between(0, TAU)
    const depth = between(0.25, 0.7)
    const steps = fine ? 260 : 130
    let d = ''
    for (let line = 0; line < lines; line++) {
      const shift = (line / lines) * TAU
      for (let i = 0; i <= steps; i++) {
        const t = (i / steps) * TAU
        const envelope = 1 - depth + depth * Math.cos(fold * t + turn)
        const r = radius + swing * envelope * Math.sin(petals * t + shift + turn)
        d += `${i ? 'L' : 'M'}${(100 + r * Math.cos(t)).toFixed(1)} ${(100 + r * Math.sin(t)).toFixed(1)}`
      }
    }
    return { d, ink: ink + 1 }
  })
}
