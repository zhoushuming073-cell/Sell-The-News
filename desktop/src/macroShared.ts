export type MacroFact = {
  name: string
  code: string
  other?: string
  status: string
  value: number | null
  unit: string
  date: string | null
  base?: string | null
  vintage: string | null
}
export type MacroHead = {
  at: number
  asof: string
  live: boolean
  partial: boolean
  label: string
  confirmed: boolean
  narrative: string
  warnings: string[]
  period: string | null
  probability: number | null
  inputs: string[]
  coverage: number
  total: number
  up: number
  down: number
  covered: number
  axes: { key: string; name: string; label: string; fact: MacroFact | null }[]
  future: { period: string; target: string; probability: number; beatsBase: boolean | null } | null
  stale: boolean
}
export type MacroProgress = {
  running: boolean
  total: number
  done: number
  started: number
  error?: boolean
  interrupted?: boolean
  rateLimited?: boolean
  retryAt?: number
  outage?: boolean
  failed: string[]
}
export function probability(n?: number | null) {
  if (n == null || !Number.isFinite(n)) return '—'
  if (n < 0.0005) return '<0.1%'
  if (n >= 0.9995) return '>99.9%'
  return (n * 100).toFixed(1) + '%'
}
export function macroLabel(h: MacroHead, key: string) {
  return h.axes.find((x) => x.key === key)?.label || '待补'
}
// Use one formatter for all observations, including intraday samples in charts.
const eastern = new Intl.DateTimeFormat('sv-SE', {
  timeZone: 'America/New_York',
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
  second: '2-digit',
  hourCycle: 'h23',
})
export function quoteTime(at: number) {
  return eastern.format(at * 1000)
}
export function macroTime(at: number) {
  return quoteTime(at).slice(0, 16)
}
