// Combine the briefing's per-request `stats` with the /sources registry into
// one coverage summary (so either one can be missing).
//
// Two different totals, with two different words: SOURCES are what Seethru asks (feeds, searches, price services), OUTLETS
// are the publishers behind them. A Google News search is a source, but it is not an outlet.

export function summarizeCoverage(stats, sources) {
  const enabled = sources.filter((s) => s.enabled && !s.standby)
  const outlets = new Set(sources.filter((s) => s.enabled && s.publisher).map((s) => s.publisher)).size
  const nameFor = new Map()
  for (const s of sources) {
    nameFor.set(s.id.toLowerCase(), s.name)
    nameFor.set(s.name.toLowerCase(), s.name)
  }

  let failed = []
  if (stats?.failed?.length) {
    failed = stats.failed.map((f) => ({ name: nameFor.get(f.source.toLowerCase()) || f.source, error: f.error }))
  } else if (!stats) {
    failed = enabled.filter((s) => s.status === 'error').map((s) => ({ name: s.name, error: s.error }))
  }

  // Only a finished briefing knows how many sources it asked: a topic search asks more of them than the front page does.
  // Counting the list in the meantime made the total jump from 86 to 80 when the stories arrived.
  const checked = stats?.checked ?? null
  const ok = stats?.ok ?? null
  return {
    checked,
    ok,
    outlets: outlets || null,
    failed,
    pending: (stats?.pending ?? []).map((id) => nameFor.get(id.toLowerCase()) || id),
    articles: stats?.articlesFetched ?? null,
    stories: stats?.stories ?? null,
    durationMs: stats?.durationMs || null, // 0: it came from the cache
    cached: Boolean(stats?.cached),
    hasStats: Boolean(stats),
  }
}
