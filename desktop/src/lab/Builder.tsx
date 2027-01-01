import { useEffect, useRef, useState, useMemo } from 'react'
import {
  ArrowRight,
  CircleAlert,
  CodeXml,
  GitCompareArrows,
  Database,
  FileCode2,
  Play,
  RefreshCw,
  Save,
  Settings2,
} from 'lucide-react'
import { Dialog } from '../Dialogs'
import { api, num, type Actions, type Config, type DB, type Strategy, type Submit } from './types'
import {
  channelDraft,
  configFor,
  freezeNotice,
  fromPreset,
  isSignalCatalog,
  issueFor,
  matches,
  modelTitles,
  newDraft,
  pickModel,
  planPresets,
  replayCaveat,
  shortId,
  sourceFor,
  summaryName,
  symbolsFor,
  timingFor,
  timingOptions,
  selectTiming,
  type BuilderDraft,
  type Model,
  type SignalCatalog,
} from './planBuilder'
import { filteredChannelTemplate } from './ChannelTemplate'
import type { LabLink } from '../navigation'
import { readCatalog } from './signalCatalog'
import './builder.css'

const directions = { all: '全部方向', up: '上行通道', down: '下行通道', range: '震荡通道' }
const allDirections = { ...directions, absent: '无通道', insufficient: '历史不足' }
const scans = { day: '每日', week: '每周首个交易日', month: '每月首个交易日' }
const weights = { slots: '等额分仓', cash: '按可用资金平分', score: '按分数加权' }
const ranks = { model: '模型分数', shape: '形态分', entry: '买点分', liquidity: '当日成交额' }
const money = (v: number) => num(v, 0)
type NumericKey = {
  [K in keyof BuilderDraft]-?: BuilderDraft[K] extends number ? K : never
}[keyof BuilderDraft]
export type Drafts = Partial<Record<BuilderDraft['family'], BuilderDraft>> & {
  last?: BuilderDraft['family']
}
export type PlanStart = (prepare: () => Promise<Submit[]>) => void

function select<T extends string>(
  label: string,
  value: T,
  options: Partial<Record<T, string>>,
  onPick: (v: T) => void,
) {
  return (
    <label className="vb-field">
      <span>{label}</span>
      <select aria-label={label} value={value} onChange={(e) => onPick(e.target.value as T)}>
        {Object.entries(options).map(([k, v]) => (
          <option key={k} value={k}>
            {String(v)}
          </option>
        ))}
      </select>
    </label>
  )
}

function toMessage(error: unknown) {
  return error instanceof Error ? error.message : String(error)
}

export function Builder({
  db,
  defaults,
  actions,
  location,
  ready,
  loading,
  start,
  memory,
}: {
  db: DB
  defaults: Config
  actions: Actions
  location: LabLink
  ready: boolean
  loading: boolean
  start: PlanStart
  memory: { current: Drafts }
}) {
  const [catalogs, setCatalogs] = useState<Partial<Record<'watch' | 'market', SignalCatalog>>>({})
  const [retry, reload] = useState(0)
  const [error, setError] = useState('')
  const [info, note] = useState('')
  const [pending, setPending] = useState(false)
  const [showSource, preview] = useState(false)
  const mayFallback = useRef(!memory.current.channel && !location.channelRange)
  const [fallback, showFallback] = useState(false)
  const [selection, update] = useState<BuilderDraft>(() => {
    if (location.model || location.channelRange) return channelDraft(location, memory.current.channel)
    const family = memory.current.last || 'channel'
    return memory.current[family] || newDraft(undefined, undefined, family)
  })
  const lastLocation = useRef(location)
  const d = selection
  const channel = d.family === 'channel'
  const source = d.signalSource
  const market = source === 'market'
  const cat = catalogs[source]
  const coverage = isSignalCatalog(cat)
  const fetching = channel && !cat && !error
  const symbols = symbolsFor(d, cat)
  const plans = useMemo(() => planPresets(db), [db])
  const project = sourceFor(d)
  const config = configFor(d, defaults, cat)
  const locked = loading || pending
  const risk = issueFor(d, cat)
  const changedScore = d.v18 !== 50 || d.shape !== 70 || d.entry !== 70 || d.strict19
  const timing = timingFor(d)
  const unsupportedDirection = d.direction === 'absent' || d.direction === 'insufficient'
  const directionChoices = unsupportedDirection ? allDirections : directions

  function commit(value: BuilderDraft) {
    memory.current[value.family] = value
    memory.current.last = value.family
    update(value)
    note('')
  }
  function set(diff: Partial<BuilderDraft>) {
    commit({ ...d, ...diff })
  }
  function switchTo(family: BuilderDraft['family']) {
    if (family === d.family) return
    const previous = memory.current[family]
    const fresh = newDraft(family === 'rotation' ? catalogs.watch : catalogs.market, '1.8', family)
    commit(
      previous ??
        (family === 'rotation'
          ? { ...fresh, start: fresh.start || defaults.start, end: fresh.end || defaults.end }
          : fresh),
    )
  }
  useEffect(() => {
    if (lastLocation.current === location) return
    lastLocation.current = location
    if (location.model || location.channelRange) {
      if (location.channelRange) {
        mayFallback.current = false
        showFallback(false)
        // A foreground V7 update can advance the dictionary without changing
        // the pool. Re-read coverage even when returning to the same source.
        if (channel && source === location.channelRange.scope) refresh()
      }
      commit(channelDraft(location, memory.current.channel))
    }
  }, [location])
  useEffect(() => {
    if (!channel) return
    let active = true
    setError('')
    const tryWatch = () => {
      if (!mayFallback.current || source !== 'market') return false
      mayFallback.current = false
      showFallback(true)
      update((current) =>
        current.family === 'channel' && current.signalSource === 'market'
          ? { ...current, signalSource: 'watch', pool: 'covered', symbols: '', start: '', end: '' }
          : current,
      )
      return true
    }
    readCatalog(source)
      .then((result) => {
        if (!active) return
        if (!isSignalCatalog(result) && tryWatch()) return
        if (!result) throw Error('没有返回信号库信息。')
        setCatalogs((prev) => ({ ...prev, [source]: result }))
        if (isSignalCatalog(result)) {
          mayFallback.current = false
          update((current) => {
            if (
              current.signalSource !== source ||
              current.family !== 'channel' ||
              current.start ||
              current.end
            )
              return current
            return { ...current, start: result.start, end: result.end }
          })
        }
      })
      .catch((e) => {
        if (!active) return
        if (tryWatch()) return
        setCatalogs((prev) => ({ ...prev, [source]: undefined }))
        setError(toMessage(e))
      })
    return () => {
      active = false
    }
  }, [source, channel, retry])
  useEffect(() => {
    memory.current[d.family] = d
    memory.current.last = d.family
  }, [d])
  function refresh() {
    setError('')
    setCatalogs((p) => ({ ...p, [source]: undefined }))
    reload((n) => n + 1)
  }
  function changePool(nextSource: BuilderDraft['signalSource']) {
    mayFallback.current = false
    showFallback(false)
    const full = catalogs[nextSource]
    setError('')
    set({
      signalSource: nextSource,
      pool: 'covered',
      symbols: '',
      origin: undefined,
      subset: undefined,
      start: full?.start || '',
      end: full?.end || '',
    })
  }
  const number = (
    label: string,
    key: NumericKey,
    opts: { min?: number; max?: number; integer?: boolean } = {},
  ) => (
    <label className="vb-field">
      <span>{label}</span>
      <input
        type="number"
        aria-label={label}
        min={opts.min ?? 0}
        max={opts.max}
        step={opts.integer ? 1 : 'any'}
        required
        value={Number.isFinite(d[key]) ? d[key] : ''}
        onChange={(e) => set({ [key]: e.currentTarget.valueAsNumber })}
      />
    </label>
  )
  const bool = (label: string, k: 'skipMid' | 'takeMid' | 'strict19' | 'useBeta') => (
    <label className="vb-switch">
      <input type="checkbox" checked={d[k]} onChange={(e) => set({ [k]: e.target.checked })} />
      {label}
    </label>
  )
  async function ensureStrategy(preset?: string) {
    // Read and verify the catalog again at the explicit action boundary.
    if (channel) {
      const current = await readCatalog(source)
      if (!isSignalCatalog(current) || current.fingerprint !== cat?.fingerprint) {
        refresh()
        throw Error('信号版本发生变化，请复核区间并重新确认。')
      }
    }
    let strategy = db.strategies.find((s) => matches(s, project))
    const created = !strategy
    if (!strategy) {
      strategy = await api<Strategy>('save', {
        id: '',
        name: channel
          ? project['main.py'] === filteredChannelTemplate
            ? '通道选股 · V7 筛选'
            : '通道选股 · 可视化'
          : '动量轮动 · 可视化',
        project,
      })
    }
    if (strategy.check.issues.length) throw Error(strategy.check.issues[0].message)
    if (created || preset) {
      await api('preset', { name: preset || summaryName(d), strategyId: strategy.id, config })
    }
    return strategy
  }
  function save() {
    if (locked || risk) return
    actions.ask(
      '保存可视化预设',
      '保存策略源码及本次参数，原策略和历史记录不变。',
      (name) => {
        if (!name.trim()) return actions.fail('预设名称不能为空。')
        setPending(true)
        ensureStrategy(name.trim())
          .then(async () => {
            await actions.refresh()
            note('已保存「' + name.trim() + '」')
          })
          .catch(actions.fail)
          .finally(() => setPending(false))
      },
      summaryName(d),
    )
  }
  function loadPlan(value: string) {
    const preset = plans.find((p) => p.id === value)
    if (!preset) return
    mayFallback.current = false
    showFallback(false)
    const restored = fromPreset(preset.config, catalogs[preset.config.signalSource || 'watch'])
    commit(restored)
    note('已载入「' + preset.name + '」')
  }
  function run(compare = false) {
    if (locked || !ready || risk) return
    const list = compare ? (['1.8', '1.9'] as Model[]).map((model) => ({ ...d, model })) : [d]
    const issue = list.map((s) => issueFor(s, cat)).find(Boolean)
    if (issue) return actions.fail(issue)
    const title = list.map(summaryName).join('　/　')
    const text = [
      title,
      d.start +
        ' 至 ' +
        d.end +
        '　' +
        (config.market ? '动态美股' : symbols.length + ' 个标的') +
        '　基准 ' +
        config.benchmark,
      money(d.capital) + ' USD　单边费率 ' + d.fee + ' bp　滑点 ' + d.slip + ' bp',
      channel
        ? allDirections[d.direction] +
          ' · ' +
          (compare ? (d.firstOnly ? '每轮首次' : '每个信号日') : timingOptions[timing]) +
          ' · ' +
          ranks[d.rank] +
          '降序'
        : '',
      channel
        ? [
            (compare || d.model !== '1.9') && '1.8 反弹分 ≥ ' + d.v18,
            (compare || d.model !== '1.8') &&
              '1.9 形态 / 买点 ' + (d.strict19 ? '>' : '≥') + ' ' + d.shape + ' / ' + d.entry,
            d.useBeta && 'Beta > ' + d.beta,
          ]
            .filter(Boolean)
            .join('，')
        : '',
      channel
        ? '字典版本 ' + shortId(cat?.fingerprint) + ' · ' + replayCaveat(config, cat?.priceAdjustment)
        : '日线动量排名，次日开盘调仓。',
      channel && d.origin && d.pool === 'custom' && d.subset ? d.origin : '',
      compare ? '分别使用两版各自的分数线与轨道，提交两个独立任务。' : '',
      channel && market ? freezeNotice : '',
      '本地运行生成的 Python 策略，首次运行会保存源码和预设。仅模拟交易。',
    ]
      .filter(Boolean)
      .join('\n')
    actions.ask('确认运行本地 LEAN', text, () => {
      start(async () => {
        const s = await ensureStrategy()
        const group = compare ? crypto.randomUUID() : undefined
        return list.map((x) => ({
          id: s.id,
          version: s.version,
          config: configFor(x, defaults, cat),
          name: summaryName(x),
          group,
          channelCatalog: channel ? cat?.fingerprint : undefined,
        }))
      })
    })
  }
  const maxtotal =
    Number.isFinite(d.gross) && Number.isFinite(d.count) && Number.isFinite(d.cap)
      ? Math.min(d.gross, d.cap * d.count)
      : 0
  const numOfSignals = coverage
    ? {
        '1.8': cat.v18,
        '1.9': cat.v19,
        both: cat.both,
        either: cat.v18 + cat.v19 - cat.both,
      }
    : undefined
  const heading = channel ? '通道选股' : '动量轮动'
  const singleLimit =
    d.weights === 'slots' || !channel ? Math.min(d.cap, d.gross / d.count) : Math.min(d.cap, d.gross)

  return (
    <>
      <form
        className="config vb"
        onSubmit={(e) => {
          e.preventDefault()
          run()
        }}
        onInvalidCapture={(e) => {
          const group = (e.target as HTMLElement).closest('details')
          if (group) group.open = true
        }}
      >
        <div className="tools vb-toolbar">
          <strong>策略搭建</strong>
          <div className="vb-segment" aria-label="策略类型">
            <button type="button" aria-pressed={channel} onClick={() => switchTo('channel')}>
              通道选股
            </button>
            <button type="button" aria-pressed={!channel} onClick={() => switchTo('rotation')}>
              动量轮动
            </button>
          </div>
          <div className="spacer" />
          {!!plans.length && (
            <select
              className="vb-preset"
              value=""
              aria-label="读取搭建预设"
              onChange={(e) => loadPlan(e.target.value)}
            >
              <option value="" disabled>
                读取预设
              </option>
              {plans.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </select>
          )}
          <button type="button" disabled={!!risk || locked} onClick={save}>
            <Save />
            保存预设
          </button>
          <button type="button" onClick={() => preview(true)}>
            <FileCode2 />
            查看源码
          </button>
        </div>
        <div className="scroll vb-scroll">
          <div className="vb-wrap">
            <div className="vb-main">
              <section>
                <h3>
                  <span>
                    <i>01</i>
                    {channel ? '选股模型' : '动量选股'}
                  </span>
                  {channel && <small>原版首次信号 · 全库</small>}
                </h3>
                {channel ? (
                  <>
                    {d.origin && <p className="vb-origin">{d.origin}</p>}
                    <div className="vb-models">
                      {(Object.keys(modelTitles) as Model[]).map((k) => (
                        <button
                          type="button"
                          key={k}
                          aria-pressed={k === d.model}
                          aria-label={modelTitles[k]}
                          onClick={() => commit(pickModel(d, k))}
                        >
                          <strong>{modelTitles[k]}</strong>
                          <span>
                            {k === '1.8'
                              ? '反弹'
                              : k === '1.9'
                                ? '双分'
                                : k === 'both'
                                  ? '交集'
                                  : '并集'}{' '}
                            · {numOfSignals?.[k] ?? '—'}
                          </span>
                        </button>
                      ))}
                    </div>
                    <div className="vb-grid three">
                      {select('通道方向', d.direction, directionChoices, (direction) =>
                        set({ direction }),
                      )}
                      {select(
                        '选股时机',
                        timing,
                        d.model === 'either'
                          ? timingOptions
                          : { first: timingOptions.first, all: timingOptions.all },
                        (value) => set(selectTiming(value)),
                      )}
                      {select('降序排名', d.rank, ranks, (rank) => set({ rank }))}
                    </div>
                    {d.match && (
                      <p>
                        {timing === 'splitFirst'
                          ? '仅一版当天首发，排除两版同日首发。'
                          : timing === 'split'
                            ? '仅一版当天发出提示，排除两版同时提示。'
                            : '当天有提示且两版均未首发，只看同轮后续信号。'}
                      </p>
                    )}
                    <div className="vb-grid score">
                      {d.model !== '1.9' && number('V1.8 反弹分 ≥', 'v18', { max: 100 })}
                      {d.model !== '1.8' && (
                        <>
                          {number('形态分 ' + (d.strict19 ? '>' : '≥'), 'shape', { max: 100 })}
                          {number('买点分 ' + (d.strict19 ? '>' : '≥'), 'entry', { max: 100 })}
                        </>
                      )}
                      {d.model !== '1.8' && bool('严格高于', 'strict19')}
                      <button
                        type="button"
                        className="vb-link"
                        onClick={() => set({ v18: 50, shape: 70, entry: 70, strict19: false })}
                      >
                        恢复原分数线
                      </button>
                    </div>
                    <div className="vb-beta">
                      {bool('限制 Beta', 'useBeta')}
                      {d.useBeta && number('Beta >', 'beta', { min: -100 })}
                      <small>
                        {d.useBeta
                          ? '用截至当日的 126 日收益对 SPY 回归，缺值排除。'
                          : '已取消 Beta 限制'}
                      </small>
                    </div>
                  </>
                ) : (
                  <>
                    <div className="vb-grid">
                      {number('回看交易日', 'lookback', { min: 1, max: 511, integer: true })}
                      {number('最低涨幅 %', 'momentum', { min: -100 })}
                      {select('调仓频率', d.frequency, scans, (frequency) => set({ frequency }))}
                    </div>
                    <p>
                      每日累积历史，调仓时按区间涨幅排序。卖出离开排名的股票，对前列股票等权调仓。预热期包含在回测区间内。
                    </p>
                  </>
                )}
              </section>
              <section>
                <h3>
                  <span>
                    <i>02</i>资金分配
                  </span>
                  <small>
                    {maxtotal > 0 ? '初始预算 ' + num((d.capital * maxtotal) / 100, 0) + ' USD' : ''}
                  </small>
                </h3>
                <div className="vb-grid three">
                  {number('最多持仓数', 'count', { min: 1, max: 512, integer: true })}
                  {number('总仓上限 %', 'gross', { max: 100 })}
                  {number('单股上限 %', 'cap', { max: 100 })}
                  {channel && (
                    <>
                      {select('分配方式', d.weights, weights, (weights) => set({ weights }))}
                      {number('单次新增上限 %', 'daily', { max: 100 })}
                      {select('选股频率', d.frequency, scans, (frequency) => set({ frequency }))}
                    </>
                  )}
                </div>
                {channel && (
                  <p>
                    {d.weights === 'slots'
                      ? '按持仓名额等分总仓，缺额留现金。'
                      : d.weights === 'cash'
                        ? '可用预算平分给当天入选股票。'
                        : '按模型分数比例分配可用预算，单股超限部分留现金。'}
                    单股目标至多 {num(singleLimit)}%，已有持仓不加仓。
                  </p>
                )}
              </section>
              <section>
                <h3>
                  <span>
                    <i>03</i>退出规则
                  </span>
                  <small>填 0 关闭对应条件</small>
                </h3>
                <div className="vb-grid three">
                  {number('最长持有日', 'days', { integer: true })}
                  {number('止盈 %', 'take')}
                  {number('止损 %', 'stop', { max: 99.9999 })}
                </div>
                {channel && (
                  <div className="vb-checks">
                    {bool('次开达到中线就跳过', 'skipMid')}
                    {bool('盘中触及中线即退出', 'takeMid')}
                  </div>
                )}
                <p>
                  买入当天算第 1 日，保护单自开盘成交后生效。
                  {d.days > 0 ? '到期未触发则在第 ' + d.days + ' 日收盘退出。' : ''}
                  {channel && d.takeMid ? '沿信号日中线延伸，可能亏损退出。' : ''}
                  {channel && d.takeMid && d.take > 0 ? '止盈价与中线取较低者。' : ''}
                </p>
              </section>
            </div>
            <aside className="vb-rail">
              <section>
                <h3>
                  <span>
                    <Database />
                    回测样本
                  </span>
                  {channel && (
                    <button
                      type="button"
                      aria-label="刷新信号库"
                      className="vb-icon"
                      title="刷新信号库"
                      onClick={refresh}
                    >
                      <RefreshCw />
                    </button>
                  )}
                </h3>
                {channel && (
                  <>
                    <div className="vb-segment pool">
                      <button
                        type="button"
                        aria-pressed={!market}
                        onClick={() => !market || changePool('watch')}
                      >
                        原 100 股
                      </button>
                      <button
                        type="button"
                        aria-pressed={market}
                        onClick={() => market || changePool('market')}
                      >
                        动态美股
                      </button>
                    </div>
                    {!market && fallback && <p role="status">动态字典暂不可用，已切换到原 100 股。</p>}
                    {fetching ? (
                      <p role="status">读取信号覆盖范围…</p>
                    ) : coverage ? (
                      <p className="vb-stamp" title={cat.fingerprint}>
                        {cat.days} 个交易日 · {money(cat.rows)} 条判断
                        <span>版本 {shortId(cat.fingerprint)}</span>
                      </p>
                    ) : (
                      <p className="neg" role="alert">
                        {error || cat?.note || '暂未找到可用信号，请刷新。'}
                      </p>
                    )}
                  </>
                )}
                <div className="vb-grid two">
                  {(['start', 'end'] as const).map((k) => (
                    <label key={k} className="vb-field">
                      <span>{k === 'start' ? '开始日期' : '结束日期'}</span>
                      <input
                        type="date"
                        required
                        min={channel ? cat?.start : undefined}
                        max={channel ? cat?.end : undefined}
                        value={d[k]}
                        onChange={(e) => set({ [k]: e.target.value })}
                      />
                    </label>
                  ))}
                  {number('初始资金 · USD', 'capital')}
                  <label className="vb-field">
                    <span>基准</span>
                    <input
                      required
                      value={d.benchmark}
                      onChange={(e) => set({ benchmark: e.target.value.toUpperCase().trim() })}
                    />
                  </label>
                </div>
                {channel && (
                  <div className="vb-actions">
                    <button
                      type="button"
                      className="vb-link"
                      disabled={!coverage}
                      onClick={() => set({ start: cat?.start || '', end: cat?.end || '' })}
                    >
                      完整区间
                    </button>
                    <button
                      type="button"
                      className="vb-link"
                      onClick={() =>
                        set({
                          pool: d.pool === 'covered' ? 'custom' : 'covered',
                          origin: undefined,
                          subset: undefined,
                        })
                      }
                    >
                      {d.pool === 'covered' ? '指定子集' : '全库选股'} <ArrowRight />
                    </button>
                  </div>
                )}
                {(!channel || d.pool === 'custom') && (
                  <label className="vb-field symbols">
                    <span>指定股票 · {symbols.length} 只</span>
                    <textarea
                      placeholder="AAPL, MSFT, NVDA"
                      value={d.subset ? symbols.join(', ') : d.symbols}
                      onChange={(e) =>
                        set({
                          symbols: e.target.value.toUpperCase(),
                          origin: undefined,
                          subset: undefined,
                        })
                      }
                    />
                  </label>
                )}
                {channel && coverage && (
                  <div className="vb-caution">
                    <CircleAlert />
                    <p>{replayCaveat(config, cat.priceAdjustment)}</p>
                  </div>
                )}
              </section>
              <section>
                <h3>
                  <span>
                    <Settings2 />
                    成交与成本
                  </span>
                  <small>本地 LEAN</small>
                </h3>
                <div className="vb-grid two">
                  {number('单边佣金 bp', 'fee')}
                  {number('单边滑点 bp', 'slip', { max: 9999.999 })}
                </div>
                {select(
                  '同日双触发',
                  d.path,
                  { conservative: '保守 · 止损优先', optimistic: '乐观 · 止盈优先' },
                  (path) => set({ path }),
                )}
                <p>
                  收盘判断，次日开盘整股成交。跳空先按开盘处理，日线无法确认双触发先后。期末按收盘估值。
                </p>
                <details>
                  <summary>查看假设与适用范围</summary>
                  <p>
                    使用未复权日线。股息按发放日可用，缺发放日则列为应收。费用、滑点按成交计算，资金不足、缺失行情可能导致未成交。日内策略不能用这套日线撮合验证。
                  </p>
                  {channel && cat?.priceAdjustment === 'asof_raw' && (
                    <p>
                      迟报股息按除息前持股在获知日收盘入账。经核实的一对一更名保留原持仓和成本，改用新代码行情。持仓跨越无法可靠计价的公司行动会中止回测。
                    </p>
                  )}
                  {channel && (
                    <>
                      <p>{cat?.note}</p>
                      <p>
                        V1.8 按原交易中线，V1.9 按双线均值。两版同时入选只买一笔，优先使用 V1.9 的中线。
                      </p>
                      <p>
                        模型分取本版最低分，共识取两版较低分，任一取较高分。分数相同时按代码排序，排序字段缺失排最后。
                      </p>
                      <p>
                        {changedScore
                          ? '修改过的分数线从区间起点重新分轮。'
                          : '原版分数线使用快照中的首发标记。'}
                        同股距上次入选超过三个交易日算新一轮。选股频率只决定检查日期，非检查日的首发不顺延。
                      </p>
                    </>
                  )}
                </details>
              </section>
              <button className="vb-link alt" type="button" onClick={() => actions.go('策略')}>
                <CodeXml />
                打开 Python 与原生 LEAN 策略库 <ArrowRight />
              </button>
            </aside>
          </div>
        </div>
        <footer className="vb-foot">
          <div className={risk && !fetching ? 'neg' : ''} aria-live="polite">
            {fetching
              ? '正在检查信号…'
              : risk || (!ready ? '请先连接行情源。' : info || summaryName(d) + ' · ' + d.benchmark)}
          </div>
          {channel && (
            <button
              type="button"
              disabled={!ready || !!risk || locked || d.direction === 'range' || !!d.match}
              onClick={() => run(true)}
              title={
                d.match
                  ? '分歧或跟踪需要两版联合判断。选择每轮首次或每个信号日后可分别对比。'
                  : '按相同资金和退出规则分别运行 1.8、1.9'
              }
            >
              <GitCompareArrows />
              两版对比
            </button>
          )}
          <button type="submit" className="primary" disabled={!ready || !!risk || locked}>
            <Play />
            {loading ? '提交中' : '开始回测'}
          </button>
        </footer>
      </form>
      {showSource && (
        <Dialog title={heading + ' · Python'} close={() => preview(false)}>
          <div className="vb-source">
            <p>上方为运行时覆盖参数，原始模板可在策略库继续编辑。持仓与费用沿用当前回测配置。</p>
            <pre>{JSON.stringify(config.params, null, 2)}</pre>
            <pre>{project['main.py']}</pre>
          </div>
        </Dialog>
      )}
    </>
  )
}
