import { Loading } from '../Loading'
import { Link } from '../researchShared'
import { useEffect, useState, useRef } from 'react'
import type { ResearchProps } from './researchTypes'

const fields = {
  revenue: '营收 · 亿美元',
  growth: '营收同比',
  margin: '毛利率',
  net: '净利率',
  debt: '资产负债率 ↓',
}
type Metric = keyof typeof fields
const metrics = Object.keys(fields) as Metric[]
type Factor = { score: number | null; confidence: number; available: string | null; detail: string }
type Source = { period: string; available: string; ref: string; source: string }
type Row = Partial<Source> & {
  symbol: string
  issue: string
  prior: Source | null
  metrics: Partial<Record<Metric, number>>
}
type Route = {
  side: 'up' | 'down'
  path: string[]
  decay: number
  impact: number | null
  confidence: number
  available: string | null
  detail: string
  evidence: {
    source: string
    available: string
    data: { supplier: string; customer: string; evidence: string; start: string; end: string }
  }[]
  events: {
    headline: string
    source: string
    published: string | null
    available: string
    score: number | null
    confidence: number
  }[]
}
type Panel = {
  peers: string[]
  form: string
  saved: string | null
  preview: boolean
  rows: Row[]
  summary: Record<Metric, { n: number; median: number | null; rank: number | null }>
  factor: Factor
  chain: Factor
  peer: Factor
  paths: Route[]
}

const time = (v?: string | null) =>
  v ? new Date(v).toLocaleString('sv-SE', { timeZone: 'America/New_York' }) : '—'
const score = (n?: number | null) => (n == null ? '—' : (n > 0 ? '+' : '') + n.toFixed(2))
const pct = (n?: number | null) => (n == null ? '—' : (100 * n).toFixed(1) + '%')
const show = (k: Metric, n?: number | null) =>
  n == null
    ? '—'
    : k === 'revenue'
      ? (n / 1e8).toLocaleString('en-US', { maximumFractionDigits: 2 })
      : pct(n)

function Comparison({ data }: { data: Panel }) {
  return (
    <section>
      <h3>
        {data.form} 同行对比 <small>按目标报告期前后 45 天匹配，排名含目标，↓ 表示越低越优</small>
      </h3>
      <table>
        <thead>
          <tr>
            <th>公司</th>
            <th>报告期</th>
            {metrics.map((k) => (
              <th key={k}>{fields[k]}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {data.rows.map((r, i) => (
            <tr
              key={r.symbol}
              style={
                i === 0
                  ? { color: 'var(--app-accent)', background: 'var(--app-accent-soft)' }
                  : undefined
              }
            >
              <td>
                <b>{r.symbol}</b>
                {r.issue && <small>　{r.issue}</small>}
              </td>
              <td>{r.period || '—'}</td>
              {metrics.map((k) => (
                <td key={k}>{show(k, r.metrics[k])}</td>
              ))}
            </tr>
          ))}
          <tr>
            <td>同行中位数</td>
            <td>不含目标</td>
            {metrics.map((k) => (
              <td key={k}>{show(k, data.summary[k].median)}</td>
            ))}
          </tr>
          <tr>
            <td>目标排名</td>
            <td>并列同名次</td>
            {metrics.map((k) => {
              const { rank, n } = data.summary[k]
              return <td key={k}>{rank ? `${rank} / ${n + 1}` : '—'}</td>
            })}
          </tr>
        </tbody>
      </table>
      <p>
        {data.peer.detail}
        。营收规模只作参考。各指标以胜出比例减落后比例后取平均，缺项跳过。无目标申报时仅展示同行各自最新数据。
      </p>
      <details>
        <summary>SEC 申报依据与缺失处理</summary>
        <p>
          季度报告期距截止日超过 230 天、年度超过 500 天不参与。营收同比需要相隔 330–380
          天的同类申报。分母非正时对应比率留空。时间均为纽约时间。
        </p>
        {data.rows.map((r) => (
          <p key={r.symbol}>
            <b>{r.symbol}</b>　{r.issue}
            {r.ref && (
              <>
                　{r.period} · {r.ref} · 可用 {time(r.available)}
                <br />
                {r.source} {r.source && <Link url={r.source} />}
              </>
            )}
            {r.prior && (
              <>
                <br />
                同比基期　{r.prior.period} · {r.prior.ref} · 可用 {time(r.prior.available)}
                <br />
                {r.prior.source} <Link url={r.prior.source} />
              </>
            )}
          </p>
        ))}
      </details>
    </section>
  )
}

function Transmission({ data }: { data: Panel }) {
  return (
    <section>
      <h3>
        上下游事件传导 <small>{data.chain.detail}</small>
      </h3>
      <p>
        箭头指向受影响的公司。沿供货方向观察上游供给，逆供货方向观察下游需求。每跳保留一半新闻分值，每家公司只计一条最短路径。传导为同向情景假设，实际影响可能相反。
      </p>
      {!data.paths.length && <p>请展开上方的「供货核验」确认关系，传导计算还需要关联公司的新闻。</p>}
      {data.paths.map((r) => (
        <details key={r.path[0]}>
          <summary>
            <span>{r.side === 'up' ? '上游供给' : '下游需求'}</span>　<b>{r.path.join(' → ')}</b>　传导{' '}
            {score(r.impact)}　
            <span>
              保留 {pct(r.decay)} · {r.impact == null ? '缺少新闻' : `新闻置信度 ${pct(r.confidence)}`}
            </span>
          </summary>
          <p>
            {r.detail}　可用 {time(r.available)} ET
          </p>
          {r.events.map((e, i) => (
            <p key={i}>
              <b>{e.headline}</b>　{score(e.score)} · 置信度 {pct(e.confidence)}
              <br />
              公开 {time(e.published)} · 可用 {time(e.available)} ET
              <br />
              {e.source} <Link url={e.source} />
            </p>
          ))}
          {r.evidence.map((e) => (
            <p key={e.data.supplier}>
              <b>
                {e.data.supplier} 供货给 {e.data.customer}
              </b>
              　{e.data.start} 至 {e.data.end || '未注明'} · 可用 {time(e.available)} ET
              <br />
              {e.data.evidence}
              <br />
              {e.source} <Link url={e.source} />
            </p>
          ))}
        </details>
      ))}
    </section>
  )
}

function IndustryPanel({ symbol, at, request }: ResearchProps) {
  const [data, setData] = useState<Panel>()
  const [peers, setPeers] = useState('')
  const [form, setForm] = useState('10-Q')
  const [busy, setBusy] = useState(true)
  const [error, setError] = useState('')
  const requester = useRef(request)
  const [query, setQuery] = useState<Record<string, unknown>>({ action: 'read' })
  useEffect(() => {
    if (requester.current === request) return
    requester.current = request
    // A relationship/SEC update must never replay a write or discard a pool in progress.
    setQuery({ action: 'read', refresh: true })
  }, [request])
  useEffect(() => {
    let active = true
    setBusy(true)
    setError('')
    async function read() {
      // Avoid duplicate IPC on the development strict-mode remount.
      await Promise.resolve()
      if (!active) return
      try {
        const { refresh, ...params } = query
        const result = await requester.current<Panel>({ op: 'industry', ...params })
        if (active) {
          setData(result)
          if (!refresh || !data) {
            setPeers(result.peers.join(', '))
            setForm(result.form)
          }
        }
      } catch (e) {
        if (active) setError(String(e))
      } finally {
        if (active) setBusy(false)
      }
    }
    void read()
    return () => {
      active = false
    }
  }, [query])
  const modified = data && (peers.trim() !== data.peers.join(', ') || form !== data.form)
  return (
    <>
      <h2>行业比较与传导</h2>
      <section>
        <form
          onSubmit={(e) => {
            e.preventDefault()
            setQuery({ action: 'preview', peers, form })
          }}
        >
          <div className="rw-line">
            <label style={{ flex: 3 }}>
              {symbol} 的同行代码 · 最多 24 家
              <input
                disabled={busy}
                value={peers}
                placeholder="用逗号或空格分隔"
                onChange={(e) => setPeers(e.target.value)}
              />
            </label>
            <label>
              申报口径
              <select disabled={busy} value={form} onChange={(e) => setForm(e.target.value)}>
                <option value="10-Q">季度 · 10-Q</option>
                <option value="10-K">年度 · 10-K</option>
              </select>
            </label>
            <button type="submit" disabled={busy}>
              预览
            </button>
            <button type="button" disabled={busy} onClick={() => setQuery({ action: 'read' })}>
              读取已存池
            </button>
            <button
              className="primary"
              type="button"
              disabled={busy || !!at}
              onClick={() => setQuery({ action: 'save', peers, form })}
            >
              {peers.trim() ? '保存比较池' : '保存空池'}
            </button>
          </div>
        </form>
        <small>
          请先为各公司同步 SEC。{at ? '回放期间仅可预览。' : '保存后用于综合评分，按保存时间生效。'}
          {data?.preview
            ? '下方为临时预览。'
            : data?.saved
              ? `当前版本保存于 ${time(data.saved)} ET。`
              : data
                ? '尚未保存比较池。'
                : ''}
        </small>
        {modified && !busy && (
          <p role="status" className="rw-msg">
            同行名单或申报口径已更改，请预览或保存后查看结果。
          </p>
        )}
        {busy && data && <p role="status">读取快照中…</p>}
        {error && (
          <p role="alert" className="rw-msg err">
            {data && !modified && '显示上次读取的快照 · '}
            {error}
          </p>
        )}
      </section>
      {!data && busy && <Loading label={symbol + ' · 正在读取同行和产业链快照…'} variant="page" />}
      {data && !modified && (
        <>
          <div className="rw-cards">
            <article>
              同行相对表现<strong>{score(data.peer.score)}</strong>
            </article>
            <article>
              产业链传导<strong>{score(data.chain.score)}</strong>
            </article>
            <article>
              行业合成 · {data.preview ? '预览' : '当前'}
              <strong>{score(data.factor.score)}</strong>
            </article>
            <article>
              合成置信度<strong>{pct(data.factor.confidence)}</strong>
            </article>
          </div>
          <Comparison data={data} />
          <Transmission data={data} />
          <p>
            行业分取两个可用分项的置信度加权均值，范围 −1 至
            +1。缺失项置信度按零计入整体覆盖。最新输入可用时间 {time(data.factor.available)} ET。
          </p>
        </>
      )}
    </>
  )
}

export function Industry(props: ResearchProps) {
  return <IndustryPanel key={props.symbol + '|' + props.at} {...props} />
}
