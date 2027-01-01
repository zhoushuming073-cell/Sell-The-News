import type { Config, DB, Project, Strategy } from './types.ts'
import type { LabLink } from '../navigation.ts'
import {
  channelTemplate,
  filteredChannelTemplate,
  isChannelTemplate,
  rotationTemplate,
} from './ChannelTemplate.ts'

export type Model = '1.8' | '1.9' | 'both' | 'either'

/** Coverage of the local history and the two frozen models, independent of trading rules. */
export function replayCaveat(
  c: Pick<Config, 'signals' | 'signalSource' | 'start' | 'end'>,
  priceAdjustment: SignalCatalog['priceAdjustment'] = 'all',
) {
  if (!c.signals) return ''
  const early = Boolean(c.start && c.start < '2016-07-05' && c.end >= '2016-01-04')
  return [
    c.signalSource === 'market' ? '动态名单存在历史缺口。' : '固定名单为事后选择。',
    priceAdjustment === 'asof_raw'
      ? '按当日原价及当时已知、已生效的公司行动调整窗口。'
      : '全复权信号换回当日原价，仍可能包含事后调整。',
    '模型用过 2026 年事后标注。',
    early && '本地日线始于 2016-01-04。形态最早可从 03-30 识别，126 日 Beta 自 07-05 起仅部分个股可用。',
  ]
    .filter(Boolean)
    .join('')
}
export const freezeNotice = '确认后才封存逐日信号。首次处理大区间可能较慢，完成后自动进入任务记录。'
export const modelTitles: Record<Model, string> = {
  '1.8': 'V1.8',
  '1.9': 'V1.9',
  both: '两版共识',
  either: '任一入选',
}
export type SignalCatalog = {
  priceAdjustment?: 'all' | 'asof_raw'
  ready: boolean
  start: string
  end: string
  symbols: string[]
  days: number
  rows: number
  fingerprint: string
  note: string
  v18: number
  v19: number
  both: number
}
export type BuilderDraft = {
  family: 'channel' | 'rotation'
  signalSource: 'watch' | 'market'
  model: Model
  direction: 'all' | 'up' | 'down' | 'range' | 'absent' | 'insufficient'
  firstOnly: boolean
  match?: 'split' | 'follow'
  subset?: { query: string; watch?: string[] }
  origin?: string
  v18: number
  shape: number
  entry: number
  strict19: boolean
  useBeta: boolean
  beta: number
  rank: 'model' | 'shape' | 'entry' | 'liquidity'
  weights: 'slots' | 'cash' | 'score'
  daily: number
  skipMid: boolean
  takeMid: boolean
  start: string
  end: string
  pool: 'covered' | 'custom'
  symbols: string
  capital: number
  benchmark: string
  count: number
  gross: number
  cap: number
  take: number
  stop: number
  days: number
  frequency: 'day' | 'week' | 'month'
  fee: number
  slip: number
  path: 'conservative' | 'optimistic'
  lookback: number
  momentum: number
}

export const shortId = (fingerprint?: string) => fingerprint?.slice(0, 10) || '—'
export const isSignalCatalog = (x?: SignalCatalog): x is SignalCatalog & { ready: true } =>
  !!x?.ready && !!x.symbols?.length && !!x.start && !!x.end && !!x.fingerprint

export function newDraft(
  catalog?: SignalCatalog,
  model: Model = '1.8',
  family: BuilderDraft['family'] = 'channel',
  source: BuilderDraft['signalSource'] = 'market',
): BuilderDraft {
  const rotation = family === 'rotation'
  return {
    family,
    model,
    signalSource: rotation ? 'watch' : source,
    start: catalog?.start || '',
    end: catalog?.end || '',
    pool: rotation ? 'custom' : 'covered',
    symbols: rotation ? 'AAPL, MSFT, NVDA, AMD, SPY' : '',
    benchmark: 'SPY',
    capital: 100000,
    count: 3,
    gross: 90,
    cap: 100,
    days: rotation ? 0 : 10,
    take: rotation ? 0 : 5,
    stop: 0,
    fee: 5,
    slip: 0,
    direction: 'all',
    firstOnly: true,
    v18: 50,
    shape: 70,
    entry: 70,
    strict19: false,
    useBeta: !rotation,
    beta: 2,
    rank: 'model',
    weights: 'slots',
    daily: 100,
    skipMid: true,
    takeMid: true,
    frequency: rotation ? 'month' : 'day',
    path: 'conservative',
    lookback: 20,
    momentum: 0,
  }
}

export function pickModel(d: BuilderDraft, model: Model): BuilderDraft {
  const score = (x: number, fallback: number) => (x >= 0 && x <= 100 ? x : fallback)
  // A cleared numeric input must not keep a different, now hidden model invalid.
  return {
    ...d,
    ...(model !== 'either' && d.match ? { match: undefined } : {}),
    model,
    v18: model === '1.9' ? score(d.v18, 50) : d.v18,
    shape: model === '1.8' ? score(d.shape, 70) : d.shape,
    entry: model === '1.8' ? score(d.entry, 70) : d.entry,
  }
}

export const timingOptions = {
  first: '每轮首次',
  all: '每个信号日',
  splitFirst: '单一首发',
  split: '模型分歧',
  follow: '同轮跟踪',
}
export type Timing = keyof typeof timingOptions
export function timingFor(d: BuilderDraft): Timing {
  if (d.model === 'either') {
    if (d.match === 'split') return d.firstOnly ? 'splitFirst' : 'split'
    if (d.match === 'follow') return 'follow'
  }
  return d.firstOnly ? 'first' : 'all'
}
export function selectTiming(value: Timing): Pick<BuilderDraft, 'firstOnly' | 'match'> {
  return {
    firstOnly: value === 'first' || value === 'splitFirst',
    match:
      value === 'follow' ? 'follow' : value === 'split' || value === 'splitFirst' ? 'split' : undefined,
  }
}
export const planModel = (d: BuilderDraft) => (d.model === 'either' && d.match ? d.match : d.model)

/** Reversal owns the panel's signal selection. Keep Beta, scores and trading choices editable. */
export function channelDraft(
  link: Pick<LabLink, 'model' | 'channelRange'>,
  previous?: BuilderDraft,
): BuilderDraft {
  const prior = previous?.family === 'channel' ? previous : newDraft()
  const d = pickModel(prior, link.model ?? prior.model)
  const range = link.channelRange
  if (!range) return d
  const base: BuilderDraft = {
    ...d,
    signalSource: range.scope,
    start: range.start,
    end: range.end,
    pool: 'covered',
    symbols: '',
    direction:
      d.direction === 'range' && (d.model === '1.8' || d.model === 'both') ? 'all' : d.direction,
  }
  delete base.subset
  delete base.match
  delete base.origin
  if (!range.panel) return base
  const history = range.panel === 'history'
  const filter = range.filter || 'first'
  const query = (range.search || '')
    .trim()
    .toUpperCase()
    .slice(0, history ? 24 : 50)
  const watch = filter === 'watch' ? range.watch || [] : undefined
  const hints = [history ? '来自买点复盘。' : '来自市场监测。']
  if (filter === 'strict') {
    base.model = '1.9'
    base.shape = base.entry = 80
    base.strict19 = true
    base.rank = 'model'
    hints.push('初始条件来自 V1.9 双高分提示。')
  }
  if (['formed', 'changed', 'lost', 'personal'].includes(filter))
    hints.push('通道变化与个人偏好仅供观察，不参与回测筛选。')
  if (query) hints.push('按代码包含「' + query + '」筛选。' + (history ? '' : '公司名称不参与匹配。'))
  if (watch) hints.push('只选当前自选中有字典记录的代码，自选名单含事后选择。')
  if (filter === 'history') hints.push('未按标注记录筛选，改用全池买点。')
  if (filter === 'channel' || filter === 'all') hints.push('仅交易触发模型买点的股票。')
  hints.push('回测使用冻结分数，Beta、门槛和排序按本页设置。')
  base.origin = hints.join('')
  if (query || watch) {
    base.pool = 'custom'
    base.subset = { query, watch }
  }
  const dir = range.direction
  base.direction =
    dir === 'up' || dir === 'down' || dir === 'range' || dir === 'absent' || dir === 'insufficient'
      ? dir
      : 'all'
  base.firstOnly =
    history || !['v18', 'v19', 'active', 'consensus', 'split', 'follow', 'strict'].includes(filter)
  if (d.model === 'either' && (filter === 'split' || filter === 'follow')) base.match = filter
  return base
}

export function symbolsFor(d: BuilderDraft, catalog?: SignalCatalog) {
  if (d.family === 'channel' && d.pool === 'covered') return catalog?.symbols ?? []
  if (d.family === 'channel' && d.subset) {
    const { query, watch } = d.subset
    const names = watch ? new Set(watch.map((s) => s.trim().toUpperCase())) : null
    return (catalog?.symbols ?? []).filter((s) => (!names || names.has(s)) && s.includes(query))
  }
  return [
    ...new Set(
      d.symbols
        .toUpperCase()
        .split(/[\s,，]+/)
        .filter(Boolean),
    ),
  ]
}

export function summaryName(d: BuilderDraft) {
  return (
    (d.family === 'rotation'
      ? '动量轮动'
      : d.model === 'either' && d.match
        ? timingOptions[timingFor(d)] + ' 通道'
        : modelTitles[d.model] + ' 通道') +
    ' · 前 ' +
    d.count +
    ' 只' +
    (d.days ? ' · ' + d.days + ' 日' : '')
  )
}

export function sourceFor(d: BuilderDraft): Project {
  const enhanced = (d.model === 'either' && d.match) || (d.model !== '1.8' && d.strict19 && !d.firstOnly)
  return {
    'main.py':
      d.family === 'rotation' ? rotationTemplate : enhanced ? filteredChannelTemplate : channelTemplate,
  }
}

export function matches(s: Strategy, project: Project) {
  return Object.keys(s.project).length === 1 && s.project['main.py'] === project['main.py']
}

// Only offer a visual round trip for settings the form can represent.
// Never silently drop per-share commissions or replace edited Python.
export function canRestore(c: Config, s?: Strategy) {
  if (
    !s ||
    !c.dayProtection ||
    Object.keys(s.project).length !== 1 ||
    (c.signals ? !isChannelTemplate(s.project['main.py']) : s.project['main.py'] !== rotationTemplate)
  )
    return false
  const draft = fromPreset(c)
  if (draft.match && s.project['main.py'] !== filteredChannelTemplate) return false
  if (!Object.hasOwn(modelTitles, draft.model) || !['day', 'week', 'month'].includes(draft.frequency))
    return false
  if (
    c.signals &&
    (!['slots', 'cash', 'score'].includes(draft.weights) ||
      !['all', 'up', 'down', 'range'].includes(draft.direction) ||
      !['shape', 'entry', 'liquidity', 'model'].includes(draft.rank))
  )
    return false
  const rebuilt = configFor(draft, c)
  const same = (a: unknown, b: unknown) =>
    typeof a === 'number' && typeof b === 'number'
      ? Math.abs(a - b) < 1e-10
      : JSON.stringify(a) === JSON.stringify(b)
  return (
    (Object.keys(c) as (keyof Config)[]).every((k) => k === 'params' || same(c[k], rebuilt[k])) &&
    [...new Set([...Object.keys(c.params), ...Object.keys(rebuilt.params)])].every((k) =>
      same(c.params[k], rebuilt.params[k]),
    )
  )
}

export function planPresets(db: DB) {
  const strategies = new Map(db.strategies.map((s) => [s.id, s]))
  return db.presets.filter((p) => p.strategyId && canRestore(p.config, strategies.get(p.strategyId)))
}

export function configFor(d: BuilderDraft, defaults: Config, catalog?: SignalCatalog): Config {
  const channel = d.family === 'channel'
  return {
    ...defaults,
    mode: 'raw',
    start: d.start,
    end: d.end,
    symbols:
      channel && d.pool === 'covered' && d.signalSource === 'market' ? [] : symbolsFor(d, catalog),
    market: channel && d.pool === 'covered' && d.signalSource === 'market',
    capital: d.capital,
    benchmark: d.benchmark.trim().toUpperCase(),
    maxWeight: d.cap / 100,
    maxNames: d.count,
    maxGross: d.gross / 100,
    maxDays: d.days,
    takeProfit: d.take / 100,
    stopLoss: d.stop / 100,
    feeBps: d.fee,
    feeFixed: 0,
    feeShare: 0,
    feeCap: 0,
    feeMin: 0,
    slipBps: d.slip,
    fractional: false,
    dividend: 'payable',
    execution: 'open',
    path: d.path,
    intraday: false,
    signals: channel,
    signalSource: channel ? d.signalSource : 'watch',
    dayProtection: true,
    frequency: channel ? 'day' : d.frequency,
    params: channel
      ? {
          source: planModel(d),
          direction: d.direction,
          first_only: d.firstOnly,
          use_beta: d.useBeta,
          min_beta: Number.isFinite(d.beta) ? d.beta : 2,
          v18_min: d.v18,
          shape_min: d.shape,
          entry_min: d.entry,
          strict19: d.strict19,
          rank_by: d.rank,
          weights: d.weights,
          daily_pct: d.daily,
          skip_mid: d.skipMid,
          take_mid: d.takeMid,
          scan: d.frequency,
        }
      : { lookback: d.lookback, minimum_pct: d.momentum },
  }
}

export function fromPreset(c: Config, catalog?: SignalCatalog): BuilderDraft {
  const v = c.params
  const match = v.source === 'split' || v.source === 'follow' ? v.source : undefined
  const d = newDraft(
    catalog,
    c.signals ? (match ? 'either' : (v.source as Model)) : '1.8',
    c.signals ? 'channel' : 'rotation',
  )
  const all =
    c.signals &&
    (c.market ||
      (!!catalog &&
        c.signalSource !== 'market' &&
        c.symbols.length === catalog.symbols.length &&
        c.symbols.every((s, i) => s === catalog.symbols[i])))
  const pct = (v: number) => Number((v * 100).toPrecision(12))
  return {
    ...d,
    signalSource: c.signalSource || 'watch',
    start: c.start,
    end: c.end,
    pool: all ? 'covered' : 'custom',
    symbols: all ? '' : c.symbols.join(', '),
    benchmark: c.benchmark,
    capital: c.capital,
    count: c.maxNames,
    gross: pct(c.maxGross),
    cap: pct(c.maxWeight),
    days: c.maxDays,
    take: pct(c.takeProfit),
    stop: pct(c.stopLoss),
    fee: c.feeBps,
    slip: c.slipBps,
    path: c.path === 'optimistic' ? 'optimistic' : 'conservative',
    frequency: (c.signals ? v.scan : c.frequency) as BuilderDraft['frequency'],
    ...(c.signals
      ? {
          direction: v.direction as BuilderDraft['direction'],
          firstOnly: !!v.first_only,
          ...(match ? { match } : {}),
          useBeta: !!v.use_beta,
          beta: Number(v.min_beta ?? 2),
          v18: Number(v.v18_min),
          shape: Number(v.shape_min),
          entry: Number(v.entry_min),
          strict19: !!v.strict19,
          rank: v.rank_by as BuilderDraft['rank'],
          weights: v.weights as BuilderDraft['weights'],
          daily: Number(v.daily_pct),
          skipMid: !!v.skip_mid,
          takeMid: !!v.take_mid,
        }
      : { lookback: Number(v.lookback), momentum: Number(v.minimum_pct) }),
  }
}

export function issueFor(d: BuilderDraft, catalog?: SignalCatalog) {
  const channel = d.family === 'channel'
  if (channel && !isSignalCatalog(catalog)) return '通道信号尚未就绪。请刷新或改用动量轮动。'
  if (channel && catalog && catalog.days < 2) return '当前信号不足两个交易日，尚不能模拟次开买入。'
  if (!d.start || !d.end || d.start >= d.end) return '请选择有效区间，至少留出一个后续交易日。'
  if (channel && catalog && (d.start < catalog.start || d.end > catalog.end))
    return '信号覆盖 ' + catalog.start + ' 至 ' + catalog.end + '。请调整区间。'
  const symbols = symbolsFor(d, catalog)
  const market = channel && d.pool === 'covered' && d.signalSource === 'market'
  if (channel && d.pool === 'custom' && d.subset && !symbols.length)
    return '当前代码筛选在信号库中无匹配项，请编辑指定股票或切换全库。'
  if (!market && (!symbols.length || symbols.length > 512)) return '请指定 1 至 512 个不同代码。'
  const symbolPattern = /^[A-Z][A-Z0-9.-]{0,14}$/
  if (!symbolPattern.test(d.benchmark.trim().toUpperCase())) return '请填写有效的基准代码。'
  if (!market && symbols.some((s) => !symbolPattern.test(s)))
    return '请检查股票代码，使用空格或逗号分隔。'
  if (channel && catalog) {
    if (d.direction === 'absent' || d.direction === 'insufficient')
      return '无通道或历史不足的股票没有可交易买点，请改选通道方向。'
    if (d.useBeta && (!Number.isFinite(d.beta) || d.beta < -100)) return '请填写有效的 Beta 门槛。'
    if (d.pool === 'custom') {
      const allowed = new Set(catalog.symbols)
      const missing = symbols.filter((s) => !allowed.has(s))
      if (missing.length)
        return (
          '信号库未覆盖 ' + missing.slice(0, 4).join('、') + (missing.length > 4 ? ' 等标的。' : '。')
        )
    }
    if (d.direction === 'range' && (d.model === '1.8' || d.model === 'both'))
      return 'V1.8 没有震荡通道。请选择其他方向或使用 V1.9。'
    if (![d.v18, d.shape, d.entry, d.daily].every((x) => x >= 0 && x <= 100) || !d.daily)
      return '评分应在 0–100 之间，每次预算须大于 0%。'
    if (d.model !== '1.8' && d.strict19 && Math.max(d.shape, d.entry) === 100)
      return '严格高于 100 分没有可选信号。'
  } else if (
    !Number.isInteger(d.lookback) ||
    d.lookback < 1 ||
    d.lookback > 511 ||
    !Number.isFinite(d.momentum) ||
    d.momentum < -100
  )
    return '请检查动量门槛和回看期，回看期为 1–511 个交易日。'
  if (!Number.isFinite(d.capital) || d.capital <= 0) return '初始资金须大于 0。'
  if (!Number.isInteger(d.count) || d.count < 1 || d.count > 512) return '持仓数须为 1–512 之间的整数。'
  if (!Number.isInteger(d.days) || d.days < 0) return '持有日数须为非负整数，0 表示不限制。'
  if (![d.gross, d.cap].every((x) => x > 0 && x <= 100))
    return '总仓和单股上限均须大于 0% 且不超过 100%。'
  if (!Number.isFinite(d.take) || d.take < 0 || !(d.stop >= 0 && d.stop < 100))
    return '止盈须为非负数，止损须在 0% 至 100% 之间。'
  if (!Number.isFinite(d.fee) || d.fee < 0 || !(d.slip >= 0 && d.slip < 10000))
    return '成本不能为负，单边滑点须低于 10,000 bp。'
  return ''
}
