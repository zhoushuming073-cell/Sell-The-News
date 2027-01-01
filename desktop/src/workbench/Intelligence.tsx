import { Loading } from '../Loading'
import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import {
  Activity,
  ArrowUpRight,
  BookOpen,
  BrainCircuit,
  ChevronDown,
  FileText,
  Globe2,
  ListFilter,
  Radio,
  RefreshCw,
  Search,
  X,
} from 'lucide-react'
import { api, date, Link } from '../researchShared'
import { messageOf } from '../platform/command'
import type { AgentTarget } from './Agent'
import type { Health } from './Observation'
import './intelligence.css'

type EventRow = {
  headline?: { zh: string; tier: string }
  id: string
  title: string
  source: string
  via: string[]
  symbols: string[]
  url: string | null
  kind: string
  confidence: number | null
  importance: number | null
  direction: string | null
  verified: boolean
  risks: string[]
  summary: string
  evidence: string
  firstSeen: string
  processed: string
  published: string | null
  accepted: boolean
  dateOnly: string | null
  versions: number
  accession: string | null
  stage?: string
  decision?: {
    priority: string
    reason: string
    model: string
    actual: boolean
    delta?: string
    novelty?: number | null
  }
}
type Fact = {
  id: number
  kind: string
  at: string
  source: string
  url: string | null
  text: string
  confidence: number
}
type Summary = {
  symbol: string
  snapshotAt: string | null
  score: number | null
  change: string | null
  flags: string[]
  thesis: string | null
  risk: string | null
  note: string | null
  fundamentals: string | null
  comparison: string | null
  secAt: string | null
  secUrl: string | null
  macro: string | null
  macroAt: string | null
  indicators: Record<string, string>
  latest: Fact | null
  news: string | null
  pending: string[]
}
type Timeline = { items: EventRow[]; at: string; more: boolean }
type Props = {
  memory: boolean
  active: boolean
  symbol: string
  watch: string[]
  focus?: { symbol: string; search?: boolean }
  onNews: (symbol: string) => void
  onAgent: (target: AgentTarget) => void
  onDesk: (symbol: string) => void
}
const labels: Record<string, string> = {
  agent_snapshot: '研究快照',
  sec_fundamentals: 'SEC 基本面',
  news_event: '新闻事件',
  news_summary: '新闻摘要',
  agent_note: '研究笔记',
  sec_financial_trend: '财务趋势',
}
const sourceLabels: Record<string, string> = {
  agent_snap: '个股评分',
  news: '实时新闻',
  'news.aggregate': '新闻聚合',
  news_intel: '公开来源',
  'SEC-derived': 'SEC 财务分析',
}
const percentage = (v: number | null) => (v == null ? '—' : Math.round(v * 100) + '%')
const clock = new Intl.DateTimeFormat('zh-CN', {
  hour: '2-digit',
  minute: '2-digit',
  second: '2-digit',
  hourCycle: 'h23',
})
const day = new Intl.DateTimeFormat('zh-CN', { month: '2-digit', day: '2-digit' })
const short = (iso: string) => day.format(new Date(iso)) + ' ' + clock.format(new Date(iso)).slice(0, 5)

// A changed symbol or query immediately hides the old response. A poll failure
// for the same selection leaves the last known result visible with a warning.
function usePanel<T>(active: boolean, operation: string, params: object, refresh: number, ms: number) {
  const payload = JSON.stringify(params)
  // Pagination only extends a list. Keep its current rows while fetching more.
  const key = JSON.stringify(params, (name, value) => (name === 'limit' ? undefined : value))
  const previousQuery = useRef('')
  const [state, set] = useState<{ key: string; data?: T; error?: string; loading: boolean }>({
    key: '',
    loading: false,
  })
  useEffect(() => {
    if (!active) {
      previousQuery.current = ''
      return
    }
    let closed = false
    let timer: number | undefined
    let running = false
    const input = JSON.parse(payload)
    // WebKit can report a covered desktop window as hidden. Always answer
    // explicit requests, and use visibility only to suspend periodic polling.
    function poll() {
      if (!document.hidden) void read()
    }
    async function read() {
      if (closed || running) return
      running = true
      clearTimeout(timer)
      set((old) => ({ key, data: old.key === key ? old.data : undefined, loading: true }))
      try {
        const data = await api<T>(operation, input)
        if (!closed) set({ key, data, loading: false })
      } catch (e) {
        if (!closed)
          set((old) => ({
            key,
            data: old.key === key ? old.data : undefined,
            loading: false,
            error: messageOf(e),
          }))
      } finally {
        running = false
        if (!closed && !document.hidden) timer = window.setTimeout(poll, ms)
      }
    }
    if (input.query && previousQuery.current !== input.query) timer = window.setTimeout(read, 260)
    else void read()
    previousQuery.current = input.query
    document.addEventListener('visibilitychange', poll)
    return () => {
      closed = true
      clearTimeout(timer)
      document.removeEventListener('visibilitychange', poll)
    }
  }, [active, key, payload, operation, refresh, ms])
  return state.key === key ? state : { loading: active, data: undefined, error: undefined }
}

function HealthStrip({ data: h, error, manage }: { data?: Health; error?: string; manage: () => void }) {
  const jobs = h?.jobs || []
  const issues = jobs.filter((j) => j.fail || j.stale || j.gap || j.state === '窗口可能截断')
  const latency = h?.timing['内部处理']?.p95
  const status = error
    ? '读取失败'
    : !h
      ? '读取中'
      : !h.options.collect
        ? '采集已关'
        : localStorage.getItem('newsPaused') === '1'
          ? '已暂停'
          : h.active
            ? '采集中'
            : '心跳离线'
  return (
    <div className="ix-flex ix-health">
      <span className={status === '采集中' ? 'ix-ok' : 'ix-warn'}>{status}</span>
      {h && (
        <>
          <small title={h.heartbeat ? date(h.heartbeat) : undefined}>
            心跳 {h.heartbeat ? short(h.heartbeat) : '—'}
          </small>
          <small title="本机入库至完成事件识别的第 95 百分位耗时">
            处理 P95 {latency == null ? '—' : latency.toFixed(2) + ' s'} · 待处理 {h.pending}
          </small>
        </>
      )}
      {(issues.length > 0 || error || (h && status !== '采集中')) && (
        <button className="ix-warn" onClick={manage} title="前往来源健康，查看来源和重试任务">
          <Activity size={14} />
          {issues.length ? issues.length + ' 项异常' : '检查来源'}
          <ArrowUpRight size={14} />
        </button>
      )}
    </div>
  )
}

// The engine keeps provenance gaps beside event-specific warnings. Preserve all
// of them in the details, but lead with a substantive warning in the compact row.
function riskLabel(risks: string[]) {
  if (!risks.length) return null
  const specific = risks.filter((r) => r !== '披露阶段不明' && r !== '缺逐字正文证据')
  const label = specific[0] || (risks.includes('缺逐字正文证据') ? '缺原文证据' : '阶段待核实')
  const full = risks.join(' · ')
  return (
    <span className={specific.length ? 'ix-warn' : 'ix-incomplete'} title={full} aria-label={full}>
      {label}
      {specific.length > 1 && ' +' + (specific.length - 1)}
    </span>
  )
}

function StoryEvent({
  item: r,
  pick,
  watch,
}: {
  item: EventRow
  pick: (s: string) => void
  watch: string[]
}) {
  const [open, expand] = useState(false)
  const high = (r.importance ?? 0) >= 0.75
  const published = r.dateOnly ? r.dateOnly + ' · 仅日期' : r.published ? date(r.published) : '未知'
  const seen = new Date(r.firstSeen)
  return (
    <article className="ix-event" data-major={high}>
      <time title={'首次捕捉 ' + date(r.firstSeen)} dateTime={r.firstSeen}>
        {clock.format(seen)}
      </time>
      <div className="ix-story">
        <button className="ix-title" aria-expanded={open} onClick={() => expand(!open)}>
          <strong>{r.headline?.zh || r.title}</strong>
          <ChevronDown size={15} />
        </button>
        <div className="ix-flex ix-meta">
          {r.symbols.slice(0, 4).map((s) =>
            watch.includes(s) ? (
              <button key={s} onClick={() => pick(s)} title={'筛选 ' + s + ' 的事件并查看摘要'}>
                {s}
              </button>
            ) : (
              <span key={s}>{s}</span>
            ),
          )}
          {r.symbols.length > 4 && <span>+{r.symbols.length - 4}</span>}
          <span>{r.source}</span>
          {r.kind !== '其他' && <span>{r.kind}</span>}
          {high && <span className="ix-warn">重点</span>}
          {r.direction && (
            <span className={r.direction === '利好' ? 'up' : r.direction === '利空' ? 'down' : ''}>
              {r.direction}
            </span>
          )}
          {!open && riskLabel(r.risks)}
          {r.headline && <span>{r.headline.tier} 标题快译</span>}
          {r.versions > 1 && <span>{r.versions} 条记录</span>}
        </div>
        {open && (
          <div className="ix-detail">
            {r.headline && <p lang="en">{r.title}</p>}
            {r.url && <Link url={r.url} />}
            <small>渠道　{r.via.join(' / ')}</small>
            {r.decision && (
              <small>
                {r.decision.actual ? '分流记录' : '规则预判'}　{r.decision.priority} ·{' '}
                {[
                  r.decision.model === 'rules' ? '规则处理' : r.decision.model,
                  r.stage,
                  r.decision.delta,
                ]
                  .filter(Boolean)
                  .join(' · ')}{' '}
                · {r.decision.reason}
                {r.decision.novelty != null ? ' · 增量 ' + percentage(r.decision.novelty) : ''}
              </small>
            )}
            {r.summary && r.summary !== r.title && r.summary !== r.headline?.zh && <p>{r.summary}</p>}
            {r.evidence && r.evidence !== r.title && (
              <p>
                {r.verified ? '原文证据' : '提取片段'} · {r.evidence}
              </p>
            )}
            {!!r.symbols.length && <small>关联代码　{r.symbols.join(' · ')}</small>}
            <small>
              {r.accepted ? '受理' : '发布'}　{published}
            </small>
            <small>首次捕捉　{date(r.firstSeen)}</small>
            <small>本条处理　{r.processed ? date(r.processed) : '—'}</small>
            <small>
              重要性 {percentage(r.importance)}　置信度 {percentage(r.confidence)} ·{' '}
              {r.direction || '方向待核实'}
            </small>
            {r.accession && <small>SEC 申报号　{r.accession}</small>}
            {!!r.risks.length && <small className="ix-warn">{r.risks.join(' · ')}</small>}
          </div>
        )}
      </div>
    </article>
  )
}

function MemorySummary({ data: d, file, news }: { data: Summary; file: () => void; news: () => void }) {
  return (
    <>
      <div className="ix-score">
        <div className="ix-flex">
          <div>
            <small>综合评分</small>
            <strong>
              {d.score?.toFixed(1) ?? '—'}
              <small> / 100</small>
            </strong>
          </div>
          <div className="rs-end">
            {d.change || '尚无评分快照'}
            <small>{d.snapshotAt ? short(d.snapshotAt) : '等待 Agent 建档'}</small>
          </div>
        </div>
        {!!d.flags.length && <small className="ix-warn">{d.flags.join(' · ')}</small>}
      </div>
      <div className="ix-actions">
        <button onClick={file}>
          个股评分 <ArrowUpRight size={13} />
        </button>
        <button onClick={news}>
          {d.symbol} 新闻 <ArrowUpRight size={13} />
        </button>
      </div>
      <details className="ix-part">
        <summary>
          <Radio size={15} />
          新闻记忆
          <ChevronDown size={14} />
        </summary>
        {d.news && <small>{d.news}</small>}
        <p>{d.latest?.text || '暂无已归档的个股新闻'}</p>
        {d.latest && (
          <div className="ix-flex">
            <small>可用时间 {short(d.latest.at)}</small>
            {d.latest.url && <Link url={d.latest.url} />}
          </div>
        )}
      </details>
      {(d.thesis || d.risk || d.note || d.pending.length > 0) && (
        <details className="ix-part">
          <summary>
            <BookOpen size={15} />
            研究记录
            {!!d.pending.length && <small className="ix-warn">待核实 {d.pending.length}</small>}
            <ChevronDown size={14} />
          </summary>
          {d.thesis && <p>{d.thesis}</p>}
          {d.risk && <p>反证 · {d.risk}</p>}
          {d.note && <p>笔记 · {d.note}</p>}
          {d.pending.map((q) => (
            <p key={q}>待核实 · {q}</p>
          ))}
        </details>
      )}
      <details className="ix-part">
        <summary>
          <FileText size={15} />
          公司基本面
          <ChevronDown size={14} />
        </summary>
        <p>{d.fundamentals || '暂无可比财报'}</p>
        {d.comparison && (
          <details>
            <summary>查看同比变化</summary>
            {d.comparison}
          </details>
        )}
        <div className="ix-flex">
          {d.secAt && <small>可用时间 {short(d.secAt)}</small>}
          {d.secUrl && <Link url={d.secUrl} />}
        </div>
      </details>
      <details className="ix-part">
        <summary>
          <Globe2 size={15} />
          宏观环境
          <ChevronDown size={14} />
        </summary>
        <p>{d.macro || '暂无宏观观测'}</p>
        {Object.entries(d.indicators).map(([key, v]) => (
          <div className="ix-indicator" key={key}>
            <small>{key}</small>
            <span>{v}</span>
          </div>
        ))}
        {d.macroAt && <small>可用时间 {short(d.macroAt)}</small>}
      </details>
    </>
  )
}

export default function Intelligence({
  active,
  symbol,
  watch,
  focus,
  memory,
  onNews,
  onAgent,
  onDesk,
}: Props) {
  const stocks = watch.filter((s) => s !== 'SPY' && s !== 'QQQ')
  const [eventSymbol, chooseEvent] = useState('')
  const [memorySymbol, chooseMemory] = useState('')
  const current = memory
    ? stocks.includes(memorySymbol)
      ? memorySymbol
      : stocks.includes(symbol)
        ? symbol
        : stocks[0] || ''
    : stocks.includes(eventSymbol)
      ? eventSymbol
      : ''
  const [major, highlight] = useState(false)
  const [kind, classify] = useState('')
  const [eventQuery, editEvent] = useState('')
  const [memoryQuery, editMemory] = useState('')
  const query = memory ? memoryQuery : eventQuery
  const edit = memory ? editMemory : editEvent
  const [eventLimit, resizeEvent] = useState(30)
  const [memoryLimit, resizeMemory] = useState(30)
  const limit = memory ? memoryLimit : eventLimit
  const resize = memory ? resizeMemory : resizeEvent
  const [revision, refresh] = useState(0)
  const [sync, syncing] = useState('')
  const [notice, notify] = useState<{ symbol: string; text: string; error?: boolean }>()
  const searchBox = useRef<HTMLInputElement>(null)
  const chooseStock = (s: string) => {
    if (memory) chooseMemory(s)
    else chooseEvent(s)
    resize(30)
  }
  useLayoutEffect(() => {
    if (!focus) return
    if (focus.search === false) {
      chooseEvent(focus.symbol)
      editEvent('')
      highlight(false)
      resizeEvent(30)
    } else {
      chooseMemory(focus.symbol)
      classify('')
      editMemory('')
      resizeMemory(30)
    }
    searchBox.current?.focus()
  }, [focus])
  const health = usePanel<Health>(active && !memory, 'wire', { action: 'read' }, revision, 15000)
  const timeline = usePanel<Timeline>(
    active && !memory,
    'integrated',
    {
      op: 'news_intel',
      action: 'timeline',
      query: query.trim(),
      symbol: current || undefined,
      major,
      limit,
    },
    revision,
    8000,
  )
  const summary = usePanel<Summary>(
    active && !!current,
    'integrated',
    { op: 'agent', action: 'recall', symbol: current },
    revision,
    30000,
  )
  const facts = usePanel<{ items: Fact[]; at: string }>(
    active && memory && !!current,
    'integrated',
    { op: 'agent', action: 'recall', symbol: current, search: true, query: query.trim(), kind, limit },
    revision,
    30000,
  )
  const list = memory ? facts : timeline
  const filtered = !!query || (memory ? !!kind : major || !!current)
  async function syncSec() {
    const s = current
    syncing(s)
    notify(undefined)
    try {
      const result = await api<{ count: number }>('integrated', {
        op: 'news_intel',
        action: 'sync_sec',
        symbol: s,
      })
      notify({ symbol: s, text: s + ' 近 7 天返回 ' + result.count + ' 份申报，重复申报已合并。' })
      refresh((v) => v + 1)
    } catch (e) {
      notify({ symbol: s, text: messageOf(e), error: true })
    } finally {
      syncing('')
    }
  }
  if (memory && !current)
    return (
      <p className="ix-empty" role="status">
        在行情页添加自选个股后，这里会显示对应的研究记忆。
      </p>
    )
  return (
    <div
      key={memory ? 'memory' : 'timeline'}
      className="ix"
      role="region"
      aria-label={memory ? '个股记忆' : '事件时间线'}
    >
      <div className="ix-flex ix-head">
        {!memory && (
          <HealthStrip
            data={health.data}
            error={health.error}
            manage={() => onAgent({ panel: 'health' })}
          />
        )}
        <small>{memory ? (query.trim() ? '按相关性排序' : '按可用时间排序') : '按首次捕捉排序'}</small>
        <small role="status">
          {list.loading && !list.data ? '检索中…' : list.data ? list.data.items.length + ' 条' : ''}
        </small>
        <div className="ix-flex ix-update rs-end">
          <small>本机时间{list.data && ' · ' + clock.format(new Date(list.data.at)) + ' 更新'}</small>
          <button
            disabled={list.loading}
            onClick={() => refresh((n) => n + 1)}
            aria-label={memory ? '刷新个股记忆' : '刷新事件时间线'}
            title="重新读取本地情报与记忆"
          >
            <RefreshCw size={15} />
          </button>
        </div>
      </div>
      {!memory && health.error && (
        <div role="alert" className="rs-error">
          来源状态更新失败 · {health.error}
        </div>
      )}
      <div className={current ? 'ix-grid' : undefined}>
        <section className="ix-panel ix-stream" aria-label="检索面板">
          <div className="ix-controls">
            <div className="ix-flex ix-filters">
              {(memory || !!stocks.length) && (
                <select
                  aria-label={memory ? '记忆股票' : '事件范围'}
                  value={current}
                  onChange={(e) => chooseStock(e.target.value)}
                >
                  {!memory && <option value="">全市场</option>}
                  {stocks.map((s) => (
                    <option key={s}>{s}</option>
                  ))}
                </select>
              )}
              <div className="ix-flex ix-search">
                <Search size={16} />
                <input
                  ref={searchBox}
                  type="text"
                  aria-label={memory ? '检索个股记忆' : '检索新闻情报'}
                  value={query}
                  maxLength={120}
                  onChange={(e) => {
                    edit(e.target.value)
                    resize(30)
                  }}
                  placeholder={
                    memory
                      ? '检索 ' + current + ' 的新闻、财报、快照或笔记'
                      : '搜索新闻、正文、来源或代码'
                  }
                />
                {query && (
                  <button
                    aria-label="清除搜索"
                    onClick={() => {
                      edit('')
                      resize(30)
                      searchBox.current?.focus()
                    }}
                  >
                    <X size={14} />
                  </button>
                )}
              </div>
              {memory ? (
                <select
                  aria-label="记忆类型"
                  value={kind}
                  onChange={(e) => {
                    classify(e.target.value)
                    resize(30)
                  }}
                >
                  <option value="">全部记忆</option>
                  {Object.entries(labels).map(([k, v]) => (
                    <option key={k} value={k}>
                      {v}
                    </option>
                  ))}
                </select>
              ) : (
                <button
                  aria-pressed={major}
                  onClick={() => {
                    highlight(!major)
                    resize(30)
                  }}
                  title="重要性不低于 75%"
                >
                  <ListFilter size={14} />
                  仅重点
                </button>
              )}
            </div>
          </div>
          {list.error && (
            <div className="rs-error" role="alert">
              更新失败 · {list.error}
            </div>
          )}
          {list.loading && !list.data && (
            <Loading label={memory ? '检索个股记忆…' : '读取事件时间线…'} />
          )}
          {!list.error && list.data?.items.length === 0 && (
            <div className="ix-empty">
              <p>
                {filtered
                  ? '未找到匹配记录'
                  : memory
                    ? '该股尚未建立记忆'
                    : '暂无事件，请在「来源健康」中检查采集和事件识别。'}
              </p>
              {filtered && (
                <button
                  onClick={() => {
                    edit('')
                    if (memory) classify('')
                    else {
                      highlight(false)
                      chooseEvent('')
                    }
                    resize(30)
                  }}
                >
                  重置筛选
                </button>
              )}
            </div>
          )}
          {memory
            ? facts.data?.items.map((f) => (
                <article className="ix-fact" key={f.id}>
                  <div className="ix-flex">
                    <b>{labels[f.kind] || f.kind}</b>
                    <small title={f.source}>{sourceLabels[f.source] || f.source}</small>
                    <small className="rs-end">{date(f.at)}</small>
                  </div>
                  {f.text.length > 180 ? (
                    <details className="ix-long">
                      <summary>
                        <span>{f.text.slice(0, 140)}… </span>
                        <span>展开全文</span>
                        <span>收起全文</span>
                      </summary>
                      <p>{f.text}</p>
                    </details>
                  ) : (
                    <p>{f.text}</p>
                  )}
                  <div className="ix-flex">
                    <small>
                      记录 #{f.id} · 置信度 {percentage(f.confidence)}
                    </small>
                    {f.url && <Link url={f.url} />}
                  </div>
                </article>
              ))
            : timeline.data?.items.map((r, i, rows) => (
                <div key={r.id}>
                  {(i === 0 ||
                    new Date(rows[i - 1].firstSeen).toDateString() !==
                      new Date(r.firstSeen).toDateString()) && (
                    <div className="ix-day">
                      {new Date(r.firstSeen).toLocaleDateString('zh-CN', {
                        month: 'long',
                        day: 'numeric',
                        weekday: 'short',
                      })}
                    </div>
                  )}
                  <StoryEvent item={r} pick={chooseStock} watch={stocks} />
                </div>
              ))}
          {(memory
            ? facts.data?.items.length === limit && limit < 100
            : timeline.data?.more && limit < 150) && (
            <button
              className="ix-more"
              disabled={list.loading}
              onClick={() => resize((n) => Math.min(memory ? 100 : 150, n + 30))}
            >
              显示更多 <ChevronDown size={14} />
            </button>
          )}
        </section>
        {current && (
          <section className="ix-panel ix-memory" aria-label="个股记忆摘要">
            <div className="ix-flex ix-memory-head">
              <BrainCircuit size={17} />
              <b>{current} · 个股摘要</b>
            </div>
            {summary.error && (
              <div role="alert" className="rs-error">
                记忆读取失败 · {summary.error}
              </div>
            )}
            {summary.data ? (
              <MemorySummary
                key={current}
                data={summary.data}
                file={() => onAgent({ panel: 'file', symbol: current })}
                news={() => onNews(current)}
              />
            ) : (
              summary.loading && <Loading label="读取个股档案…" variant="cards" />
            )}
            <div className="ix-actions ix-sec">
              <button onClick={() => onDesk(current)}>
                公司档案 <ArrowUpRight size={13} />
              </button>
              <button
                title="请求所选个股近 7 天的公开 SEC EDGAR 申报"
                onClick={syncSec}
                disabled={!!sync}
              >
                {sync ? sync + ' 同步中…' : '补采 SEC 申报'}
              </button>
            </div>
            {notice?.symbol === current && (
              <div role="status" className={notice.error ? 'rs-error' : 'rs-note'}>
                {notice.text}
              </div>
            )}
          </section>
        )}
      </div>
    </div>
  )
}
