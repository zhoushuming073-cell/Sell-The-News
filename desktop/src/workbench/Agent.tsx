import { Loading } from '../Loading'
import { useEffect, useState, useRef, type ReactNode } from 'react'
import { Activity, ChevronRight, RefreshCw, Sparkles } from 'lucide-react'
import { messageOf } from '../platform/command'
import { api, Link, date, RetainedView } from '../researchShared'
import { StudyPanel } from './Observation'
import Review from './Review'
import type { ResearchPageFor } from '../navigation'

const names = {
  news: '新闻',
  fund: '基本面',
  valuation: '估值',
  macro: '宏观',
  market: '量价',
  industry: '行业',
}
const windows = { short: '短期', medium: '中期', long: '长期' }
type Period = keyof typeof windows
type Key = keyof typeof names
const periods = Object.keys(windows) as Period[]
const keys = Object.keys(names) as Key[]
type Score = { value: number | null; coverage: number; parts: Partial<Record<Key, number>> }
type Row = {
  symbol: string
  at: string
  ratings: Record<Period, Score> & { overall: number | null }
  delta: number | null
  flags: string[]
  change: string
  missing: Key[]
}
type Snapshot = Row & {
  report?: Detail['report']
  id: number
  day: string | null
  price: number | null
  positive: Key[]
  negative: Key[]
  weights?: Record<Period, number[]>
  version: string
  factors: Record<
    Key,
    {
      score: number | null
      available: string | null
      confidence: number
      detail: string
      links?: string[]
      context?: Record<string, string>
    }
  >
  events: { headline: string; published: string; source: string; score: number }[]
}
type Board = {
  rows: Row[]
  enabled: boolean
  checked?: string
  last?: { at: string; updates: string[]; failures: string[] }
  issue: string
  worker: string
  pending: number
  reviews: number
  automatic: boolean
  learnOn: boolean
  calls: number
  settled: number
  aiOn: boolean
  secOn: boolean
  weights: Record<Period, number[]>
}
type Detail = {
  snapshot: Snapshot | null
  history: { id: number; at: string; value: number | null; change: string; reviewed: boolean }[]
  memo: { text: string; at: string | null }
  report?: { model: string; at: string; thesis: string; risk: string; verify: string; sources: string[] }
  sec?: { at: string; status: string }
}
const request = <T,>(action: string, params: object = {}) =>
  api<T>('integrated', { op: 'agent', action, ...params })
const signed = (n: number | null | undefined) => (n == null ? '—' : (n > 0 ? '+' : '') + n.toFixed(1))
const stamp = (at: string) =>
  new Date(at).toLocaleString('sv-SE', { timeZone: 'America/New_York' }).slice(5, 16)
const tone = (n?: number | null, center = 50) =>
  n == null ? 'blank' : n > center ? 'up' : n < center ? 'down' : 'flat'
function Point({ v }: { v?: number | null }) {
  return (
    <span className="ag-point" data-tone={tone(v)}>
      {v == null ? '—' : v.toFixed(1)}
    </span>
  )
}
function bands(x: Row) {
  return (
    <div className="ag-bands">
      {periods.map((k) => (
        <div key={k}>
          <small>
            {windows[k]} · {{ short: '1–5 日', medium: '1–3 月', long: '6–12 月' }[k]}
          </small>
          <Point v={x.ratings[k].value} />
          <small>覆盖 {x.ratings[k].coverage}%</small>
        </div>
      ))}
    </div>
  )
}
function Table({
  board,
  loading,
  choices,
  choose,
}: {
  board?: Board
  loading: boolean
  choices: string[]
  choose: (sym: string) => void
}) {
  const [filter, set] = useState(''),
    [sort, order] = useState('自选顺序')
  const score = (x: Row) =>
    sort === '变动幅度'
      ? Math.abs(x.delta || 0)
      : sort === '综合'
        ? x.ratings?.overall
        : sort === '短期'
          ? x.ratings?.short.value
          : sort === '中期'
            ? x.ratings?.medium.value
            : x.ratings?.long.value
  // The saved watchlist is already available, even when rating snapshots are not.
  const bySymbol = new Map(board?.rows.map((row) => [row.symbol, row]))
  const rows = choices.filter((symbol) => symbol.includes(filter.toUpperCase().trim()))
  function rank(symbol: string) {
    const row = bySymbol.get(symbol)
    return row ? (score(row) ?? -1) : -1
  }
  if (sort !== '自选顺序') rows.sort((a, b) => rank(b) - rank(a))
  const ready = board?.rows.filter((x) => periods.every((k) => x.ratings?.[k].value != null)).length
  return (
    <>
      <div className="ag-kpis">
        {[
          ['自选个股', choices.length],
          ['三周期齐备', ready ?? '—'],
          ['信号分歧', board?.rows.filter((r) => r.flags?.includes('信号分歧')).length ?? '—'],
          ['当前快照已研判', board?.reviews ?? '—'],
        ].map(([k, v]) => (
          <div key={k}>
            <small>{k}</small>
            <b>{v}</b>
          </div>
        ))}
      </div>
      <div className="rs-row">
        <input
          value={filter}
          onChange={(e) => set(e.target.value)}
          placeholder="筛选自选代码"
          aria-label="筛选代码"
        />
        <select value={sort} onChange={(e) => order(e.target.value)} aria-label="排序">
          {['自选顺序', '综合', '短期', '中期', '长期', '变动幅度'].map((k) => (
            <option key={k}>{k}</option>
          ))}
        </select>
        <small className="rs-end">0–100 分 · 50 为中性 · 低覆盖留空</small>
      </div>
      <div className="ag-table">
        <table>
          <thead>
            <tr>
              {[
                '个股',
                '综合',
                '变化',
                '短期',
                '中期',
                '长期',
                '中期覆盖',
                '信号与变化',
                '快照 · ET',
              ].map((t) => (
                <th key={t}>{t}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((symbol) => {
              const x = bySymbol.get(symbol)
              return (
                <tr key={symbol} onClick={() => choose(symbol)}>
                  <td>
                    <button>
                      <b>{symbol}</b>
                      <ChevronRight size={12} />
                    </button>
                  </td>
                  {loading ? (
                    Array.from({ length: 8 }, (_, column) => (
                      <td key={column} aria-hidden="true">
                        <i className="ag-pending-cell" />
                      </td>
                    ))
                  ) : !x?.ratings ? (
                    <td colSpan={8}>{x ? '等待建档' : '—'}</td>
                  ) : (
                    <>
                      <td>
                        <Point v={x.ratings.overall} />
                      </td>
                      <td data-tone={tone(x.delta, 0)}>{signed(x.delta)}</td>
                      {periods.map((k) => (
                        <td key={k} title={'证据覆盖 ' + x.ratings[k].coverage + '%'}>
                          <Point v={x.ratings[k].value} />
                        </td>
                      ))}
                      <td>
                        <div className="ag-cover">
                          <i>
                            <i style={{ width: x.ratings.medium.coverage + '%' }} />
                          </i>
                          {x.ratings.medium.coverage}%
                        </div>
                      </td>
                      <td className="ag-change" title={x.change}>
                        {x.flags[0] || x.change}
                      </td>
                      <td>
                        <small>{stamp(x.at)}</small>
                      </td>
                    </>
                  )}
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
      {!rows.length && (
        <p>{filter ? '没有匹配的代码。' : '请在行情页添加自选个股。SPY、QQQ 仅作基准。'}</p>
      )}
      <p className="ag-caption">
        点击个股查看归因。变化相对上一份不同的快照。短期看 1–5 个交易日，中期看 1–3 个月，长期看 6–12
        个月。评分为实验性证据汇总，不代表收益概率。
      </p>
    </>
  )
}
type NoteSave = { pending?: boolean; memo?: Detail['memo']; error?: string }

function ResearchFile({
  symbol,
  board,
  revision,
  active,
  picker,
  notes,
  save,
  persist,
  ask,
  notify,
}: {
  symbol: string
  board?: Board
  revision: string
  active: boolean
  picker: ReactNode
  notes: Map<string, string>
  save?: NoteSave
  persist: (text: string) => void
  ask: (text: string) => void
  notify: () => void
}) {
  const [data, set] = useState<Detail>(),
    [past, replay] = useState<Snapshot>(),
    [period, focus] = useState<Period>('medium')
  const [draft, edit] = useState(notes.get(symbol)),
    [busy, wait] = useState(''),
    [error, fail] = useState('')
  const seq = useRef(0)
  async function load(action: string, params: object = {}) {
    const id = ++seq.current
    wait(action)
    fail('')
    try {
      if (action === 'history') {
        const snap = await request<Snapshot>(action, { symbol, ...params })
        if (id === seq.current) replay(snap)
      } else {
        const d = await request<Detail>(action, { symbol, ...params })
        if (id !== seq.current) return
        set(d)
        if (action !== 'detail') notify()
      }
    } catch (e) {
      if (id === seq.current) fail(messageOf(e))
    } finally {
      if (id === seq.current) wait('')
    }
  }
  const row = board?.rows.find((r) => r.symbol === symbol)
  useEffect(() => {
    if (!active || (busy && busy !== 'detail')) return
    void load('detail')
  }, [active, revision])
  // A save may finish after this ticker has been reopened with an older snapshot.
  useEffect(() => edit(notes.get(symbol)), [notes, symbol, save?.memo])
  const newer =
    save?.memo &&
    (!data?.memo.at ||
      (save.memo.at ?? '') > data.memo.at ||
      (save.memo.at === data.memo.at && save.memo.text !== data.memo.text))
      ? save.memo
      : undefined
  const memo = newer ?? data?.memo
  const text = draft ?? memo?.text ?? ''
  const x = past || data?.snapshot
  const weights = x?.weights ?? board?.weights
  const report = past ? past.report : newer ? undefined : data?.report
  const labels = (list: Key[]) => list.map((k) => names[k]).join('、') || '暂无'
  return (
    <>
      <div className="rs-row">
        {picker}
        {x && (
          <small>
            {x.day && x.price != null ? x.day + ' 拆股调整收盘 $' + x.price.toFixed(2) : '行情待核实'}
          </small>
        )}
        <div className="rs-end" />
        {past ? (
          <button className="primary" onClick={() => replay(undefined)}>
            返回最新
          </button>
        ) : (
          <button disabled={!!busy} onClick={() => load('detail')}>
            {error && !data ? '重试' : '刷新快照'}
          </button>
        )}
      </div>
      {error && (
        <p className="rs-error" role="alert">
          {symbol} · {error}
        </p>
      )}
      {!x ? (
        !data ? (
          <>
            {row?.ratings && (
              <div className="ag-summary">
                <div>
                  <small>自选总览 · {stamp(row.at)} ET</small>
                  <div>
                    <Point v={row.ratings.overall} />
                  </div>
                </div>
                {bands(row)}
              </div>
            )}
            {!error && <Loading label={symbol + ' · 正在读取研究档案…'} />}
          </>
        ) : (
          <p>{symbol} 尚无研究快照。可在「自选总览」刷新评级。</p>
        )
      ) : (
        <>
          <div className="ag-summary">
            <div>
              <small>
                {past ? '历史快照' : '综合评分'} · {stamp(x.at)} ET
              </small>
              <div>
                <Point v={x.ratings.overall} />{' '}
                <span data-tone={tone(x.delta, 0)}>{signed(x.delta)}</span>
              </div>
            </div>
            {bands(x)}
          </div>
          <div className="ag-line">
            <b>{x.flags.join(' · ') || '证据概览'}</b>　中期贡献变化　{x.change}
          </div>
          <section className="ag-panel">
            <div className="rs-row">
              <b>证据与反证</b>
              <span className="rs-end" />
              {!past && (
                <button
                  className="primary"
                  disabled={!!busy || save?.pending}
                  onClick={() => load('explain', { id: x.id })}
                >
                  <Sparkles size={14} />
                  {busy === 'explain' ? '研判中…' : '模型研判'}
                </button>
              )}
              <button
                onClick={() =>
                  ask(
                    JSON.stringify(
                      {
                        代码: symbol,
                        时点: x.at,
                        各周期评分: x.ratings,
                        因子证据: x.factors,
                        新闻: x.events,
                        ...(!past ? { 研究笔记: memo?.text } : {}),
                        本次变化: x.change,
                        研判: report,
                      },
                      null,
                      2,
                    ),
                  )
                }
              >
                带入材料分析
              </button>
            </div>
            <div className="ag-sides">
              <div>
                <small>正向证据</small>
                <b data-tone="up">{labels(x.positive)}</b>
              </div>
              <div>
                <small>负向证据</small>
                <b data-tone="down">{labels(x.negative)}</b>
              </div>
              <div>
                <small>数据缺口</small>
                <b>{labels(x.missing)}</b>
              </div>
            </div>
            {report ? (
              <>
                <p>
                  <b>主要判断　</b>
                  {report.thesis}
                </p>
                <p>
                  <b>反证或缺口　</b>
                  {report.risk}
                </p>
                <p>
                  <b>持续跟踪　</b>
                  {report.verify}
                </p>
                <small>
                  {report.model} · {stamp(report.at)} ET · 引用 {report.sources.join('、')} ·
                  模型选取证据与跟踪问题，数值来自快照
                </small>
              </>
            ) : (
              <small>
                {past
                  ? '该历史快照没有保存模型研判。'
                  : '当前快照尚无模型解释。可手动研判，或在「模型管理 → 运行中心」查看任务。'}
              </small>
            )}
          </section>
          <section className="ag-panel">
            <div className="rs-row">
              <b>六因子归因</b>
              <div className="rs-end" />
              {periods.map((k) => (
                <button key={k} className={period === k ? 'selected' : ''} onClick={() => focus(k)}>
                  {windows[k]}
                </button>
              ))}
            </div>
            {keys.map((k, i) => {
              const f = x.factors[k],
                part = x.ratings[period].parts[k]
              return (
                <div className="ag-factor" key={k}>
                  <div>
                    <b>{names[k]}</b>
                    <small>权重 {weights ? Number(weights[period][i].toFixed(2)) + '%' : '—'}</small>
                  </div>
                  <div>
                    <b data-tone={tone(part, 0)}>{signed(part)} 分</b>
                    <small>有效度 {(100 * f.confidence).toFixed(0)}%</small>
                  </div>
                  <div>
                    {f.detail}{' '}
                    {f.links?.map((url) => (
                      <Link url={url} key={url} />
                    ))}
                    <small>
                      {f.available && '可用 ' + stamp(f.available) + ' ET'}{' '}
                      {f.context &&
                        Object.entries(f.context)
                          .map(([a, b]) => a + ' ' + b)
                          .join(' · ')}
                    </small>
                  </div>
                </div>
              )
            })}
            <small>
              版本 {x.version} · 分项贡献为相对 50 分的增减。每周期至少两项因子且有效覆盖不低于
              25%。综合按短、中、长 1∶2∶1 汇总，任一周期缺失则留空。
            </small>
          </section>
          <section className="ag-panel">
            <b>新闻依据 · 最近五条</b>
            {x.events.map((ev, i) => (
              <p key={i}>
                <span data-tone={tone(ev.score, 0)}>{signed(ev.score)}</span>　{ev.headline}{' '}
                <Link url={ev.source} />
                <small>　{stamp(ev.published)} ET</small>
              </p>
            ))}
            {!x.events.length && <p>暂无 72 小时内可评分的新闻。</p>}
          </section>
        </>
      )}
      {data && memo && (
        <section className="ag-panel">
          <div className="rs-row">
            <b>研究笔记与评分快照</b>
          </div>
          {!past && (
            <>
              <textarea
                aria-label="公司研究笔记"
                placeholder="核心假设、失效条件、待验证事项… 保存后仅用于本机研判。"
                rows={3}
                value={text}
                maxLength={1500}
                onChange={(e) => {
                  const next = e.target.value
                  const revert = !save?.pending && next === memo.text
                  edit(revert ? undefined : next)
                  if (revert) notes.delete(symbol)
                  else notes.set(symbol, next)
                }}
              />
              <div className="rs-row">
                <small role="status">
                  {save?.pending
                    ? '正在保存笔记…'
                    : text !== memo.text
                      ? '未保存 · 仅在本次运行中保留'
                      : memo.at
                        ? '笔记更新 ' + date(memo.at)
                        : '笔记独立保存，不计入评分。'}
                </small>
                <button
                  className="rs-end"
                  disabled={!!busy || save?.pending || text === memo.text}
                  onClick={() => persist(text)}
                >
                  保存笔记
                </button>
              </div>
              {save?.error && text !== memo.text && (
                <p role="alert" className="rs-error">
                  {save.error}
                </p>
              )}
            </>
          )}
          <small>{data.sec && 'SEC · ' + data.sec.status + ' · ' + stamp(data.sec.at) + ' ET'}</small>
          <div className="ag-history">
            {data.history.map((h) => (
              <button
                key={h.id}
                disabled={!!busy}
                className={past?.id === h.id ? 'selected' : ''}
                onClick={() =>
                  h.id === data.snapshot?.id ? replay(undefined) : load('history', { id: h.id })
                }
              >
                <small>{stamp(h.at)} ET</small>
                <Point v={h.value} />
                {h.reviewed && '模型 · '}
                {h.change}
              </button>
            ))}
          </div>
        </section>
      )}
    </>
  )
}

export type AgentTarget = { panel: 'file'; symbol: string } | { panel: 'health' }
type TrackingPage = ResearchPageFor<'tracking'>
export default function Agent({
  page,
  go,
  onIntel,
  symbol,
  onSymbol,
  watch,
  active,
  draft,
}: {
  page?: TrackingPage
  go: (page: TrackingPage) => void
  symbol: string
  onSymbol: (symbol: string) => void
  watch: string[]
  active: boolean
  draft: (context: string, symbol: string) => void
  onIntel: (symbol: string) => void
}) {
  const notes = useRef(new Map<string, string>())
  const [saves, setSaves] = useState<Record<string, NoteSave>>({})
  async function persist(ticker: string, text: string) {
    if (saves[ticker]?.pending) return
    function mark(change: NoteSave) {
      setSaves((prev) => ({ ...prev, [ticker]: { ...prev[ticker], ...change } }))
    }
    mark({ pending: true, error: undefined })
    try {
      const { memo } = await request<Detail>('memo', { symbol: ticker, text })
      // Returned text is trimmed. Only discard the exact draft that was submitted.
      if (notes.current.get(ticker) === text) notes.current.delete(ticker)
      mark({ pending: false, memo })
      void read()
    } catch (e) {
      mark({ pending: false, error: messageOf(e) })
    }
  }
  // The first board supplies fallback weights, not a reason to restart in-flight detail reads.
  const [{ data, first }, set] = useState<{ data?: Board; first?: Board }>({}),
    [error, fail] = useState(''),
    [readError, setReadError] = useState(''),
    [reading, setReading] = useState(false),
    [busy, wait] = useState(false)
  const seq = useRef(0)
  const watching = useRef(false)
  async function read() {
    if (!watching.current) return
    const n = ++seq.current
    setReading(true)
    try {
      const result = await request<Board>('board')
      if (n === seq.current) {
        set((previous) => ({ data: result, first: previous.first ?? result }))
        setReadError('')
      }
    } catch (e) {
      if (n === seq.current) setReadError(messageOf(e))
    } finally {
      if (n === seq.current) setReading(false)
    }
  }
  async function change(name?: string, value?: boolean) {
    wait(true)
    fail('')
    try {
      await request(name ? 'setting' : 'refresh', name ? { name, value } : {})
      if (name === 'learnOn' && data?.enabled) await request('refresh')
      await read()
    } catch (e) {
      fail(messageOf(e))
    } finally {
      wait(false)
    }
  }
  useEffect(() => {
    if (!active) return
    watching.current = true
    let closed = false
    let timer: number
    async function poll() {
      await read()
      if (!closed) timer = window.setTimeout(poll, 15000)
    }
    void poll()
    return () => {
      closed = true
      watching.current = false
      clearTimeout(timer)
      seq.current += 1
    }
  }, [active, watch.join()])
  const choices = watch.filter((s) => s !== 'SPY' && s !== 'QQQ')
  const chosen = choices.includes(symbol) ? symbol : ''
  function revision(select: (b: Board) => string) {
    if (!data || !first) return ''
    const value = select(data)
    return value === select(first) ? '' : value
  }
  const awaiting = chosen && data && !data.rows.some((row) => row.symbol === chosen)
  const overview = page === '自选总览'
  const selected = page === '个股评分'
  const settings = page === '跟踪设置'
  const live =
    !readError && data?.enabled && data?.checked && Date.now() - Date.parse(data.checked) < 180000
  return (
    <div className="ag">
      {(overview || settings) && (
        <div className="rs-row ag-toolbar">
          <small className="ag-state" data-tone={live ? 'up' : 'flat'}>
            <Activity size={14} />
            {readError
              ? '读取失败'
              : !data
                ? '读取自选记录中'
                : !data.enabled
                  ? '已暂停'
                  : live
                    ? '持续监测'
                    : '等待调度'}
          </small>
          <div className="rs-end" />
          <small>{data?.checked && '检查于 ' + stamp(data.checked) + ' ET'}</small>
          <button
            title="立即重新检查全部自选个股"
            disabled={busy || !!readError}
            onClick={() => change()}
          >
            <RefreshCw size={14} />
            {busy ? '处理中…' : '刷新评级'}
          </button>
        </div>
      )}
      {readError && (
        <div className="rs-row rs-error" role="alert">
          <span>
            {data ? '显示上次读取的自选记录' : '无法读取自选记录'} · {readError}
          </span>
          <button className="rs-end" disabled={reading} onClick={read}>
            {reading ? '读取中…' : '重试'}
          </button>
        </div>
      )}
      {(error || data?.issue) && (
        <div role="alert" className="rs-error">
          {error || data?.issue}
        </div>
      )}
      {!data && !readError && settings && <Loading label="正在读取跟踪设置…" variant="page" />}
      {awaiting && !overview && !settings && !readError && (
        <div className="rs-row" role="status">
          {reading ? '正在同步 ' + chosen + ' 的自选记录…' : chosen + ' 尚未出现在最新自选记录中。'}
          {!reading && <button onClick={read}>重新读取</button>}
        </div>
      )}
      <RetainedView visible={overview}>
        <Table
          loading={!data && !readError}
          choices={choices}
          board={data && { ...data, rows: data.rows.filter((row) => choices.includes(row.symbol)) }}
          choose={(s) => {
            onSymbol(s)
            go('个股评分')
          }}
        />
      </RetainedView>
      <RetainedView visible={selected}>
        {chosen ? (
          <ResearchFile
            key={chosen}
            symbol={chosen}
            board={data}
            revision={revision((b) =>
              JSON.stringify([b.rows.find((r) => r.symbol === chosen)?.at, b.reviews]),
            )}
            active={active && selected}
            notify={read}
            notes={notes.current}
            save={saves[chosen]}
            persist={(text) => persist(chosen, text)}
            picker={
              <>
                <select
                  aria-label="选择研究公司"
                  value={chosen}
                  onChange={(e) => onSymbol(e.target.value)}
                >
                  {choices.map((s) => (
                    <option key={s}>{s}</option>
                  ))}
                </select>
                <button onClick={() => onIntel(chosen)}>个股记忆</button>
              </>
            }
            ask={(text) => draft(text, chosen)}
          />
        ) : (
          <p>请在行情页添加自选个股，SPY 与 QQQ 仅用作基准。</p>
        )}
      </RetainedView>
      <RetainedView visible={page === '波段研究'}>
        <div className="rv">
          <StudyPanel
            active={active && page === '波段研究'}
            symbol={chosen}
            symbols={choices}
            choose={onSymbol}
            revision={revision((b) => JSON.stringify(b.last?.at ?? null))}
          />
        </div>
      </RetainedView>
      <RetainedView visible={page === '预测复盘'}>
        <Review
          active={active && page === '预测复盘'}
          symbol={chosen}
          symbols={choices}
          choose={onSymbol}
          revision={revision((b) => [b.last?.at, b.learnOn, b.calls, b.settled].join())}
        />
      </RetainedView>
      {settings && data && (
        <>
          <section className="ag-panel">
            <h3>本机调度</h3>
            {(
              [
                [
                  'enabled',
                  '自选股动态评价',
                  '客户端运行时每分钟检查，新数据触发重算。每 15 分钟更新时效。',
                ],
                ['learnOn', '逐股动态权重', '下一轮重算生效。关闭后使用固定权重，仍记录并复盘预测。'],
                ['secOn', '分批同步 SEC', '先补缺失的申报，再检查超过一天未更新的公司。'],
                [
                  'aiOn',
                  '自动研判',
                  '优先处理变化大、证据充分的公司。同一股票自动请求间隔至少 6 小时。',
                ],
              ] as const
            ).map(([key, label, hint]) => (
              <div key={key} className="ag-job">
                <div>
                  <b>{label}</b>
                  <small>{hint}</small>
                </div>
                <button
                  disabled={busy || !!readError}
                  aria-label={label}
                  aria-pressed={data[key]}
                  className={data[key] ? 'selected' : ''}
                  onClick={() => change(key, !data[key])}
                >
                  {data[key] ? '已开启' : '已关闭'}
                </button>
              </div>
            ))}
            <p>
              {data.enabled ? data.worker : '已暂停自动任务，进行中的任务可能仍会完成。'} · SEC 待检查{' '}
              {data.pending} 家
            </p>
            {!data.automatic && <p>新闻自动解读已关闭，自动研判随之暂停。</p>}
            <small>
              自动研判复用新闻的本地模型队列。暂停新闻采集、模型忙碌、低电量或内存压力过高时延后。手动问答和定量计算独立可用。
            </small>
          </section>
          <section className="ag-panel">
            <b>上轮计算</b>
            <p>
              累计锁定 {data.calls} 条研究预测 · 已结算 {data.settled} 条　
            </p>
            <p>
              {data.last
                ? stamp(data.last.at) +
                  ' ET · 新增快照 ' +
                  data.last.updates.length +
                  ' 家 · 失败 ' +
                  data.last.failures.length +
                  ' 家'
                : '等待首次计算'}
            </p>
            {!!data.last?.updates.length && <small>{data.last.updates.join(' · ')}</small>}
            {!!data.last?.failures.length && (
              <p className="rs-error">未能更新 {data.last.failures.join('、')}</p>
            )}
          </section>
          <section className="ag-panel">
            <b>基准权重 · 实验参数</b>
            <div className="ag-table">
              <table>
                <thead>
                  <tr>
                    <th>周期</th>
                    {keys.map((k) => (
                      <th key={k}>{names[k]}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {periods.map((k) => (
                    <tr key={k}>
                      <td>{windows[k]}</td>
                      {data.weights[k].map((w, i) => (
                        <td key={i}>{w}%</td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <p>
              因子贡献 = 50 × 权重 × 有效度 ×
              方向分。覆盖率为有效权重之和，缺少数据时不把权重转给其他因子。自选评价与「量化研究」的单日信号分别存档，只有手动锁定才会写入单日预测。
            </p>
          </section>
        </>
      )}
    </div>
  )
}
