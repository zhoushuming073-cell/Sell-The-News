import { Activity, useEffect, useRef, useState, type ReactNode } from 'react'
import { Loading } from './Loading'
import { ArrowUpRight, CalendarClock, RefreshCw, Search } from 'lucide-react'
import { Plot } from './lab/Plot'
import { api, Link, fmt, date, Time, type Stamp } from './researchShared'
import { MacroLab, Overview, useMacroFilters, type Catalog } from './MacroLab'
import { macroLabel, probability, type MacroHead, type MacroProgress } from './macroShared'
import './macro.css'

type Row = [string, number]
type Snapshot = {
  rows: Row[]
  updated: string
  fetched: number
  failed?: boolean
  url?: string
  seasonal?: string
  reports?: Record<string, [number, number, string]>
}
type Series = Snapshot & Stamp & { code: string; title: string; units: string; frequency: string }
type Release = {
  at: number
  label: string
  group: number
  source: string
  url: string
  codes: string[]
  hits: string[]
}
type Board = {
  catalog: Catalog
  climate?: MacroHead
  macroProgress?: MacroProgress
  snapshots: Record<string, Snapshot>
  events: Release[]
  live: boolean
  pollAt: number
  calendarAt: number
  beat: number
  status: string
}

const delta = (n: number) => (n > 0 ? '+' : '') + fmt(Number(n.toFixed(4)))
const tone = (n: number) => (n > 0 ? 'mx-up' : n < 0 ? 'mx-down' : '')
const clock = (at: number, et = false) =>
  new Date(at * 1000).toLocaleString('zh-CN', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hourCycle: 'h23',
    timeZone: et ? 'America/New_York' : undefined,
  })
function Countdown({ at }: { at: number }) {
  const [now, tick] = useState(() => Date.now())
  useEffect(() => {
    const id = window.setInterval(() => tick(Date.now()), 1000)
    return () => window.clearInterval(id)
  }, [])
  const s = Math.ceil(at - now / 1000)
  const pad = (n: number) => String(Math.floor(n)).padStart(2, '0')
  return (
    <b className="mx-timer">
      {s <= 0
        ? '等待新值'
        : (s >= 86400 ? Math.floor(s / 86400) + ' 天 ' : '') +
          pad((s / 3600) % 24) +
          ':' +
          pad((s / 60) % 60) +
          ':' +
          pad(s % 60)}
    </b>
  )
}

function Calendar({
  board,
  choose,
  filters,
}: {
  board?: Board
  choose: (ev: Release) => void
  filters: ReturnType<typeof useMacroFilters>['overview']
}) {
  const { includeRates, update } = filters
  const now = Date.now() / 1000
  const recent = board?.events.filter((ev) => ev.at <= now) || []
  const future = board?.events.filter((ev) => ev.at > now) || []
  const featured = future.find((ev) => ev.group === 18)
  const list = includeRates
    ? future
    : future.filter((ev) => ev.group !== 18 || ev === featured).slice(0, 5)
  return (
    <section className="mx-panel mx-calendar">
      <div className="rs-row">
        <CalendarClock size={16} />
        <b>发布排期</b>
        <button
          className="rs-end"
          title="切换每日利率排期"
          onClick={() => update({ includeRates: !includeRates })}
        >
          {includeRates ? '精简日历' : '全部排期'}
        </button>
      </div>
      <small>本机时间 · 悬停查看美东时间</small>
      {board && !board.live && (
        <small className="gold"> · {board.calendarAt ? '缓存排期' : '排期待核验'}</small>
      )}
      <div className="mx-agenda">
        {[...list.slice(0, 1), ...recent.slice(-2).reverse(), ...list.slice(1)].map((ev, i) => {
          const due = ev.at <= now,
            first = ev === list[0]
          return (
            <div
              className={first ? 'mx-next' : ''}
              key={ev.at + '-' + i}
              title={'美东 ' + clock(ev.at, true) + ' · ' + ev.codes.join(' / ')}
            >
              <div className="rs-row">
                <time dateTime={new Date(ev.at * 1000).toISOString()}>{clock(ev.at)}</time>
                {first && <Countdown at={ev.at} />}
                {due && (
                  <small className={ev.hits.length === ev.codes.length ? 'rs-ok' : 'gold'}>
                    {ev.hits.length === ev.codes.length
                      ? 'FRED 已更新'
                      : ev.hits.length
                        ? '部分已更新'
                        : '等待新值'}
                  </small>
                )}
              </div>
              <button className="mx-release" onClick={() => choose(ev)}>
                {ev.label}
              </button>
              <div className="rs-row">
                <small>{ev.source}</small>
                <Link url={ev.url} />
              </div>
            </div>
          )
        })}
        {!list.length && <p>{board ? '暂未获取后续排期' : '正在读取排期…'}</p>}
      </div>
      <details>
        <summary>发布时间与数据到达</summary>
        <p>
          监测 CPI、PCE、PPI、零售、就业、初请失业金、GDP、FOMC 和
          H.15。发布时间以来源公告为准，快照或常规时刻可能调整。客户端运行时到点查询 FRED，最初 5 分钟每
          15 秒检查，随后逐步放慢，24 小时内补查。FRED 入库可能延迟，其他预设定期同步。
        </p>
        <small>
          {board?.calendarAt
            ? (board.live ? '排期检查 ' : '沿用缓存 ') + date(board.calendarAt)
            : '等待在线排期'}
        </small>
      </details>
    </section>
  )
}

// A hidden study keeps its last dated result and controls. Activity disconnects
// polling, quote leases and chart observers until the next visit.
function Study({ visible, children }: { visible: boolean; children: ReactNode }) {
  const [visited, visit] = useState(visible)
  useEffect(() => {
    if (visible) visit(true)
  }, [visible])
  if (!visible && !visited) return null
  return (
    <Activity mode={visible ? 'visible' : 'hidden'}>
      <div className="mx">{children}</div>
    </Activity>
  )
}

export default function Macro({
  active,
  publication,
  tab,
  change,
  onStatus,
}: {
  active: boolean
  publication: number
  tab: number
  change: (tab: number) => void
  onStatus: (status: string) => void
}) {
  const filters = useMacroFilters()
  const overview = active && tab === 0
  const [input, edit] = useState('DGS10')
  const [code, select] = useState('DGS10')
  const [years, span] = useState(5)
  const [data, setData] = useState<Series>()
  const [board, setBoard] = useState<Board>()
  const [boardError, setBoardError] = useState(false)
  const [error, fail] = useState('')
  const [busy, wait] = useState(false)
  const [mode, changeMode] = useState<'level' | 'diff'>('level')
  const [more, expand] = useState(false)
  const seq = useRef(0)
  async function load(k: string, refresh = false) {
    k = k.toUpperCase().trim()
    if (!k) return
    const id = ++seq.current
    select(k)
    wait(true)
    fail('')
    try {
      const value = await api<Series>('macro', { series: k, refresh })
      if (id === seq.current) {
        setData(value)
        if (board?.catalog[k])
          setBoard((prev) =>
            prev
              ? {
                  ...prev,
                  snapshots: {
                    ...prev.snapshots,
                    [k]: { ...value, rows: value.rows.slice(-40) },
                  },
                }
              : prev,
          )
      }
    } catch (e) {
      if (id === seq.current) fail(String(e))
    } finally {
      if (id === seq.current) wait(false)
    }
  }
  function choose(k: string) {
    filters.overview.update({ group: undefined, expanded: false })
    change(0)
    edit(k.trim().toUpperCase())
    changeMode('level')
    load(k)
  }
  useEffect(() => {
    if (!active) return
    let done = false,
      timer: number
    async function poll() {
      let delay = 30000
      try {
        const b = await api<Board>('macro_board')
        if (done) return
        setBoard(b)
        setBoardError(false)
        if (
          b.macroProgress?.running ||
          b.events.some(
            (ev) =>
              ev.at < Date.now() / 1000 + 30 &&
              ev.at > Date.now() / 1000 - 600 &&
              ev.hits.length < ev.codes.length,
          )
        )
          delay = 5000
      } catch {
        if (!done) setBoardError(true)
        delay = 15000
      } finally {
        if (!done) timer = window.setTimeout(poll, delay)
      }
    }
    poll()
    return () => {
      done = true
      clearTimeout(timer)
    }
  }, [active])
  useEffect(() => {
    if (active) onStatus(boardError ? '连接中断 · 重试中' : board?.status || '读取监测状态')
  }, [boardError, board?.status, active, onStatus])
  const stamp = board?.snapshots[code]?.fetched
  useEffect(() => {
    if (
      overview &&
      !busy &&
      (!seq.current ||
        (stamp && ((data?.code === code && stamp > data.fetched) || (data?.code !== code && !error))))
    )
      load(code)
  }, [overview, stamp, data?.fetched])
  const studies = [1, 2, 3, 4, 5].map((id) => (
    <Study key={id} visible={active && tab === id}>
      <MacroLab tab={id} {...{ board, filters, code, choose, publication }} />
    </Study>
  ))
  const d = overview && data?.code === code ? data : undefined
  const all = d?.rows || []
  const last = all.at(-1)
  const unit = board?.catalog[code]?.[2] || (d?.units === 'Percent' ? '%' : d?.units || '')
  const isRate = unit === '%'
  const mult = isRate ? 100 : 1
  const shift = (i: number) => (i ? mult * (all[i][1] - all[i - 1][1]) : null)
  const rows = last
    ? all.filter((r) => Date.parse(r[0]) >= Date.parse(last[0]) - years * 365.25 * 86400000)
    : []
  const values = rows.map((r) => r[1])
  const now = last?.[1] ?? 0,
    low = Math.min(...values),
    high = Math.max(...values)
  const lastDiff = shift(Math.max(0, all.length - 1))
  const unitOfChange = isRate ? ' bp' : unit ? ' ' + unit : ''
  return (
    <>
      {studies}
      {overview && (
        <div className="mx">
          {board?.climate && (
            <button
              type="button"
              className="mx-climate-link"
              onClick={() => {
                filters.environment.update({ asof: '', draft: '' })
                change(4)
              }}
            >
              <strong>宏观环境</strong>
              <span>{board.climate.stale ? '待核实' : board.climate.label}</span>
              <small>
                {board.climate.period?.slice(0, 7)} 收缩概率 {probability(board.climate.probability)}
              </small>
              <span>{macroLabel(board.climate, 'prices')}</span>
              <span>{macroLabel(board.climate, 'finance')}</span>
              <small className="rs-end">
                查看依据 <ArrowUpRight size={14} />
              </small>
            </button>
          )}
          <Overview filters={filters.overview} {...{ board, code, choose }}>
            <form
              className="rs-row mx-form"
              onSubmit={(e) => {
                e.preventDefault()
                choose(input)
              }}
            >
              <input
                aria-label="FRED 序列代码"
                value={input}
                onChange={(e) => edit(e.target.value.toUpperCase())}
                placeholder="输入 FRED 序列代码"
              />
              <button title="查询 FRED" aria-label="查询 FRED" disabled={busy || !input.trim()}>
                <Search size={14} />
              </button>
              <button
                type="button"
                aria-label="刷新序列"
                title="刷新序列"
                disabled={busy || !input.trim()}
                onClick={() => load(input, true)}
              >
                <RefreshCw size={14} />
              </button>
            </form>
          </Overview>
          <div className="mx-main">
            <div>
              {error && <div className="rs-error">{error}</div>}
              {d && last ? (
                <>
                  <section className="mx-panel mx-series">
                    <div className="rs-row">
                      <b>
                        {d.code === 'PAYEMS' ? '非农就业总量' : board?.catalog[d.code]?.[1] || d.code}
                      </b>
                      <span className="mx-id">
                        {d.code}
                        {board?.catalog[d.code]?.[3] &&
                          board.catalog[d.code][3] !== 'level' &&
                          ' · 原始序列'}
                      </span>
                      <div className="rs-end rs-row">
                        <Link url={d.url || 'https://fred.stlouisfed.org/series/' + d.code} />
                      </div>
                    </div>

                    <div className="rs-row mx-stat">
                      <strong>
                        {fmt(now)}
                        {unit && <small>{unit}</small>}
                      </strong>
                      {lastDiff != null && (
                        <span className={tone(lastDiff)}>
                          较前值 {delta(lastDiff)}
                          {unitOfChange}
                        </span>
                      )}
                      <small className="rs-end">观测日 {last[0]}</small>
                    </div>
                    {d.stale && <small className="gold">刷新失败，沿用缓存</small>}
                    <div className="rs-row mx-tools">
                      <button
                        className={mode === 'level' ? 'selected' : ''}
                        onClick={() => changeMode('level')}
                      >
                        原值
                      </button>
                      <button
                        className={mode === 'diff' ? 'selected' : ''}
                        onClick={() => changeMode('diff')}
                      >
                        变化{isRate ? ' · bp' : ''}
                      </button>
                      <div className="rs-end mx-switch">
                        {[1, 3, 5, 10].map((y) => (
                          <button
                            key={y}
                            className={years === y ? 'selected' : ''}
                            onClick={() => span(y)}
                          >
                            {y} 年
                          </button>
                        ))}
                      </div>
                    </div>
                    <Plot
                      dates={rows.map((r) => r[0])}
                      lines={
                        mode === 'level'
                          ? [{ name: d.code, data: values, color: '#83d5b5' }]
                          : [
                              {
                                name: '较前值' + unitOfChange,
                                data: rows.map((_, i) => shift(i + all.length - rows.length)),
                                color: '#53d6b6',
                                type: 'bar',
                              },
                            ]
                      }
                    />
                    <div className="mx-range">
                      <span>原值低点 {fmt(low)}</span>
                      <div>
                        <i
                          style={{
                            left: (high === low ? 50 : (100 * (now - low)) / (high - low)) + '%',
                          }}
                        />
                      </div>
                      <span>高点 {fmt(high)}</span>
                    </div>
                    <div className="mx-meta">
                      <small>
                        {d.title} · {d.units} · {d.frequency}
                        {d.seasonal ? ' · ' + d.seasonal : ''}
                      </small>
                    </div>
                    <div className="rs-row">
                      <small>
                        {d.url ? 'ISM 公告' : 'FRED 更新'} {d.updated}
                      </small>
                      <div className="rs-end">
                        <Time data={d} />
                      </div>
                    </div>
                  </section>
                  <section className="mx-panel mx-history">
                    <div className="rs-row">
                      <b>历史观测</b>
                      <small>{d.url ? 'ISM 公告值' : '最新可用版本'}</small>
                      <button className="rs-end" onClick={() => expand(!more)}>
                        {more ? '收起' : '更多记录'}
                      </button>
                    </div>
                    <table>
                      <thead>
                        <tr>
                          <th>观测日</th>
                          <th>数值</th>
                          <th>前值</th>
                          <th>变化{isRate ? ' (bp)' : ''}</th>
                        </tr>
                      </thead>
                      <tbody>
                        {all
                          .slice(more ? -24 : -6)
                          .reverse()
                          .map(([day, value], j) => {
                            const i = all.length - 1 - j,
                              diff = shift(i)
                            return (
                              <tr key={day}>
                                <td>
                                  {day} {d.reports?.[day] && <Link url={d.reports[day][2]} />}
                                </td>
                                <td>{fmt(value)}</td>
                                <td>{fmt(all[i - 1]?.[1] ?? null)}</td>
                                <td className={tone(diff ?? 0)}>{diff == null ? '—' : delta(diff)}</td>
                              </tr>
                            )
                          })}
                      </tbody>
                    </table>
                  </section>
                </>
              ) : busy || !seq.current ? (
                <div className="mx-panel">
                  <Loading label={'读取 ' + code + ' · FRED 历史序列'} variant="chart" />
                </div>
              ) : (
                !error && <p>该序列暂无可用观测。</p>
              )}
            </div>
            <Calendar
              filters={filters.overview}
              board={board}
              choose={(ev) => {
                if (ev.group === 18) {
                  change(2)
                  return
                }
                filters.events.update({ key: ev.group + '/' + ev.at })
                change(1)
              }}
            />
          </div>
        </div>
      )}
    </>
  )
}
