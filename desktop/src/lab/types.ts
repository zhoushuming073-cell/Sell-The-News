import { command } from '../platform/command'
import type { Mode } from '../model'

export const api = <T>(op: string, data: object = {}) => command<T>('lab', op, data)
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
  signals?: boolean
  signalSource?: 'watch' | 'market'
  dayProtection?: boolean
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
  manifest?: RunManifest
}
export type RunManifest = {
  channels?: {
    priceAdjustment?: 'all' | 'asof_raw'
    revision?: string
    fingerprint: string
    days: number
    rows: number
    symbols: number
    start: string
    end: string
    scope?: 'market' | 'watch'
    omitted?: number
    note?: string
  }
  schema: string
  runId: string
  createdAt: string
  strategy: {
    id?: string
    name: string
    version: number
    digest: string
    snapshotDigest: string
    files: { path: string; bytes: number; sha256: string }[]
  }
  config: {
    digest: string
    values: Config
    start?: string
    end?: string
    symbols: string[]
    benchmark?: string
    mode?: string
    dividend?: string
    intraday: boolean
    parameters: Params
  }
  data: {
    fingerprint?: string
    groups: Record<string, { count: number; bytes: number; files: RecordRow[] }>
  }
  pointInTime: {
    start?: string
    end?: string
    companyActions: boolean
    historicalAssetMaster: boolean
    calendar: boolean
    warning?: string | null
  }
  replay: { source: string; network: string; sandbox: boolean; status: string }
  result?: { engine?: string; audit?: Record<string, unknown> }
}
export type RecordRow = Record<string, unknown>
export type Trade = RecordRow & {
  symbol: string
  exitSymbol?: string
  signal?: string
  entryOrder?: number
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
export type TickerChange = {
  date: string
  symbol: string
  quoteSymbol: string
  cusip: string
  actionId: string
  qty: number
  close: number | null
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
  openInvested?: number
  staleValue?: number
  cashRatio: number
}
export type Result = {
  periods: { months: Record<string, number>; years: Record<string, number> }
  distribution: Record<string, number>
  stress?: { name: string; return: number; impact: number }[]
  attribution?: {
    symbol: string
    trades: number
    gross: number
    net: number
    fees: number
    slip: number
    contribution: number | null
    winRate: number | null
  }[]
  days: Day[]
  metrics: Metric
  trades: Trade[]
  orders: RecordRow[]
  logs: RecordRow[]
  warnings: string[]
  audit: Record<string, unknown> & {
    renames?: TickerChange[]
    channels?: {
      priceAdjustment?: 'all' | 'asof_raw'
      scope?: 'market' | 'watch'
      fingerprint: string
      days: number
      rows: number
      symbols: number
      covered: number
      missing: number
      noQuote: number
      scaled: number
      skippedOpen: number
      entered: number
      midExits: number
      sameDayExits: number
      checkedRaw?: number
      maxCloseError?: number
      identityChanges?: number
      identityUpgrades?: number
    }
    protection?: {
      checked: number
      sameDayExits: number
      midExits: number
      timeouts: number
      conflicts: number
    }
    execution?: {
      days: number
      fills: number
      openUtilization: number
      maxOpenExposure: number
      staleDays: number
      staleSymbols: string[]
      terminalStale: number
      maxStaleValue: number
      maxCashError: number
      maxNavError: number
      maxFeeError: number
      checkedPrices: number
      checkedOpenEntries: number
      checkedBracketExits: number
      checkedActions?: number
      checkedBracketDays?: number
      lateDistributions?: number
      lateIncome?: number
      dividendDelta?: number
      dividendRounding?: number
    }
  }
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
  portfolios?: PaperPortfolio[]
  live?: Live
}
export type PaperPortfolio = {
  id: string
  name: string
  capital: number
  cash: number
  equity?: number
  realizedPnl?: number
  turnover?: number
  positions?: {
    symbol: string
    qty: number
    price: number
    marketValue: number
    pnl: number
    weight: number | null
  }[]
  risk?: { grossRatio: number | null; largestWeight: number; breaches: { code: string }[]; ok: boolean }
  trades?: number
}
export const num = (n: unknown, precision = 2) =>
  typeof n === 'number' && Number.isFinite(n)
    ? n.toLocaleString('en-US', { minimumFractionDigits: precision, maximumFractionDigits: precision })
    : '—'
export const pct = (n: unknown) =>
  typeof n === 'number' && Number.isFinite(n) ? num(n * 100) + '%' : '—'
export const metrics: Record<string, [string, boolean?]> = {
  capital: ['初始资金'],
  final: ['最终资产'],
  profit: ['净利润'],
  total: ['总收益率', true],
  cagr: ['CAGR', true],
  drawdown: ['最大回撤', true],
  sharpe: ['Sharpe'],
  count: ['平仓笔数'],
  openPositions: ['未平仓批次'],
  openPnl: ['未平仓浮动盈亏'],
  openNotional: ['未平仓名义金额'],
  win: ['胜率', true],
  fees: ['总手续费'],
  slip: ['滑点成本'],
  conflicts: ['路径冲突'],
  vol: ['年化波动', true],
  sortino: ['Sortino'],
  calmar: ['Calmar'],
  alpha: ['Alpha', true],
  beta: ['Beta'],
  trackingError: ['跟踪误差', true],
  information: ['信息比率'],
  var95: ['日 VaR 95%', true],
  cvar95: ['日 CVaR 95%', true],
  skew: ['收益偏度'],
  bestDay: ['最佳日收益', true],
  worstDay: ['最差日收益', true],
  positiveDays: ['盈利交易日'],
  negativeDays: ['亏损交易日'],
  maxDrawdownDays: ['最长回撤天数'],
  maxExposure: ['最大资金暴露', true],
  costBps: ['交易成本 / bp'],
  payoff: ['盈亏比'],
  pf: ['Profit Factor'],
  expectancy: ['每笔净期望'],
  meanDays: ['平均持有日'],
  turnover: ['双边换手', true],
  utilization: ['资金利用率', true],
  openUtilization: ['平均开盘仓位', true],
}
export const format = (key: string, n: unknown) =>
  metrics[key]?.[1]
    ? pct(n)
    : num(
        n,
        ['count', 'conflicts', 'positiveDays', 'negativeDays', 'maxDrawdownDays'].includes(key) ? 0 : 2,
      )
export type Page = '搭建' | '策略' | '回测' | '任务' | '结果' | '对比' | '实验' | '组合'
export type Submit = {
  channelCatalog?: string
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
  rebuild: (r: Run) => void
  ask: (label: string, text: string, done: (s: string) => void, value?: string) => void
  queue: (items: Submit[], priceAdjustment?: 'all' | 'asof_raw') => void
}
export const busy = (r: Run) => ['运行', '排队'].includes(r.status)

export function strategyConfig(defaults: Config, strategy: Strategy, preset?: Config): Config {
  const base = preset ?? defaults
  return {
    ...defaults,
    ...base,
    dividend: base.dividend ?? 'ex',
    signals: !strategy.check.native && !!base.signals,
    dayProtection: !strategy.check.native && !!base.dayProtection,
    intraday: !strategy.check.native && !base.market && base.mode === 'raw' && !!base.intraday,
    params: Object.fromEntries(
      Object.entries(strategy.check.params).map(([key, value]) => [key, preset?.params[key] ?? value]),
    ),
  }
}
