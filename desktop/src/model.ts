export const minutes = { m5: '5分', m15: '15分', m30: '30分', m60: '60分' }
export const widthOf = (k: Period) => (k in minutes ? Number(k.slice(1)) : 0)
export const periods = { ...minutes, day: '日', week: '周', month: '月' }
export const modes = { raw: '未复权', split: '拆股复权', all: '全复权' }
export const windows = [5, 20, 60]
export const palette = ['#f1c65b', '#83d5b5', '#c7f36a']
export type Period = keyof typeof periods
export type Mode = keyof typeof modes
export interface Bar {
  finish?: string
  session?: 'pre' | 'regular' | 'post'
  vwap?: number | null
  observed?: number
  expected?: number
  trades?: number
  time: string
  open: number
  high: number
  low: number
  close: number
  volume: number
  days: number
}
export interface Quote {
  symbol: string
  close: number
  previous: number | null
  time: string
}
export interface Catalog {
  minute?: { stamp: string; first: string; last: string; parts: number; rows: number } | null
  minuteError?: string
  path: string
  symbols: string[]
  latest: string
  modes: { mode: Mode; first: string; last: string; rows: number; feed: string }[]
}
export interface Settings {
  watch: string[]
  symbol: string
  period: Period
  mode: Mode
  extended: boolean
  red: boolean
  hidden: boolean
  ma: number[]
}
export const initial: Settings = {
  symbol: 'AAPL',
  period: 'day',
  mode: 'raw',
  watch: ['AAPL', 'MSFT', 'NVDA', 'AMZN', 'TSLA', 'META', 'SPY', 'QQQ'],
  extended: false,
  red: false,
  hidden: false,
  ma: [5, 20, 60],
}
export function average(rows: Bar[], n: number) {
  let sum = 0
  return rows.map((b, i) => {
    sum += b.close
    if (i >= n) sum -= rows[i - n].close
    return i >= n - 1 ? sum / n : undefined
  })
}
export function change(value: number, prev?: number | null) {
  if (!prev) return { tone: '', diff: '', pct: '—' }
  const d = value - prev,
    sign = d > 0 ? '+' : ''
  return {
    tone: d > 0 ? 'up' : d < 0 ? 'down' : '',
    diff: sign + (Math.abs(value) < 1 ? exact(d) : d.toFixed(2)),
    pct: sign + ((d * 100) / prev).toFixed(2) + '%',
  }
}
export const price = (v?: number) =>
  v === undefined ? '—' : v.toFixed(Math.abs(v) < 1 && v !== 0 ? 4 : 2)
export const dayName = (d: string) => '日一二三四五六'[new Date(d + 'T12:00:00Z').getUTCDay()]
export function findSymbols(symbols: string[], term: string) {
  const q = term.trim().toUpperCase()
  const start = symbols.filter((s) => s.startsWith(q))
  return (
    start.length >= 40 ? start : start.concat(symbols.filter((s) => !s.startsWith(q) && s.includes(q)))
  ).slice(0, 40)
}

const decimal = new Intl.NumberFormat('en-US', {
  minimumFractionDigits: 2,
  maximumFractionDigits: 6,
  useGrouping: false,
})
export const exact = (v: number) => decimal.format(v)

// The last successful frame may still be mounted while a request is pending or failed.
// Minute data are always raw; a stored daily adjustment is irrelevant in that mode.
export function matchesSelection(
  frame: Pick<Settings, 'symbol' | 'period' | 'mode'> & { cut: string; extended?: boolean },
  prefs: Settings,
  cut: string,
) {
  const minute = !!widthOf(prefs.period)
  return (
    frame.symbol === prefs.symbol &&
    frame.period === prefs.period &&
    frame.cut === cut &&
    frame.mode === (minute ? 'raw' : prefs.mode) &&
    (!minute || !!frame.extended === prefs.extended)
  )
}
