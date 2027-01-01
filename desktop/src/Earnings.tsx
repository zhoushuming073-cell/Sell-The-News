import { Loading } from './Loading'
import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import {
  ArrowUpRight,
  RefreshCw,
  Sparkles,
  Search,
  ChevronLeft,
  ChevronRight,
  LibraryBig,
  ChevronDown,
} from 'lucide-react'
import { api, date, fmt, Link, Time, useTask, RetainedView, type Stamp } from './researchShared'
import { Original } from './Original'
import { Plot } from './lab/Plot'
import './earnings.css'

type N = number | null
type Doc = { id: string; form: string; url: string; date: string; period: string; items: string }
type Row = {
  epsSource?: string
  date: string
  fiscal: string
  form: string
  filed: string
  url: string
  id: string
  values: Record<string, N>
  derived: string[]
}
type Event = {
  period: string
  fiscal: string
  date: string | null
  source: string
  hour: string | null
  url: string
  epsActual: N
  epsEstimate: N
  revenueActual: N
  revenueEstimate: N
  day1: N
  day5: N
  end1: string | null
  end5: string | null
  baseDate: string | null
}
type Group = 'income' | 'balance' | 'cash'
type Data = Stamp & {
  name: string
  symbol: string
  exchange: string
  industry: string
  cik: string
  quarters: Row[]
  rows: Row[]
  docs: Doc[]
  events: Event[]
  statements: Record<Group, string[]>
  report: string
  notes: string[]
}
type Evidence = { text: string; quote: string; line: number; date: string; form: string; url: string }
type Insight = {
  symbol: string
  id: string
  period: string
  at: number
  model?: string
  notes: Record<string, Evidence>
  sources: string[]
}
type Context = {
  symbol: string
  memory: Insight[]
  news: {
    id: string
    title: string
    displayTitle?: string
    dateOnly?: string | null
    filing?: string | null
    published: string
    source: string
    url: string
    direction?: string
  }[]
  edges: { src: string; dst: string; kind: string; evidence: string }[]
}
type Props = {
  symbol: string
  active: boolean
  watch: string[]
  onSymbol?: (s: string) => void
  analyze: (t: string, q: string) => void
  news: (s: string) => void
  relations: (s: string) => void
  show: (s: string) => void
}
const metrics = ['营业收入', '净利润', '稀释每股收益', '毛利率 %', '经营现金流', '自由现金流']
const topics = { highlights: '经营亮点', drivers: '变动原因', risks: '潜在风险', guidance: '管理层指引' }
const labels: Record<Group, string> = { income: '利润表', balance: '资产负债表', cash: '现金流量表' }
const isRate = (k: string) => k.includes('%')
const unit = (k: string) => (isRate(k) ? '%' : k.includes('每股') ? '美元' : '亿美元')
const scale = (v: N, k: string) => (v == null ? null : unit(k) === '亿美元' ? v / 1e8 : v)
const pretty = (v: N, places = 2) =>
  v == null
    ? '—'
    : v.toLocaleString('zh-CN', { minimumFractionDigits: places, maximumFractionDigits: places })
const name = (k: string) => k.replace('稀释每股收益', '稀释 EPS').replace(' %', '')
const growth = (v: N, b: N, rate = false) =>
  v == null || b == null || (!rate && b <= 0) ? null : rate ? v - b : 100 * (v / b - 1)
const signed = (n: N, suffix = '%') => (
  <span className={n == null || !n ? '' : n > 0 ? 'up' : 'down'}>
    {n == null ? '—' : (n > 0 ? '+' : '') + pretty(n) + suffix}
  </span>
)
const label = (r: Row) => r.fiscal || r.date
const comparable = (r: Row, rows: Row[], days: number) =>
  rows.find(
    (x) =>
      Math.abs((Date.parse(r.date) - Date.parse(x.date)) / 86400000 - days) < (days > 200 ? 19 : 12),
  )
function Spark({ values }: { values: N[] }) {
  const nums = values.filter((n): n is number => n != null)
  if (nums.length < 2) return null
  const lo = Math.min(...nums),
    hi = Math.max(...nums)
  const y = (n: number) => (hi === lo ? 12 : 21 - (18 * (n - lo)) / (hi - lo))
  return (
    <svg className="er-spark" viewBox="0 0 140 24" preserveAspectRatio="none" aria-hidden="true">
      <path d="M0 22H140" stroke="var(--app-edge-strong)" strokeDasharray="2 3" />
      <path
        d={values
          .map((v, i) =>
            v == null
              ? ''
              : (values[i - 1] == null ? 'M' : 'L') + (i * 139) / (values.length - 1) + ' ' + y(v),
          )
          .join(' ')}
        fill="none"
        stroke="currentColor"
        strokeWidth="1.7"
        vectorEffect="non-scaling-stroke"
      />
    </svg>
  )
}
function Market({ events, initial }: { events: Event[]; initial: string }) {
  const [period, select] = useState(initial)
  const ev = events.find((x) => x.period === period) || events[0]
  if (!ev)
    return (
      <section className="er-panel">
        <b>市场预期与股价反应</b>
        <p>暂无可匹配的财季。数据可用时将展示公告时段和披露后收益。</p>
      </section>
    )
  const surprise = (v: N, b: N) => (v == null || !b ? null : ((v - b) / Math.abs(b)) * 100)
  const hour = ev.hour
    ? ({ amc: '盘后', bmo: '盘前', dmh: '盘中' } as Record<string, string>)[ev.hour]
    : ''
  return (
    <section className="er-panel er-market">
      <div className="er-row">
        <b title="按财季计算，偏差为实际值与预期之差除以预期绝对值">市场预期差</b>
        <select
          className="rs-end"
          value={ev.period}
          onChange={(e) => select(e.target.value)}
          aria-label="业绩公布财季"
        >
          {events.map((x) => (
            <option key={x.period} value={x.period}>
              {x.fiscal || x.period}
            </option>
          ))}
        </select>
      </div>
      <div className="er-market-table">
        <table aria-label="财季市场预期差">
          <thead>
            <tr>
              <th>Finnhub</th>
              <th>预期</th>
              <th>实际</th>
              <th>偏差</th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <td>EPS ($)</td>
              <td>{fmt(ev.epsEstimate)}</td>
              <td>{fmt(ev.epsActual)}</td>
              <td>{signed(surprise(ev.epsActual, ev.epsEstimate))}</td>
            </tr>
            <tr>
              <td>营收 (亿美元)</td>
              <td>{pretty(scale(ev.revenueEstimate, '营业收入'))}</td>
              <td>{pretty(scale(ev.revenueActual, '营业收入'))}</td>
              <td>{signed(surprise(ev.revenueActual, ev.revenueEstimate))}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <small>每股口径可能与 SEC 不同 · 缺失项以 — 标注</small>
      <div className="er-row er-divider">
        <b>披露后股价反应</b>
        <small className="rs-end">
          {ev.date || '暂无公告日期'} {hour}
        </small>
      </div>
      <div className="er-returns">
        {(
          [
            ['首个交易日', ev.day1, ev.end1],
            ['第 5 个交易日', ev.day5, ev.end5],
          ] as const
        ).map(([t, n, end]) => (
          <div key={t} title={end || '暂无对应交易日收盘价'}>
            <small>{t}</small>
            <strong>{signed(n)}</strong>
          </div>
        ))}
      </div>
      <small>{ev.baseDate ? ev.baseDate + ' 收盘为基准' : '暂无完整行情区间'} · 拆股复权</small>
      <div className="er-row">
        <small>
          {ev.source || '无匹配来源'}
          {ev.source?.includes('代理') ? ' · 时间近似' : ''}
        </small>
        {ev.url && <Link url={ev.url} />}
      </div>
    </section>
  )
}

function Facts({ data }: { data: Insight }) {
  return (
    <div className="er-facts">
      {Object.entries(topics).map(([key, label]) => {
        const note = data.notes[key]
        return (
          <div className={'er-fact er-' + key} key={key}>
            <b>{label}</b>
            {note ? (
              <>
                <p>{note.text || note.quote}</p>
                <details>
                  <summary>{note.form} · 原文证据</summary>
                  <blockquote>{note.quote}</blockquote>
                  <div className="er-row">
                    <small>
                      {note.date} · 提取文本第 {note.line} 行
                    </small>
                    <Link url={note.url} />
                  </div>
                </details>
              </>
            ) : (
              <p className="er-muted">所选披露节选未提供可核对的依据。</p>
            )}
          </div>
        )
      })}
    </div>
  )
}
function ResearchNote({
  d,
  active,
  onSaved,
  initial,
  ctx,
}: {
  d: Data
  active: boolean
  onSaved: () => void
  initial?: string
  ctx?: Context
}) {
  const reports = d.docs.filter((f) => ['10-K', '10-Q', '20-F'].includes(f.form))
  const [id, select] = useState(initial || '')
  const doc = reports.find((f) => f.id === id) || reports[0]
  const t = useTask<Insight>('insights')
  const run = (refresh = false) =>
    t.run({ symbol: d.symbol, id: doc.id, refresh }).then((x) => {
      if (x) onSaved()
    })
  const last = useRef('')
  useEffect(() => {
    if (active && doc && last.current !== doc.id) {
      last.current = doc.id
      run()
    }
  }, [active, doc?.id])
  const result = t.data?.id === doc?.id ? t.data : undefined
  const archive = ctx?.memory.filter((m) => m.id !== result?.id)
  return (
    <section className="er-panel">
      <div className="er-row">
        <Sparkles size={16} color="var(--app-accent)" />
        <b>SEC 披露节选</b>
        <small>{result?.model || '本机解读'}</small>
        {doc && (
          <>
            <select
              className="rs-end"
              aria-label="选择解读文件"
              value={doc.id}
              disabled={t.busy}
              onChange={(e) => select(e.target.value)}
            >
              {reports.map((f) => (
                <option key={f.id} value={f.id}>
                  {f.form}　{f.period || f.date}
                </option>
              ))}
            </select>
            <button disabled={t.busy} onClick={() => run(true)}>
              <RefreshCw />
              {result ? '重新解读' : '重试解读'}
            </button>
          </>
        )}
      </div>
      {!doc && <p>未找到可自动提取的定期报告，可在近期披露中选取文件。</p>}
      {t.busy ? <p className="er-progress">正在提取经营讨论与业绩公告，并核对原句…</p> : t.notice}
      {result && (
        <>
          <Facts data={result} />
          <small>
            {result.sources.join(' / ')}　·　{date(result.at)}　·　仅基于选段，预测与指引可能变化
          </small>
        </>
      )}
      {!!archive?.length && <Archive archive={archive} />}
    </section>
  )
}
function Reports({
  d,
  rows,
  annual,
  analyze,
}: {
  d: Data
  rows: Row[]
  annual: boolean
  analyze: Props['analyze']
}) {
  const [group, select] = useState<Group>('income')
  const [yoy, toggle] = useState(false)
  const ledger = useRef<HTMLDivElement>(null)
  const [left, canLeft] = useState(false)
  const [right, canRight] = useState(false)
  useEffect(() => {
    const el = ledger.current!
    const update = () => {
      canLeft(el.scrollLeft > 1)
      canRight(el.scrollWidth - el.clientWidth - el.scrollLeft > 1)
    }
    const observer = new ResizeObserver(update)
    observer.observe(el)
    observer.observe(el.querySelector('table')!)
    el.addEventListener('scroll', update)
    return () => {
      observer.disconnect()
      el.removeEventListener('scroll', update)
    }
  }, [group, annual])
  const shift = (direction: number) => {
    const el = ledger.current!
    const first = el.querySelector('th')!.offsetWidth
    el.scrollBy({ left: direction * Math.max(100, el.clientWidth - first - 100) })
  }
  return (
    <section className="er-panel">
      <div className="er-row">
        <div className="er-switch">
          {(Object.keys(labels) as Group[]).map((k) => (
            <button key={k} aria-pressed={group === k} onClick={() => select(k)}>
              {labels[k]}
            </button>
          ))}
        </div>
        <button className="rs-end er-yoy" aria-pressed={yoy} onClick={() => toggle(!yoy)}>
          {yoy ? '显示金额' : '同比变化'}
        </button>
        {annual && (
          <button
            onClick={() => analyze(d.report, '比较各年营收、利润和现金流。保留原单位，区分事实与推断。')}
          >
            <Sparkles />
            分析年度数据
          </button>
        )}
        {(left || right) && (
          <div className="er-row er-paging">
            <button
              title="查看较新财期"
              aria-label="查看较新财期"
              disabled={!left}
              onClick={() => shift(-1)}
            >
              <ChevronLeft size={15} />
            </button>
            <button
              title="查看较早财期"
              aria-label="查看较早财期"
              disabled={!right}
              onClick={() => shift(1)}
            >
              <ChevronRight size={15} />
            </button>
          </div>
        )}
      </div>
      <div
        ref={ledger}
        className="er-ledger"
        role="region"
        tabIndex={0}
        aria-label={labels[group] + '，可横向滚动查看历史财期'}
        key={group + String(annual)}
      >
        <table aria-label={(annual ? '年度' : '季度') + labels[group]}>
          <thead>
            <tr>
              <th>{yoy ? '同比 · % 或百分点' : '亿美元 · EPS 为美元'}</th>
              {rows.map((r) => (
                <th scope="col" key={r.date}>
                  {r.fiscal || r.form}
                  <br />
                  {r.date}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {d.statements[group].map((k) => (
              <tr key={k}>
                <th scope="row">{k}</th>
                {rows.map((r) => {
                  const v = r.values[k],
                    prev = comparable(r, rows, 365)
                  return (
                    <td
                      key={r.date}
                      title={r.form + ' · ' + r.filed + (r.derived?.includes(k) ? ' · 推算值' : '')}
                    >
                      {yoy
                        ? signed(growth(v, prev?.values[k] ?? null, isRate(k)), isRate(k) ? ' pp' : '%')
                        : pretty(scale(v, k))}
                      {r.derived?.includes(k) && v != null && <sup> *</sup>}
                    </td>
                  )
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {group === 'income' &&
        rows
          .filter((p) => p.epsSource)
          .map((p) => (
            <div key={p.date} className="er-row">
              <small>{label(p)} · 稀释 EPS 取自 8-K 附件</small>
              <Link url={p.epsSource!} />
            </div>
          ))}
      <small>* 推算或计算值 · 现金流按累计差额还原单季 · 上期非正数时不列增长率 · pp 为百分点</small>
    </section>
  )
}
function Archive({ archive }: { archive: Insight[] }) {
  return (
    <section className="er-panel er-divider">
      <div className="er-row">
        <LibraryBig size={16} />
        <b>其他财报解读</b>
        <small>最近 12 份 · 按报告期倒序</small>
      </div>
      {archive.map((m) => (
        <details className="er-archive" key={m.id}>
          <summary>
            {m.period}　{m.sources.join(' / ')} · {date(m.at)}
            {m.model && ' · ' + m.model}
          </summary>
          <Facts data={m} />
        </details>
      ))}
    </section>
  )
}
function Related({
  ctx,
  news,
  relations,
}: {
  ctx: Context
  news: Props['news']
  relations: Props['relations']
}) {
  const others = ctx.edges
  return (
    <div className="er-split">
      <section className="er-panel">
        <div className="er-row">
          <b>企业关系线索</b>
          <button className="rs-end" onClick={() => relations(ctx.symbol)}>
            企业关系
            <ArrowUpRight />
          </button>
        </div>
        {others.length ? (
          others.map((e) => (
            <details key={e.src + e.kind + e.dst}>
              <summary>
                {e.src}　→　{e.dst}　·　{e.kind}
              </summary>
              {e.evidence}
            </details>
          ))
        ) : (
          <p>暂无关系线索，可在企业关系中添加供货、竞争或合作依据。</p>
        )}
      </section>
      <section className="er-panel">
        <div className="er-row">
          <b>相关新闻</b>
          <button className="rs-end" onClick={() => news(ctx.symbol)}>
            查看个股新闻
            <ChevronRight />
          </button>
        </div>
        {ctx.news.map((n) => (
          <div key={n.id} className="er-story">
            <div title={n.title}>{n.displayTitle || n.title}</div>
            <div className="er-row">
              <small>
                {n.dateOnly
                  ? n.dateOnly + ' · 仅日期'
                  : (n.filing ? '受理 ' : '发布 ') + date(n.published)}{' '}
                · {n.source}　{n.direction}
              </small>
              <div className="rs-end">
                <Original story={n} />
              </div>
            </div>
          </div>
        ))}
        {!ctx.news.length && <p>本机暂无关联新闻，可在实时新闻中同步该股。</p>}
      </section>
    </div>
  )
}
function Disclosures({ d, analyze }: { d: Data; analyze: Props['analyze'] }) {
  const doc = useTask<{ text: string }>('excerpt')
  const [filter, set] = useState('')
  const [more, expand] = useState(false)
  const rows = d.docs.filter((f) => !filter || filter === f.form)
  return (
    <section className="er-panel">
      <div className="er-row">
        <b>SEC 文件</b>
        <small>
          显示 {Math.min(rows.length, more ? rows.length : 5)} / {rows.length} 份
          {filter && ' · 共 ' + d.docs.length + ' 份'}
        </small>
        <select
          className="rs-end"
          aria-label="筛选披露类型"
          value={filter}
          onChange={(e) => {
            set(e.target.value)
            expand(false)
          }}
        >
          <option value="">全部类型</option>
          {Array.from(new Set(d.docs.map((x) => x.form))).map((x) => (
            <option key={x}>{x}</option>
          ))}
        </select>
      </div>
      {doc.notice}
      {!rows.length && <p>暂无可显示的披露文件。</p>}
      {rows.slice(0, more ? undefined : 5).map((f) => (
        <div className="rs-row rs-doc" key={f.id}>
          <small>{f.date}</small>
          <b>{f.form}</b>
          <small>{f.id}</small>
          <div className="rs-end">
            <Link url={f.url} />
            <button
              disabled={doc.busy}
              onClick={async () => {
                const x = await doc.run({ symbol: d.symbol, id: f.id })
                if (x)
                  analyze(x.text, '分析这段 SEC 文件节选，列出关键变化、风险与原文依据，注明节选局限。')
              }}
            >
              提取并解读
            </button>
          </div>
        </div>
      ))}
      {rows.length > 5 && (
        <button onClick={() => expand(!more)}>
          {more ? '收起' : '查看全部 ' + rows.length + ' 份文件'}
        </button>
      )}
    </section>
  )
}
const views = ['业绩概览', '财务报表', 'AI 解读', '近期披露', '新闻与关系'] as const
type View = (typeof views)[number]
function Dashboard({
  symbol,
  d,
  props,
  busy,
}: {
  symbol: string
  d?: Data
  props: Props
  busy: boolean
}) {
  const [yearly, change] = useState(false)
  const annual = !!d && (!d.quarters.length || (yearly && !!d.rows.length))
  const [selected, setView] = useState<View>()
  const noRows = d && !d.quarters.length && !d.rows.length
  const view = noRows && (!selected || selected === '财务报表') ? '近期披露' : (selected ?? '业绩概览')
  const [details, setDetails] = useState(false)
  const [period, select] = useState('')
  const [metric, choose] = useState(metrics[0])
  const [ctx, setContext] = useState<Context>()
  const [contextIssue, setContextIssue] = useState('')
  const [revision, bump] = useState(0)
  const needsContext = view === 'AI 解读' || view === '新闻与关系'
  useEffect(() => {
    if (!props.active || !needsContext) return
    let closed = false
    let timer: number
    async function poll() {
      try {
        const x = await api<Context>('company_context', { symbol })
        if (!closed) {
          setContext(x)
          setContextIssue('')
        }
      } catch (e) {
        if (!closed) setContextIssue(String(e))
      }
      if (!closed) timer = window.setTimeout(poll, 60000)
    }
    void poll()
    return () => {
      closed = true
      clearTimeout(timer)
    }
  }, [symbol, props.active, revision, needsContext])
  const rows = !d ? [] : annual ? d.rows : d.quarters
  const index = period
    ? Math.max(
        0,
        rows.findIndex((row) => row.date === period),
      )
    : 0
  const r = rows[index]
  const prior = r && comparable(r, rows, 365)
  const prev = !annual && r && comparable(r, rows, 91)
  const points = rows.slice(index, index + 8).reverse()
  const comp =
    metric === '营业收入'
      ? '净利润'
      : metric === '毛利率 %'
        ? '净利率 %'
        : metric === '净利润'
          ? '营业利润'
          : metric === '经营现金流'
            ? '自由现金流'
            : metric === '自由现金流'
              ? '经营现金流'
              : '基本每股收益'
  const line = (k: string) => points.map((p) => scale(p.values[k], k))
  const latest = d?.docs.find((x) => ['10-Q', '10-K', '20-F'].includes(x.form))
  const overview = view === '业绩概览'
  return (
    <div className="er-stack">
      <section className="er-company" aria-label="公司与披露口径">
        <div className="er-row">
          <strong>{symbol}</strong>
          {d && <h3 title={d.name}>{d.name}</h3>}
          <button onClick={() => props.show(symbol)} title={'查看 ' + symbol + ' 行情'}>
            行情 <ArrowUpRight size={14} />
          </button>
          {d && (
            <div className="rs-end er-row">
              {latest && (
                <>
                  <small>
                    最新 {latest.form} · {latest.date} 申报
                  </small>
                  <Link url={latest.url} />
                </>
              )}
              <button aria-expanded={details} onClick={() => setDetails(!details)}>
                数据口径{d.notes.length ? ' · ' + d.notes.length : ''}
                <ChevronDown size={14} />
              </button>
            </div>
          )}
        </div>
        {d && details && (
          <div className="er-caveats">
            <div>
              {[d.name, d.exchange, d.industry, d.cik && 'CIK ' + d.cik].filter(Boolean).join(' · ')}
            </div>
            <div>
              财报使用 SEC 最新修订数据，可能包含财期结束后才披露的信息。金额为亿美元，每股收益为美元。
            </div>
            <div>
              市场预期与实际值按财季匹配，偏差为实际值减去预期值后除以预期绝对值。股价反应为披露后累计涨跌，未剔除市场影响。
            </div>
            {d.notes.map((n) => (
              <div key={n}>{n}</div>
            ))}
          </div>
        )}
      </section>
      <div className="er-row er-navigation">
        <nav className="er-row er-tabs" aria-label="财报视图">
          {views.map((v) => (
            <button
              key={v}
              aria-pressed={view === v}
              onClick={() => setView(v)}
              disabled={noRows && v === '财务报表'}
            >
              {v}
            </button>
          ))}
        </nav>
        {d && r && (overview || view === '财务报表') && (
          <div className="er-row rs-end">
            <div className="er-switch">
              {['季度', '年度'].map((title, i) => (
                <button
                  key={title}
                  disabled={!(i ? d.rows : d.quarters).length}
                  aria-pressed={annual === !!i}
                  onClick={() => {
                    if (annual !== !!i) {
                      change(!!i)
                      select('')
                    }
                  }}
                >
                  {title}
                </button>
              ))}
            </div>
            {overview && (
              <select
                aria-label="指标报告期"
                value={index}
                onChange={(e) => select(rows[+e.target.value]?.date || '')}
              >
                {rows.map((p, i) => (
                  <option key={p.date} value={i}>
                    {i === 0 ? '最新 · ' : ''}
                    {label(p)}
                  </option>
                ))}
              </select>
            )}
          </div>
        )}
      </div>
      {!d && busy && overview && (
        <div className="er-skeleton" aria-label="财报加载中">
          {metrics.map((k) => (
            <span key={k}>{name(k)}</span>
          ))}
        </div>
      )}
      {!d && busy && !overview && view !== '新闻与关系' && (
        <Loading label={symbol + ' · 正在读取' + view + '所需的披露文件…'} />
      )}
      {d && overview && !r && <p>SEC 暂无可比的美元财务数据，请查阅近期披露中的原文。</p>}
      {d && r && (
        <RetainedView visible={overview}>
          <div className="er-metrics">
            {metrics.map((k) => {
              const v = r.values[k]
              return (
                <button
                  key={k}
                  className="er-stat"
                  title={'查看' + name(k) + '趋势，单位为' + unit(k)}
                  aria-pressed={metric === k}
                  onClick={() => choose(k)}
                >
                  <span>
                    {name(k)} <small>{unit(k)}</small>
                  </span>
                  <strong>{pretty(scale(v, k))}</strong>
                  <div>
                    同比{' '}
                    {signed(growth(v, prior?.values[k] ?? null, isRate(k)), isRate(k) ? ' pp' : '%')}
                  </div>
                  <Spark values={line(k)} />
                </button>
              )
            })}
          </div>
          <div className="er-split er-data">
            <section className="er-panel er-chart">
              <div className="er-row">
                <b>{name(metric)}趋势</b>
                <small>
                  {unit(metric)} · 截至 {r.date}
                </small>
                {prev && (
                  <small className="rs-end">
                    环比{' '}
                    {signed(
                      growth(r.values[metric], prev.values[metric], isRate(metric)),
                      isRate(metric) ? ' pp' : '%',
                    )}
                  </small>
                )}
              </div>
              {overview && props.active && (
                <Plot
                  dates={points.map((p) => label(p).replace('FY20', "'"))}
                  lines={[
                    { name: name(metric), data: line(metric), type: 'bar', color: '#899f60' },
                    { name: name(comp), data: line(comp), color: '#ffdeac' },
                  ]}
                />
              )}
              <small>
                {r.form} {r.filed && '· ' + r.filed + ' 申报'} ·{' '}
                {r.derived?.includes(metric) ? '当前指标为计算值' : '按财期截止日对齐'}
              </small>
            </section>
            <Market key={r.date} initial={r.date} events={d.events} />
          </div>
        </RetainedView>
      )}
      {d && r && (
        <RetainedView visible={view === '财务报表'}>
          <Reports d={d} rows={rows} annual={annual} analyze={props.analyze} />
        </RetainedView>
      )}
      {needsContext && contextIssue && (
        <div role="alert" className="rs-error">
          企业记录读取失败{ctx && '，保留上次记录'} · {contextIssue}
          <button onClick={() => bump((v) => v + 1)}>重试企业记录</button>
        </div>
      )}
      {!d && view === 'AI 解读' && !!ctx?.memory.length && <Archive archive={ctx.memory} />}
      {d && (
        <RetainedView visible={view === 'AI 解读'}>
          <ResearchNote
            key={r?.id || 'current'}
            initial={r?.id}
            d={d}
            active={props.active && view === 'AI 解读'}
            ctx={ctx}
            onSaved={() => bump((v) => v + 1)}
          />
        </RetainedView>
      )}
      {d && (
        <RetainedView visible={view === '近期披露'}>
          <Disclosures d={d} analyze={props.analyze} />
        </RetainedView>
      )}
      {needsContext && !ctx && !contextIssue && <Loading label={symbol + ' · 读取企业记录…'} />}
      {ctx && (
        <RetainedView visible={view === '新闻与关系'}>
          <Related ctx={ctx} news={props.news} relations={props.relations} />
        </RetainedView>
      )}
    </div>
  )
}
export default function Earnings(props: Props) {
  const fallback = (s: string) =>
    ['SPY', 'QQQ'].includes(s) ? props.watch.find((x) => !['SPY', 'QQQ'].includes(x)) || '' : s
  const [input, edit] = useState(fallback(props.symbol))
  const t = useTask<Data>('earnings')
  const lastPropSymbol = useRef('')
  const [query, remember] = useState(fallback(props.symbol))
  const generation = useRef(0)
  const load = async (code: string, mode: 'query' | 'refresh' | 'sync' = 'query') => {
    const symbol = code.trim().toUpperCase()
    if (!symbol) return
    edit(symbol)
    remember(symbol)
    const version = generation.current
    const result = await t.run({ symbol, refresh: mode === 'refresh' })
    if (
      version === generation.current &&
      mode === 'query' &&
      result?.symbol === symbol &&
      props.onSymbol
    ) {
      lastPropSymbol.current = symbol
      props.onSymbol(symbol)
    }
  }
  useLayoutEffect(() => {
    generation.current++
    if (!props.active || lastPropSymbol.current === props.symbol) return
    lastPropSymbol.current = props.symbol
    const next = fallback(props.symbol)
    if (!next) {
      edit('')
      remember('')
      return
    }
    void load(next, 'sync')
  }, [props.active, props.symbol, props.watch.join()])
  const d = t.data?.symbol === query ? t.data : undefined
  return (
    <div className="er" role="region" aria-label="企业财报">
      <form
        className="er-row er-toolbar"
        onSubmit={(e) => {
          e.preventDefault()
          void load(input)
        }}
      >
        <div className="er-row er-query">
          <input
            value={input}
            list="er-watch"
            placeholder="公司代码"
            aria-label="公司代码"
            onChange={(e) => edit(e.target.value.toUpperCase())}
          />
          <datalist id="er-watch">
            {props.watch
              .filter((s) => !['SPY', 'QQQ'].includes(s))
              .map((s) => (
                <option value={s} key={s} />
              ))}
          </datalist>
          <button
            type="submit"
            aria-label="查询 SEC"
            title="查询 SEC 财报"
            disabled={!input.trim() || (t.busy && input.trim() === query)}
          >
            <Search size={15} />
          </button>
        </div>
        {input !== props.symbol && !['SPY', 'QQQ'].includes(props.symbol) && (
          <button
            type="button"
            disabled={t.busy && props.symbol === query}
            onClick={() => load(props.symbol)}
          >
            返回 {props.symbol}
          </button>
        )}
        {d && (
          <div className="er-row rs-end">
            <Time data={d} />
            <button
              type="button"
              title={'刷新 ' + d.symbol + ' 的财报数据'}
              aria-label="刷新财报"
              disabled={t.busy}
              onClick={() => load(d.symbol, 'refresh')}
            >
              <RefreshCw size={15} />
            </button>
          </div>
        )}
      </form>
      {!query && !t.busy && <p role="status">输入公司代码查询 SEC 财报。SPY 与 QQQ 为基准。</p>}
      {t.busy ? (
        <div className="er-progress">{query} · 正在汇总 SEC 披露、市场预期与本机复权行情…</div>
      ) : (
        t.notice
      )}
      {query && <Dashboard key={query} symbol={query} d={d} props={props} busy={t.busy} />}
    </div>
  )
}
