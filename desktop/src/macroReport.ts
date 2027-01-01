import type { MacroHead, MacroProgress, MacroFact } from './macroShared'
import type { Audit } from './MacroHistory'
import type { Catalog } from './MacroLab'
export type N = number | null
export type Axis = {
  key: string
  name: string
  label: string
  note: string
  facts: MacroFact[]
  covered: number
}
export type Price = {
  key: string
  title: string
  date: string | null
  value: N
  unit: string
  stale: boolean
  observed?: number | null
  revisionAt?: number | null
  comparisonUrl?: string
  referenceDate?: string | null
  referenceValue?: N
  samples?: [number, number][]
  cot?: {
    date: string
    at: number
    name: string
    group: string
    net: number
    openInterest: number
    share: number
    weekly: N
    url: string
  } | null
  auction?: {
    date: string
    at: number
    maturity: string
    amount: number
    bidCover: number
    previousBidCover: N
    highYield: number
    reopening: boolean
    indirect: N
    url: string
  } | null
  change: N
  month: N
  deltaUnit: string
  rows: [string, number][]
  source: string
  url: string
  method?: string
  note?: string
}
export type Fit = {
  trainStart: string
  trainEnd: string
  trainN: number
  recessionN: number
  base: number
}
export type SurpriseEvent = {
  code: string
  label: string
  day: string
  at: number
  actual: N
  expected: number
  error: N
  unit: string
  errorUnit: string
  basis: string
  source: string
  range: [number, number]
  pollAt?: number | null
  n: number
  z: N
}
export type Surprise = {
  count: number
  referenceCount: number
  rows: SurpriseEvent[]
  references: SurpriseEvent[]
  pending?: SurpriseEvent | null
  note: string
  missing: number
}
export type Report = {
  surprises?: Surprise
  pending: false
  head: MacroHead & { scenarios?: string[]; speed?: string }
  activity?:
    (Fit & { trained: string[]; previous: N; prior: N; leaveOneOut: Record<string, number> }) | null
  curve?:
    | (Fit & { beta: number[]; spread: number; period: string; target: string; extrapolated: boolean })
    | null
  axes: Axis[]
  breadth: {
    covered: number
    comparable: number
    faster: number
    slower: number
    observations: (MacroFact & { one: N; earlier: N; latest?: string })[]
  }
  scenarios: {
    name: string
    state: string
    conditions: { name: string; met: boolean | null }[]
    focus: string
  }[]
  priorities: {
    label: string
    key: string
    text?: string
    date?: string
    source: string
    partial: boolean
    proxy: boolean
    url?: string
    why?: string
  }[]
  prices: Price[]
  ratePath?: { date: string; rows: [string, number][]; url: string; at: number }
  sources: {
    code: string
    status: string
    date?: string
    since?: string
    through?: string
    at?: number
    vintage?: string
  }[]
  audit: Audit
}
export type Filters = { asof: string; draft: string; topic: string }
export type Props = {
  filters: Filters & { update: (patch: Partial<Filters>) => void }
  progress?: MacroProgress
  stamp?: number
  revision: number
  climate?: MacroHead
  snapshots?: Record<string, { rows: [string, number][]; failed?: boolean }>
  choose: (code: string) => void
  catalog: Catalog
}
export const num = (n?: N, decimals = 2) =>
  n == null
    ? '—'
    : n.toLocaleString('zh-CN', { maximumFractionDigits: decimals, minimumFractionDigits: decimals })
export const delta = (v?: N, u = '%') => {
  if (v == null) return '—'
  const decimals = u === 'bp' ? 0 : 2
  const precision =
    Math.abs(v) > 0
      ? Math.min(5, Math.max(decimals, -Math.floor(Math.log10(Math.abs(v))) + 1))
      : decimals
  return (v > 0 ? '+' : v < 0 ? '−' : '') + num(Math.abs(v), precision) + u
}
export const month = (t?: string | null) => t?.slice(0, 7) ?? '—'
export const tone = (v: N) => (v == null || !v ? '' : v > 0 ? 'mx-up' : 'mx-down')
export const fred = (code: string) =>
  'https://alfred.stlouisfed.org/series?seid=' + encodeURIComponent(code)
