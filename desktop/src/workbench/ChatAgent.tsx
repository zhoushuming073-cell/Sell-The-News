import { researchItem } from '../navigation'
import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import {
  ArrowUp,
  ArrowUpRight,
  ArrowDown,
  BookMarked,
  Bot,
  Check,
  CircleAlert,
  CircleDashed,
  CircleMinus,
  Languages,
  ListChecks,
  LoaderCircle,
  Newspaper,
  Pause,
  Pencil,
  Play,
  Plus,
  SlidersHorizontal,
  Sparkles,
  ChartNoAxesCombined,
  ShieldCheck,
  Undo2,
  Square,
  Trash2,
  X,
} from 'lucide-react'
import { api, date, Link } from '../researchShared'
import { messageOf } from '../platform/command'
import type { Size } from './TaskAssignments'
import './chat-agent.css'

type Turn = {
  id: string
  at: string
  question: string
  summary: string
  symbols: string[]
  planner: string
  state: 'running' | 'confirm' | 'done' | 'error' | 'cancelled'
  steps: {
    tool: string
    tier?: string
    state: 'pending' | 'done' | 'error' | 'skipped'
    detail?: string
  }[]
  sources: { id: number; symbol: string; source: string; at: string; url: string; text: string }[]
  points: { kind: string; text: string; ref?: number }[]
  changes: string[]
  confirmation?: string
  page?: string
  error?: string
}
type Headlines = {
  enabled: boolean
  tier: Size
  scope: 'watch' | 'all'
  revision: number
  pending: number
  done: number
  failed: number
  used?: number
  limit?: number
  updated: string
  recent: { title: string; zh: string; tier: string }[]
}
type History = { turns: Turn[]; preferences: string[]; headlines: Headlines }
type Props = {
  active: boolean
  visible: boolean
  symbol: string
  rev: number
  navigate: (page: string, symbol?: string) => void
  stockPicker: ReactNode
  onActivity?: (activity: string) => void
}
type Action = 'chatPlan' | 'chatApply' | 'chatCancel' | 'chatNext' | 'chatClear'
const rpc = <T,>(action: Action | 'chatHistory', input: object = {}) =>
  api<T>('integrated', { op: 'desk', action, ...input })

const statuses = {
  running: '执行中',
  confirm: '待确认',
  done: '已完成',
  error: '出错',
  cancelled: '已取消',
}
const steps = { pending: '等待', done: '完成', error: '失败', skipped: '跳过' }
const points: Record<string, string> = {
  answer: '研究结论',
  risk: '风险',
  next: '下一步',
  counter: '反证',
  verify: '证伪条件',
  fact: '事实',
  screen: '初筛',
}
const headlinePrompt = (tier: Size, scope: string) =>
  '以后用 ' + tier + ' 优先翻译' + (scope === 'watch' ? '自选股' : '全部新闻') + '的新标题'
function Intro({ fill, symbol }: { fill: (s: string) => void; symbol: string }) {
  const examples = symbol
    ? [
        { icon: Newspaper, text: '用 2B 筛今天的自选新闻，再用 9B 查风险' },
        { icon: ChartNoAxesCombined, text: symbol + ' 最近的利润和现金流有何变化？' },
        { icon: ShieldCheck, text: '分析 ' + symbol + ' 的业绩指引，并给出反证' },
      ]
    : [
        { icon: Newspaper, text: '打开行情' },
        { icon: Languages, text: '以后让 9B 优先翻译自选股的新标题' },
        { icon: BookMarked, text: '记住我更关注现金流' },
      ]
  return (
    <div className="ca-intro">
      <div className="dk-row">
        <Sparkles />
        <h3>今天想研究什么？</h3>
      </div>
      <p>
        {symbol
          ? '可以连续追问，也可以安排多步任务。修改设置前会先请你确认。'
          : '研究个股前，请先在行情中添加自选股。可以先设置偏好或快译。'}
      </p>
      {examples.map(({ icon: Icon, text }) => (
        <button key={text} onClick={() => fill(text)}>
          <Icon />
          <span>{text}</span>
          <ArrowUpRight />
        </button>
      ))}
    </div>
  )
}

function Source({ item }: { item: Turn['sources'][number] }) {
  return (
    <details className="ca-source">
      <summary>
        〔{item.id}〕{[item.symbol, item.source, item.at && date(item.at)].filter(Boolean).join(' · ')}
      </summary>
      <p>{item.text}</p>
      {item.url && <Link url={item.url} />}
    </details>
  )
}

function Answer({
  turn,
  running,
  navigate,
}: {
  turn: Turn
  running: boolean
  navigate: Props['navigate']
}) {
  const pending = turn.steps.findIndex((s) => s.state === 'pending')
  const refs = new Set(turn.points.map((p) => p.ref))
  const rest = turn.sources.filter((s) => !refs.has(s.id))
  const changes = (
    <ul className="ca-change-list">
      {turn.changes.map((item, i) => (
        <li key={i}>{item}</li>
      ))}
    </ul>
  )
  return (
    <article className="ca-turn">
      <div className="ca-question">{turn.question}</div>
      <div className="dk-row ca-meta">
        <Bot />
        <b>{turn.planner}</b>
        <small data-tone={turn.state === 'done' ? 'up' : turn.state === 'running' ? '' : 'warn'}>
          {turn.state === 'running' && !running ? '待继续' : statuses[turn.state]}
        </small>
        {!!turn.symbols.length && <small>{turn.symbols.join(' · ')}</small>}
        <small className="dk-end">{date(turn.at)}</small>
      </div>
      {turn.points.map((p, i) => {
        const source = turn.sources.find((s) => s.id === p.ref)
        return (
          <div className="ca-point" key={i}>
            {p.kind && (
              <small data-tone={['risk', 'counter'].includes(p.kind) ? 'warn' : 'up'}>
                {p.kind === 'answer' && !source ? '回复' : points[p.kind] || p.kind}
              </small>
            )}
            <p>{p.text}</p>
            {source && <Source item={source} />}
          </div>
        )
      })}
      {!!rest.length && (
        <details className="ca-rest">
          <summary>
            {turn.sources.length !== rest.length ? '其他来源' : '来源'} · {rest.length}
          </summary>
          {rest.map((item) => (
            <Source item={item} key={item.id} />
          ))}
        </details>
      )}
      {!!turn.steps.length && (
        <details className="ca-steps">
          <summary>
            执行明细 · {turn.steps.filter((s) => s.state === 'done').length} / {turn.steps.length}
            {turn.state === 'running' && pending >= 0 && ' · ' + turn.steps[pending].tool}
          </summary>
          {turn.summary && <p>{turn.summary}</p>}
          {turn.steps.map((step, i) => {
            const working = running && i === pending
            const Icon = working
              ? LoaderCircle
              : { done: Check, pending: CircleDashed, skipped: CircleMinus, error: CircleAlert }[
                  step.state
                ]
            return (
              <div className="ca-step" key={i}>
                <div
                  className="dk-row"
                  data-tone={
                    step.state === 'error' ? 'warn' : step.state === 'done' || working ? 'up' : ''
                  }
                >
                  <Icon className={working ? 'ca-spin' : ''} />
                  <b>{step.tool}</b>
                  {step.tier && <span className="dk-label">{step.tier}</span>}
                  <span className="dk-end">{working ? '处理中' : steps[step.state]}</span>
                </div>
                {step.detail && <p>{step.detail}</p>}
              </div>
            )
          })}
        </details>
      )}
      {!!turn.changes.length &&
        (turn.state === 'confirm' ? (
          <div className="ca-changes" role="status">
            <b className="dk-row">
              <ListChecks />
              请确认以下改动
            </b>
            {changes}
          </div>
        ) : (
          <details>
            <summary>改动清单 · {turn.changes.length}</summary>
            {changes}
          </details>
        ))}
      {turn.error && (
        <p role="alert" data-tone="warn">
          {turn.error}
        </p>
      )}
      {turn.page && turn.state === 'done' && (
        <button className="dk-link" onClick={() => navigate(turn.page!, turn.symbols[0])}>
          打开{researchItem(turn.page)?.label ?? turn.page}
          <ArrowUpRight />
        </button>
      )}
    </article>
  )
}

type Fill = (text: string) => void
type Draft = { text: string; draft: string }
function Translation({ data, fill }: { data: Headlines; fill: Fill }) {
  const [tier, setTier] = useState(data.tier)
  const [scope, setScope] = useState(data.scope)
  const changed = tier !== data.tier || scope !== data.scope
  return (
    <section className="dk-card">
      <h3>
        <Languages /> 标题快译
        <small data-tone={data.enabled ? 'up' : ''}>
          {data.enabled ? '已开启' : data.revision ? '已暂停' : '未开启'}
        </small>
      </h3>
      <div className="ca-config">
        <small>只翻译启用后新增或更新的标题。暂停自动解读不会暂停快译。</small>
        <div className="dk-row">
          <label className="dk-picker">
            模型
            <select
              aria-label="标题快译模型"
              value={tier}
              onChange={(e) => setTier(e.target.value as Size)}
            >
              <option>2B</option>
              <option>9B</option>
            </select>
          </label>
          <label className="dk-picker">
            范围
            <select
              aria-label="标题快译范围"
              value={scope}
              onChange={(e) => setScope(e.target.value as Headlines['scope'])}
            >
              <option value="watch">自选股</option>
              <option value="all">全部新闻</option>
            </select>
          </label>
          <button
            onClick={() => fill(changed || !data.enabled ? headlinePrompt(tier, scope) : '暂停标题快译')}
          >
            {changed ? <Pencil /> : data.enabled ? <Pause /> : <Play />}
            {changed
              ? data.enabled
                ? '更改设置'
                : '按新设置开启'
              : data.enabled
                ? '暂停快译'
                : data.revision
                  ? '恢复快译'
                  : '开启快译'}
          </button>
        </div>
        {changed && (
          <small>
            当前设置 · {data.tier} / {data.scope === 'watch' ? '自选股' : '全部新闻'}
          </small>
        )}
        <div className="dk-row">
          <small>
            待译 {data.pending} · 已完成 {data.done} · 失败 {data.failed}
          </small>
          {data.used != null && data.limit != null && (
            <small data-tone={data.used >= data.limit ? 'warn' : ''}>
              近 1 小时调用　{data.used} / {data.limit}
              {data.used >= data.limit && ' · 暂无额度'}
            </small>
          )}
        </div>
        {data.updated && <small>更新于 {date(data.updated)}</small>}
      </div>
      {!!data.recent.length && (
        <details className="dk-item">
          <summary>最近译文 · {data.recent.length}</summary>
          {data.recent.map((item, i) => (
            <div className="ca-translation" key={i}>
              <p>{item.zh}</p>
              <small>
                {item.tier} · {item.title}
              </small>
            </div>
          ))}
        </details>
      )}
    </section>
  )
}

function Preferences({ items, fill }: { items: string[]; fill: Fill }) {
  return (
    <section className="dk-card">
      <h3>
        <BookMarked /> 长期偏好 <small>本机 · {items.length} 条</small>
        <button className="dk-link" onClick={() => fill('记住我更关注')}>
          <Plus />
          添加偏好
        </button>
      </h3>
      {items.map((item, i) => (
        <div className="dk-item ca-pref" key={i}>
          <p>{item}</p>
          <button onClick={() => fill('忘记偏好：' + item)} aria-label={'忘记偏好：' + item}>
            忘记
          </button>
        </div>
      ))}
      {!items.length && (
        <p className="dk-empty">告诉助手你关心的指标或风险，确认后会在后续对话中使用。</p>
      )}
    </section>
  )
}

export default function ChatAgent({
  active,
  visible,
  symbol,
  rev,
  navigate,
  onActivity,
  stockPicker,
}: Props) {
  const [history, setHistory] = useState<History>()
  const [error, setError] = useState('')
  const [readError, setReadError] = useState('')
  const [drafts, setDrafts] = useState<Record<string, Draft>>({})
  const { text: question, draft } = drafts[symbol] ?? { text: '', draft: '' }
  function compose(next: Draft) {
    setDrafts((prev) => ({ ...prev, [symbol]: next }))
  }
  const [sent, setSent] = useState('')
  const [tier, setTier] = useState<Size>('9B')
  const [busy, setBusy] = useState<Action>()
  const [stopping, setStopping] = useState(false)
  const [clearing, setClearing] = useState(false)
  const settings = useRef<HTMLDialogElement>(null)
  const [scrolled, setScrolled] = useState(false)
  const [refresh, setRefresh] = useState(0)
  const execution = useRef(0)
  const stop = useRef(false)
  const follow = useRef(true)
  const input = useRef<HTMLTextAreaElement>(null)
  const log = useRef<HTMLDivElement>(null)
  const destination = useRef({ active, navigate, symbol })
  useLayoutEffect(() => {
    destination.current = { active, navigate, symbol }
  })
  const turns = history?.turns || []
  const last = turns.at(-1)
  const open = last?.state === 'running' || last?.state === 'confirm'
  const activity = busy ? '执行中' : last?.state === 'confirm' ? '待确认' : open ? '待继续' : ''
  useEffect(() => onActivity?.(activity), [onActivity, activity])
  const headlines = history?.headlines
  const translation =
    headlines?.enabled && !readError
      ? headlines.tier + (headlines.scope === 'watch' ? ' 自选' : ' 全部新闻')
      : ''
  useEffect(() => {
    if (!active) settings.current?.close()
  }, [active])
  const canSend = !!history && !!question.trim() && !busy && !open && !clearing

  useEffect(() => {
    if (!active || busy || clearing) return
    let disposed = false,
      reading = false
    const version = execution.current
    async function read() {
      if (reading) return
      reading = true
      try {
        const snapshot = await rpc<History>('chatHistory')
        if (!disposed && version === execution.current) {
          setHistory(snapshot)
          setReadError('')
        }
      } catch (e) {
        if (!disposed && version === execution.current) setReadError(messageOf(e))
      } finally {
        reading = false
      }
    }
    // A covered WebView can still receive an explicit navigation request.
    const poll = () => {
      if (!document.hidden) void read()
    }
    void read()
    const timer = window.setInterval(poll, 20000)
    document.addEventListener('visibilitychange', poll)
    return () => {
      disposed = true
      window.clearInterval(timer)
      document.removeEventListener('visibilitychange', poll)
    }
  }, [active, busy, rev, refresh, clearing])

  function latest() {
    follow.current = true
    setScrolled(false)
    if (log.current) log.current.scrollTop = log.current.scrollHeight
  }
  useLayoutEffect(() => {
    const el = log.current
    if (!active || !el?.clientHeight || !follow.current) return
    // For a long reply, start reading at the answer instead of its last citation.
    const turn = el.lastElementChild
    if (last?.state === 'done' && !busy && turn && turn.clientHeight > el.clientHeight) {
      const start = turn.querySelector('.ca-meta') || turn
      el.scrollTop += start.getBoundingClientRect().top - el.getBoundingClientRect().top - 12
    } else {
      latest()
    }
  }, [
    active,
    last?.id,
    last?.state,
    last?.steps.filter((s) => s.state === 'done').length,
    busy,
    error,
    readError,
    clearing,
  ])

  function fill(text: string) {
    settings.current?.close()
    const save = question.trim() && !(busy === 'chatPlan' && question === sent)
    compose({ text, draft: draft || (save ? question : '') })
    requestAnimationFrame(() => {
      input.current?.focus()
      input.current?.setSelectionRange(text.length, text.length)
    })
  }

  async function run(action: Action) {
    if (!history || busy || (action === 'chatPlan' && !canSend)) return
    execution.current++
    stop.current = false
    setBusy(action)
    if (action === 'chatPlan') setSent(question)
    setError('')
    setClearing(false)
    latest()
    try {
      if (action === 'chatClear') {
        setHistory(await rpc<History>(action))
        return
      }
      let turn = await rpc<Turn>(
        action,
        action === 'chatPlan'
          ? { question: question.trim(), symbol, tier }
          : action === 'chatApply'
            ? { id: last!.id, confirmation: last!.confirmation }
            : { id: last!.id },
      )
      if (action === 'chatPlan') {
        setDrafts((prev) => {
          const current = prev[symbol]
          return current?.text === question
            ? { ...prev, [symbol]: { text: current.draft, draft: '' } }
            : prev
        })
      }
      while (true) {
        const result = turn
        setHistory(
          (prev) =>
            prev && {
              ...prev,
              turns: [...prev.turns.filter((t) => t.id !== result.id), result],
            },
        )
        if (stop.current && (turn.state === 'running' || turn.state === 'confirm')) {
          setBusy('chatCancel')
          turn = await rpc<Turn>('chatCancel', { id: turn.id })
          stop.current = false
        } else if (turn.state === 'running') {
          setBusy('chatNext')
          turn = await rpc<Turn>('chatNext', { id: turn.id })
        } else {
          if (
            !stop.current &&
            turn.state === 'done' &&
            turn.page &&
            destination.current.active &&
            destination.current.symbol === symbol
          ) {
            destination.current.navigate(turn.page, turn.symbols[0])
          }
          break
        }
      }
    } catch (e) {
      setError(messageOf(e))
    } finally {
      setBusy(undefined)
      setStopping(false)
      setRefresh((n) => n + 1)
    }
  }

  return (
    <div hidden={!visible} className="ca">
      <div
        className="ca-log"
        ref={log}
        role="region"
        aria-label="对话记录"
        tabIndex={0}
        onScroll={(e) => {
          const el = e.currentTarget
          follow.current = el.scrollHeight - el.clientHeight - el.scrollTop < 48
          setScrolled(!follow.current)
        }}
      >
        {!history && !readError && <small role="status">读取本机对话…</small>}
        {!turns.length && busy !== 'chatPlan' && <Intro symbol={symbol} fill={fill} />}
        {turns.map((t) => (
          <Answer key={t.id} turn={t} running={t === last && busy === 'chatNext'} navigate={navigate} />
        ))}
        {busy === 'chatPlan' && (
          <article className="ca-turn">
            <div className="ca-question">{sent}</div>
          </article>
        )}
        {!busy && open && (
          <div className="dk-row ca-decision" role="group" aria-label="待处理任务">
            <button
              className="primary"
              onClick={() => void run(last.state === 'confirm' ? 'chatApply' : 'chatNext')}
            >
              <Check />
              {last.state === 'confirm' ? '确认并执行' : '继续执行'}
            </button>
            <button onClick={() => void run('chatCancel')}>取消任务</button>
          </div>
        )}
      </div>
      <div className="ca-footer">
        {readError && (
          <div className="dk-error" role="alert">
            <span>{readError}</span>
            <button onClick={() => setRefresh((n) => n + 1)}>重试</button>
          </div>
        )}
        {error && (
          <div className="dk-error" role="alert">
            <span>{error}</span>
            <button aria-label="关闭错误提示" onClick={() => setError('')}>
              <X />
            </button>
          </div>
        )}
        {(busy || (open && scrolled)) && (
          <div className="dk-row ca-progress" role="status">
            {busy ? (
              <>
                <LoaderCircle className="ca-spin" />
                {stopping
                  ? '当前步骤结束后停止'
                  : busy === 'chatPlan'
                    ? tier + ' 正在规划…'
                    : busy === 'chatApply'
                      ? '正在应用改动…'
                      : busy === 'chatCancel'
                        ? '正在取消…'
                        : busy === 'chatClear'
                          ? '正在清空…'
                          : '正在执行 · ' +
                            (last?.steps.find((s) => s.state === 'pending')?.tool || '整理结果')}
              </>
            ) : (
              <button onClick={latest}>
                {last?.state === 'confirm' ? '请先确认或取消以上改动' : '任务未结束，请继续或取消'}{' '}
                <ArrowDown />
              </button>
            )}
          </div>
        )}
        {draft && (
          <div className="dk-row ca-draft">
            <span>已暂存草稿，发送后恢复</span>
            <button
              onClick={() => {
                compose({ text: draft, draft: '' })
                input.current?.focus()
              }}
            >
              <Undo2 />
              恢复草稿
            </button>
          </div>
        )}
        <div className="ca-compose">
          <textarea
            aria-label="给对话 Agent 发送任务"
            ref={input}
            rows={2}
            maxLength={1000}
            value={question}
            placeholder={last ? '继续追问，或安排新任务…' : '输入问题，或告诉我接下来要做什么…'}
            onChange={(e) => compose({ text: e.target.value, draft })}
            onKeyDown={(e) => {
              if (
                e.key === 'Enter' &&
                !e.shiftKey &&
                !e.nativeEvent.isComposing &&
                e.nativeEvent.keyCode !== 229
              ) {
                e.preventDefault()
                if (canSend && !e.repeat) void run('chatPlan')
              }
            }}
          />
          <div className="dk-row ca-compose-tools">
            {stockPicker}
            <label className="dk-picker">
              <span>规划模型</span>
              <select
                value={tier}
                aria-label="规划模型"
                disabled={!!busy}
                onChange={(e) => setTier(e.target.value as Size)}
              >
                <option>9B</option>
                <option>2B</option>
              </select>
            </label>
            <button
              className="ca-settings"
              aria-haspopup="dialog"
              aria-label={'对话偏好与标题快译' + (translation ? ' · 已开启 ' + translation : '')}
              title={
                translation
                  ? '已开启 ' + translation + '标题快译 · 长期偏好与对话记录'
                  : '长期偏好、标题快译与对话记录'
              }
              disabled={!history}
              onClick={() => settings.current?.showModal()}
            >
              <SlidersHorizontal />
              偏好与快译
              {translation && <span className="ca-enabled">{translation}</span>}
            </button>
            <div className="dk-row dk-end">
              {scrolled && !open && (
                <button className="ca-latest" onClick={latest}>
                  <ArrowDown /> 最新对话
                </button>
              )}
              {question.length > 800 ? (
                <small>{question.length}/1000</small>
              ) : (
                !scrolled && <small className="ca-hint">Shift + Enter 换行</small>
              )}
            </div>
            {busy && busy !== 'chatClear' ? (
              <button
                className="ca-stop"
                disabled={stopping || busy === 'chatCancel'}
                onClick={() => {
                  stop.current = true
                  setStopping(true)
                }}
              >
                <Square />
                停止
              </button>
            ) : (
              <button
                className="primary"
                disabled={!canSend}
                onClick={() => void run('chatPlan')}
                title="Enter 发送"
              >
                发送
                <ArrowUp />
              </button>
            )}
          </div>
        </div>
      </div>
      <dialog
        className="ca-settings-dialog"
        aria-label="对话偏好与标题快译"
        ref={settings}
        onClose={() => setClearing(false)}
        onClick={(e) => {
          if (e.target === settings.current) settings.current?.close()
        }}
      >
        <div className="ca-side">
          <div className="dk-row ca-settings-head">
            <small>设置指令会填入对话，发送并确认后生效。</small>
            <button
              className="dk-end"
              aria-label="关闭对话设置"
              onClick={() => settings.current?.close()}
            >
              <X />
            </button>
          </div>
          {history && (
            <>
              <Translation key={history.headlines.revision} data={history.headlines} fill={fill} />
              <Preferences items={history.preferences} fill={fill} />
              <div className="dk-row ca-clear">
                {clearing ? (
                  <>
                    <span>清空对话？长期偏好和快译设置将保留。</span>
                    <button className="dk-end" onClick={() => setClearing(false)}>
                      取消
                    </button>
                    <button
                      data-tone="warn"
                      disabled={!!busy || open}
                      onClick={() => {
                        settings.current?.close()
                        void run('chatClear')
                      }}
                    >
                      确认清空
                    </button>
                  </>
                ) : (
                  <>
                    <small>本机对话 · {turns.length} 轮</small>
                    <button
                      className="dk-end"
                      disabled={!turns.length || !!busy || open}
                      onClick={() => setClearing(true)}
                    >
                      <Trash2 />
                      清空对话
                    </button>
                  </>
                )}
              </div>
            </>
          )}
        </div>
      </dialog>
    </div>
  )
}
