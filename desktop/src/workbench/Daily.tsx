import { Loading } from '../Loading'
import { Link } from '../researchShared'
import { useState, useEffect } from 'react'
import type { ResearchProps } from './researchTypes'

type Factor = { score: number | null; confidence: number; available: string | null; detail: string }
type Panel = {
  at: string
  target: string | null
  archived: boolean
  history: number
  locked: { buy: number; sell: number; at: string } | null
  session: string
  day: string | null
  price: number | null
  result: {
    buy: number | null
    sell: number | null
    support: number | null
    resistance: number | null
    weights: Record<string, number>
    warnings: string[]
    coverage: number
    pivot: number | null
    atr14: number | null
    settled: number
  }
  factors: Record<string, Factor>
  events: { headline: string; source: string; score: number; published: string; available: string }[]
  warnings: string[]
}
const labels: Record<string, string> = {
  news: '个股新闻',
  valuation: '企业估值',
  macro: '市场环境',
  industry: '行业传导',
}
const time = (v: string | null) =>
  v ? new Date(v).toLocaleString('sv-SE', { timeZone: 'America/New_York' }) : '—'
const decimal = (v?: number | null, digits = 2) => (v == null ? '—' : v.toFixed(digits))
const percent = (x: number) => decimal(100 * x, 1) + '%'
export function Daily({ symbol, at, request }: ResearchProps) {
  const [data, set] = useState<Panel>()
  const [error, fail] = useState('')
  const [key, setKey] = useState('')
  const [busy, wait] = useState(true)
  useEffect(() => {
    let active = true
    request<Panel>({ op: 'daily' })
      .then((d) => {
        if (active) set(d)
      })
      .catch((e) => {
        if (active) fail(String(e))
      })
      .finally(() => {
        if (active) wait(false)
      })
    return () => {
      active = false
    }
  }, [request])
  async function load(action: string) {
    fail('')
    wait(true)
    try {
      if (action === 'sync') {
        setKey('')
        await request({ op: 'news', action, key })
      }
      set(await request<Panel>({ op: 'daily', action: action === 'archive' ? action : 'read' }))
    } catch (e) {
      fail(String(e))
    } finally {
      wait(false)
    }
  }
  const r = data?.result
  return (
    <>
      <div className="rw-line">
        <h2>{symbol} · 每日买卖强度</h2>
        <small>实验性评分 · 未验证交易表现</small>
        <div className="rw-flex" />
        <button disabled={busy} onClick={() => load('read')}>
          重新计算
        </button>
      </div>
      {busy &&
        (!data ? (
          <Loading label={symbol + ' · 正在读取单日信号…'} variant="page" />
        ) : (
          <p role="status">正在更新单日信号…</p>
        ))}
      {error && (
        <p className="rw-msg err" role="alert">
          {error}
        </p>
      )}
      {data && r && (
        <>
          <p>
            {time(data.at)} ET　·　{data.session}　·　最近日线 {data.day ?? '—'}　收盘{' '}
            {decimal(data.price)} USD
          </p>
          <div className="daily-grid">
            {(
              [
                ['买入强度', r.buy, '#50d3af'],
                ['卖出强度', r.sell, '#ff968d'],
              ] as const
            ).map(([label, v, color]) => (
              <section key={label}>
                <div className="rw-line">
                  <h3>{label}</h3>
                  <div className="rw-flex" />
                  <strong style={{ color }}>{decimal(v, 1)}</strong>
                  <small>/ 100</small>
                </div>
                <div className="daily-track">
                  <span style={{ width: (v ?? 0) + '%', background: color }} />
                </div>
              </section>
            ))}
          </div>
          <section>
            <div className="rw-line">
              <h3>支撑位　{decimal(r.support)}</h3>
              <div className="rw-flex" />
              <h3>压力位　{decimal(r.resistance)}</h3>
            </div>
            <p>
              枢轴 {decimal(r.pivot)}　·　14 日平均真实波幅 {decimal(r.atr14)}
              　·　价格单位为美元。强度表示方向证据，不能解释为上涨概率、仓位或交易指令。
            </p>
            {[...new Set([...data.warnings, ...r.warnings])].map((m) => (
              <p key={m} style={{ color: '#f3bf80' }}>
                {m}
              </p>
            ))}
          </section>
          <section>
            <h3>
              动态权重　
              <small>
                已结算 {r.settled} 个交易日　·　有效覆盖 {percent(r.coverage)}
              </small>
            </h3>
            <table className="daily-table">
              <thead>
                <tr>
                  {['来源', '方向', '可信度', '权重', '贡献分', '可用时间 · ET', '依据'].map((h) => (
                    <th key={h}>{h}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {Object.entries(data.factors).map(([k, f]) => (
                  <tr key={k}>
                    <td>{labels[k] ?? k}</td>
                    <td>{decimal(f.score)}</td>
                    <td>{percent(f.confidence)}</td>
                    <td>{percent(r.weights[k] ?? 0)}</td>
                    <td>
                      {f.score == null || !r.weights[k]
                        ? '—'
                        : decimal(100 * r.coverage * r.weights[k] * f.score)}
                    </td>
                    <td>{time(f.available)}</td>
                    <td>{f.detail}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p>
              贡献分 = 100 × 有效覆盖 × 权重 ×
              方向。正负贡献分别计入买卖强度。学习只使用已结算交易日。缺少历史时从相同先验出发，按数据可信度调整。每个交易日仅锁定一次。
            </p>
            <div className="rw-line">
              <button
                disabled={busy || !!at || data.archived || !data.target || r.buy == null}
                onClick={() => load('archive')}
              >
                {data.archived ? '已锁定预测' : '重新计算并锁定'}
              </button>
              <small>
                {data.target
                  ? '目标交易日 ' + data.target + ' · 开盘至收盘'
                  : '交易日历未覆盖下次开盘，无法锁定'}
              </small>
            </div>
            {data.locked && (
              <p>
                锁定于 {time(data.locked.at)} ET　买入 {decimal(data.locked.buy)}　卖出{' '}
                {decimal(data.locked.sell)}。上方为当前重算值。
              </p>
            )}
          </section>
          <section>
            <h3>
              个股新闻证据　<small>本机 模型全文解读 · 单条权重系数 0.5 · 可选外部新闻</small>
            </h3>
            {!at && (
              <div className="rw-line">
                <input
                  type="password"
                  aria-label="新闻 API Key"
                  autoComplete="off"
                  placeholder="Alpha Vantage Key"
                  value={key}
                  onChange={(e) => setKey(e.target.value)}
                />
                <button disabled={!key || busy} onClick={() => load('sync')}>
                  拉取最新新闻
                </button>
              </div>
            )}
            {!data.events.length && <p>暂无可识别的近期新闻。可在「实时新闻」精读原文。</p>}
            {data.events.map((e, i) => (
              <article key={i}>
                <b>
                  {decimal(e.score)}　{e.headline}
                </b>
                <p>
                  {e.source} <Link url={e.source} />
                  <br />
                  发布 {time(e.published)} · 可用 {time(e.available)} ET
                </p>
              </article>
            ))}
          </section>
        </>
      )}
    </>
  )
}
