import { command } from '../platform/command'
import type { Candle, Drawing } from './ChannelChart'

export type Pool = 'fixed' | 'market'
export type Mode = 'base' | 'live' | number
export type Side = 'up' | 'down' | 'range' | 'absent' | 'insufficient'
export type Target = '1.8' | '1.9' | 'both' | 'either'
export type Tags = Record<string, [string, number]>
export type Edits = {
  shape?: number
  entry?: number
  tags?: string[]
  direction?: Side
  note?: string
  decision?: 'keep' | 'reject' | 'skip'
  drawing?: Drawing
}
export type Review = {
  id: number
  blind_id: number
  seen: number
  aided: number
  stamp: string | null
  doc: Edits
  canUndo: boolean
  report?: number
  targets?: string[]
  converted?: boolean
  readOnly?: string
  undo?: number
}
export type Model = {
  v0: number[] | null
  v1: number[] | null
  side: Side
  quality: number | null
  pos: number | null
  shape: number | null
  entry: number | null
  v18: number | null
  passed: boolean
  s18: boolean
  s19: boolean
  f18: boolean
  f19: boolean
  beta: number | null
  hit: number | null
  brief: number | null
  failed: number | null
}
export type Score = {
  shape: number | null
  entry: number | null
  v18: number | null
  risk: number
  relevance: number
  structure: number
  timing: number
  direction: number
  upper: number
  lower: number
}
export type BoardRow = Pick<
  Model,
  'side' | 'shape' | 'entry' | 'v18' | 'passed' | 'pos' | 'beta' | 's18' | 's19' | 'f18' | 'f19'
> & {
  day?: string
  symbol: string
  company: string
  close: number | null
  done: boolean
  adjusted: Score
  previousSide?: Side | null
  effect?: number
}
export type State = {
  mode: Mode
  total: number
  examples: Record<string, number>
  generation: number
  pending: number
  trained: string | null
  auto: boolean
}
export type Progress = {
  running?: boolean
  stamp?: string
  note?: string
  error?: string
  n?: number
  total?: number
}
export type Dataset = {
  days: string[]
  created: string
  revision: string
  source: string
  rows: number
  symbols: string[]
  quarantined: number
  priceAdjustment?: string
}
export type Info = {
  catalog: Partial<Record<Pool, Dataset>>
  tags: Tags
  state: State
  progress: Progress
}
export type Board = {
  rows: BoardRow[]
  count: number
  totals: Record<string, number>
  size: number
  completed: number
  mode: Mode
  session?: { scanned: number; missing: number; unmatched: number; raw_count: number }
}
export type Result = {
  blocked: boolean
  mid: number
  hit: string | null
  closed: string | null
  broken: string | null
  recovered: string | null
  failed: boolean | null
}
export type Legacy = {
  source: string
  day: string
  symbol: string
  summary: string
  ref: string
  note?: string
}
export type Full = {
  day: string
  symbol: string
  company: string
  bars: Candle[]
  future: Candle[]
  n: number
  stamp: string
  review: Review
  model: Model | null
  personal: Score | null
  mode: Mode
  outcome: Record<string, Result>
  previous?: { day: string; model: Model; change: 'formed' | 'changed' | 'lost' | null }
  trail?: { date: string; model: Model; outcome: Record<string, Result> }[]
  legacy: Legacy[]
  archive?: Drawing | null
}
export type Saved = {
  review: Review
  state: State
  personal: Score | null
  before: Score | null
  related: { symbol: string; metric: string; old: number; new: number; change: number }[]
}
export type Metric = {
  n: number
  improved?: number
  worse?: number
  trained?: number
  issuers?: number
  unit?: string
  examples?: {
    id: number
    symbol: string
    day: string
    pool: Pool
    base: number
    online: number
    candidate: number
  }[]
  tested: number
  reason?: string
  loss: number
  baseline: number
  online: number
  cut: string
  width: number
}
export type Version = {
  id: number
  digest?: string
  stamp: string
  report: Record<string, Metric>
  origin: string
  state: string
  count: number
}
export type History = {
  id: number
  stamp: string
  symbol: string
  day: string
  seen: number
  undo: number
  doc: Edits
  pool: Pool
}
export type Center = {
  state: State
  versions: Version[]
  legacy: Record<string, number>
  history: History[]
  reviewed: number
  post: number
  blind: number
  events: number
}
export const rpc = <T>(op: string, body: object = {}) =>
  command<T>('reversal', op, { ...body, version: 7, op })
export const sides: Record<Side, string> = {
  up: '上行',
  down: '下行',
  range: '震荡',
  absent: '无通道',
  insufficient: '历史不足',
}
export const fmt = (v: number | null | undefined, n = 1) => (v == null ? '—' : v.toFixed(n))
export const diff = (v: number) =>
  !Number.isFinite(v) || Math.abs(v) < 0.05 ? '' : (v > 0 ? '+' : '') + v.toFixed(1)
export const when = (s: string | null) =>
  s
    ? new Date(s).toLocaleString('zh-CN', {
        month: '2-digit',
        day: '2-digit',
        hour: '2-digit',
        minute: '2-digit',
        second: '2-digit',
        hour12: false,
      })
    : '—'
export const versionLabel = (m: Mode) =>
  m === 'live' ? '即时学习' : m === 'base' ? '原始评分' : '偏好版 #' + m
export const describe = (d: Edits) =>
  [
    d.decision && { keep: '保留', reject: '剔除', skip: '跳过' }[d.decision],
    d.direction && sides[d.direction],
    ...(d.tags || []),
    d.shape != null ? '形态 ' + d.shape : '',
    d.entry != null ? '买点 ' + d.entry : '',
    d.drawing ? '手工标记' : '',
    d.note,
  ]
    .filter(Boolean)
    .join(' · ') || '已撤销'
export const asOf = (days: string[], value: string) =>
  days.filter((d) => d <= value).at(-1) ?? days[0] ?? ''
export const keyOf = (r: { symbol: string; day?: string }, day: string) =>
  r.symbol + '/' + (r.day || day)
export const historyTitle = (pool: Pool) => (pool === 'fixed' ? '原 100 股' : '动态市场')
