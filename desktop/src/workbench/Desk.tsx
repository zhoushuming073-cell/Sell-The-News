import { Loading } from '../Loading'
import { useEffect, useRef, useState, type ReactNode } from 'react'
import {
  ArrowUpRight,
  ArrowUp,
  BrainCircuit,
  Check,
  ChevronRight,
  Cpu,
  FileClock,
  History,
  RefreshCw,
  Search,
  ShieldCheck,
  BookmarkPlus,
  X,
} from 'lucide-react'
import { researchItem } from '../navigation'
import { api, date, Link } from '../researchShared'
import { api as labApi, type Strategy } from '../lab/types'
import { messageOf } from '../platform/command'
import TaskAssignments, { type Size, type Assignments } from './TaskAssignments'
import ChatAgent from './ChatAgent'
import './desk.css'

type Entry = {
  title: string
  detail: string
  source?: string
  url?: string
  at?: string
  before?: string
  after?: string
  beforeUrl?: string
  tone?: string
}
type Section = { title: string; items: Entry[]; empty?: string }
type Story = {
  title: string
  source: string
  at: string
  stage: string
  day?: string
  seen: string
  type: string
  url?: string
  evidence: string
  confirmed: boolean
  weight: number
  novelty: number | null
  symbol: string
  first: string
  key: string
  count: number
  stages: string[]
  providers: string[]
  changes: Story[]
}
type Overview = {
  symbol: string
  score: number | null
  change: string
  at: string
  flags: string[]
  questions: string[]
  events: Story[]
  calendar: Story[]
  sections: Section[]
  memo: { text: string; at: string | null }
}
type Source = {
  symbol: string
  source: string
  text: string
  at: string | null
  url?: string
  id: number
}
type Template = { id: number; question: string; main: Size; critic: Size | 'off'; whole: boolean }
const sizeOf = (model: string) => (model === 'qwen3.5:2b' ? '2B' : model === 'qwen3.5:9b' ? '9B' : model)
type Answer = {
  criticModel?: string
  id: number
  question: string
  at: string
  asOf: string
  model: string
  points: { kind: string; text: string; ref: number; withheld?: boolean; rule?: boolean }[]
  sources: Source[]
  review?: string
  cached?: boolean
  auto: boolean
}
type Audit = { labels: string[]; counts: Record<string, number>; total: number; answers: number }
type Rate = { used: number; limit: number; share: number; borrowed: number }
type Runtime = {
  assigned: Assignments['values']
  enabled: boolean
  agentEnabled: boolean
  online: boolean
  pressure: string
  loaded: { name: string; gb: number }[]
  review: Audit
  models: Record<
    string,
    {
      calls: number
      avgMs: number
      failed: number
      cacheHits: number
      timeouts: number
      autoCalls: number
    }
  >
  queue: {
    quick: number
    deep: number
    retry: number
    running: number
    oldestSec: number
    byPriority: Record<string, number>
  }
  budget: Record<string, Rate & { breakdown: Record<string, Rate> }>
  degraded: string[]
  recent: { at: number; model: string; task: string; state: string; ms: number | null; auto: boolean }[]
  duplicates: number
  rules: number
  state?: { text: string; symbol?: string; at: string }
}
type Feature = Record<string, number | null>
type Study = {
  symbol: string
  labels: Record<string, string>
  features: Feature
  day: string
  at: string
  sections: Section[]
  stages: Record<string, number>
}
type HistoryData = {
  rows: {
    at: string
    available: string
    features: Feature
    model?: { model: string; available: string }
  }[]
  labels: Record<string, string>
  stages: Record<string, number>
}
type Brief = {
  slot: string
  at: string
  previous: string | null
  days: number
  symbols: number
  total: number
  incremental: number
  macro: string | null
  calendar: Story[]
  stories: Story[]
  archive: { slot: string; at: string }[]
  flags: { symbol: string; flags: string[] }[]
  categories: Record<string, number>
  changes: { symbol: string; delta: number; score: number; text: string }[]
  movers: { symbol: string; change: number; at: string; leads: Story[] }[]
}
const askDesk = <T,>(action: string, input: object = {}) =>
  api<T>('integrated', { op: 'desk', action, ...input })
const pct = (v: number | null) => (v == null ? '—' : (v * 100).toFixed(1) + '%')
const short = (iso: string | number) => date(iso).replace(/^\d+\//, '')
const pointNames: Record<string, string> = {
  answer: '研究结论',
  risk: '局限与风险',
  next: '下一步核实',
  counter: '独立反证',
  verify: '证伪条件',
}
const readLabels = {
  overview: '公司档案',
  assignments: '任务分配',
  status: '模型运行状态',
  study: '事件研究与量化特征',
  brief: '市场简报',
  history: '时点特征',
  answers: '历史研判',
  templates: '常用任务',
}
function useRead<T>(
  active: boolean,
  action: keyof typeof readLabels,
  args: object,
  rev: number,
  poll = 0,
) {
  const key = JSON.stringify([action, args])
  const [retry, retryRead] = useState(0)
  const [value, set] = useState<{ key: string; data?: T; error?: string }>()
  useEffect(() => {
    if (!active) return
    let stale = false,
      timer: number | undefined,
      busy = false
    async function read() {
      if (stale || busy) return
      busy = true
      clearTimeout(timer)
      try {
        const data = await askDesk<T>(action, JSON.parse(key)[1])
        if (!stale) set({ key, data })
      } catch (e) {
        if (!stale)
          set((prev) => ({ key, data: prev?.key === key ? prev.data : undefined, error: messageOf(e) }))
      } finally {
        busy = false
        if (!stale && poll && !document.hidden) timer = window.setTimeout(read, poll)
      }
    }
    function visible() {
      if (!document.hidden) void read()
    }
    void read()
    if (poll) document.addEventListener('visibilitychange', visible)
    return () => {
      stale = true
      clearTimeout(timer)
      document.removeEventListener('visibilitychange', visible)
    }
  }, [active, action, key, rev, poll, retry])
  const current = value?.key === key ? value : undefined
  return {
    pending: active && !current?.data && !current?.error,
    data: current?.data,
    // Keep a successful write visible even if the following status read is slow or fails.
    commit(change: Partial<T>) {
      set((previous) =>
        previous?.key === key && previous.data
          ? { ...previous, data: { ...previous.data, ...change } }
          : previous,
      )
    },
    notice: !active ? null : current?.error ? (
      <div className="dk-error" role="alert">
        <span>
          {readLabels[action]} · {current.error}
        </span>
        <button onClick={() => retryRead((n) => n + 1)}>重试</button>
      </div>
    ) : !current?.data ? (
      action === 'templates' || action === 'assignments' ? (
        <small role="status">正在读取{readLabels[action]}…</small>
      ) : (
        <Loading
          label={'正在读取' + readLabels[action] + '…'}
          variant={action === 'status' || action === 'brief' ? 'page' : 'rows'}
        />
      )
    ) : null,
  }
}

function SourceLine({ source: s }: { source: Entry | Source }) {
  return (
    <div className="dk-row dk-source">
      <small>
        {s.source}
        {s.at && ' · ' + short(s.at)}
      </small>
      {s.url && <Link url={s.url} />}
    </div>
  )
}
function Sections({ rows, controls }: { rows: Section[]; controls?: ReactNode }) {
  const [selected, select] = useState(0)
  const current = rows[selected] || rows[0]
  if (!current)
    return (
      <div className="dk-row dk-controls">
        {controls}
        <small>尚无可用资料</small>
      </div>
    )
  return (
    <div className="dk-columns dk-reports">
      <div className="dk-card dk-index">
        {rows.map((section, i) => (
          <button key={section.title} aria-pressed={section === current} onClick={() => select(i)}>
            <span>{section.title}</span>
            <small>{section.items.length}</small>
          </button>
        ))}
      </div>
      <div className="dk-card">
        <h3 className="dk-report-title">
          <span>{current.title}</span>
          <select
            className="dk-section-picker"
            aria-label="资料章节"
            value={rows.indexOf(current)}
            onChange={(e) => select(Number(e.target.value))}
          >
            {rows.map((section, i) => (
              <option key={section.title} value={i}>
                {section.title} · {section.items.length}
              </option>
            ))}
          </select>
          {controls && <div className="dk-row dk-end">{controls}</div>}
        </h3>
        {current.items.map((r, i) => (
          <article className="dk-item" key={i}>
            <b data-tone={r.tone}>{r.title}</b>
            <p>{r.detail}</p>
            {(r.before || r.after) && (
              <div className="dk-compare">
                {r.before && (
                  <div>
                    <small>此前 {r.beforeUrl && <Link url={r.beforeUrl} />}</small>
                    <p>{r.before}</p>
                  </div>
                )}
                {r.after && (
                  <div>
                    <small>本次</small>
                    <p>{r.after}</p>
                  </div>
                )}
              </div>
            )}
            <SourceLine source={r} />
          </article>
        ))}
        {!current.items.length && (
          <div className="dk-empty">{current.empty || '没有符合条件的证据'}</div>
        )}
      </div>
    </div>
  )
}
function EventItem({ r, focus }: { r: Story; focus?: (s: string) => void }) {
  return (
    <details className="dk-event">
      <summary>
        <span className="dk-row">
          <small className="dk-green">{r.symbol}</small>
          <span className="dk-label">{r.type}</span>
          <small>
            {r.stage}
            {r.count > 1 && ' · ' + r.count + ' 条合并'}
          </small>
          <small className="dk-end">{short(r.seen)}</small>
        </span>
        <b>{r.title}</b>
      </summary>
      <div className="dk-row">
        <small>
          {r.providers.join(' / ')} · 首次捕捉 {date(r.first)}
        </small>
        {focus && (
          <button className="dk-end" onClick={() => focus(r.symbol)}>
            研究 {r.symbol}
            <ArrowUpRight size={14} />
          </button>
        )}
      </div>
      {r.changes.map((step, i) => (
        <article key={i} className="dk-step">
          <small>
            {step.stage} · {step.source} · {date(step.at)}
          </small>
          <p>{step.title}</p>
          {step.evidence && step.evidence !== step.title && (
            <p>
              {step.confirmed ? '原文证据' : '资料摘录'} · {step.evidence}
            </p>
          )}
          {step.url && <Link url={step.url} />}
        </article>
      ))}
    </details>
  )
}
function Chains({ data, controls }: { data: Overview; controls: ReactNode }) {
  const [query, edit] = useState('')
  const [mode, choose] = useState('')
  const filtered = data.events.filter(
    (r) =>
      (!mode || r.type === mode) &&
      [r.title, r.stage, r.source, r.evidence]
        .join(' ')
        .toLowerCase()
        .includes(query.trim().toLowerCase()),
  )
  return (
    <div className="dk-columns">
      <section className="dk-card">
        <h3>
          事件进展 <small>近 30 天 · 最近 {data.events.length} 组</small>
        </h3>
        <div className="dk-row dk-query">
          {controls}
          <Search size={15} />
          <input
            aria-label="查找事件链"
            placeholder="搜索主体、事件或来源"
            value={query}
            onChange={(e) => {
              edit(e.target.value)
            }}
          />
          <select aria-label="事件类别" value={mode} onChange={(e) => choose(e.target.value)}>
            <option value="">全部类型</option>
            {Array.from(new Set(data.events.map((r) => r.type))).map((k) => (
              <option key={k}>{k}</option>
            ))}
          </select>
        </div>
        {filtered.map((r) => (
          <EventItem key={r.key} r={r} />
        ))}
        {!filtered.length && <p className="dk-empty">没有匹配的事件</p>}
      </section>
      <div>
        <section className="dk-card">
          <h3>财报日历</h3>
          {data.calendar.map((r) => (
            <div className="dk-item" key={r.key}>
              <b className="dk-green">{r.day}</b>
              <p>{r.title}</p>
              <small>{r.count} 条记录合并 · 等待实际业绩</small>
              {r.url && <Link url={r.url} />}
            </div>
          ))}
          {!data.calendar.length && <p className="dk-empty">近期公告中未发现明确的财报日期</p>}
        </section>
        <section className="dk-card">
          <h3>证据状态</h3>
          <div className="dk-item">
            <p>
              同一事件的报道按本机捕捉时间排列。只有主体与事项能够对应时才合并。修订保留前后记录，日程公告单独归档。
            </p>
          </div>
        </section>
      </div>
    </div>
  )
}
function ModelAnswer({
  a,
  labels,
  onReview,
  waiting,
}: {
  a: Answer
  labels: string[]
  onReview: (label: string) => void
  waiting: boolean
}) {
  return (
    <div className="dk-answer">
      <div className="dk-row">
        <BrainCircuit size={17} />
        <b>
          {a.auto ? '自动研判' : '研究记录'} #{a.id}
        </b>
        <small className="dk-green">
          主答 {sizeOf(a.model)}
          {a.criticModel ? ' · 反证 ' + sizeOf(a.criticModel) : ''}
        </small>
        <small className="dk-end">
          {date(a.at)} {a.cached ? ' · 已复用' : ''}
        </small>
      </div>
      <p className="dk-question">{a.question}</p>
      {a.points.map((p) => {
        const src = a.sources[p.ref - 1]
        return (
          <div className="dk-point" key={p.kind}>
            <b data-tone={p.withheld || p.kind === 'risk' || p.kind === 'counter' ? 'warn' : ''}>
              {pointNames[p.kind]}
              {p.rule && <small title="模型表述未通过核验，显示从日程通知提取的事实"> · 规则核验</small>}
            </b>
            <p>{p.text}</p>
            {src && (
              <details>
                <summary>
                  〔{p.ref}〕{src.symbol} · {src.source}
                  {src.at ? '　' + short(src.at) : ''}
                </summary>
                <p>{src.text}</p>
                {src.url && <Link url={src.url} />}
              </details>
            )}
          </div>
        )
      })}
      <details className="dk-foot">
        <summary>
          查看全部 {a.sources.length} 条输入证据 · {a.model}
          {a.criticModel && a.criticModel !== a.model ? ' / ' + a.criticModel : ''}
        </summary>
        <small>
          证据截止 {date(a.asOf)}　生成完成 {date(a.at)}
        </small>
        {a.sources.map((s) => (
          <section className="dk-item" key={s.id}>
            <small>
              〔{s.id}〕{s.symbol}
            </small>
            <p>{s.text}</p>
            <SourceLine source={s} />
          </section>
        ))}
      </details>
      <div className="dk-row dk-foot">
        <small>人工复核</small>
        <select
          aria-label="记录研判复核结果"
          value={a.review || ''}
          disabled={waiting}
          onChange={(e) => onReview(e.target.value)}
        >
          <option value="" disabled>
            待复核
          </option>
          {labels.map((x) => (
            <option key={x}>{x}</option>
          ))}
        </select>
        {a.review && <Check size={14} />}
        <small className="dk-end">模型判断需对照原文</small>
      </div>
    </div>
  )
}

type QuestionSession = {
  q: string
  whole: boolean
  mainTier: Size | ''
  criticTier: Size | '' | 'off'
  selected?: { scope: string; id: number; cached?: boolean }
  started?: number
  err?: string
  templateInfo?: string
  pendingTemplate?: boolean
  remove?: number
}
const emptyQuestion: QuestionSession = {
  q: '',
  whole: false,
  mainTier: '',
  criticTier: '',
}

function ResearchQA({
  assignments,
  assignmentStatus,
  overviewStatus,
  symbol,
  active,
  overview,
  rev,
  stockPicker,
  reload,
  openFile,
}: {
  symbol: string
  active: boolean
  overview?: Overview
  rev: number
  stockPicker: ReactNode
  reload: ReactNode
  openFile: () => void
  assignments?: Assignments
  assignmentStatus: ReactNode
  overviewStatus: ReactNode
}) {
  // Keep lightweight drafts and run state, not a mounted answer panel for every ticker.
  const [sessions, setSessions] = useState<Record<string, QuestionSession>>({})
  const {
    q,
    whole,
    mainTier,
    criticTier,
    selected,
    started,
    err,
    pendingTemplate,
    templateInfo,
    remove,
  } = sessions[symbol] ?? emptyQuestion
  function update(change: Partial<QuestionSession>) {
    // Each async completion writes back to the ticker that started the request.
    setSessions((all) => ({ ...all, [symbol]: { ...(all[symbol] ?? emptyQuestion), ...change } }))
  }
  const busy = started != null
  const [timer, elapsed] = useState(0)
  const box = useRef<HTMLTextAreaElement>(null)
  const scope = whole ? 'WATCH' : symbol
  const [v, refresh] = useState(0)
  const [changed, updated] = useState(0)
  const saved = useRead<Template[]>(active, 'templates', {}, rev + changed)
  const critic = criticTier !== 'off'
  const main = mainTier || assignments?.values['研究问答'],
    other = criticTier || assignments?.values['独立反证']
  function payload() {
    return {
      symbol,
      question: q,
      critic,
      watch: whole,
      mainTier: main,
      criticTier: critic ? other : undefined,
    }
  }
  async function template(id?: number) {
    if (pendingTemplate || busy) return
    update({ pendingTemplate: true, templateInfo: '', err: '' })
    try {
      await askDesk(id ? 'deleteTemplate' : 'saveTemplate', id ? { id } : payload())
      updated((v) => v + 1)
      update({ remove: undefined, templateInfo: id ? '已移除常用任务' : '已保存任务和模型分工' })
    } catch (e) {
      update({ err: messageOf(e) })
    } finally {
      update({ pendingTemplate: false })
    }
  }
  function applyTask(t: Template) {
    update({
      whole: t.whole,
      mainTier: t.main,
      criticTier: t.critic,
      err: '',
      remove: undefined,
    })
    load(t.question)
  }
  function picker(role: '研究问答' | '独立反证') {
    const review = role === '独立反证'
    return (
      <label
        className="dk-picker"
        title={review ? '用同一批证据单独推理，寻找其他解释和证伪条件' : '只修改本次研究使用的模型'}
      >
        {review && <ShieldCheck className={critic ? 'dk-green' : ''} />}
        {review ? '独立反证' : '主答'}
        <select
          aria-label={review ? '反证模型' : '主答模型'}
          value={review ? criticTier : mainTier}
          disabled={busy || !assignments}
          onChange={(e) => {
            if (review)
              update({ criticTier: e.target.value as QuestionSession['criticTier'], templateInfo: '' })
            else update({ mainTier: e.target.value as QuestionSession['mainTier'], templateInfo: '' })
          }}
        >
          <option value="">默认 · {assignments?.values[role] || '…'}</option>
          <option value="2B">2B</option>
          <option value="9B">9B</option>
          {review && <option value="off">关闭反证</option>}
        </select>
      </label>
    )
  }
  useEffect(() => {
    if (!active || started == null) return
    const tick = () => elapsed(Math.floor((Date.now() - started) / 1000))
    tick()
    const id = window.setInterval(tick, 1000)
    return () => clearInterval(id)
  }, [active, started])
  const { data, notice } = useRead<{ items: Answer[]; review: Audit }>(
    active && !!symbol,
    'answers',
    { symbol, watch: whole },
    rev + v,
  )
  const current =
    data?.items.find((r) => r.id === selected?.id && scope === selected.scope) || data?.items[0]
  async function submit() {
    if (busy || !q.trim() || !assignments) return
    update({ started: Date.now(), err: '' })
    try {
      const ans = await askDesk<Answer>('ask', payload())
      update({ selected: { id: ans.id, scope, cached: ans.cached } })
      refresh((x) => x + 1)
    } catch (e) {
      update({ err: messageOf(e) })
    } finally {
      update({ started: undefined })
    }
  }
  async function mark(label: string) {
    if (!current) return
    try {
      await askDesk('review', { symbol, watch: whole, id: current.id, label })
      refresh((x) => x + 1)
    } catch (e) {
      update({ err: messageOf(e) })
    }
  }
  const presets = whole
    ? [
        '哪些公司的利润与经营现金流背离？',
        '哪些自选股出现了值得跟踪的信号分歧？',
        '今天新增了哪些有明确来源的重要事件？',
      ]
    : [
        ...(overview?.calendar.length ? ['财报日程公告是否包含实际业绩？还需要核实什么？'] : []),
        '最近有哪些证据改变了原有研究假设？',
        '利润和现金流是否同步？',
        '哪些宏观变化值得跟踪？',
      ]
  function load(text: string) {
    update({ q: text.slice(0, 400), templateInfo: '' })
    box.current?.focus()
  }
  return (
    <div className="dk-columns" key={symbol}>
      <div>
        <section className="dk-card dk-ask">
          <div className="dk-row">
            {stockPicker}
            <label className="dk-scope">
              <input
                type="checkbox"
                checked={whole}
                disabled={busy}
                onChange={(e) => update({ whole: e.target.checked, templateInfo: '', err: '' })}
              />
              覆盖全部自选
            </label>
            <small className="dk-end">{q.length}/400</small>
            {reload}
          </div>
          <textarea
            maxLength={400}
            aria-label="向本地研究员提问"
            ref={box}
            placeholder={
              whole
                ? '比较自选公司的业绩变化、风险和异常信号…'
                : '结合 ' + symbol + ' 的新闻、财报和历史快照提问…'
            }
            value={q}
            onChange={(e) => {
              update({ q: e.target.value, templateInfo: '' })
            }}
            onKeyDown={(e) => {
              if (
                (e.metaKey || e.ctrlKey) &&
                e.key === 'Enter' &&
                !e.nativeEvent.isComposing &&
                e.nativeEvent.keyCode !== 229
              ) {
                e.preventDefault()
                if (!e.repeat) void submit()
              }
            }}
          />
          <div className="dk-row dk-qa-models" role="group" aria-label="本次研究的模型">
            {picker('研究问答')}
            {picker('独立反证')}
          </div>
          {assignmentStatus}
          <div className="dk-row dk-qa-actions">
            <button
              title="保存问题、研究范围和指定模型，稍后可用于当前个股或全部自选"
              disabled={!q.trim() || busy || pendingTemplate || !assignments}
              onClick={() => template()}
            >
              <BookmarkPlus />
              保存为常用任务
            </button>
            {templateInfo && <small role="status">{templateInfo}</small>}
            <button
              className="primary dk-end"
              title="⌘ + Enter 开始研究"
              disabled={!q.trim() || busy || !assignments}
              onClick={submit}
            >
              <ArrowUp size={16} />
              {busy ? '分析中 · ' + timer + 's' : '开始研究'}
            </button>
          </div>
          {saved.notice}
          {!!saved.data?.length && (
            <details className="dk-foot dk-templates">
              <summary>常用任务 · {saved.data.length}</summary>
              {saved.data.map((t) => (
                <div className="dk-row" key={t.id}>
                  <button className="dk-jump" disabled={busy} onClick={() => applyTask(t)}>
                    <span>
                      {t.question}
                      <small>
                        {t.whole ? '全部自选' : '当前个股'} · 主答 {t.main} ·{' '}
                        {t.critic === 'off' ? '不做反证' : '反证 ' + t.critic}
                      </small>
                    </span>
                  </button>
                  {remove === t.id ? (
                    <>
                      <button disabled={pendingTemplate} onClick={() => template(t.id)}>
                        确认移除
                      </button>
                      <button onClick={() => update({ remove: undefined })}>取消</button>
                    </>
                  ) : (
                    <button
                      aria-label={'移除常用任务 ' + t.id}
                      disabled={busy}
                      onClick={() => update({ remove: t.id })}
                    >
                      <X />
                    </button>
                  )}
                </div>
              ))}
            </details>
          )}
          {busy && (
            <div className="dk-progress" role="status">
              正在核对本地证据{critic ? '并独立检查反证' : ''}。可以切换其他面板。
            </div>
          )}
          {err && (
            <div role="alert" className="dk-error">
              {err}
            </div>
          )}
        </section>
        <div className="dk-chips">
          {presets.map((t) => (
            <button key={t} onClick={() => load(t)}>
              {t}
            </button>
          ))}
        </div>
        {current && data && (
          <section className="dk-card">
            <ModelAnswer
              a={{ ...current, cached: selected?.id === current.id && selected.cached }}
              labels={data.review.labels}
              onReview={mark}
              waiting={busy}
            />
          </section>
        )}
        {!current && !whole && overview && (
          <section className="dk-card">
            <h3>
              先看证据 <small>最近的变化与风险</small>
            </h3>
            {overview.sections
              .slice(0, 2)
              .map((section) =>
                section.items.find((x) => x.detail && !x.title.startsWith(symbol + ' · ')),
              )
              .filter((x): x is Entry => !!x)
              .map((x, i) => (
                <article key={i} className="dk-item">
                  <b>{x.title}</b>
                  <p>{x.detail}</p>
                  <SourceLine source={x} />
                </article>
              ))}
            {overview.events.slice(0, 2).map((x) => (
              <EventItem r={x} key={x.key} />
            ))}
          </section>
        )}
      </div>
      <div>
        {!whole && overviewStatus}
        {overview && !whole && (
          <section className="dk-card">
            <h3>
              <BrainCircuit size={17} />
              研究记忆<span className="dk-end">{symbol}</span>
            </h3>
            <div className="dk-item">
              <div className="dk-row">
                <strong>{overview.score?.toFixed(1) ?? '—'}</strong>
                <small>/ 100</small>
                <small className="dk-end">{overview.change || '等待评级'}</small>
              </div>
              {overview.flags.length > 0 && <p data-tone="warn">{overview.flags.join(' · ')}</p>}
              {overview.memo.text && <p>我的假设 · {overview.memo.text}</p>}
              {overview.calendar[0] && <p>财报日程　{overview.calendar[0].day}</p>}
              <button className="dk-link" onClick={openFile}>
                维护研究笔记 <ArrowUpRight size={13} />
              </button>
            </div>
          </section>
        )}
        {overview && !whole && (
          <section className="dk-card">
            <h3>待核实事项</h3>
            {overview.questions.slice(0, 4).map((x) => (
              <button className="dk-jump" key={x} onClick={() => load(x)}>
                {x}
                <ChevronRight size={15} />
              </button>
            ))}
            {!overview.questions.length && <p className="dk-empty">暂无新增问题</p>}
          </section>
        )}
        <section className="dk-card">
          <h3>
            <History size={15} />
            历史研判
          </h3>
          {notice}
          {data?.items.map((a) => (
            <button
              className="dk-jump"
              key={a.id}
              aria-pressed={current?.id === a.id}
              onClick={() => update({ selected: { id: a.id, scope } })}
            >
              <span>
                {a.question.slice(0, 65)}
                <small>
                  {short(a.at)} · {a.review || '待复核'}
                </small>
              </span>
            </button>
          ))}
          {data?.items.length === 0 && <p className="dk-empty">每次研究将保留证据与完成时间</p>}
        </section>
      </div>
    </div>
  )
}
function Briefing({
  data,
  notice,
  choose,
  slot,
  go,
  reload,
}: {
  reload: ReactNode
  data?: Brief
  notice: ReactNode
  choose: (s: string) => void
  slot: string
  go: (s: string) => void
}) {
  const [archive, remember] = useState<Brief['archive']>([])
  useEffect(() => {
    if (data) remember(data.archive)
  }, [data])
  return (
    <>
      <div className="dk-row dk-controls">
        <b>美东 · {data?.slot || slot || '实时预览'}</b>
        {data && (
          <small>
            {data.days} 天 · {data.symbols} 只自选
          </small>
        )}
        <select
          className="dk-end"
          aria-label="历史简报"
          value={slot}
          onChange={(e) => choose(e.target.value)}
        >
          <option value="">实时预览</option>
          {(data?.archive ?? archive).map((x) => (
            <option key={x.slot}>{x.slot}</option>
          ))}
        </select>
        {reload}
      </div>
      {notice}
      {data && <BriefContent data={data} go={go} />}
    </>
  )
}
function BriefContent({ data, go }: { data: Brief; go: (s: string) => void }) {
  return (
    <div className="dk-columns">
      <div>
        <section className="dk-card">
          <h3>
            新增情报{' '}
            <small>
              {data.incremental} / {data.total} 组 · 按重要性展示前 12 组
            </small>
          </h3>
          <div className="dk-item">
            <small>
              生成于 {date(data.at)}　{data.previous ? '对比 ' + date(data.previous) : '首次观察'}
            </small>
            <div className="dk-row dk-categories">
              {Object.entries(data.categories).map(([k, v]) => (
                <span className="dk-label" key={k}>
                  {k}　{v}
                </span>
              ))}
            </div>
          </div>
          {data.stories.map((r) => (
            <EventItem key={r.symbol + r.key} r={r} focus={go} />
          ))}
          {!data.stories.length && <p className="dk-empty">时段内没有新的关联事件</p>}
        </section>
        <section className="dk-card">
          <h3>
            异动调查 <small>自选快照 · 相对前收 ±3% 以上</small>
          </h3>
          {data.movers.map((m) => (
            <div className="dk-item" key={m.symbol}>
              <div className="dk-row">
                <button className="dk-link" onClick={() => go(m.symbol)}>
                  {m.symbol} <ArrowUpRight size={12} />
                </button>
                <b>{pct(m.change)}</b>
                <small>{date(m.at)}</small>
              </div>
              {m.leads.map((l) => (
                <p key={l.key}>
                  {l.title} {l.url && <Link url={l.url} />}
                </p>
              ))}
              <small>
                {m.leads.length ? '此前 24 小时内的相关线索，因果待核实' : '未发现可验证的直接催化剂'}
              </small>
            </div>
          ))}
          {!data.movers.length && <p className="dk-empty">近 24 小时没有符合条件的本机报价</p>}
        </section>
      </div>
      <div>
        <section className="dk-card">
          <h3>宏观环境</h3>
          <div className="dk-item">{data.macro || '等待宏观观测'}</div>
        </section>
        <section className="dk-card">
          <h3>评分变化</h3>
          {data.changes.map((x) => (
            <button className="dk-jump" onClick={() => go(x.symbol)} key={x.symbol}>
              <span>
                <b>{x.symbol}</b>
                <small>{x.text}</small>
              </span>
              <b data-tone={x.delta < 0 ? 'warn' : 'up'}>
                {x.delta > 0 ? '+' : ''}
                {x.delta.toFixed(1)}
              </b>
            </button>
          ))}
          {!data.changes.length && <p className="dk-empty">暂无可比变化</p>}
        </section>
        <section className="dk-card">
          <h3>关注风险</h3>
          {data.flags.map((x) => (
            <button key={x.symbol} className="dk-jump" onClick={() => go(x.symbol)}>
              <b>{x.symbol}</b>
              <span>{x.flags.join(' · ')}</span>
            </button>
          ))}
          {!data.flags.length && <p className="dk-empty">暂无风险标记</p>}
        </section>
      </div>
    </div>
  )
}

function RuntimePanel({
  data: d,
  reload,
  assign,
}: {
  data: Runtime
  reload: ReactNode
  assign: () => void
}) {
  const states: Record<string, string> = {
    cache: '缓存',
    ok: '完成',
    failed: '失败',
    running: '运行中',
    timeout: '超时',
    interrupted: '中断',
  }
  return (
    <>
      <div className="dk-row dk-controls">
        <span className={d.online ? 'dk-green' : ''}>Ollama · {d.online ? '在线' : '离线'}</span>
        <small>
          内存压力 {d.pressure}　
          {d.loaded.length
            ? d.loaded.map((m) => m.name + ' · ' + m.gb + ' GB').join(' / ')
            : '暂无驻留模型'}
        </small>
        <button className="dk-end" onClick={assign} title="前往任务分配管理自动解读">
          <span data-tone={d.enabled ? 'up' : 'warn'}>自动解读 · {d.enabled ? '已开启' : '已暂停'}</span>
          <ArrowUpRight />
        </button>
        {reload}
      </div>
      {(!d.agentEnabled || d.degraded.length > 0) && (
        <div className="dk-alert">
          {[!d.agentEnabled && '自选跟踪的自动研判已暂停', ...d.degraded].filter(Boolean).join(' · ')}
        </div>
      )}
      <div className="dk-pair">
        {['2B', '9B'].map((k) => {
          const m = d.models[k],
            quota = d.budget[k]
          return (
            <section className="dk-card dk-model" key={k}>
              <div className="dk-row">
                <Cpu size={17} />
                <b>Qwen3.5 · {k}</b>
                <span className="dk-end dk-label">
                  {Object.values(d.assigned).filter((v) => v === k).length} 项分配
                </span>
              </div>
              <p>
                {Object.keys(d.assigned)
                  .filter((key) => d.assigned[key] === k)
                  .join(' · ') || '暂无分配，仍可在研究问答中临时指定'}
              </p>
              <div className="dk-kpis">
                {[
                  ['24h 调用', m.calls],
                  ['平均耗时', m.calls ? (m.avgMs / 1000).toFixed(1) + 's' : '—'],
                  ['缓存复用', m.cacheHits],
                  ['失败', m.failed],
                ].map(([name, value]) => (
                  <div key={name}>
                    <small>{name}</small>
                    <strong>{value}</strong>
                  </div>
                ))}
              </div>
              <progress max={quota.limit} value={quota.used} />
              <div className="dk-row">
                <small>
                  近 1 小时自动调用　{quota.used} / {quota.limit}
                </small>
                <small className="dk-end">超时 {m.timeouts}</small>
              </div>
            </section>
          )
        })}
      </div>
      <div className="dk-columns">
        <div>
          <section className="dk-card">
            <h3>
              任务队列 <small>自选新闻 · 当前窗口</small>
            </h3>
            <div className="dk-kpis dk-pad">
              {[
                ['运行中', d.queue.running],
                ['待初筛', d.queue.quick],
                ['待精读', d.queue.deep],
                ['待重试', d.queue.retry],
              ].map(([n, v]) => (
                <div key={n}>
                  <small>{n}</small>
                  <strong>{v}</strong>
                </div>
              ))}
            </div>
            <div className="dk-row dk-pad">
              {Object.entries(d.queue.byPriority).map(([p, n]) => (
                <span className="dk-label" key={p}>
                  {p}　{n}
                </span>
              ))}
              <small>
                规则处理 {d.rules} · 重复 {d.duplicates}
              </small>
            </div>
            {d.state && (
              <div className="dk-item">
                <small>
                  {d.state.symbol} {d.state.text} · {short(d.state.at)}
                </small>
              </div>
            )}
          </section>
          <section className="dk-card">
            <h3>
              最近调用 <small>过去 24 小时</small>
            </h3>
            {d.recent.map((x, i) => (
              <div className="dk-log" key={i}>
                <small>{date(x.at).split(' ').at(-1)}</small>
                <b>{x.model}</b>
                <span>
                  {x.task} · {x.auto ? '自动' : '手动'}
                </span>
                <span data-tone={['failed', 'timeout', 'interrupted'].includes(x.state) ? 'warn' : ''}>
                  {states[x.state] || x.state}
                </span>
                <small>{x.ms == null ? '—' : (x.ms / 1000).toFixed(2) + 's'}</small>
              </div>
            ))}
            {!d.recent.length && <p className="dk-empty">统计从本版本首次调用开始</p>}
          </section>
        </div>
        <div>
          <section className="dk-card">
            <h3>
              9B 自动预算 <small>每滚动小时</small>
            </h3>
            {Object.entries(d.budget['9B'].breakdown)
              .sort((a, b) => b[1].share - a[1].share)
              .map(([k, r]) => (
                <div className="dk-row dk-item" key={k}>
                  <span>{k}</span>
                  <small>{r.share}%</small>
                  <span className="dk-end">
                    {r.used} / {r.limit}
                  </span>
                  {r.borrowed > 0 && <small>借用 {r.borrowed}</small>}
                </div>
              ))}
            <div className="dk-item">
              <small>显示已用次数与基准配额。空闲额度可借用，用户主动提问优先。</small>
            </div>
          </section>
          <section className="dk-card">
            <h3>人工复核</h3>
            <div className="dk-item">
              <b>
                {d.review.total} / {d.review.answers} 份已复核
              </b>
              <p>
                已复核中标记事实准确　
                {d.review.total ? pct((d.review.counts['事实准确'] || 0) / d.review.total) : '样本不足'}
              </p>
              {Object.entries(d.review.counts).map(([k, v]) => (
                <div className="dk-row" key={k}>
                  <small>{k}</small>
                  <small className="dk-end">{v}</small>
                </div>
              ))}
              <small>仅统计研究问答最新的人工标记，与事件收益分开。</small>
            </div>
          </section>
        </div>
      </div>
    </>
  )
}

function Cuts({ symbol, rev, onSaved }: { symbol: string; rev: number; onSaved: () => void }) {
  const [asOf, pick] = useState(''),
    [when, apply] = useState(''),
    [busy, wait] = useState(false),
    [msg, note] = useState('')
  const history = useRead<HistoryData>(true, 'history', { symbol, asOf: when || undefined }, rev)
  async function send() {
    wait(true)
    note('')
    try {
      const batch = await askDesk<object>('export', { symbol })
      await labApi('init')
      const strategy = await labApi<Strategy>('research_cuts', batch)
      window.dispatchEvent(new Event('research-strategy'))
      note('已保存 ' + strategy.name + '。按 ⌘2 查看候选模板，默认不发出委托。')
      onSaved()
    } catch (e) {
      note(messageOf(e))
    } finally {
      wait(false)
    }
  }
  return (
    <section className="dk-card">
      <h3>
        时点特征 <small>只读回看 · 本机时间</small>
      </h3>
      <div className="dk-row dk-pad">
        <input
          type="datetime-local"
          step="1"
          aria-label="特征截止时间"
          value={asOf}
          onChange={(e) => pick(e.target.value)}
        />
        <button
          disabled={!asOf || !Number.isFinite(Date.parse(asOf))}
          onClick={() => apply(new Date(asOf).toISOString())}
        >
          查询时点
        </button>
        <button
          onClick={() => {
            pick('')
            apply('')
          }}
        >
          最新
        </button>
        <button
          disabled={busy || !history.data?.rows.length || !!when}
          className="dk-end"
          onClick={send}
        >
          导入回测候选 <ArrowUpRight size={14} />
        </button>
      </div>
      <div className="dk-pad">
        <small>保留完整采集与推理耗时。导出采用归档后第一个已结束交易日，默认只记录候选。</small>
        {msg && <p role="status">{msg}</p>}
      </div>
      {history.notice}
      {history.data?.rows.map((row, i) => (
        <details className="dk-item" key={i}>
          <summary>
            {date(row.available)}　{row.model?.model || '研究特征快照'}
          </summary>
          <p>
            研究截止 {date(row.at)}　可用 {row.available}
          </p>
          <div className="dk-factors">
            {Object.entries(row.features).map(([k, v]) => (
              <div key={k} title={k}>
                <small>{history.data?.labels[k] || k}</small>
                <b>{v == null ? '—' : Number(v.toFixed(5))}</b>
              </div>
            ))}
          </div>
        </details>
      ))}
      {history.data?.rows.length === 0 && (
        <p className="dk-empty">
          {when ? '此时点之前没有可用快照' : '点击「更新档案」冻结第一份时点特征'}
        </p>
      )}
    </section>
  )
}
function Quant({
  data,
  symbol,
  notice,
  rev,
  refresh,
  controls,
}: {
  data?: Study
  symbol: string
  notice: ReactNode
  rev: number
  refresh: () => void
  controls: ReactNode
}) {
  const [panel, view] = useState('事件研究')
  return (
    <>
      <div className="dk-row dk-controls">
        {controls}
        <select aria-label="复盘内容" value={panel} onChange={(e) => view(e.target.value)}>
          {['事件研究', '量化特征', '历史与回测'].map((t) => (
            <option key={t}>{t}</option>
          ))}
        </select>
        {data && <small className="dk-end">最近可用日线 {data.day || '—'}</small>}
      </div>
      {panel !== '历史与回测' && notice}
      {panel === '历史与回测' ? (
        <Cuts key={symbol} symbol={symbol} rev={rev} onSaved={refresh} />
      ) : !data ? null : panel === '事件研究' ? (
        <Sections key={symbol} rows={data.sections} />
      ) : (
        <section className="dk-card">
          <h3>
            研究候选特征 <small>比率以小数表示，缺失保留为空</small>
          </h3>
          <div className="dk-factors dk-pad">
            {Object.entries(data.labels).map(([k, n]) => (
              <div key={k}>
                <span>
                  {n}
                  <small>{k}</small>
                </span>
                <b>{data.features[k] == null ? '—' : Number(data.features[k]!.toFixed(5))}</b>
              </div>
            ))}
          </div>
          <div className="dk-item">
            <small>
              阶段编码　
              {Object.entries(data.stages)
                .map(([k, v]) => v + ' ' + k)
                .join(' · ')}
            </small>
          </div>
        </section>
      )}
    </>
  )
}

type Props = {
  active: boolean
  symbol: string
  watch: string[]
  focus?: { symbol: string }
  page: string
  onPage: (page: string) => void
  onActivity?: (state: string) => void
  onSymbol?: (symbol: string) => void
  openFile: (symbol: string) => void
  showQuote?: (symbol: string) => void
}
export default function Desk({
  active,
  symbol,
  watch,
  focus,
  page,
  onPage,
  onActivity,
  onSymbol,
  openFile,
  showQuote,
}: Props) {
  const stocks = watch.filter((s) => s !== 'SPY' && s !== 'QQQ')
  const [stock, choose] = useState(''),
    [rev, revise] = useState(0),
    [slot, select] = useState('')
  const [syncing, wait] = useState(''),
    [msg, note] = useState<{ symbol: string; text: string }>()
  const current =
    focus && stocks.includes(focus.symbol)
      ? focus.symbol
      : stocks.includes(stock)
        ? stock
        : stocks.includes(symbol)
          ? symbol
          : stocks[0] || ''
  // Once a research question is opened, later market navigation must not retarget it.
  useEffect(() => {
    if (active && page === '研究问答' && current && current !== stock) choose(current)
  }, [active, page, current, stock])
  useEffect(() => {
    if (focus) choose(focus.symbol)
  }, [focus])
  function selectStock(ticker: string) {
    choose(ticker)
    note(undefined)
    onSymbol?.(ticker)
  }
  const chat = page === '对话 Agent'
  const main = active && !!current && ['研究问答', '公司档案', '事件链'].includes(page)
  function navigate(target: string, ticker?: string) {
    if (target === '行情') return showQuote?.(ticker && watch.includes(ticker) ? ticker : current)
    if (target === '宏观周期') return onPage(target)
    if (researchItem(target)?.module !== 'desk') return
    if (ticker && stocks.includes(ticker)) selectStock(ticker)
    onPage(target)
  }
  const overview = useRead<Overview>(main, 'overview', { symbol: current }, rev, 60000)
  const assignments = useRead<Assignments>(
    active && (page === '任务分配' || page === '研究问答'),
    'assignments',
    {},
    rev,
    page === '任务分配' ? 20000 : 0,
  )
  const status = useRead<Runtime>(active && page === '运行中心', 'status', {}, rev, 12000)
  const study = useRead<Study>(
    active && page === '量化复盘' && !!current,
    'study',
    { symbol: current },
    rev,
  )
  const brief = useRead<Brief>(active && page === '市场简报', 'brief', { slot }, rev, slot ? 0 : 60000)
  const refresh = () => revise((n) => n + 1)
  async function sync() {
    wait(current)
    note(undefined)
    try {
      const r = await askDesk<{ documents: number; exposures: number; available: string }>('sync', {
        symbol: current,
      })
      note({
        symbol: current,
        text:
          current +
          ' 已归档 · ' +
          short(r.available) +
          '　新增 ' +
          r.documents +
          ' 份本地文件、' +
          r.exposures +
          ' 项宏观观测',
      })
      refresh()
    } catch (e) {
      note({ symbol: current, text: messageOf(e) })
    } finally {
      wait('')
    }
  }
  const across = page === '运行中心' || page === '市场简报' || page === '任务分配'
  const stockPicker = current && (
    <select
      className="dk-ticker"
      aria-label="智能研究股票"
      value={current}
      onChange={(e) => selectStock(e.target.value)}
    >
      {stocks.map((s) => (
        <option key={s}>{s}</option>
      ))}
    </select>
  )
  const reload = (
    <button className="dk-refresh" aria-label="刷新本机数据" title="刷新本机数据" onClick={refresh}>
      <RefreshCw />
    </button>
  )
  const archiveControls = (
    <>
      {stockPicker}
      <button
        className="dk-sync"
        onClick={sync}
        disabled={!current || !!syncing}
        title="用本机资料更新研究记忆，并保存当前时点的特征"
      >
        <FileClock />
        {syncing ? '归档中…' : '更新档案'}
      </button>
      {reload}
    </>
  )
  return (
    <div className={chat ? 'dk dk-chatting' : 'dk'}>
      <ChatAgent
        active={active && chat}
        visible={chat}
        symbol={current}
        rev={rev}
        navigate={navigate}
        onActivity={onActivity}
        stockPicker={chat && stockPicker}
      />
      {msg?.symbol === current && (page === '公司档案' || page === '量化复盘') && (
        <div role="status" className="dk-alert">
          {msg.text}
          <button onClick={() => note(undefined)}>收起</button>
        </div>
      )}
      <div hidden={!current || page !== '研究问答'}>
        <ResearchQA
          assignments={assignments.data}
          assignmentStatus={assignments.notice}
          overviewStatus={overview.notice}
          active={active && !!current && page === '研究问答'}
          symbol={current}
          rev={rev}
          overview={overview.data}
          stockPicker={page === '研究问答' && stockPicker}
          reload={page === '研究问答' && reload}
          openFile={() => openFile(current)}
        />
      </div>
      {page === '任务分配' &&
        (assignments.pending ? <Loading label="正在读取任务分配…" /> : assignments.notice)}
      {assignments.data && (
        <div hidden={page !== '任务分配'}>
          <TaskAssignments
            data={assignments.data}
            reload={refresh}
            commit={(change) => {
              assignments.commit(change)
              if (change.enabled !== undefined) status.commit({ enabled: change.enabled })
              refresh()
            }}
          />
        </div>
      )}
      {!current && !across && !chat ? (
        <div className="dk-empty">先在行情中添加自选公司</div>
      ) : (
        <>
          {current && ['公司档案', '事件链'].includes(page) && !overview.data && (
            <div className="dk-row dk-controls">
              {page === '公司档案' ? (
                archiveControls
              ) : (
                <>
                  {stockPicker}
                  {reload}
                </>
              )}
            </div>
          )}
          {page !== '研究问答' && overview.notice}
          {page === '运行中心' && !status.data && (
            <div className="dk-row dk-controls">
              <b>本地模型</b>
              <button className="dk-end" onClick={() => onPage('任务分配')}>
                任务分配 <ArrowUpRight />
              </button>
              {reload}
            </div>
          )}
          {status.notice}
          {page === '公司档案' && overview.data && (
            <Sections key={current} rows={overview.data.sections} controls={archiveControls} />
          )}
          {page === '事件链' && overview.data && (
            <Chains
              key={current}
              data={overview.data}
              controls={
                <>
                  {stockPicker}
                  {reload}
                </>
              }
            />
          )}
          {page === '量化复盘' && current && (
            <Quant
              symbol={current}
              notice={study.notice}
              data={study.data}
              rev={rev}
              refresh={refresh}
              controls={archiveControls}
            />
          )}
          {page === '市场简报' && (
            <Briefing
              notice={brief.notice}
              data={brief.data}
              slot={slot}
              choose={select}
              reload={reload}
              go={(s) => navigate('研究问答', s)}
            />
          )}
          {page === '运行中心' && status.data && (
            <RuntimePanel data={status.data} reload={reload} assign={() => onPage('任务分配')} />
          )}
        </>
      )}
    </div>
  )
}
