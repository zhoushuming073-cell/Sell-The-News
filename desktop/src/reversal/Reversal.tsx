import { useEffect, useState, useRef } from 'react'
import {
  ArrowUpRight,
  BookOpen,
  Brain,
  ChevronLeft,
  ChevronRight,
  CircleCheck,
  FlaskConical,
  ListChecks,
  PanelLeftClose,
  Radar,
  RefreshCw,
  Search,
  X,
  Layers,
} from 'lucide-react'
import { reversalTabs as tabs, type LabLink } from '../navigation'
import { messageOf } from '../platform/command'
import {
  asOf,
  fmt,
  historyTitle,
  keyOf,
  rpc,
  sides,
  versionLabel,
  type Board,
  type Info,
  type Pool,
  type Progress,
  type State,
  type Target,
} from './studio'
import StudyCard from './StudyCard'
import LearningCenter from './LearningCenter'
import './studio.css'

const icons = [Radar, Layers, BookOpen, Brain, ListChecks]
const filters = [
  ['first', '首次提示'],
  ['active', '所有提示'],
  ['follow', '同轮跟踪'],
  ['consensus', '两版共同'],
  ['split', '模型分歧'],
  ['v18', '1.8 提示'],
  ['v19', '1.9 提示'],
  ['strict', '1.9 双分 >80'],
  ['channel', '有效通道'],
  ['formed', '新增通道'],
  ['changed', '方向变化'],
  ['lost', '通道消失'],
  ['personal', '偏好有调整'],
  ['watch', '我的自选'],
  ['history', '已标注'],
  ['all', '全部股票'],
]
const reviewFilters = [
  ['first', '全部首发'],
  ['v18', '1.8 首发'],
  ['v19', '1.9 首发'],
  ['consensus', '同日首发'],
  ['split', '单一首发'],
]
const sorts = [
  ['rank', '综合'],
  ['shape', '形态分'],
  ['entry', '下沿分'],
  ['v18', '1.8 分'],
  ['beta', 'β 值'],
  ['pos', '距下沿'],
  ['symbol', '代码'],
]
type Props = {
  active: boolean
  watch: string[]
  ticker: string
  ma?: number[]
  cutoff: string
  red: boolean
  destination?: { page: number; trade?: { symbol: string; day: string; pool: Pool; revision?: string } }
  toLab: (model: Target, range?: LabLink['channelRange']) => void
}
export default function Reversal({
  active,
  watch,
  red,
  destination,
  toLab,
  ma,
  ticker,
  cutoff: marketCut,
}: Props) {
  const [info, update] = useState<Info>(),
    [progress, setProgress] = useState<Progress>({}),
    [err, fail] = useState('')
  const [page, setPage] = useState(destination?.page ?? 0),
    [pool, source] = useState<Pool>('market')
  const [date, setDate] = useState(''),
    [start, from] = useState('')
  const [text, search] = useState(''),
    [filter, filterBy] = useState('first'),
    [dir, direct] = useState('all'),
    [sort, order] = useState('rank')
  const [offset, scroll] = useState(0),
    [selected, select] = useState(''),
    [result, setBoard] = useState<Board & { query: string }>(),
    [loading, load] = useState(false)
  const [locked, lock] = useState(false),
    [drawer, expand] = useState(false),
    [list, collapse] = useState(true)
  const [finished, finish] = useState(false),
    [nonce, refresh] = useState(0),
    [message, tell] = useState(''),
    [queryError, showQueryError] = useState('')
  const [running, setRunning] = useState(false)
  const handled = useRef<Props['destination']>(undefined)
  const [trade, setTrade] = useState<NonNullable<Props['destination']>['trade']>()
  const current = useRef(0),
    job = useRef(false),
    pref = useRef(''),
    lastRow = useRef(false),
    selectedButton = useRef<HTMLButtonElement>(null)
  const catalog = info?.catalog || {},
    dataset = catalog[pool],
    days = dataset?.days || [],
    latest = days.at(-1) || ''
  const day = date && dataset ? asOf(days, date) : latest
  const marketDay = /^\d{4}-\d\d-\d\d/.test(marketCut) ? marketCut.slice(0, 10) : latest
  const index = days.indexOf(day)
  const daily = page === 2,
    history = page === 1,
    show = page < 3
  const lower = history ? start || days.find((d) => d.slice(0, 4) === day.slice(0, 4)) || day : ''
  const query = JSON.stringify({
    pool,
    day,
    text: daily ? '' : text,
    filter: daily ? 'daily' : filter,
    direction: dir,
    sort,
    offset,
    start: lower,
    watch: filter === 'watch' ? watch : [],
  })
  const board = result?.query === query ? result : undefined
  const rows = board?.rows ?? [],
    pos = rows.findIndex((r) => keyOf(r, day) === selected)
  const pick = rows[pos],
    cutoff = pick?.day || day
  const total = board?.count || 0
  const canNext = offset + pos + 1 < total
  const work = running || progress.running
  function notify(s: string) {
    tell(s)
    window.setTimeout(() => tell((current) => (current === s ? '' : current)), 4300)
  }
  async function reload() {
    const token = ++current.current
    try {
      const next = await rpc<Info>('info')
      if (current.current !== token) return
      if (!next?.catalog || !next.state || !next.progress || !next.tags)
        throw new Error('模型组件版本不匹配，请重新打开 Sell the News')
      update(next)
      setProgress(next.progress)
      fail('')
      if (!next.catalog[pool] && next.catalog.fixed) source('fixed')
    } catch (e) {
      if (current.current === token) fail(messageOf(e))
    }
  }
  async function run(op: 'train' | 'refresh', manual = true) {
    if (job.current || progress.running) return
    job.current = true
    setRunning(true)
    setProgress({ running: true, note: op === 'train' ? '核对训练样本' : '核对行情…' })
    fail('')
    try {
      const v = await rpc<Progress>(op, { manual })
      if (!v.running) notify(v.note || '完成')
      if (op === 'refresh') refresh((i) => i + 1)
    } catch (e) {
      fail(messageOf(e))
    } finally {
      job.current = false
      setRunning(false)
      void reload()
    }
  }
  useEffect(() => {
    if (!active) return
    void reload()
    function updated() {
      void reload()
    }
    window.addEventListener('channels-updated', updated)
    return () => window.removeEventListener('channels-updated', updated)
  }, [active])
  useEffect(() => {
    if (!work || !active) return
    const timer = setInterval(
      () =>
        rpc<Progress>('progress')
          .then((p) => {
            setProgress(p)
            if (!p.running && !job.current) void reload()
          })
          .catch((e) => fail(messageOf(e))),
      1100,
    )
    return () => clearInterval(timer)
  }, [work, active])
  function reset() {
    setTrade(undefined)
    pref.current = ''
    lastRow.current = false
    scroll(0)
    select('')
    search('')
    filterBy('first')
    direct('all')
    order('rank')
    finish(false)
    expand(false)
  }
  function view(i: number) {
    reset()
    setPage(i)
    if (i === 1) from('')
  }
  useEffect(() => {
    if (!destination || handled.current === destination || !active || !info || locked) return
    handled.current = destination
    if (destination.trade) {
      const t = destination.trade
      jump(t.symbol, t.day, t.pool)
      setTrade(t)
    } else view(destination.page)
  }, [destination, active, info, locked])
  function movePage(p: Pool) {
    reset()
    source(p)
    setDate('')
    from('')
  }
  function until(d: string) {
    pref.current = ''
    if (days.length && d < days[0]) {
      notify('本池最早可查看 ' + days[0])
      return
    }
    const v = asOf(days, d)
    if (d !== v) notify('已定位交易日 ' + v)
    setDate(v === latest ? '' : v)
    scroll(0)
    select('')
    finish(false)
    if (start && start > v) from('')
  }
  function jump(symbol: string, d: string = day, p: Pool = pool) {
    if (!catalog[p]) {
      notify('该记录对应的股票池不可用')
      return
    }
    const ds = catalog[p]!.days
    if (!ds.includes(d)) {
      notify('本地信号库未覆盖该日')
      return
    }
    view(0)
    pref.current = symbol + '/' + d
    source(p)
    setDate(d === ds.at(-1) ? '' : d)
    search(symbol)
    filterBy('all')
    select(pref.current)
    refresh((i) => i + 1)
  }
  useEffect(() => {
    if (!show || !active || !day || !dataset) return
    let alive = true
    load(true)
    showQueryError('')
    const t = window.setTimeout(
      () => {
        rpc<Board>(history ? 'rounds' : 'board', JSON.parse(query))
          .then((b) => {
            if (!alive) return
            const preferred = pref.current,
              end = lastRow.current
            setBoard({ ...b, query })
            if (preferred && !b.rows.some((r) => keyOf(r, day) === preferred)) {
              showQueryError(preferred.split('/')[0] + ' 在当日无可用记录，请核对股票池和日期')
              pref.current = ''
              lastRow.current = false
              select('')
              return
            }
            select((prev) => {
              const key = preferred || prev
              const want = b.rows.find((r) => keyOf(r, day) === key)
              if (want) return key
              const first = end
                ? b.rows.at(-1)
                : ((daily ? b.rows.find((r) => !r.done) : null) ?? b.rows[0])
              return first ? keyOf(first, day) : ''
            })
            pref.current = ''
            lastRow.current = false
          })
          .catch((e) => {
            if (alive) {
              showQueryError(messageOf(e))
              setBoard(undefined)
            }
          })
          .finally(() => {
            if (alive) load(false)
          })
      },
      text ? 120 : 0,
    )
    return () => {
      alive = false
      clearTimeout(t)
    }
  }, [active, query, show, history, daily, dataset?.revision, nonce])
  useEffect(() => {
    selectedButton.current?.scrollIntoView({ block: 'nearest' })
  }, [selected, board])
  function go(i: number, saved = false) {
    if (!rows[i] || (locked && !saved)) return
    select(keyOf(rows[i], day))
    finish(false)
    expand(false)
  }
  function step(delta: number, saved = false) {
    if ((loading || locked) && !saved) return
    if (rows[pos + delta]) {
      go(pos + delta, saved)
      return
    }
    if (delta > 0 && !canNext) {
      if (daily) {
        const pending = rows.findIndex((r, i) => !r.done && i !== pos)
        if (pending >= 0) go(pending, saved)
        else finish(true)
      } else notify('本组已完成')
      return
    }
    if (offset === 0 && delta < 0) return
    lastRow.current = delta < 0
    scroll(Math.max(0, offset + (delta > 0 ? 100 : -100)))
    select('')
  }
  function onUpdate(state: State, complete: boolean) {
    update((prev) => (prev ? { ...prev, state } : prev))
    setBoard((b) =>
      !b || b.query !== query
        ? b
        : {
            ...b,
            completed: b.completed + Number(complete) - Number(!!b.rows[pos]?.done),
            rows: b.rows.map((r, i) => (i === pos ? { ...r, done: complete } : r)),
          },
    )
    if (!history && !daily) refresh((i) => i + 1)
    if (state.pending >= 10 && state.auto && !work) void run('train', false)
  }
  const symbol = pick?.symbol
  function changeDay(shift: number) {
    const i = days.indexOf(cutoff)
    if (symbol && days[i + shift]) jump(symbol, days[i + shift])
  }
  const hide = !daily && !list
  const fromReport =
    !!trade && pool === trade.pool && symbol === trade.symbol && cutoff === trade.day && page === 0
  function lab(model: Target) {
    const start = lower || days.find((d) => d.startsWith(day.slice(0, 4))) || day
    toLab(
      model,
      day
        ? {
            scope: pool === 'market' ? 'market' : 'watch',
            start,
            end: day,
            ...(page < 2
              ? {
                  panel: history ? ('history' as const) : ('monitor' as const),
                  filter,
                  direction: dir,
                  search: text,
                  watch: filter === 'watch' ? watch : undefined,
                }
              : {}),
          }
        : undefined,
    )
  }
  return (
    <section className="reversal-studio v7">
      <div className="v7-nav">
        <nav className="rvtabs">
          {tabs.map((t, i) => {
            const Icon = icons[i]
            return (
              <button
                key={t}
                aria-current={i === page ? 'page' : undefined}
                disabled={locked}
                onClick={() => view(i)}
              >
                <Icon size={16} />
                {t}
              </button>
            )
          })}
        </nav>
        <div className="v7-spacer" />
        {info && (
          <button className="v7-learning" onClick={() => view(3)} disabled={locked}>
            <i />
            {versionLabel(info.state.mode)} · {info.state.total}
          </button>
        )}
        <button
          className="v7-ghost"
          disabled={locked}
          onClick={() =>
            lab(
              filter === 'v18'
                ? '1.8'
                : filter === 'v19' || filter === 'strict'
                  ? '1.9'
                  : filter === 'consensus'
                    ? 'both'
                    : 'either',
            )
          }
        >
          <FlaskConical size={15} />
          策略回测
          <ArrowUpRight size={13} />
        </button>
      </div>
      {(err || progress.error) && (
        <div className="v7-banner">
          {err || progress.error}
          <button onClick={() => void run('refresh')} disabled={!!work}>
            重试
          </button>
          <button
            onClick={() => {
              setProgress({})
              fail('')
            }}
            aria-label="收起错误"
          >
            <X size={14} />
          </button>
        </div>
      )}
      {work && (
        <div className="v7-running">
          <RefreshCw size={14} className="v7-spin" />
          {progress.note}{' '}
          {progress.total && progress.total > 1 ? progress.n + ' / ' + progress.total : ''}
          <button onClick={() => void rpc('cancel')}>取消</button>
        </div>
      )}
      {message && (
        <div className="v7-toast" role="status">
          {message}
        </div>
      )}
      {!info ? (
        <div className="empty">{err || '打开模型研究…'}</div>
      ) : !show ? (
        <LearningCenter
          info={info}
          logs={page === 4}
          active={active}
          jump={jump}
          train={() => void run('train')}
          reload={reload}
          lab={lab}
        />
      ) : !dataset ? (
        <div className="v7-blank">
          尚未生成本地信号。
          <button className="primary" disabled={!!work} onClick={() => void run('refresh')}>
            生成信号库
          </button>
        </div>
      ) : (
        <>
          <div className="v7-toolbar">
            <select
              disabled={locked}
              value={pool}
              aria-label="股票池"
              onChange={(e) => movePage(e.target.value as Pool)}
            >
              {(['market', 'fixed'] as const)
                .filter((k) => !!catalog[k])
                .map((k) => (
                  <option key={k} value={k}>
                    {historyTitle(k)}
                  </option>
                ))}
            </select>
            {history && (
              <>
                <input
                  type="date"
                  aria-label="开始交易日"
                  value={lower}
                  min={days[0]}
                  max={day}
                  disabled={locked}
                  onChange={(e) => {
                    from(e.target.value)
                    scroll(0)
                    select('')
                  }}
                />
                <small>至</small>
              </>
            )}
            <div className="v7-date">
              <button
                title="上一交易日"
                aria-label="上一交易日"
                disabled={locked || index < 1}
                onClick={() => until(days[index - 1])}
              >
                <ChevronLeft size={15} />
              </button>
              <input
                disabled={locked}
                type="date"
                aria-label="截止交易日"
                min={days[0]}
                max={latest}
                value={day}
                onChange={(e) => e.target.value && until(e.target.value)}
              />
              <button
                title="下一交易日"
                aria-label="下一交易日"
                disabled={locked || index >= days.length - 1}
                onClick={() => until(days[index + 1])}
              >
                <ChevronRight size={15} />
              </button>
            </div>
            <button className="v7-today" disabled={locked || !date} onClick={() => until(latest)}>
              最新
            </button>
            {daily ? (
              <>
                <b className="v7-progress-text">
                  每日 {board?.completed || 0} / {board?.size || 0}
                </b>
                <div className="v7-steps">
                  {rows.map((r, i) => (
                    <button
                      key={r.symbol}
                      onClick={() => go(i)}
                      aria-current={pos === i}
                      aria-label={'第 ' + (i + 1) + ' 张'}
                      data-done={!!r.done}
                    >
                      {r.done ? <CircleCheck size={14} /> : i + 1}
                    </button>
                  ))}
                </div>
              </>
            ) : (
              !history && (
                <div className="v7-counts">
                  {(
                    [
                      ['all', '扫描'],
                      ['channel', '通道'],
                      ['first', '首发'],
                      ['consensus', '共识'],
                    ] as const
                  ).map(([k, v]) => (
                    <button
                      key={k}
                      aria-pressed={filter === k}
                      disabled={locked}
                      onClick={() => {
                        scroll(0)
                        filterBy(k)
                        direct('all')
                        search('')
                        select('')
                      }}
                    >
                      {v} <b>{(board?.totals[k] ?? 0).toLocaleString()}</b>
                    </button>
                  ))}
                </div>
              )
            )}
            <div className="v7-spacer" />
            {!daily && !history && ticker && (
              <button
                className="v7-market-link"
                disabled={locked}
                title={'定位行情页当前股票 ' + ticker + '，截止 ' + marketDay}
                onClick={() => {
                  if (marketDay < days[0]) {
                    notify('本池最早可查看 ' + days[0])
                    return
                  }
                  jump(ticker, asOf(days, marketDay))
                }}
              >
                行情 · {ticker}
                <ArrowUpRight size={13} />
              </button>
            )}
            <small className="v7-fresh" title={'日线截止 ' + latest + ' · ' + dataset.source}>
              {date ? '历史回溯' : '美股日线 ' + latest}
            </small>
            <button
              className="v7-refresh"
              title="核对共享行情并更新信号"
              disabled={!!work || locked}
              onClick={() => void run('refresh')}
            >
              <RefreshCw size={14} />
              更新
            </button>
          </div>
          <div
            className={
              'v7-work ' +
              (daily ? 'daily ' : '') +
              (hide ? 'hidden-list ' : '') +
              (drawer ? 'drawer ' : '')
            }
          >
            {drawer && (
              <button className="v7-scrim" aria-label="收起列表" onClick={() => expand(false)} />
            )}
            {!daily && (
              <aside className="v7-pool">
                <div className="v7-search">
                  <label>
                    <Search size={14} />
                    <input
                      placeholder={history ? '查找买点代码' : '搜索全池代码或公司'}
                      aria-label="搜索股票"
                      type="search"
                      value={text}
                      disabled={locked}
                      onChange={(e) => {
                        pref.current = ''
                        search(e.target.value)
                        scroll(0)
                        if (!history && e.target.value) {
                          filterBy('all')
                          direct('all')
                        }
                      }}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter' && rows.length) go(0)
                      }}
                    />
                  </label>
                  <button
                    title="收起列表"
                    onClick={() => {
                      if (drawer) expand(false)
                      else collapse(false)
                    }}
                  >
                    <PanelLeftClose size={15} />
                  </button>
                </div>
                <div className="v7-filters">
                  <select
                    aria-label="提示类型"
                    value={filter}
                    disabled={locked}
                    onChange={(e) => {
                      filterBy(e.target.value)
                      scroll(0)
                      select('')
                    }}
                  >
                    {(history ? reviewFilters : filters).map(([k, v]) => (
                      <option key={k} value={k}>
                        {v}
                      </option>
                    ))}
                  </select>
                  <select
                    aria-label="筛选方向"
                    value={dir}
                    disabled={locked}
                    onChange={(e) => {
                      direct(e.target.value)
                      scroll(0)
                      select('')
                    }}
                  >
                    <option value="all">全方向</option>
                    {Object.entries(sides).map(([k, v]) => (
                      <option value={k} key={k}>
                        {v}
                      </option>
                    ))}
                  </select>
                </div>
                <div className="v7-list-meta">
                  <span>{loading ? '更新中…' : total.toLocaleString() + ' 条'}</span>
                  {!history ? (
                    <select
                      title="排序"
                      aria-label="排序"
                      disabled={locked}
                      value={sort}
                      onChange={(e) => {
                        order(e.target.value)
                        scroll(0)
                      }}
                    >
                      {sorts.map(([k, v]) => (
                        <option key={k} value={k}>
                          {v}排序
                        </option>
                      ))}
                    </select>
                  ) : (
                    <small>原版 · 日期倒序</small>
                  )}
                </div>
                <div className="v7-items">
                  {rows.map((r, i) => (
                    <button
                      className="v7-item"
                      ref={pos === i ? selectedButton : null}
                      aria-current={pos === i}
                      data-symbol={r.symbol}
                      onClick={() => go(i)}
                      key={keyOf(r, day)}
                      disabled={locked}
                    >
                      <div>
                        <b>{r.symbol}</b>
                        {r.done && <CircleCheck size={12} />}
                        {r.day && <small>{r.day}</small>}
                        <em data-side={r.side}>
                          {r.previousSide ? sides[r.previousSide] + ' → ' : ''}
                          {sides[r.side]}
                        </em>
                      </div>
                      <div>
                        <span className={r.s18 ? 'v7-on' : ''}>
                          1.8 <b>{r.passed ? fmt(r.adjusted.v18, 0) : '—'}</b>
                        </span>
                        <span className={r.s19 ? 'v7-on' : ''}>
                          1.9{' '}
                          <b>
                            {fmt(r.adjusted.shape, 0)} / {fmt(r.adjusted.entry, 0)}
                          </b>
                        </span>
                      </div>
                    </button>
                  ))}
                </div>
                {total > 100 && (
                  <div className="v7-pages">
                    <button
                      disabled={!offset || locked}
                      onClick={() => {
                        scroll(offset - 100)
                        select('')
                      }}
                    >
                      <ChevronLeft size={16} />
                    </button>
                    {offset + 1}–{offset + rows.length} / {total}
                    <button
                      disabled={offset + rows.length >= total || locked}
                      onClick={() => {
                        scroll(offset + 100)
                        select('')
                      }}
                    >
                      <ChevronRight size={16} />
                    </button>
                  </div>
                )}
              </aside>
            )}
            {finished ? (
              <div className="v7-blank">
                <CircleCheck size={28} />
                今日 {board?.completed} 张已复核
                <button className="primary" onClick={() => view(3)}>
                  查看学习记录
                </button>
                <button onClick={() => go(0)}>再次复核</button>
              </div>
            ) : symbol ? (
              <StudyCard
                key={pool + selected + page + (fromReport ? 'report' : '')}
                fromReport={fromReport}
                differentSnapshot={fromReport && trade?.revision !== dataset.revision}
                pool={pool}
                day={cutoff}
                symbol={symbol}
                ma={ma}
                active={active}
                red={red}
                tags={info.tags}
                daily={daily}
                blindStart={daily}
                change={step}
                cut={(d) => jump(symbol, d)}
                nextDay={changeDay}
                updated={onUpdate}
                create={(tags) => update((i) => (i ? { ...i, tags } : i))}
                jump={(s) => jump(s, cutoff)}
                showList={() => {
                  collapse(true)
                  if (window.innerWidth < 1090) expand(true)
                }}
                lock={lock}
                previous={pos + offset > 0}
                more={canNext}
                canReveal={cutoff < latest}
                position={offset + pos + 1}
                total={total}
              />
            ) : (
              <div className="v7-blank">
                {loading ? '正在读取本地信号…' : queryError || '本次范围没有符合条件的股票'}
                {!loading && (
                  <button
                    className="v7-ghost"
                    onClick={() => {
                      reset()
                      if (daily || history) setPage(0)
                      filterBy('all')
                      collapse(true)
                      if (window.innerWidth < 1090) expand(true)
                    }}
                  >
                    查看当日所有股票
                  </button>
                )}
              </div>
            )}
          </div>
          <footer className="v7-status">
            <span>
              {daily
                ? '按截止日独立判断，未评分留空'
                : history
                  ? '同股间隔超过 3 个交易日为新一轮'
                  : filter === 'strict'
                    ? '1.9 原始双分均 >80 · 个人分仅作参考'
                    : filter === 'personal'
                      ? '按偏好分变化幅度排序 · 不改变交易信号'
                      : '冻结信号 · 个人分只影响复核排序'}
            </span>
            <span className="v7-evidence">
              {board?.session && !daily && '窗口不足 ' + board.session.missing + ' · '}
              {pool === 'market' ? '历史名录筛选，含 ADR 与 REIT' : '固定名单回放'}
            </span>
            <div className="v7-spacer" />
            <span>← → 翻卡　↑ ↓ 回溯　K 保留　X 剔除　空格 揭晓</span>
          </footer>
        </>
      )}
    </section>
  )
}
