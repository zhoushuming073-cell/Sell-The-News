import type { Day } from './types.ts'

// Match the report's own 252-session annualization, including its initial capital.
// Use only the benchmark paths inside the immutable result, never the live feed.
export function compareBenchmarks(days: Pick<Day, 'bench'>[], capital: number, benchmark: string) {
  const result: { name: string; total: number; cagr: number | null; drawdown: number }[] = []
  if (!days.length || !Number.isFinite(capital) || capital <= 0) return result
  for (const name of new Set([benchmark, 'SPY', 'QQQ'])) {
    let peak = capital,
      final = capital,
      drawdown = 0
    for (const d of days) {
      final = d.bench?.[name]
      if (!Number.isFinite(final) || final <= 0) break
      peak = Math.max(final, peak)
      drawdown = Math.min(drawdown, final / peak - 1)
    }
    if (!Number.isFinite(final) || final <= 0) continue
    const total = final / capital - 1
    const annual = (final / capital) ** (252 / days.length) - 1
    result.push({ name, total, cagr: Number.isFinite(annual) ? annual : null, drawdown })
  }
  return result
}
