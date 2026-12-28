import { invoke } from '@tauri-apps/api/core'
import type { Mode } from '../model'

export const api = <T>(op: string, data: object = {}) => invoke<T>('lab', { op, data })
export type Params = Record<string, number | string | boolean>
export type Project = Record<string, string>
export type Check = {
  native?: string | null
  issues: { file: string; line: number; message: string }[]
  params: Params
  imports: string[]
}
export type Strategy = {
  id: string
  name: string
  project: Project
  version: number
  check: Check
  updated: string
}
export type Config = {
  start: string
  end: string
  capital: number
  symbols: string[]
  benchmark: string
  mode: Mode
  intraday?: boolean
  market: boolean
  feeFixed: number
  feeBps: number
  feeShare: number
  feeMin: number
  feeCap: number
  slipBps: number
  dividend: 'payable' | 'ex'
  fractional: boolean
  maxNames: number
  maxWeight: number
  maxGross: number
  stopLoss: number
  takeProfit: number
  maxDays: number
  frequency: string
  execution: string
  path: string
  params: Params
}
export type Metric = Record<string, number | null>
export type Study = {
  kind: string
  trial: number
  stage: string
  axes: string[]
  fold: number
  values: Params
  parent?: string
  seed?: number
}
export type Run = {
  study?: Study
  id: string
  name: string
  strategy: string
  strategyId: string
  updated: string
  version: number
  status: string
  config: Config
  metrics?: Metric
  error?: string
  archived: boolean
  note: string
  duration?: number
  group: string
  engine?: string
  fingerprint?: string
  digest: string
}
export type RecordRow = Record<string, unknown>
export type Trade = RecordRow & {
  symbol: string
  entryDate: string
  exitDate: string
  entry: number
  exit: number
  net: number
  ret: number
  days: number
  mae: number
  mfe: number
}
export type Day = {
  levels: Record<string, { stop: number | null; take: number | null }>
  rolling: number | null
  vol: number | null
  excess: number
  date: string
  equity: number
  receivable?: number
  receivableRatio?: number
  cash: number
  daily: number
  bench: Record<string, number>
  drawdown: number
  holdings: RecordRow[]
  notes: string[]
  decisions: RecordRow[]
  candidates: RecordRow[]
  rebalance: boolean
  ret: number
  invested: number
  cashRatio: number
}
export type Result = {
  periods: { months: Record<string, number>; years: Record<string, number> }
  distribution: Record<string, number>
  days: Day[]
  metrics: Metric
  trades: Trade[]
  orders: RecordRow[]
  logs: RecordRow[]
  warnings: string[]
  audit: Record<string, number>
  fingerprint: string
  version: string
}
export type Live = {
  logs?: { date: string; message: string }[]
  id: string
  progress: number
  cpu: string
  mb: number
  elapsed: number
  detail: string
  date: string
}
export type DB = {
  strategies: Strategy[]
  runs: Run[]
  presets: { id: string; name: string; strategyId?: string; config: Config }[]
  live?: Live
}
export const num = (n: unknown, precision = 2) =>
  typeof n === 'number'
    ? n.toLocaleString('en-US', { minimumFractionDigits: precision, maximumFractionDigits: precision })
    : '—'
export const pct = (n: unknown) => (typeof n === 'number' ? num(n * 100) + '%' : '—')
export const metrics: Record<string, [string, boolean?]> = {
  capital: ['初始资金'],
  final: ['最终资产'],
  profit: ['净利润'],
  total: ['总收益率', true],
  cagr: ['CAGR', true],
  drawdown: ['最大回撤', true],
  sharpe: ['Sharpe'],
  count: ['平仓笔数'],
  win: ['胜率', true],
  fees: ['总手续费'],
  slip: ['滑点成本'],
  conflicts: ['路径冲突'],
  vol: ['年化波动', true],
  sortino: ['Sortino'],
  calmar: ['Calmar'],
  alpha: ['Alpha', true],
  beta: ['Beta'],
  payoff: ['盈亏比'],
  pf: ['Profit Factor'],
  expectancy: ['每笔净期望'],
  meanDays: ['平均持有日'],
  turnover: ['双边换手', true],
  utilization: ['资金利用率', true],
}
export const format = (key: string, n: unknown) =>
  metrics[key]?.[1] ? pct(n) : num(n, ['count', 'conflicts'].includes(key) ? 0 : 2)
export type Page = '策略' | '回测' | '任务' | '结果' | '对比' | '实验'
export type Submit = {
  study?: Study
  id: string
  version: number
  config: Config
  name?: string
  fromRun?: string
  group?: string
}
export type Actions = {
  refresh: () => Promise<void>
  fail: (e: unknown) => void
  go: (p: Page) => void
  openRun: (r: Run) => void
  configure: (s: Strategy, c?: Config) => void
  ask: (label: string, text: string, done: (s: string) => void, value?: string) => void
  queue: (items: Submit[]) => void
}
export const busy = (r: Run) => ['运行', '排队'].includes(r.status)
