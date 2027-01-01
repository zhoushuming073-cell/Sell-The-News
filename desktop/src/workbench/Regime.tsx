import { Loading } from '../Loading'
import { useEffect, useRef, useState } from 'react'
import { probability, type MacroHead } from '../macroShared'
import type { ResearchProps } from './researchTypes'

type Quote = {
  symbol: string
  price?: number
  previousClose?: number
  previousDate?: string
  observed?: string
  available?: string
  source?: string
  change: number | null
  status: string
}
type Indicator = {
  code: string
  name: string
  status: string
  date?: string
  available?: string
  source?: string
  value?: number
  delta?: number
  baseDate?: string
}
type Snapshot = {
  at: string
  session: string
  quotes: Quote[]
  macro: Indicator[]
  climate?: MacroHead
  factor: { score: number | null; confidence: number; detail: string }
  environment: Record<string, string>
  issues: string[]
}

const ny = (t?: string) =>
  t ? new Date(t).toLocaleString('sv-SE', { timeZone: 'America/New_York' }).slice(0, 16) : '—'
const num = (n?: number | null, unit = '', signed = false) =>
  n == null ? '—' : (signed && n > 0 ? '+' : '') + n.toFixed(2) + unit
const rates = ['FEDFUNDS', 'DGS10', 'UNRATE']
function change(m: Indicator) {
  if (m.delta == null) return '—'
  if (m.code === 'VIXCLS') return num(m.delta, ' 点', true)
  if (rates.includes(m.code)) return num(m.delta * 100, ' bp', true)
  return (m.code === 'GDP' ? '季环比 ' : '同比 ') + num(m.delta, '%', true)
}

export function Regime({ symbol, at, request }: ResearchProps) {
  const [data, setData] = useState<Snapshot>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [saved, setSaved] = useState('')
  const seq = useRef(0)
  async function load(quote?: Record<string, unknown>) {
    const id = ++seq.current
    setBusy(true)
    setError('')
    setSaved('')
    try {
      const result = await request<Snapshot>({ op: 'regime', ...(quote && { quotes: [quote] }) })
      if (id !== seq.current) return
      setData(result)
      if (quote) setSaved(String(quote.symbol) + ' 已保存。仅同日、未过期且交易日已核实的报价参与计算。')
    } catch (e) {
      if (id === seq.current) setError(String(e))
    } finally {
      if (id === seq.current) setBusy(false)
    }
  }
  useEffect(() => {
    // Integrated keys this panel by symbol and ET cutoff. Same-key refreshes
    // leave the dated snapshot and the user's manual quote form intact.
    void load()
    return () => {
      ++seq.current
    }
  }, [symbol, at, request])
  const spy = data?.quotes.find((q) => q.symbol === 'SPY')
  const stock = data?.quotes.find((q) => q.symbol === symbol)
  const relative =
    stock &&
    spy &&
    stock.status === '有效' &&
    spy.status === '有效' &&
    stock.change != null &&
    spy.change != null &&
    symbol !== 'SPY'
      ? stock.change - spy.change
      : null
  const vix = data?.macro.find((m) => m.code === 'VIXCLS' && m.status === '有效')
  return (
    <>
      <div className="rw-line">
        <h2>盘前市场情绪</h2>
        <small>{data && ny(data.at) + ' 纽约 · ' + data.session}</small>
        <div className="rw-flex" />
        <button disabled={busy} onClick={() => void load()}>
          {busy ? '读取中…' : '刷新快照'}
        </button>
      </div>
      {!data && !error && <Loading label={symbol + ' · 正在读取盘前行情与宏观指标…'} variant="page" />}
      {error && (
        <p className="rw-msg err" role="alert">
          {data && '显示上次盘前快照 · '}
          {error}
        </p>
      )}
      {data && (
        <>
          <div className="rw-cards">
            <article>
              盘前风险偏好
              <strong>{data.factor.detail.split(' · ')[0]}</strong>
            </article>
            <article>
              盘前指标覆盖<strong>{Math.round(data.factor.confidence * 100)}%</strong>
            </article>
            <article>
              {symbol === 'SPY' ? 'SPY 盘前' : symbol + ' 相对 SPY'}
              <strong>
                {symbol === 'SPY'
                  ? num(spy?.status === '有效' ? spy.change : null, '%', true)
                  : num(relative, ' 个百分点', true)}
              </strong>
            </article>
            <article>
              最近有效 VIX 收盘<strong>{num(vix?.value)}</strong>
            </article>
          </div>
          <section>
            <h3>
              盘前行情 <small>04:00–09:30 · 纽约时间</small>
            </h3>
            {data.issues.map((x) => (
              <p key={x}>{x}</p>
            ))}
            <table>
              <thead>
                <tr>
                  {['代码', '盘前价', '前收', '涨跌幅', '观测时间', '来源', '状态'].map((x) => (
                    <th key={x}>{x}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {data.quotes.map((q) => (
                  <tr key={q.symbol}>
                    <td>
                      <b>{q.symbol}</b>
                    </td>
                    <td>{num(q.price)}</td>
                    <td title={q.previousDate}>{num(q.previousClose)}</td>
                    <td>{num(q.change, '%', true)}</td>
                    <td>{ny(q.observed)}</td>
                    <td title={'可用时间 ' + ny(q.available)}>{q.source || '—'}</td>
                    <td>{q.status}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p>
              最新模式结合已完成的 5 分钟线、延迟 SIP
              与手录报价。回放只用已记录快照。未复权，除权日可能跳变。超过 15 分钟的盘前报价仅供回看。
            </p>
            {!at && (
              <details>
                <summary>录入外部盘前报价</summary>
                <form
                  key={symbol}
                  onSubmit={(e) => {
                    e.preventDefault()
                    const q = Object.fromEntries(new FormData(e.currentTarget))
                    void load({ ...q, price: Number(q.price), previousClose: Number(q.previousClose) })
                  }}
                >
                  <div className="rw-line">
                    <label>
                      代码
                      <select
                        name="symbol"
                        required
                        defaultValue={data.quotes.some((q) => q.symbol === symbol) ? symbol : ''}
                      >
                        <option value="" disabled>
                          选择报价代码
                        </option>
                        {data.quotes.map((q) => (
                          <option key={q.symbol}>{q.symbol}</option>
                        ))}
                      </select>
                    </label>
                    <label>
                      盘前价
                      <input name="price" type="number" step="any" min="0.0000000001" required />
                    </label>
                    <label>
                      上一交易日前收
                      <input name="previousClose" type="number" step="any" min="0.0000000001" required />
                    </label>
                  </div>
                  <div className="rw-line">
                    <label>
                      观测时间 · 纽约
                      <input name="observed" type="datetime-local" required />
                    </label>
                    <label>
                      来源
                      <input name="source" placeholder="行情商或原始记录编号" maxLength={200} required />
                    </label>
                    <button type="submit" className="primary" disabled={busy}>
                      保存报价
                    </button>
                  </div>
                  <small>
                    从入库时起可见。同日优先使用观测时间较新的完整报价，同一时刻外部报价优先。
                  </small>
                  {saved && <p role="status">{saved}</p>}
                </form>
              </details>
            )}
          </section>
          <section>
            <h3>
              经济环境 <small>本机已存快照 · 详细依据见「宏观环境」</small>
            </h3>
            {data.climate &&
              (data.climate.stale ? (
                <p>当前快照过期或关键版本待核实，暂缓判断。</p>
              ) : (
                <>
                  <p>
                    <b>{data.climate.label}</b>　{data.climate.period?.slice(0, 7)}　收缩状态概率{' '}
                    {probability(data.climate.probability)}　{data.climate.narrative}
                  </p>
                  {data.climate.warnings.length > 0 && <p>{data.climate.warnings.join(' ')}</p>}
                </>
              ))}
            <div className="rw-line" style={{ marginBottom: 14 }}>
              {Object.keys(data.environment).length
                ? Object.entries(data.environment).map(([k, v]) => (
                    <span key={k}>
                      <small>{k} </small>
                      <b>{v}</b>
                    </span>
                  ))
                : !data.climate && <small>该时点没有存档的宏观判断，仅列出已有观测。</small>}
            </div>
            <table>
              <thead>
                <tr>
                  {['指标', '观察期', '数值', '变化', '可用时间 · 纽约', '状态'].map((x) => (
                    <th key={x}>{x}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {data.macro.map((m) => (
                  <tr key={m.code}>
                    <td title={m.source}>
                      {m.name}
                      {m.code === 'GDP' ? ' · 十亿美元' : ''}
                    </td>
                    <td>{m.date || '—'}</td>
                    <td>{num(m.value, rates.includes(m.code) ? '%' : '')}</td>
                    <td title={m.baseDate && '对比 ' + m.baseDate}>{change(m)}</td>
                    <td>{ny(m.available)}</td>
                    <td>{m.status}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p>
              利率和失业率以基点显示变化。VIX 与美债对比上一条有效日值，联邦基金利率和失业率对比上月。VIX
              收盘有发布延迟。
            </p>
            <details>
              <summary>
                盘前情绪口径{' '}
                <span>
                  {num(data.factor.score, '', true)} · {data.factor.detail}
                </span>
              </summary>
              <p>
                SPY、QQQ、IWM 各占 20%，盘前涨跌幅除以 2%。VIX 占 25%，用 20 减去收盘值后除以
                10。十年期美债占 15%，收益率变化取负后除以 15 个基点。单项限制在
                ±1，按有效权重归一。得分达到 +0.25 为偏好风险，低至 −0.25
                为规避风险。仅用于盘前情绪展示，不参与经济周期判断。
              </p>
            </details>
          </section>
        </>
      )}
    </>
  )
}
