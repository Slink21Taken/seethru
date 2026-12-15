// Combine the briefing's per-request `stats` with the /sources registry into
// one coverage summary (so either one can be missing).

export function summarizeCoverage(stats, sources) {
  const enabled = sources.filter((s) => s.enabled)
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

  const checked = stats?.checked ?? (enabled.length || null)
  const ok = stats?.ok ?? (enabled.length ? enabled.filter((s) => s.status === 'ok').length : null)
  return {
    checked,
    ok,
    failed,
    pending: (stats?.pending ?? []).map((id) => nameFor.get(id.toLowerCase()) || id),
    articles: stats?.articlesFetched ?? null,
    stories: stats?.stories ?? null,
    durationMs: stats?.durationMs ?? null,
    cached: Boolean(stats?.cached),
    hasStats: Boolean(stats),
  }
}
