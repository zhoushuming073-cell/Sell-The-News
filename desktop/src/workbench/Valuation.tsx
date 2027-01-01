import { Loading } from '../Loading'
import { useEffect, useRef, useState } from 'react'
import type { ResearchProps } from './researchTypes'

type Inputs = Record<string, string | boolean | number>
type Case = {
  cash: number[]
  pv: number[]
  equity: number
  total: number
  terminalPV: number
  growth: number
  value: number
  lower: number | null
  higher: number
}
type Result = {
  inputs: Inputs | null
  quote: { price: number; source: string; available: string } | null
  annual: {
    period: string
    accession: string
    available: string
    values: Record<string, number>
  } | null
  target: {
    data: { manual: boolean; mean: number; low?: number; median?: number; high?: number; count?: number }
    published: string
    available: string
    source: string
  } | null
  savedAt: string | null
  model: { cases: Case[]; price: number | null; implied: number | null; multiple: number | null } | null
  factor: { detail: string }
}
const initial: Inputs = {
  method: 'FCFF',
  years: 5,
  discount: 10,
  terminal: 2,
  bear: 0,
  growth: 5,
  bull: 10,
}
const fmt = (v?: number | null) =>
  v == null ? '—' : v.toLocaleString('en-US', { maximumFractionDigits: 2 })
const pct = (v?: number | null) => (v == null ? '—' : fmt(v) + '%')
const gap = (v?: number, price?: number | null) =>
  v == null || !price ? '—' : pct((v / price - 1) * 100)
const ny = (v: string) => new Date(v).toLocaleString('sv-SE', { timeZone: 'America/New_York' })
const names = ['悲观', '基准', '乐观']

function Projection({ model, firm }: { model: NonNullable<Result['model']>; firm: boolean }) {
  const b = model.cases[1]
  return (
    <section>
      <h3>
        情景与折现率敏感度 <small>每股美元 · 折现率上下浮动 1 个百分点</small>
      </h3>
      <table>
        <thead>
          <tr>
            {['情景', '年增长率', '−1 pp', '原折现率', '+1 pp', '较参考价'].map((k) => (
              <th key={k}>{k}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {model.cases.map((c, i) => (
            <tr key={i}>
              <td>{names[i]}</td>
              <td>{pct(c.growth)}</td>
              <td>{fmt(c.lower)}</td>
              <td>
                <b>{fmt(c.value)}</b>
              </td>
              <td>{fmt(c.higher)}</td>
              <td>{gap(c.value, model.price)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p>
        基准{firm ? '企业价值' : '股权价值'} {fmt(b.total)} 百万美元
        {firm && '，扣除净债务后股权价值 ' + fmt(b.equity)}。终值现值占比{' '}
        {pct((b.terminalPV / b.total) * 100)}。{b.equity <= 0 && '股权残值非正，请检查净债务及现金流。'}
      </p>
      <p>
        反向 DCF 固定折现率、永续增长和预测年限，
        {!model.price
          ? '请提供参考股价。'
          : model.implied == null
            ? '在 −99% 至 200% 区间内未找到隐含增速。'
            : '使估值等于参考价的现金流年增速为 ' +
              pct(model.implied) +
              '，与基准相差 ' +
              fmt(model.implied - b.growth) +
              ' 个百分点。'}
      </p>
      {model.multiple != null && (
        <p>
          独立市盈率估值 {fmt(model.multiple)} 美元/股，较参考价 {gap(model.multiple, model.price)}。
        </p>
      )}
      <details>
        <summary>
          逐年现金流与折现 <span>基准情景 · 百万美元</span>
        </summary>
        <table>
          <thead>
            <tr>
              <th>预测期</th>
              <th>自由现金流</th>
              <th>现值</th>
            </tr>
          </thead>
          <tbody>
            {b.cash.map((v, i) => (
              <tr key={i}>
                <td>第 {i + 1} 年</td>
                <td>{fmt(v)}</td>
                <td>{fmt(b.pv[i])}</td>
              </tr>
            ))}
            <tr>
              <td>终值</td>
              <td>—</td>
              <td>{fmt(b.terminalPV)}</td>
            </tr>
          </tbody>
        </table>
      </details>
    </section>
  )
}

export function Valuation(props: ResearchProps) {
  return <ValuationPanel key={props.symbol + ':' + props.at} {...props} />
}

function ValuationPanel({ symbol, at, request }: ResearchProps) {
  const [result, setResult] = useState<Result>()
  const [inputs, setInputs] = useState<Inputs>(initial)
  const [consensus, setConsensus] = useState<Inputs>({})
  const [key, setKey] = useState('')
  const [state, setState] = useState<'dirty' | 'preview' | 'saved'>('saved')
  const [busy, setBusy] = useState(true)
  const [error, setError] = useState('')
  const [note, setNote] = useState('')
  const seq = useRef(0)
  async function load(action: 'read' | 'calculate' | 'save' | 'manual' | 'sync', refresh = false) {
    const id = ++seq.current
    setBusy(true)
    setError('')
    setNote('')
    if (action === 'sync') setKey('')
    try {
      const params =
        action === 'sync'
          ? { key }
          : action === 'manual'
            ? { consensus }
            : action === 'read'
              ? {}
              : { inputs }
      const next = await request<Result>({ op: 'valuation', action, ...params })
      if (id !== seq.current) return
      setResult(next)
      if (refresh && state !== 'saved') {
        setState('dirty')
        setNote('已保留未保存的假设，请按最新报表重新试算。')
      } else if (action === 'manual' || action === 'sync') {
        if (action === 'manual') setConsensus({})
        setNote('已记录目标价。面板展示发布时间最新的一条。')
        if (state === 'preview') setState('dirty')
      } else {
        if (action === 'read') setInputs(next.inputs || initial)
        setState(action === 'calculate' ? 'preview' : 'saved')
        if (action === 'save') setNote('假设已保存，可用于综合评分。')
      }
    } catch (e) {
      if (id === seq.current) setError(String(e))
    } finally {
      if (id === seq.current) setBusy(false)
    }
  }
  useEffect(() => {
    // An SEC refresh updates the result without replacing edited assumptions.
    let cancelled = false
    queueMicrotask(() => {
      if (!cancelled) void load('read', true)
    })
    return () => {
      cancelled = true
      seq.current++
    }
  }, [request])
  const { annual, target, savedAt, quote } = result || {}
  const model = state === 'dirty' ? null : result?.model
  const base = model?.cases[1]
  const price = quote?.price ?? model?.price
  const firm = inputs.method === 'FCFF'
  const edit = (values: Inputs) => {
    setInputs((prev) => ({ ...prev, ...values }))
    setState('dirty')
    setNote('')
    setError('')
  }
  const field = (name: string, label: string, manual = false, type = 'number') => (
    <label key={name}>
      {label}
      <input
        type={type}
        step={type === 'number' ? 'any' : undefined}
        disabled={busy}
        autoComplete="off"
        value={String((manual ? consensus : inputs)[name] ?? '')}
        onChange={(e) => {
          const value = e.target.value
          if (manual) setConsensus((prev) => ({ ...prev, [name]: value }))
          else edit({ [name]: value })
        }}
      />
    </label>
  )
  const importAnnual = () => {
    const v = annual?.values
    if (!v || !annual) return
    edit({
      bridge: true,
      accession: annual.accession,
      shares: v.shares ?? '',
      operating: v.operating ?? '',
      capex: v.capex ?? '',
      interest: v.interest ?? '',
      tax: '',
      netDebt: '',
      netBorrowing: '',
    })
  }
  return (
    <>
      <div className="rw-line">
        <h2>{symbol} · 估值与预期</h2>
        <small>{at ? '历史试算 · 只读' : '美股 · 美元'}</small>
        <div className="rw-flex" />
        <button disabled={busy} onClick={() => load('read')}>
          {busy ? '处理中…' : '恢复已保存假设'}
        </button>
      </div>
      {error && (
        <div role="alert" className="rw-msg err">
          {error}
        </div>
      )}
      {note && (
        <div role="status" className="rw-msg">
          {note}
        </div>
      )}
      {!result && busy ? (
        <Loading label={symbol + ' · 正在读取估值和已保存假设…'} variant="cards" />
      ) : (
        <div className="rw-cards">
          <article>
            {quote ? '本地参考价' : '手录参考价'}
            <strong>{fmt(price)}</strong>
          </article>
          <article>
            基准 DCF / 股<strong>{fmt(base?.value)}</strong>较参考价 {gap(base?.value, price)}
          </article>
          <article>
            隐含现金流年增速<strong>{pct(model?.implied)}</strong>
          </article>
          <article>
            分析师目标均价<strong>{fmt(target?.data.mean)}</strong>较参考价{' '}
            {gap(target?.data.mean, price)}
          </article>
        </div>
      )}
      {result && (
        <p>
          {quote && quote.source + ' · ' + ny(quote.available) + ' ET　'}
          {state === 'dirty'
            ? '输入有变动，请重新试算。'
            : state === 'preview'
              ? '本次试算未保存。'
              : savedAt
                ? '假设保存于 ' + ny(savedAt) + ' ET'
                : '尚无保存记录。增长率与折现率初值仅作试算。'}
        </p>
      )}
      <section>
        <div className="rw-line">
          <h3>
            现金流折现 <small>金额为百万美元，股数为百万股</small>
          </h3>
          <div className="rw-flex" />
          {['FCFF', 'FCFE'].map((m) => (
            <button
              key={m}
              className={inputs.method === m ? 'on' : ''}
              disabled={busy}
              onClick={() => {
                if (m !== inputs.method) edit({ method: m, flow: '', discount: '' })
              }}
            >
              {m === 'FCFF' ? '企业 FCFF' : '股权 FCFE'}
            </button>
          ))}
        </div>
        {annual ? (
          <>
            <p>
              SEC 10-K · {annual.period} · {annual.accession} · {ny(annual.available)} ET 可用
              <br />
              营收 {fmt(annual.values.revenue)}　净利润 {fmt(annual.values.income)}　经营现金流{' '}
              {fmt(annual.values.operating)}　资本支出 {fmt(annual.values.capex)}　现金{' '}
              {fmt(annual.values.cash)}　利息费用 {fmt(annual.values.interest)}　加权稀释股数{' '}
              {fmt(annual.values.shares)}
            </p>
            <button disabled={busy} onClick={importAnnual}>
              按年报重填现金流与股数
            </button>
            <p>重填会清空缺失项、净债务、税率与净借款。请按拆股和最新稀释情况校正股数。</p>
          </>
        ) : (
          result && <p>暂无可用 10-K，可手录全年数据，或先在本页同步 SEC 报表。</p>
        )}
        {inputs.bridge && inputs.accession && (
          <small>现金流录入起点 · 10-K {inputs.accession}，最终数值以输入框为准</small>
        )}
        <div className="rw-line">
          <label>
            <input
              type="checkbox"
              checked={!!inputs.bridge}
              disabled={busy}
              onChange={(e) => edit({ bridge: e.target.checked })}
            />
            从经营现金流推算
          </label>
          <small>
            {firm
              ? 'FCFF ≈ 经营现金流 − 资本支出 + 利息 × (1 − 税率)'
              : 'FCFE ≈ 经营现金流 − 资本支出 + 净借款'}
          </small>
        </div>
        <div className="rw-line">
          {inputs.bridge ? (
            <>
              {field('operating', '经营现金流')}
              {field('capex', '资本支出（正数）')}
              {firm ? (
                <>
                  {field('interest', '利息费用')}
                  {field('tax', '税率 %')}
                </>
              ) : (
                field('netBorrowing', '净借款（借入 − 偿还）')
              )}
            </>
          ) : (
            field('flow', '基期 ' + inputs.method)
          )}
          {firm && field('netDebt', '净债务（债务 − 现金）')}
          {field('shares', '稀释股数')}
          {!quote && field('price', '参考价（美元/股，可选）')}
        </div>
        <div className="rw-line">
          {field('years', '预测年数')}
          {field('discount', firm ? 'WACC %' : '股权成本 %')}
          {field('terminal', '永续增长率 %')}
        </div>
        <div className="rw-line">
          {field('bear', '悲观年增速 %')}
          {field('growth', '基准年增速 %')}
          {field('bull', '乐观年增速 %')}
        </div>
        <details open={inputs.eps != null && inputs.eps !== ''}>
          <summary>
            市盈率交叉验证 <span>可选 · 独立假设</span>
          </summary>
          <div className="rw-line">
            {field('eps', '未来一年 EPS（美元/股）')}
            {field('pe', '目标远期市盈率（倍）')}
          </div>
        </details>
        <div className="rw-line">
          <button className="primary" disabled={busy} onClick={() => load('calculate')}>
            试算与反推
          </button>
          {!at && (
            <button disabled={busy} onClick={() => load('save')}>
              计算并保存假设
            </button>
          )}
          <small>模型要求基期现金流为正。试算结果不参与评分。</small>
        </div>
      </section>
      {model && (
        <>
          <p>
            基期 {inputs.method} · {fmt(Number(result?.inputs?.flow))} 百万美元
          </p>
          <Projection model={model} firm={firm} />
        </>
      )}
      <section>
        <h3>
          市场一致预期 <small>分析师目标价 · 美元/股</small>
        </h3>
        {target ? (
          <>
            <table>
              <thead>
                <tr>
                  {['来源', '最低', '均值', '中位数', '最高', '分析师人数'].map((k) => (
                    <th key={k}>{k}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                <tr>
                  <td>{target.data.manual ? '手动录入' : 'Finnhub'}</td>
                  {[
                    target.data.low,
                    target.data.mean,
                    target.data.median,
                    target.data.high,
                    target.data.count,
                  ].map((v, i) => (
                    <td key={i}>{fmt(v)}</td>
                  ))}
                </tr>
              </tbody>
            </table>
            <p>
              {target.source}
              <br />
              发布或更新 {ny(target.published)} ET · 本地可用 {ny(target.available)} ET
            </p>
          </>
        ) : (
          <p>暂无可核验来源的目标价。</p>
        )}
        <p>
          分析师目标价有独立预测期限，DCF 表示当前折现价值。评分采用 180 天内的假设与 90 天内的目标价。
          {result?.factor.detail}
        </p>
        {!at && (
          <>
            <div className="rw-line">
              <label>
                Finnhub 密钥 · 留空使用本地配置
                <input
                  type="password"
                  autoComplete="off"
                  disabled={busy}
                  value={key}
                  onChange={(e) => setKey(e.target.value)}
                />
              </label>
              <button disabled={busy} onClick={() => load('sync')}>
                同步并保存目标价
              </button>
            </div>
            <p>需美股 Price Target 订阅权限。时间未指定时区时按美东时间处理。</p>
            <details>
              <summary>
                手录来自报告的目标价 <span>请核对币种、期限和股本口径</span>
              </summary>
              <div className="rw-line">
                {field('source', '来源名称与期限', true, 'text')}
                {field('published', '发布时间（美东）', true, 'datetime-local')}
                {field('mean', '目标均价', true)}
              </div>
              <div className="rw-line">
                {field('low', '最低（可选）', true)}
                {field('median', '中位数（可选）', true)}
                {field('high', '最高（可选）', true)}
                {field('count', '人数（可选）', true)}
              </div>
              <button disabled={busy} onClick={() => load('manual')}>
                记录目标价
              </button>
            </details>
          </>
        )}
      </section>
    </>
  )
}
