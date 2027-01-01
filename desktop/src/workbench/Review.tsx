import { Loading } from '../Loading'
import { useEffect, useState } from 'react'
import { api } from '../researchShared'

const labels = {
  news: '新闻',
  fund: '基本面',
  valuation: '估值',
  macro: '宏观',
  market: '量价',
  industry: '行业',
}
const keys = Object.keys(labels) as (keyof typeof labels)[]
const horizons = { short: '短期 · 5 日', medium: '中期 · 21 日', long: '长期 · 126 日' }
type Horizon = keyof typeof horizons
type Metric = { n: number; hit: number | null; loss: number | null }
type Forecast = {
  entry: string
  end: string | null
  issued: string
  settled: string | null
  value: number
  base: number
  adaptive: boolean
  coverage: number
  used: boolean
  snap: number
  weights: number[]
  signals: Record<string, number>
  outcome: null | {
    actual: number
    spy: number
    available: string
    prices: Record<string, { open: number; close: number }>
  }
}
type Result = {
  symbol: string
  horizon: Horizon
  days: number
  scale: number
  minimum: number
  next: string | null
  enabled: boolean
  base: number[]
  current: number[]
  fit: {
    windows: number
    weights: number[]
    stats: Record<string, { n: number; loss: number | null; edge: number | null }>
  }
  summary: {
    count: number
    settled: number
    paired: number
    issued: Metric
    fixed: Metric
    dynamicLoss: number | null
    baseLoss: number | null
  }
  records: Forecast[]
}
const fmt = (n: number | null, d = 3) => (n == null ? '—' : n.toFixed(d))
const pct = (n: number | null) => (n == null ? '—' : fmt(100 * n, 2) + '%')
const sign = (n: number) => (n > 0 ? 'up' : n < 0 ? 'down' : 'flat')
const time = (at: string) => new Date(at).toLocaleString('sv-SE', { timeZone: 'America/New_York' })
function RecordDetails({ row, symbol }: { row: Forecast; symbol: string }) {
  const o = row.outcome
  return (
    <details className="rv-cut">
      <summary>
        查看锁定依据 · {time(row.issued)} ET · 快照 #{row.snap}
      </summary>
      <div>
        覆盖 {row.coverage}%　{row.adaptive ? '动态权重' : '固定权重'}　
        {row.used ? '本次学习样本' : o ? '未进入当前学习窗口' : '尚未复盘'}
      </div>
      {o && (
        <p>
          {[symbol, 'SPY'].map((k) => (
            <span key={k}>
              {k}　开盘 {fmt(o.prices[k].open, 2)} → 收盘 {fmt(o.prices[k].close, 2)}　
            </span>
          ))}
          <br />
          行情可用 {time(o.available)} ET　结算 {time(row.settled!)} ET
        </p>
      )}
      <div className="rv-grid">
        {keys.map((k, i) => (
          <span key={k}>
            <small>
              {labels[k]} · {fmt(row.weights[i], 2)}%
            </small>
            <br />
            {row.signals[k] == null ? '当时缺失' : '信号 ' + fmt(row.signals[k])}
          </span>
        ))}
      </div>
    </details>
  )
}
function Report({ data: d }: { data: Result }) {
  const m = d.summary
  const [entry, pick] = useState('')
  const selected = d.records.find((r) => r.entry === entry) ?? d.records[0]
  const diff = m.dynamicLoss != null && m.baseLoss != null ? m.baseLoss - m.dynamicLoss : null
  const ready = keys.some((_, i) => d.current[i] !== d.base[i])
  const pending = d.current.some((n, i) => n !== (d.enabled ? d.fit.weights : d.base)[i])
  return (
    <>
      <div className="ag-kpis rv-kpis">
        <div>
          <small>已结算 / 已锁定</small>
          <b>
            {m.settled} / {m.count}
          </b>
        </div>
        <div>
          <small>方向命中 · {m.issued.n} 次</small>
          <b>{pct(m.issued.hit)}</b>
        </div>
        <div>
          <small>固定权重命中 · {m.fixed.n} 次</small>
          <b>{pct(m.fixed.hit)}</b>
        </div>
        <div>
          <small>动态误差改善 · {m.paired} 对</small>
          <b data-tone={sign(diff ?? 0)}>
            {diff != null && diff > 0 ? '+' : ''}
            {fmt(diff, 4)}
          </b>
        </div>
      </div>
      <section className="ag-panel">
        <div className="rs-row">
          <h3>{d.symbol}　因子权重</h3>
          <small className="rs-end">
            {pending
              ? '等待重算'
              : !d.enabled
                ? '已停用调权'
                : ready
                  ? '应用动态权重'
                  : d.fit.windows < d.minimum
                    ? '积累样本中'
                    : '使用基准权重'}
          </small>
        </div>
        <p>
          已取得 {d.fit.windows} 个非重叠区间。每个因子至少需要 {d.minimum}{' '}
          个有效区间，至少两项达标才会调权。
        </p>
        <div className="ag-table">
          <table>
            <thead>
              <tr>
                {['因子', '样本', '均方误差', '相对优势', '基准', '当前', '变化'].map((t) => (
                  <th key={t}>{t}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {keys.map((k, i) => {
                const f = d.fit.stats[k],
                  delta = d.current[i] - d.base[i]
                return (
                  <tr key={k}>
                    <td>{labels[k]}</td>
                    <td>{f.n}</td>
                    <td>{fmt(f.loss)}</td>
                    <td data-tone={sign(f.edge ?? 0)}>{fmt(f.edge)}</td>
                    <td>{d.base[i]}%</td>
                    <td>
                      <span className="rv-meter">
                        <i style={{ width: Math.min(100, d.current[i] * 2) + '%' }} />
                      </span>{' '}
                      {fmt(d.current[i], 2)}%
                    </td>
                    <td data-tone={sign(delta)}>
                      {delta > 0 ? '+' : ''}
                      {fmt(delta, 2)} pp
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
        <details>
          <summary>权重与误差如何计算</summary>
          <p>
            个股与周期独立计算，使用最近最多 60 个互不重叠的区间，半衰期 12
            个区间。缺失因子不参与，近期有效权重之和还需达到
            3。相对优势是同期因子平均平方误差减去本因子误差，再向零收缩。调整幅度最多为原权重的 25%。
          </p>
          <p>
            将区间收益除以 {pct(d.scale)}，把评分减 50 后除以 20，分别限制在 −1 至
            1。比较两者的均方误差，越小越好。调权使用各因子经有效度折减的独立信号。动态误差改善只比较实际使用动态权重的同批预测，固定误差{' '}
            {fmt(m.baseLoss, 4)} 减动态误差 {fmt(m.dynamicLoss, 4)}。正值代表误差下降。
          </p>
          <p>
            方向命中按个股涨跌判断，跳过 50
            分和零收益。逐日锁定的预测可能重叠，命中率只作描述。可在「跟踪设置」中调整逐股动态权重。
          </p>
        </details>
      </section>
      <section className="ag-panel">
        <div className="rs-row">
          <h3>预测与实际表现</h3>
          <small className="rs-end">美东时间 · 最近 100 条</small>
        </div>
        <p>
          下一交易日开盘至第 {d.days}{' '}
          个交易日收盘，使用拆股调整价，不含分红。每次开盘只锁定首份合格判断，后续更新不改写。
        </p>
        {!d.next && <p>交易日历尚未覆盖下一次开盘，暂停新增预测。</p>}
        {d.next && !d.records.some((r) => r.entry === d.next) && (
          <p>等待 {d.next} 开盘前的合格快照。需行情有效，且该周期当前与基准覆盖均达标。</p>
        )}
        {selected && (
          <>
            <div className="ag-table rv-log">
              <table>
                <thead>
                  <tr>
                    {['开盘日', '到期日', '锁定分', '基准分', '个股', '超 SPY', '方向'].map((t) => (
                      <th key={t}>{t}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {d.records.map((r) => {
                    const o = r.outcome
                    const excess = o ? (o.actual - o.spy) * 100 : null
                    return (
                      <tr key={r.entry} aria-selected={r === selected} onClick={() => pick(r.entry)}>
                        <td>
                          <button onClick={() => pick(r.entry)}>{r.entry}</button>
                        </td>
                        <td>{r.end ?? '待日历'}</td>
                        <td data-tone={sign(r.value - 50)}>{fmt(r.value, 1)}</td>
                        <td>{fmt(r.base, 1)}</td>
                        <td data-tone={sign(o?.actual ?? 0)}>{pct(o?.actual ?? null)}</td>
                        <td data-tone={sign(excess ?? 0)}>
                          {excess == null ? '—' : fmt(excess, 2) + ' pp'}
                        </td>
                        <td>
                          {!o
                            ? !r.end
                              ? '待日历'
                              : time(new Date().toISOString()).slice(0, 16) < r.end + ' 16:00'
                                ? '未到期'
                                : '待行情'
                            : r.value === 50 || o.actual === 0
                              ? '不计'
                              : (r.value - 50) * o.actual > 0
                                ? '命中'
                                : '偏离'}
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
            <RecordDetails key={selected.entry} row={selected} symbol={d.symbol} />
          </>
        )}
      </section>
    </>
  )
}

export default function Review({
  active,
  symbol,
  symbols,
  choose,
  revision,
}: {
  active: boolean
  symbol: string
  symbols: string[]
  choose: (s: string) => void
  revision: string
}) {
  const [horizon, setH] = useState<Horizon>('short')
  const [data, set] = useState<Result>()
  const [issue, fail] = useState<{ symbol: string; horizon: Horizon; text: string }>()
  const [attempt, retry] = useState(0)
  const error = issue?.symbol === symbol && issue.horizon === horizon ? issue.text : ''
  const current = data?.symbol === symbol && data.horizon === horizon ? data : undefined
  useEffect(() => {
    if (!active) return
    let cancelled = false
    fail(undefined)
    if (symbol)
      api<Result>('integrated', { op: 'agent', action: 'review', symbol, horizon })
        .then((d) => {
          if (!cancelled) set(d)
        })
        .catch((e) => {
          if (!cancelled) fail({ symbol, horizon, text: String(e) })
        })
    return () => {
      cancelled = true
    }
  }, [active, symbol, horizon, revision, attempt])
  return (
    <div className="rv">
      <div className="rs-row rv-nav">
        <select value={symbol} aria-label="复盘个股" onChange={(e) => choose(e.target.value)}>
          {symbols.map((k) => (
            <option key={k}>{k}</option>
          ))}
        </select>
        {(Object.keys(horizons) as Horizon[]).map((h) => (
          <button key={h} className={h === horizon ? 'selected' : ''} onClick={() => setH(h)}>
            {horizons[h]}
          </button>
        ))}
      </div>
      {error && (
        <div role="alert" className="rs-error rs-row">
          <span>
            {current && '显示上次复盘记录 · '}
            {error}
          </span>
          <button className="rs-end" onClick={() => retry((n) => n + 1)}>
            重试
          </button>
        </div>
      )}
      {!symbol ? (
        <p>请先添加自选股。</p>
      ) : current ? (
        <Report key={symbol + horizon} data={current} />
      ) : (
        !error && <Loading label={symbol + ' · 正在读取复盘记录…'} variant="cards" />
      )}
    </div>
  )
}
