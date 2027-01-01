import { useEffect, useState } from 'react'
import { Play } from 'lucide-react'
import {
  api,
  num as numberText,
  strategyConfig,
  type DB,
  type Actions,
  type Config,
  type Strategy,
  type Params,
} from './types'
import { modes } from '../model'
import { isSignalCatalog, replayCaveat, shortId, type SignalCatalog } from './planBuilder'
import { isChannelTemplate } from './ChannelTemplate'
import { readCatalog } from './signalCatalog'

function configIssue(c: Config, native: boolean, signalPlan: boolean, catalog?: SignalCatalog) {
  if (c.end && c.start > c.end) return '开始日期不能晚于结束日期。'
  if (!c.market && !c.symbols.length) return '请填写股票代码或选择全市场。'
  if (c.symbols.length > 512) return '股票池最多支持 512 个代码。'
  if (c.intraday && c.symbols.length > 32) return '5 分钟研究最多支持 32 个代码。'
  if (c.capital === 0) return '初始资金须大于 0。'
  if (!native) {
    if (c.maxWeight === 0 || c.maxGross === 0) return '仓位上限须大于 0。'
    if (c.stopLoss >= 1) return '止损须低于 100%。'
    if (c.slipBps >= 10000) return '单边滑点须低于 10,000 bp。'
    if (signalPlan && (!c.signals || !c.dayProtection))
      return '此通道策略需开启信号字典和首日保护。可在策略搭建中快速开始。'
    if (signalPlan && c.frequency !== 'day')
      return '通道策略需每日跟踪首发轮次，请保持每日调仓，用策略参数 scan 选择筛选频率。'
    if ((c.signals || c.dayProtection) && (c.mode !== 'raw' || c.execution !== 'open'))
      return '信号字典与首日保护均需使用未复权行情、次日开盘成交。'
    if (c.signals) {
      if (!catalog) return '正在读取信号库覆盖范围…'
      if (!isSignalCatalog(catalog)) return catalog.note || '信号尚未就绪，请更新反转页面的信号字典。'
      if (catalog.days < 2 || c.start === c.end) return '信号回放至少需要两个交易日。'
      if (c.start < catalog.start || c.end > catalog.end)
        return '当前信号覆盖 ' + catalog.start + ' 至 ' + catalog.end + '。请调整区间。'
      if (c.market && c.signalSource !== 'market') return '全市场截面只适用于动态信号库。'
      if (!c.market) {
        const available = new Set(catalog.symbols)
        const missing = c.symbols.filter((x) => !available.has(x))
        if (missing.length) return '信号库未覆盖 ' + missing.slice(0, 4).join('、') + '。请调整股票池。'
      }
    }
  }
  return ''
}

const percentage = (value: number) =>
  Number.isFinite(value) ? Number((value * 100).toPrecision(12)) + '%' : '—'

export function ConfigPreview({ defaults: c }: { defaults: Config }) {
  return (
    <section className="config-grid">
      <div>
        <h3>
          样本与账户 <small>引擎默认值 · 预设尚未载入</small>
        </h3>
        <p>
          {c.start} – {c.end}　基准 {c.benchmark}
        </p>
        <p>初始资金 {numberText(c.capital)} USD</p>
        <p>股票池　{c.market ? '全市场截面' : c.symbols.join(', ')}</p>
      </div>
    </section>
  )
}

export function Configure({
  db,
  selected,
  config: c,
  defaults,
  set,
  actions: a,
  loading,
}: {
  db: DB
  selected: Strategy
  config: Config
  defaults: Config
  set: (v: Config) => void
  actions: Actions
  loading: boolean
}) {
  const [preset, choose] = useState(
    db.presets.find(
      (p) => p.strategyId === selected.id && JSON.stringify(p.config) === JSON.stringify(c),
    )?.id ?? '',
  )
  const [symbols, text] = useState(c.symbols.join(', '))
  const native = selected.check.native
  const signalPlan = isChannelTemplate(selected.project['main.py'])
  const source = c.signalSource || 'watch'
  const [checked, read] = useState<{ source: string; catalog: SignalCatalog }>()
  const [failure, fail] = useState('')
  const [retry, recheck] = useState(0)
  const catalog = checked?.source === source ? checked.catalog : undefined
  useEffect(() => {
    read(undefined)
    fail('')
    if (!c.signals || native) return
    let cancelled = false
    readCatalog(source)
      .then((catalog) => {
        if (!cancelled) read({ source, catalog })
      })
      .catch((e) => {
        if (!cancelled) fail(String(e))
      })
    return () => {
      cancelled = true
    }
  }, [source, c.signals, native, retry])
  const useCoverage = () => {
    if (!isSignalCatalog(catalog)) return
    const market = source === 'market'
    const symbols = market ? [] : catalog.symbols
    set({
      ...c,
      start: catalog.start,
      end: catalog.end,
      market,
      symbols,
      mode: 'raw',
      execution: 'open',
      intraday: false,
    })
    text(symbols.join(', '))
  }
  const issue = selected.check.issues[0]
  const parameters = Object.entries(selected.check.params)
  const saved = db.presets.find((p) => p.id === preset)
  const apply = (id: string) => {
    const v = strategyConfig(defaults, selected, db.presets.find((p) => p.id === id)?.config)
    choose(id)
    set(v)
    text(v.symbols.join(', '))
  }
  const put = (k: keyof Config, v: unknown) =>
    set({
      ...c,
      [k]: v,
      ...((k === 'market' && v) || (k === 'mode' && v !== 'raw') ? { intraday: false } : {}),
    })
  const setParam = (key: string, v: Params[string]) => put('params', { ...c.params, [key]: v })
  const num = (label: string, k: keyof Config, factor = 1) => (
    <label>
      {label}
      <input
        type="number"
        min={k === 'maxNames' ? 1 : 0}
        step={k === 'maxNames' || k === 'maxDays' ? 1 : 'any'}
        max={k === 'maxWeight' || k === 'maxGross' || k === 'feeCap' ? 100 : undefined}
        required
        value={Number.isNaN(c[k]) ? '' : Number((Number(c[k]) * factor).toPrecision(14))}
        onChange={(e) => put(k, e.target.valueAsNumber / factor)}
      />
    </label>
  )
  const select = (label: string, k: keyof Config, options: Record<string, string>) => (
    <label>
      {label}
      <select
        value={String(k === 'signalSource' ? source : c[k])}
        onChange={(e) => put(k, e.target.value)}
      >
        {Object.entries(options).map(([key, value]) => (
          <option key={key} value={key}>
            {value}
          </option>
        ))}
      </select>
    </label>
  )
  const fee = [
    c.feeFixed && '$' + c.feeFixed + '/单',
    c.feeShare && '$' + c.feeShare + '/股',
    c.feeBps && c.feeBps + ' bp',
  ].filter(Boolean)
  const bounds = [c.feeMin && '最低 $' + c.feeMin, c.feeCap && '上限 ' + c.feeCap + '%'].filter(Boolean)
  const limits = [
    c.maxNames + ' 只',
    '单股 ' + percentage(c.maxWeight),
    '总仓 ' + percentage(c.maxGross),
    c.stopLoss && '止损 ' + percentage(c.stopLoss),
    c.takeProfit && '止盈 ' + percentage(c.takeProfit),
    c.maxDays && c.maxDays + ' 日',
  ].filter(Boolean)
  const problem = (c.signals && failure) || configIssue(c, !!native, signalPlan, catalog)
  const jobConfig = c.signals && c.market ? { ...c, symbols: [] } : c
  return (
    <form
      className="config"
      onInvalidCapture={(e) => {
        const group = (e.target as HTMLElement).closest('details')
        if (group) group.open = true
      }}
      onSubmit={(e) => {
        e.preventDefault()
        if (!problem && !issue && !loading)
          a.queue(
            [
              {
                id: selected.id,
                version: selected.version,
                config: jobConfig,
                channelCatalog: c.signals ? catalog?.fingerprint : undefined,
              },
            ],
            catalog?.priceAdjustment,
          )
      }}
    >
      <div className="tools config-tools">
        <strong>策略</strong>
        <select
          aria-label="回测策略"
          value={selected.id}
          onChange={(e) => a.configure(db.strategies.find((s) => s.id === e.target.value)!)}
        >
          {db.strategies.map((s) => (
            <option key={s.id} value={s.id}>
              {s.name} · v{s.version}
            </option>
          ))}
        </select>
        <select
          aria-label="参数预设"
          value={preset}
          onChange={(e) => {
            const action = e.target.value
            if (action === 'reset') apply('')
            else if (action === 'save') {
              if (!e.currentTarget.form?.reportValidity()) return
              if (problem) return a.fail(problem)
              a.ask(
                '保存预设',
                '预设名称',
                (name) =>
                  api<{ id: string }>('preset', { name, config: jobConfig, strategyId: selected.id })
                    .then(async (p) => {
                      await a.refresh()
                      choose(p.id)
                    })
                    .catch(a.fail),
                selected.name,
              )
            } else if (action === 'delete' && saved)
              a.ask('删除预设', '删除预设「' + saved.name + '」？', () =>
                api('delete', { kind: 'preset', id: saved.id })
                  .then(() => {
                    choose('')
                    return a.refresh()
                  })
                  .catch(a.fail),
              )
            else if (action) apply(action)
          }}
        >
          <option value="" disabled>
            参数预设
          </option>
          {!!db.presets.length && (
            <optgroup label="读取预设">
              {db.presets.map((p) => (
                <option value={p.id} key={p.id}>
                  {p.name}
                </option>
              ))}
            </optgroup>
          )}
          <optgroup label="管理">
            <option value="save">保存预设…</option>
            <option value="reset">恢复默认值</option>
            {saved && <option value="delete">删除预设…</option>}
          </optgroup>
        </select>
        <div className="spacer" />
        <button type="submit" className="primary" disabled={!!issue || !!problem || loading}>
          <Play />
          {loading ? '正在提交' : '开始回测'}
        </button>
      </div>
      {(problem || issue) && (
        <div role="alert" className="help neg">
          {issue ? issue.file + ' · 第 ' + issue.line + ' 行　' + issue.message : problem}
          {issue && (
            <button type="button" onClick={() => a.go('策略')}>
              检查源码
            </button>
          )}
        </div>
      )}
      <div className="scroll">
        <div className="config-grid">
          <section>
            <h3>样本与账户</h3>
            <div className="config-fields">
              {(['start', 'end'] as const).map((k) => (
                <label key={k}>
                  {k === 'start' ? '开始日期' : '结束日期'}
                  <input required type="date" value={c[k]} onChange={(e) => put(k, e.target.value)} />
                </label>
              ))}
              {num('初始资金 · USD', 'capital')}
              <label>
                基准代码
                <input
                  list="benchmark"
                  required
                  value={c.benchmark}
                  onChange={(e) => put('benchmark', e.target.value.toUpperCase().trim())}
                />
                <datalist id="benchmark">
                  <option>SPY</option>
                  <option>QQQ</option>
                </datalist>
              </label>
              <div className="config-wide universe">
                <div>
                  <label htmlFor="lab-symbols">
                    股票池{!c.market && ' · ' + c.symbols.length + ' 只'}
                  </label>
                  <label>
                    <input
                      type="checkbox"
                      checked={c.market}
                      onChange={(e) => put('market', e.target.checked)}
                    />
                    全市场截面
                  </label>
                </div>
                {c.market ? (
                  <p>
                    {c.signals
                      ? '使用动态库逐日有身份记录的标的，未覆盖的代码不提供信号。'
                      : '按每日有记录的证券回测，含非活跃代码。未提供历史成分快照，运行耗时较长。'}
                  </p>
                ) : (
                  <textarea
                    id="lab-symbols"
                    rows={2}
                    required
                    value={symbols}
                    placeholder="股票代码，以逗号或空格分隔"
                    onChange={(e) => {
                      text(e.target.value)
                      put('symbols', [
                        ...new Set(
                          e.target.value
                            .toUpperCase()
                            .split(/[,，\s]+/)
                            .filter(Boolean),
                        ),
                      ])
                    }}
                  />
                )}
              </div>
              {!native && select('价格口径', 'mode', modes)}
              {!native &&
                c.mode !== 'all' &&
                select('股息可用日', 'dividend', {
                  payable: '发放日 · 应收分列',
                  ex: '除息日 · LEAN 对照',
                })}
              {!native && c.mode !== 'raw' && (
                <p className="config-wide neg">供应商复权包含事后调整。严格时点研究请选择未复权。</p>
              )}
            </div>
            {!native && (
              <details open={!!c.signals || signalPlan || undefined}>
                <summary>
                  通道信号字典
                  <small>
                    {c.signals ? (source === 'watch' ? '固定 100 股' : '动态市场') : '未启用'}
                  </small>
                </summary>
                <label>
                  <input
                    type="checkbox"
                    checked={!!c.signals}
                    onChange={(e) =>
                      set(
                        e.target.checked
                          ? {
                              ...c,
                              signals: true,
                              signalSource: source,
                              execution: 'open',
                              mode: 'raw',
                              dayProtection: true,
                            }
                          : { ...c, signals: false },
                      )
                    }
                  />
                  为 on_close 提供当日信号
                </label>
                {c.signals ? (
                  <>
                    <div className="config-fields">
                      {select('信号来源', 'signalSource', { watch: '固定 100 股', market: '动态市场' })}
                      <button type="button" disabled={!isSignalCatalog(catalog)} onClick={useCoverage}>
                        采用覆盖日期与股票池
                      </button>
                    </div>
                    <p>
                      {isSignalCatalog(catalog)
                        ? catalog.start +
                          ' 至 ' +
                          catalog.end +
                          ' · ' +
                          catalog.days +
                          ' 日 · ' +
                          shortId(catalog.fingerprint)
                        : failure || catalog?.note || '读取中…'}{' '}
                      <button
                        type="button"
                        onClick={() => {
                          read(undefined)
                          recheck(retry + 1)
                        }}
                      >
                        刷新
                      </button>
                    </p>
                    <p>
                      用 ctx.signals.get(symbol) 读当日字典。调用 ctx.channel_entry 时需开启首日保护。
                      {isSignalCatalog(catalog) && replayCaveat(c, catalog.priceAdjustment)}
                    </p>
                  </>
                ) : (
                  <p>开启时切换为未复权、次日开盘和首日保护。停用字典会保留已有执行设置。</p>
                )}
              </details>
            )}
            {!native && (
              <details>
                <summary>
                  分钟数据<small>{c.intraday ? '已启用 5 分钟研究' : '仅日线'}</small>
                </summary>
                <label>
                  <input
                    type="checkbox"
                    disabled={c.market || c.mode !== 'raw'}
                    checked={!!c.intraday}
                    onChange={(e) => put('intraday', e.target.checked)}
                  />
                  5 分钟研究数据
                </label>
                <p>
                  仅支持未复权的指定股票池，最多 32 只。on_close 可用 ctx.bars_5m(symbol)
                  读取当天常规时段。成交仍按日线模拟。
                </p>
              </details>
            )}
          </section>
          <section>
            {native ? (
              <>
                <h3>LEAN · QCAlgorithm</h3>
                <p>
                  {native}{' '}
                  使用本地日线原价与公司行动。请在股票池中覆盖源码订阅的全部美股标的。基本面及云端数据集不可用。
                </p>
                <p>
                  日期、资金与报告基准来自本页。归一化、调仓、委托、费用、滑点和风控由源码及 LEAN
                  模型决定。
                </p>
              </>
            ) : (
              <>
                <h3>
                  交易规则<small>LEAN · 日线</small>
                </h3>
                <div className="config-fields">
                  {select('调仓频率', 'frequency', {
                    day: '每日',
                    week: '每周首个交易日',
                    month: '每月首个交易日',
                  })}
                  {select('收盘信号', 'execution', { open: '次日开盘成交', close: '次日收盘成交' })}
                </div>
                <details>
                  <summary>
                    成交与成本
                    <small>
                      佣金 {[fee.join(' + ') || '0', ...bounds].join(' · ')} · 滑点 {c.slipBps} bp
                      {c.fractional && ' · 允许碎股'}
                    </small>
                  </summary>
                  <div className="config-fields">
                    {num('固定佣金 / 单', 'feeFixed')}
                    {num('每股费用 / USD', 'feeShare')}
                    {num('费率 / bp', 'feeBps')}
                    {num('最低佣金 / 单', 'feeMin')}
                    {num('佣金上限 / 成交额 %', 'feeCap')}
                    {num('单边滑点 / bp', 'slipBps')}
                  </div>
                  <label>
                    <input
                      type="checkbox"
                      checked={c.fractional}
                      onChange={(e) => put('fractional', e.target.checked)}
                    />
                    允许碎股
                  </label>
                  <p>
                    费用相加后先应用最低佣金，再按成交额封顶。填 0
                    关闭对应项。订单数量在信号日确定，资金不足整单拒绝。
                  </p>
                </details>
                <details>
                  <summary>
                    组合风控<small>{limits.join(' · ')}</small>
                  </summary>
                  <div className="config-fields">
                    {num('最多持仓数', 'maxNames')}
                    {num('单股上限 %', 'maxWeight', 100)}
                    {num('总仓位上限 %', 'maxGross', 100)}
                    {num('最长交易日', 'maxDays')}
                    {num('止盈 %', 'takeProfit', 100)}
                    {num('止损 %', 'stopLoss', 100)}
                    {select('同日双触发', 'path', {
                      conservative: '保守 · 止损优先',
                      optimistic: '乐观 · 止盈优先',
                    })}
                  </div>
                  <label>
                    <input
                      type="checkbox"
                      checked={!!c.dayProtection}
                      onChange={(e) =>
                        set(
                          e.target.checked
                            ? { ...c, dayProtection: true, mode: 'raw', execution: 'open' }
                            : { ...c, dayProtection: false },
                        )
                      }
                    />
                    首日保护 · 未复权，次开成交
                  </label>
                  <p>
                    {c.dayProtection
                      ? '开盘建仓即启用止盈止损，当日计为第 1 日，到期仍持有则当日收盘退出。'
                      : '保护单自建仓日收盘后生效，次日已有策略委托时让位。'}
                    仓位按信号收盘估算，跳空会造成偏离。
                  </p>
                </details>
              </>
            )}
            <h3>
              策略参数
              <small>
                {native ? 'GetParameter' : 'PARAMS'} · v{selected.version}
              </small>
            </h3>
            <div className="config-fields config-params">
              {parameters.map(([k, v]) => (
                <label key={k}>
                  {k}
                  {typeof v === 'boolean' ? (
                    <input
                      type="checkbox"
                      checked={!!c.params[k]}
                      onChange={(e) => setParam(k, e.target.checked)}
                    />
                  ) : (
                    <input
                      required={!native}
                      type={typeof v === 'number' ? 'number' : 'text'}
                      step="any"
                      value={Number.isNaN(c.params[k]) ? '' : String(c.params[k] ?? v)}
                      onChange={(e) =>
                        setParam(k, typeof v === 'number' ? e.target.valueAsNumber : e.target.value)
                      }
                    />
                  )}
                </label>
              ))}
            </div>
            {!parameters.length && <p>此版本没有可调参数。</p>}
            {!!parameters.length && native && <p>参数名来自 get_parameter，留空使用源码默认值。</p>}
          </section>
        </div>
      </div>
    </form>
  )
}
