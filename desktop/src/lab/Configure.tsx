import { useState } from 'react'
import { Play, RotateCcw } from 'lucide-react'
import { api, type DB, type Actions, type Config, type Strategy, type Params } from './types'
import { modes } from '../model'

export function Configure({
  db,
  selected,
  config: c,
  defaults,
  set,
  actions: a,
}: {
  db: DB
  selected?: Strategy
  config: Config
  defaults: Config
  set: (v: Config) => void
  actions: Actions
}) {
  const [preset, choose] = useState(
    db.presets.find(
      (p) => p.strategyId === selected?.id && JSON.stringify(p.config) === JSON.stringify(c),
    )?.id ?? '',
  )
  const [symbols, text] = useState(c.symbols.join(', '))
  const apply = (v: Config) => {
    set(v)
    text(v.symbols.join(', '))
  }
  const put = (k: keyof Config, v: unknown) =>
    set({
      ...c,
      [k]: v,
      ...((k === 'market' && v) || (k === 'mode' && v !== 'raw') ? { intraday: false } : {}),
    })
  const num = (label: string, k: keyof Config, factor = 1) => (
    <label>
      {label}
      <input
        type="number"
        min="0"
        step="any"
        required
        value={Number.isNaN(c[k]) ? '' : Number(c[k]) * factor}
        onChange={(e) => put(k, e.target.valueAsNumber / factor)}
      />
    </label>
  )
  const select = (label: string, k: keyof Config, options: Record<string, string>) => (
    <label>
      {label}
      <select value={String(c[k])} onChange={(e) => put(k, e.target.value)}>
        {Object.entries(options).map(([key, value]) => (
          <option key={key} value={key}>
            {value}
          </option>
        ))}
      </select>
    </label>
  )
  if (!selected) return <div className="blank">请先在策略库中保存一个策略</div>
  const native = selected.check.native
  const setParam = (key: string, v: Params[string]) => set({ ...c, params: { ...c.params, [key]: v } })
  return (
    <form
      className="config"
      onSubmit={(e) => {
        e.preventDefault()
        a.queue([{ id: selected.id, version: selected.version, config: c }])
      }}
    >
      <div className="tools">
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
            choose(e.target.value)
            const v = db.presets.find((p) => p.id === e.target.value)
            if (v)
              apply({
                ...defaults,
                ...v.config,
                dividend: v.config.dividend ?? 'ex',
                params: Object.fromEntries(
                  Object.entries(selected.check.params).map(([k, val]) => [
                    k,
                    v.config.params[k] ?? val,
                  ]),
                ),
              })
          }}
        >
          <option value="">读取预设</option>
          {db.presets.map((p) => (
            <option value={p.id} key={p.id}>
              {p.name}
            </option>
          ))}
        </select>
        <button
          type="button"
          onClick={() =>
            a.ask(
              '保存预设',
              '预设名称',
              (name) => api('preset', { name, config: c }).then(a.refresh).catch(a.fail),
              selected.name,
            )
          }
        >
          保存预设
        </button>
        <button
          type="button"
          title="恢复默认值"
          onClick={() => {
            choose('')
            apply({ ...defaults, params: selected.check.params })
          }}
        >
          <RotateCcw />
        </button>
        {preset && (
          <button
            type="button"
            onClick={() =>
              a.ask('删除预设', '删除选中的参数预设？', () =>
                api('delete', { kind: 'preset', id: preset })
                  .then(() => {
                    choose('')
                    return a.refresh()
                  })
                  .catch(a.fail),
              )
            }
          >
            删除预设
          </button>
        )}
        <button type="button" onClick={() => a.go('实验')}>
          参数实验
        </button>
        <button type="submit" className="primary" disabled={!!selected.check.issues.length}>
          <Play />
          开始回测
        </button>
      </div>
      <div className="config-grid">
        <section>
          <h3>数据与账户</h3>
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
          {!native && select('价格口径', 'mode', modes)}
          {!native &&
            c.mode !== 'all' &&
            select('股息可用日', 'dividend', { payable: '发放日 · 应收分列', ex: '除息日 · LEAN 对照' })}
          {!native && c.mode !== 'raw' && (
            <p className="neg">供应商复权包含事后调整。严格时点研究请选择未复权。</p>
          )}
          <label>
            全市场截面
            <input
              type="checkbox"
              checked={c.market}
              onChange={(e) => put('market', e.target.checked)}
            />
          </label>
          {c.market ? (
            <p>使用每日有记录的证券，包含非活跃代码。全市场回测耗时较长。</p>
          ) : (
            <label>
              股票池
              <textarea
                rows={3}
                required
                value={symbols}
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
            </label>
          )}
          {!native && (
            <>
              <label title="仅限未复权的指定股票池，最多 32 个代码">
                5 分钟研究数据
                <input
                  type="checkbox"
                  disabled={c.market || c.mode !== 'raw'}
                  checked={!!c.intraday}
                  onChange={(e) => put('intraday', e.target.checked)}
                />
              </label>
              <p>
                {c.intraday
                  ? 'on_close 内可用 ctx.bars_5m(symbol) 读取当天常规时段。成交仍按日线模拟。'
                  : '仅限未复权、指定池，最多 32 个代码。'}
              </p>
            </>
          )}
        </section>
        {native ? (
          <section>
            <h3>LEAN · QCAlgorithm</h3>
            <p>{native}</p>
            <p>
              日期、初始资金及报告基准采用左侧配置。股票池应覆盖源码订阅的所有美股标的。仅提供本地日线与公司行动。
            </p>
            <p>
              使用原价文件。归一化、调仓、委托、费用、滑点与风控由源码及 LEAN
              模型决定。缺少基本面订阅和云端数据集。
            </p>
          </section>
        ) : (
          <>
            <section>
              <h3>成交与成本 · LEAN</h3>
              {select('调仓频率', 'frequency', {
                day: '每日',
                week: '每周首个交易日',
                month: '每月首个交易日',
              })}
              {select('收盘信号', 'execution', { open: '次日开盘成交', close: '次日收盘成交' })}
              {num('固定佣金 / 单', 'feeFixed')}
              {num('每股费用 / USD', 'feeShare')}
              {num('费率 / bp', 'feeBps')}
              {num('最低佣金 / 单', 'feeMin')}
              {num('佣金上限 / 成交额 %', 'feeCap', 100)}
              {num('单边滑点 / bp', 'slipBps')}
              <label>
                允许碎股
                <input
                  type="checkbox"
                  checked={c.fractional}
                  onChange={(e) => put('fractional', e.target.checked)}
                />
              </label>
              <p>
                费用相加后先应用最低佣金，再按成交额封顶。填 0
                关闭对应项。订单数量在信号日确定，资金不足整单拒绝。
              </p>
            </section>
            <section>
              <h3>组合风控</h3>
              {num('最多持仓数', 'maxNames')}
              {num('单股上限 %', 'maxWeight', 100)}
              {num('总仓位上限 %', 'maxGross', 100)}
              {num('止盈 %', 'takeProfit', 100)}
              {num('止损 %', 'stopLoss', 100)}
              {num('最长交易日', 'maxDays')}
              {select('同日双触发', 'path', {
                conservative: '保守 · 止损优先',
                optimistic: '乐观 · 止盈优先',
              })}
              <p>
                保护单自建仓日收盘后生效，次日已有策略委托时让位。仓位按信号收盘估算，跳空会造成偏离。
              </p>
            </section>
          </>
        )}
        <section>
          <h3>策略参数 · {native ? 'GetParameter' : 'PARAMS'}</h3>
          {Object.entries(selected.check.params).map(([k, v]) => (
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
                  value={String(c.params[k] ?? v)}
                  onChange={(e) =>
                    setParam(k, typeof v === 'number' ? e.target.valueAsNumber : e.target.value)
                  }
                />
              )}
            </label>
          ))}
          <p>
            {native
              ? '从 get_parameter 的常量参数名读取。空值使用源码默认值。'
              : '从 PARAMS 字面量识别，默认值随版本保存。'}
          </p>
        </section>
      </div>
    </form>
  )
}
