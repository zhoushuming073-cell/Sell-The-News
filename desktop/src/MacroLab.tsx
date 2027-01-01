import { lazy, Suspense, useState, useReducer, useEffect, useRef, type ReactNode } from 'react'
import { Loading } from './Loading'
import { api, date, fmt, Link } from './researchShared'
import { Plot } from './lab/Plot'

import type { MacroHead, MacroProgress } from './macroShared'
const Environment = lazy(() => import('./MacroEnvironment'))
const groups = [
  '通胀',
  '就业',
  '经济增长',
  '货币政策',
  '金融与流动性',
  '住房与订单',
  '信贷与债券',
  '汇率与能源',
  '财政',
  '全球与供应链',
  '政策风险与杠杆',
  '居民消费与债务',
]
const leaders = ['CPIAUCSL', 'PAYEMS', 'A191RL1Q225SBEA', 'DFEDTARU', 'NFCI']
type N = number | null
type Row = [string, number]
type Names = Record<string, string>
type Snapshot = { rows: Row[]; updated: string; fetched: number; failed?: boolean }
export type Catalog = Record<string, [number, string, string, string]>
type Board = {
  snapshots: Record<string, Snapshot>
  climate?: MacroHead
  macroProgress?: MacroProgress
  catalog: Catalog
  calendarAt: number
  pollAt: number
}
type Props = { board?: Board; code: string; choose: (k: string) => void }
function useFilters<T extends object>(initial: T) {
  const [value, update] = useReducer((value: T, patch: Partial<T>) => ({ ...value, ...patch }), initial)
  return { ...value, update }
}

// Keep only controls in the parent. Each chart and its data request lives on the visible page.
export function useMacroFilters() {
  return {
    overview: useFilters({
      group: undefined as number | undefined,
      expanded: false,
      includeRates: false,
    }),
    events: useFilters({ key: '', group: '-1', months: 12, ticker: 'SPY', h: '1' }),
    rates: useFilters({ end: '', offset: '1', line: '7', months: 12 }),
    vintage: useFilters({ series: '', asof: '', months: 36, ob: '' }),
    environment: useFilters({ asof: '', draft: '', topic: 'cycle' }),
    cycle: useFilters({ months: 36, snap: '', what: 'both' }),
    markets: useFilters({ n: 12, months: 36, factor: 'INDPRO', ticker: 'SPY', mode: 'rolling' }),
  }
}
type Filters = ReturnType<typeof useMacroFilters>
type Page<K extends keyof Filters> = { filters: Filters[K] }
type Sources = Record<string, { fetched: number; stale?: boolean } | null>
type Assets = {
  assets: Names
  market: null | { start: string; end: string; ingested: string }
  sources: Sources
}
const num = (x?: N, d = 2) => (x == null ? '—' : x.toLocaleString('zh-CN', { maximumFractionDigits: d }))
const signed = (x?: N, d = 2) => (x == null ? '—' : (x > 0 ? '+' : '') + num(x, d))
const cls = (x?: N) => (!x ? '' : x > 0 ? 'mx-up' : 'mx-down')
const move = (x?: N) => <span className={cls(x)}>{signed(x)}</span>
const minus = (a?: N, b?: N) => (a == null || b == null ? null : a - b)
const et = (at: number) =>
  new Date(at * 1000).toLocaleString('sv-SE', { timeZone: 'America/New_York' }).slice(0, 16)
const today = () => et(Date.now() / 1000).slice(0, 10)
const since = (end: string, m: number) => {
  const t = new Date(end + 'T00:00:00Z'),
    day = t.getUTCDate()
  t.setUTCDate(1)
  t.setUTCMonth(t.getUTCMonth() - m)
  const cap = new Date(t)
  cap.setUTCMonth(cap.getUTCMonth() + 1)
  cap.setUTCDate(0)
  t.setUTCDate(Math.min(day, cap.getUTCDate()))
  return t.toISOString().slice(0, 10)
}
function Table({ names, children }: { names: string[]; children: ReactNode }) {
  return (
    <div className="mx-grid">
      <table>
        <thead>
          <tr>
            {names.map((n, i) => (
              <th key={i}>{n}</th>
            ))}
          </tr>
        </thead>
        <tbody>{children}</tbody>
      </table>
    </div>
  )
}
function Pick({
  names,
  value,
  on,
  label,
}: {
  names: Names
  value: string
  on: (s: string) => void
  label: string
}) {
  return (
    <select aria-label={label} value={value} onChange={(e) => on(e.target.value)}>
      {Object.entries(names).map(([k, v]) => (
        <option key={k} value={k}>
          {v}
        </option>
      ))}
    </select>
  )
}
function Range({
  value,
  on,
  windows = [6, 12, 36, 60],
}: {
  value: number
  on: (x: number) => void
  windows?: number[]
}) {
  return (
    <select aria-label="分析跨度" className="rs-end" value={value} onChange={(e) => on(+e.target.value)}>
      {windows.map((n) => (
        <option key={n} value={n}>
          近 {n % 12 ? n + ' 个月' : n / 12 + ' 年'}
        </option>
      ))}
    </select>
  )
}
function Stats({ items }: { items: [string, ReactNode][] }) {
  return (
    <div className="mx-kpis">
      {items.map(([name, value]) => (
        <div key={name}>
          <small>{name}</small>
          <strong>{value}</strong>
        </div>
      ))}
    </div>
  )
}
// A first board response supplies metadata for already-started queries. Only
// later publications invalidate them. This avoids firing every study twice.
function useRevision(signal?: string) {
  const seen = useRef(signal)
  const [version, advance] = useState(0)
  useEffect(() => {
    if (signal === undefined) return
    if (seen.current !== undefined && seen.current !== signal) advance((x) => x + 1)
    seen.current = signal
  }, [signal])
  return version
}

function useLab<T>(query: object, revision = '') {
  const [rev, reload] = useState(0)
  const [result, set] = useState<{ id: string; params: string; data?: T; error?: string }>()
  const params = JSON.stringify(query)
  const id = params + '/' + revision + '/' + rev
  const lastRetry = useRef(rev)
  useEffect(() => {
    let ignore = false
    const refresh = rev !== lastRetry.current
    lastRetry.current = rev
    api<T>('macro_lab', { ...JSON.parse(params), refresh })
      .then((data) => {
        if (!ignore) set({ data, id, params })
      })
      .catch((e) => {
        if (!ignore)
          set((previous) => ({
            error: String(e),
            id,
            params,
            data: previous?.params === params ? previous.data : undefined,
          }))
      })
    return () => {
      ignore = true
    }
  }, [id])
  const saved = result?.params === params ? result.data : undefined
  const current = result?.id === id ? result : undefined
  return {
    d: saved,
    notice: !current ? (
      saved ? (
        <small role="status">正在核对更新 · 暂示上次结果</small>
      ) : (
        <Loading variant="page" label="核对原始数据与历史版本" />
      )
    ) : current.error ? (
      <p className="rs-error" role="alert">
        {current.error} {saved && ' · 保留上次结果'}{' '}
        <button onClick={() => reload(rev + 1)}>重试</button>
      </p>
    ) : null,
  }
}
function trace(d: Assets) {
  return (
    <details className="mx-trace">
      <summary>
        来源与抓取时间 · ALFRED{' '}
        {Object.values(d.sources).some((v) => !v || v.stale) ? '部分缺失或缓存过期' : '版本记录'} ·{' '}
        {d.market ? '行情至 ' + d.market.end : '本地行情不可用'}
      </summary>
      {Object.entries(d.sources).map(([k, v]) => (
        <div key={k}>
          {k}　{v ? date(v.fetched) + (v.stale ? ' · 旧缓存' : '') : '不可用'}{' '}
          <Link url={'https://alfred.stlouisfed.org/series?seid=' + k} />
        </div>
      ))}
      {d.market && (
        <p>
          本机全复权 ETF 日收盘 · {d.market.start} 至 {d.market.end} · 最近入库 {d.market.ingested}。ETF
          为资产代理，收益包含跟踪偏差。
        </p>
      )}
    </details>
  )
}
function trend(rows: Row[], method: string) {
  const dict = new Map(rows)
  return rows.flatMap(([d, v]): Row[] => {
    if (method === 'level') return [[d, v]]
    const a = dict.get(since(d, method === 'yoy' ? 12 : 1))
    return a == null || (!a && method !== 'change')
      ? []
      : [[d, method === 'change' ? v - a : 100 * (v / a - 1)]]
  })
}
function Spark({ rows }: { rows: Row[] }) {
  const arr = rows.map((r) => r[1]),
    low = Math.min(...arr),
    span = Math.max(...arr) - low
  if (arr.length < 2) return <span />
  return (
    <svg viewBox="0 0 78 24" aria-hidden="true">
      <polyline
        points={arr
          .map((v, i) =>
            [(i * 76) / (arr.length - 1), span ? 22 - (20 * (v - low)) / span : 12].join(','),
          )
          .join(' ')}
        fill="none"
        stroke="currentColor"
        strokeWidth="1.6"
      />
    </svg>
  )
}
export function Overview({
  board,
  choose,
  code,
  children,
  filters,
}: Props & Page<'overview'> & { children: ReactNode }) {
  const { group, expanded, update } = filters
  const matrix = useRef<HTMLDivElement>(null)
  const active = group ?? board?.catalog[code]?.[0] ?? 3
  useEffect(() => {
    const el = matrix.current
    if (!el) return
    const selected = el.querySelector<HTMLElement>('button[aria-pressed=true]')
    if (!selected) {
      el.scrollTop = 0
      return
    }
    if (
      selected.offsetTop < el.scrollTop ||
      selected.offsetTop + selected.offsetHeight > el.scrollTop + el.clientHeight
    )
      el.scrollTop = selected.offsetTop - 2 * selected.offsetHeight
  }, [active, code, !!board, expanded])
  function item(k: string, i?: number) {
    if (!board?.catalog[k]) return null
    const [, label, u, method] = board.catalog[k],
      s = board.snapshots[k],
      rows = trend(s?.rows || [], method)
    const last = rows.at(-1),
      prior = rows.at(-2),
      pct = ['pct', 'yoy'].includes(method),
      unit = pct ? '%' : u
    const x = last && last[0] === s?.rows.at(-1)?.[0] ? last[1] : null
    const adjacent = method === 'level' || (last && prior && prior[0] === since(last[0], 1))
    const diff = x != null && prior && adjacent ? (x - prior[1]) * (unit === '%' ? 100 : 1) : null
    const title = label + (method === 'yoy' ? '同比' : method === 'pct' ? '环比' : '')
    return (
      <button
        key={k}
        aria-pressed={code === k}
        onClick={() => choose(k)}
        title={
          k +
          ' · ' +
          title +
          ' · 更新 ' +
          (s?.updated || '无数据') +
          (s?.failed ? ' · 上次更新失败' : '')
        }
      >
        {i != null && <b>{groups[i]}</b>}
        <span>
          {title}
          {s?.failed ? ' ⚠' : ''}
        </span>
        <strong>
          {num(x, 3)}
          <small>{unit}</small>
        </strong>
        <span className={cls(diff)}>
          {signed(diff)}
          {unit === '%' && diff != null ? ' bp' : ''}
        </span>
        <Spark rows={rows.slice(-22)} />
        <time>{s?.rows.at(-1)?.[0] || '—'}</time>
      </button>
    )
  }
  return (
    <>
      {board && <div className="mx-strip">{leaders.map((k, i) => item(k, i))}</div>}
      <div className="rs-row mx-find">
        <button
          aria-expanded={expanded}
          disabled={!board}
          onClick={() => update({ expanded: !expanded })}
        >
          {expanded ? '收起指标' : '全部指标'} {expanded ? '－' : '＋'}
        </button>
        <small>
          {board
            ? Object.keys(board.snapshots).length + ' / ' + Object.keys(board.catalog).length + ' 个序列'
            : '等待读取序列…'}
        </small>
        {children}
      </div>
      {expanded && board && (
        <section className="mx-matrix">
          <div className="rs-row">
            <Pick
              names={Object.fromEntries(groups.map((v, i) => [i, v]))}
              value={String(active)}
              label="指标分组"
              on={(s) => update({ group: +s })}
            />
            <small>选择指标查看原始序列</small>
            <small className="rs-end">最新值　 /　 较上期　 /　 近期走势　 /　 观测日</small>
          </div>
          <div ref={matrix}>
            {Object.keys(board.catalog)
              .filter((k) => board.catalog[k][0] === active)
              .map((k) => item(k))}
          </div>
        </section>
      )}
    </>
  )
}
type Poll = {
  source: string
  url: string
  value: number
  at: N
  provider?: string
  vendor?: string
  checked?: number
  archive?: boolean
  reportedPeriod?: string
}
type Feed = { status: string; success?: number; attempt: number; next: number; count?: number; left?: N }
type EventRow = {
  group: number
  label: string
  url: string
  source: string
  at: number
  day: string
  ob: string
  basis: string
  unit: string
  codes: string[]
  actual: N
  previous: N
  revised: N
  estimate: N
  latest: N
  version: string | null
  error: N
  z: N
  n: number
  poll: null | Poll
  trail: Poll[]
  returns: Record<string, N[]>
}
const eventId = (r: EventRow) => r.group + '/' + r.at
const titles: Names = {
  '-1': '全部事件',
  10: 'CPI',
  54: 'PCE',
  50: '非农',
  180: '初请失业金',
  53: 'GDP',
  0: 'FOMC',
  46: 'PPI',
  9: '零售销售',
}
const horizons = ['前 5 → 前 1', '当日', '至后 1 日', '至后 5 日']
function Calendar({ filters, revision }: Page<'events'> & { revision: string }) {
  const { key, group, months, ticker, h, update } = filters
  const panel = useRef<HTMLElement>(null)
  useEffect(() => {
    panel.current?.closest('.rs-scroll')?.scrollTo(0, 0)
  }, [key])
  const { d, notice } = useLab<
    Assets & { rows: EventRow[]; pollTime: number; calendarAt: number; feeds: Record<string, Feed> }
  >({ section: 'events' }, revision)
  if (!d) return notice
  const now = Date.now() / 1000,
    selected = d.rows.find((x) => eventId(x) === key)
  const filtered = d.rows.filter(
    (x) => (group === '-1' || x.group === +group) && x.day >= since(today(), months),
  )
  const past = filtered.filter((x) => x.at <= now),
    future = filtered.filter((x) => x.at > now)
  const table = (rows: EventRow[], hist = false) => (
    <Table
      names={
        hist
          ? ['美东排期', '指标', '预期', '公布', '前值', '前值修正', '预期差', 'Z 分数', ticker + ' %']
          : ['美东排期', '指标', '市场预期', '前值', '口径', '来源']
      }
    >
      {rows.map((r) => (
        <tr key={eventId(r)} className={eventId(r) === key ? 'mx-chosen' : ''}>
          <td>
            <button onClick={() => update({ key: eventId(r) })}>{et(r.at)}</button>
          </td>
          <td title={r.label + ' · ' + r.basis}>
            {titles[r.group]} {r.label.split(' · ')[1]?.includes('估') ? r.label.split(' · ')[1] : ''}{' '}
            {r.unit}
          </td>
          <td
            title={
              r.poll
                ? [r.poll.source, r.poll.provider, r.poll.checked ? date(r.poll.checked) : '']
                    .filter(Boolean)
                    .join(' · ')
                : '无同口径的市场调查'
            }
          >
            {r.poll ? (
              <>
                <span>{num(r.poll.value)}</span>{' '}
                <small className="mx-provider">{r.poll.vendor || (r.poll.at ? 'FF' : 'FactSet')}</small>
              </>
            ) : (
              '不可用'
            )}
          </td>
          {hist ? (
            <>
              <td>{num(r.actual)}</td>
              <td>{num(r.previous)}</td>
              <td>{num(r.revised)}</td>
              <td>{move(r.error)}</td>
              <td>{move(r.z)}</td>
              <td>{move(r.returns[ticker]?.[+h])}</td>
            </>
          ) : (
            <>
              <td>{num(r.previous)}</td>
              <td>{r.basis}</td>
              <td>{r.source}</td>
            </>
          )}
        </tr>
      ))}
      {!rows.length && (
        <tr>
          <td colSpan={hist ? 9 : 6}>该区间暂无{hist ? '历史记录' : '已确认排期'}</td>
        </tr>
      )}
    </Table>
  )
  const assets = Object.fromEntries(Object.entries(d.assets).map(([k, v]) => [k, k + ' · ' + v]))
  const controls = (
    <div className="rs-row">
      <Pick names={assets} value={ticker} label="反应资产" on={(ticker) => update({ ticker })} />
      <Pick
        names={Object.fromEntries(horizons.entries())}
        value={h}
        label="反应区间"
        on={(h) => update({ h })}
      />
      <Range on={(months) => update({ months })} value={months} windows={[3, 6, 12, 24, 36]} />
    </div>
  )
  const feeds = (
    <details className="mx-consensus">
      <summary>
        预期来源{'　'}
        {['Algovex', 'Helious'].map((k) => k + ' ' + (d.feeds[k]?.status || '待检查')).join('　·　')}
        {'　'}
        <small>备用源延迟 1 小时</small>
      </summary>
      <div className="mx-feeds">
        {['Algovex', 'Helious'].map((k, i) => {
          const f = d.feeds[k]
          return (
            <div
              key={k}
              title={f ? '最近检查 ' + date(f.attempt) + ' · 预计下次 ' + date(f.next) : '等待首次请求'}
            >
              <b>
                {k}
                {i === 1 && <Link url="https://helious.io/calendar" />}
              </b>
              <span>{i ? '备用 · 延迟 1 小时' : '主源 · 市场共识'}</span>
              <small className={f?.status === '正常' ? 'rs-ok' : 'gold'}>{f?.status || '待检查'}</small>
              <small>
                {f?.success ? '上次成功 ' + date(f.success) : '等待同步'}
                {f?.left != null ? ' · ' + (i ? '本月共享' : '今日') + '剩余 ' + f.left : ''}
              </small>
            </div>
          )
        })}
      </div>
    </details>
  )
  const note = (
    <>
      <p>
        时间为美东排期，FRED 与 Fed
        日历仅确认日期，时刻按常规列示。百分比指标的预期差单位为百分点。预期缺失不填补。资产回报按交易日收盘计算，不能单独归因于本次发布。
      </p>
      <small>
        日历同步 {date(d.calendarAt)} · 周历预期 {d.pollTime ? date(d.pollTime) : '等待同步'} ·
        历史调查仅供复盘
      </small>
      {trace(d)}
    </>
  )
  if (!selected)
    return (
      <section className="mx-panel" ref={panel}>
        {notice}
        <div className="rs-row">
          <b>美国经济事件</b>
          <Pick names={titles} value={group} label="事件" on={(group) => update({ group })} />
          <small>美东时间 · 点击排期查看预期差与市场反应</small>
        </div>
        {feeds}
        <h3>即将公布</h3>
        {table(future.slice(0, 4))}
        {future.length > 4 && (
          <details>
            <summary>其余 {future.length - 4} 项排期</summary>
            {table(future.slice(4))}
          </details>
        )}
        <h3>历史公布与市场反应</h3>
        {controls}
        <small>资产列为 ETF 收盘回报，仅反映同期变化，不代表单一事件的影响。</small>
        {table([...past].reverse(), true)}
        {note}
      </section>
    )
  const r = selected,
    history = d.rows.filter(
      (x) => x.group === r.group && x.at <= Math.min(now, r.at) && x.day >= since(r.day, months),
    ),
    src = d.sources[r.codes[0]]
  return (
    <section className="mx-panel" ref={panel}>
      {notice}
      <div className="rs-row">
        <button onClick={() => update({ key: '' })}>← 全部事件</button>
        <b>{r.group === 50 ? '非农就业' : r.label}</b>
        <span className="mx-id">
          {r.basis} · {r.unit}
        </span>
        <small className="rs-end">
          {et(r.at)} ET · {r.source}
        </small>
        <Link url={r.url} />
      </div>
      <div className="mx-impact">
        <strong>
          {r.actual == null
            ? r.at > now
              ? '尚未公布'
              : '等待可核验的公布值'
            : r.error == null
              ? '缺少同口径预期'
              : r.error === 0
                ? '符合预期'
                : (r.error > 0 ? '高于预期 ' : '低于预期 ') +
                  num(Math.abs(r.error), 4) +
                  (r.unit === '%' ? ' 个百分点' : ' ' + r.unit)}
        </strong>
        {r.poll && (!r.poll.at || r.poll.archive) && <small className="gold">历史调查，仅供复盘</small>}
        <span className="rs-end">
          {ticker} 当日回报　{r.returns[ticker]?.[1] == null ? '—' : signed(r.returns[ticker][1]) + '%'}
        </span>
      </div>
      <Stats
        items={[
          ['市场预期', r.poll ? num(r.poll.value) : '不可用'],
          ['公布值', num(r.actual)],
          ['预期差', move(r.error)],
          ['意外程度 Z', move(r.z)],
          ['前值 → 修正', num(r.previous) + ' → ' + num(r.revised)],
          ['本期最新', num(r.latest)],
        ]}
      />
      <p>
        {r.codes[0]} · {r.actual == null ? '目标期（按排期推定）' : '观测日'} {r.ob} · ALFRED 版本{' '}
        {r.version || '不可用'} · 抓取 {src ? date(src.fetched) : '不可用'}{' '}
        {src?.stale ? '（旧缓存）' : ''}
        {r.estimate != null ? ' · 本季此前估计 ' + num(r.estimate) + '%' : ''}
      </p>
      <div className="rs-row">
        <small>
          {r.poll
            ? r.poll.source +
              (r.poll.provider ? ' · ' + r.poll.provider : '') +
              (r.poll.at ? ' · ' + date(r.poll.at) : ' · 非本机事前快照')
            : '缺少同口径的公布前预期'}{' '}
          · 同源历史误差 {r.n} 期，至少 3 期且样本标准差非零才计算 Z
        </small>
        {r.poll && <Link url={r.poll.url} />}
      </div>
      {!!r.trail.length && (
        <details className="mx-trace">
          <summary>市场预期来源与变更 · {r.trail.length} 条</summary>
          <Table names={['来源', '调查出处', '预期 ' + r.unit, '首次记录（本机）', '最近核验', '类型']}>
            {r.trail.map((x, i) => (
              <tr key={i}>
                <td>{x.vendor}</td>
                <td>
                  {x.provider}
                  {x.reportedPeriod && r.group === 180 ? ' · ' + x.reportedPeriod : ''}
                </td>
                <td>{num(x.value)}</td>
                <td>{x.at ? date(x.at) : '—'}</td>
                <td>{x.checked ? date(x.checked) : '—'}</td>
                <td>{x.archive ? '历史调查' : '公布前'}</td>
              </tr>
            ))}
          </Table>
          <small>
            相同预期只更新核验时间。优先使用公布前记录，历史调查仅供复盘。
            {r.group === 180 ? '初请人数按千人计，按同一发布日期匹配，观测日取美国劳工部周六口径。' : ''}
          </small>
        </details>
      )}
      {r.group === 0 && <p>利率使用次日生效的目标区间上限，非决议瞬间报价。公布前请核对联储声明。</p>}
      <h3>跨资产反应 · 收益率 %</h3>
      <small>按交易日收盘计算，多种消息可能同时影响价格，无法将收益单独归因于本次发布。</small>
      <Table names={['ETF 代理', ...horizons]}>
        {Object.keys(d.assets).map((k) => (
          <tr key={k}>
            <td>{assets[k]}</td>
            {horizons.map((v, i) => (
              <td key={v}>{move(r.returns[k]?.[i])}</td>
            ))}
          </tr>
        ))}
      </Table>
      <small>除首列外均以事件前一交易日收盘为基准。缺交易日或行情时留空。</small>
      <h3>同类历史 · 公布与反应</h3>
      {controls}
      {history.length > 0 && (
        <Plot
          dates={history.map((x) => x.day)}
          lower={false}
          lines={[
            { name: '公布 ' + r.unit, data: history.map((x) => x.actual) },
            { name: '预期', type: 'scatter', data: history.map((x) => x.poll?.value ?? null) },
            {
              name: ticker + ' %',
              axis: 1,
              type: 'bar',
              data: history.map((x) => x.returns[ticker]?.[+h] ?? null),
            },
          ]}
        />
      )}
      {table([...history].reverse(), true)}
      {note}
    </section>
  )
}
type Curve = [string, N, N, N, N, N, N, N, N]
const tenors = ['3M', '2Y', '5Y', '10Y', '30Y', '10Y 实际', '10Y 盈亏平衡', '10Y − 2Y', '10Y − 3M']
function metric(r: Curve, i: number): N {
  if (i < 7) return r[i + 1] as N
  return minus(r[4], r[i === 7 ? 2 : 1] as N)
}
const bp = (x?: N) => (x == null ? null : x * 100)
function Rates({ board, choose, revision, filters }: Props & Page<'rates'> & { revision: string }) {
  const { end, offset, line, months, update } = filters
  const { d, notice } = useLab<{ codes: string[]; rows: Curve[]; sources: Sources }>(
    { section: 'rates' },
    revision,
  )
  if (!d) return notice
  const rows = d.rows.filter((r) => !end || r[0] <= end)
  const last = rows.at(-1)
  const actions = (
    <div className="rs-row">
      {notice}
      <b>美国国债 · 共同观测日</b>
      <input
        type="date"
        aria-label="曲线日期"
        min={d.rows[0]?.[0]}
        max={d.rows.at(-1)?.[0]}
        value={end || d.rows.at(-1)?.[0] || ''}
        onChange={(e) => update({ end: e.target.value })}
      />
      <button onClick={() => update({ end: '' })}>最新</button>
      <Pick
        label="对照日期"
        value={offset}
        on={(offset) => update({ offset })}
        names={{
          0: '前一观测日',
          1: '一个月前',
          3: '三个月前',
          6: '半年前',
          12: '一年前',
          24: '两年前',
        }}
      />
    </div>
  )
  if (!last)
    return (
      <section className="mx-panel">
        {actions}
        <p>该日之前无完整期限数据</p>
      </section>
    )
  const prior = +offset ? rows.filter((r) => r[0] <= since(last[0], +offset)).at(-1) : rows.at(-2)
  const overlays = [last, prior, rows.filter((r) => r[0] <= since(last[0], 12)).at(-1)].filter(
    (x, i, all): x is Curve => !!x && all.indexOf(x) === i,
  )
  const delta = (i: number) => (prior ? bp(minus(metric(last, i), metric(prior, i))) : null)
  const slope = metric(last, 7),
    change = delta(7)
  const series = rows.filter((r) => r[0] >= since(last[0], months))
  return (
    <>
      <section className="mx-panel">
        {actions}
        <div className="mx-impact">
          <strong>
            {slope == null
              ? '期限数据不足'
              : slope > 0
                ? '十年期高于两年期'
                : slope < 0
                  ? '十年期与两年期倒挂'
                  : '两端持平'}
          </strong>
          <small>
            {change == null
              ? '更早对照日无记录'
              : '较 ' +
                prior![0] +
                ' ' +
                (Math.abs(change) < 0.001
                  ? '持平'
                  : (change > 0 ? '变陡 ' : '变平 ') + num(Math.abs(change)) + ' bp')}
          </small>
          <small className="rs-end">{last[0]} · 纵轴 % · 横轴为分类期限</small>
        </div>
        <Stats
          items={[
            ['10Y 收益率 %', num(last[4])],
            ['10Y 实际 %', num(last[6])],
            ['10Y 盈亏平衡 %', num(last[7])],
            ['10Y − 2Y bp', move(bp(slope))],
            ['10Y − 3M bp', move(bp(metric(last, 8)))],
          ]}
        />
        <Plot
          dates={tenors.slice(0, 5)}
          lines={overlays.map((row) => ({ name: row[0], data: row.slice(1, 6) as N[] }))}
        />
        <details>
          <summary>各期限报价、利差与序列来源</summary>
          <Table names={['期限 / 指标', ...overlays.map((r) => r[0] + ' %'), '较对照 bp', '序列']}>
            {tenors.map((name, i) => (
              <tr key={name}>
                <td>
                  <button onClick={() => update({ line: String(i) })}>{name}</button>
                </td>
                {overlays.map((r) => (
                  <td key={r[0]}>{num(metric(r, i))}</td>
                ))}
                <td>{move(delta(i))}</td>
                <td>
                  {d.codes[i] ? (
                    <button
                      title={
                        d.sources[d.codes[i]] ? '抓取 ' + date(d.sources[d.codes[i]]!.fetched) : '无数据'
                      }
                      onClick={() => choose(d.codes[i])}
                    >
                      {d.codes[i]}
                    </button>
                  ) : (
                    '同日相减'
                  )}
                </td>
              </tr>
            ))}
          </Table>
        </details>
        <p>
          来源为 FRED 日度最新版本。选定日无报价时向前取共同观测日，实际利率与盈亏平衡不跨日补值。
          {Object.values(d.sources).some((s) => !s || s.stale) ? '部分序列缺失或使用旧缓存。' : ''}
        </p>
        <div className="rs-row">
          <Pick
            label="历史利率"
            names={Object.fromEntries(tenors.entries())}
            value={line}
            on={(line) => update({ line })}
          />
          <Range value={months} on={(months) => update({ months })} windows={[3, 12, 36, 60, 120]} />
        </div>
        <Plot
          dates={series.map((r) => r[0])}
          lines={[
            {
              name: tenors[+line] + (+line >= 7 ? ' bp' : ' %'),
              data: series.map((r) => (+line >= 7 ? bp(metric(r, +line)) : metric(r, +line))),
            },
          ]}
        />
      </section>
      <section className="mx-panel">
        <b>金融流动性 · 最新观测</b>
        <Table names={['指标', '观测日', '最新', '较前值', '单位', '序列']}>
          {['WALCL', 'RRPONTSYD', 'M2SL', 'SOFR', 'NFCI', 'BAMLH0A0HYM2'].map((k) => {
            const a = board?.snapshots[k]?.rows || [],
              v = a.at(-1)
            return (
              <tr key={k}>
                <td>{board?.catalog[k]?.[1] || k}</td>
                <td>{v?.[0]}</td>
                <td>{num(v?.[1], 3)}</td>
                <td>{move(minus(v?.[1], a.at(-2)?.[1]))}</td>
                <td>{board?.catalog[k]?.[2]}</td>
                <td>
                  <button onClick={() => choose(k)}>{k}</button>
                </td>
              </tr>
            )
          })}
        </Table>
      </section>
    </>
  )
}
type Point = [string, number, Row[]]
type VintageData = {
  code: string
  asof: string
  fetched: number
  versionFetched: N
  url: string
  stale: boolean
  points: Point[]
  units: string
  frequency: string
  updated: string
  official: Record<string, [number, string]>
}
function Vintage({ board, code, filters }: Props & Page<'vintage'>) {
  const { series, asof: dateFilter, months, ob, update } = filters
  const k = series || (code === 'ISM_PMI' ? 'CPIAUCSL' : code)
  const asof = dateFilter || today()
  useEffect(() => {
    if (!series) update({ series: k, asof })
  }, [series, k, asof, update])
  const names = Object.fromEntries(
    Object.entries(board?.catalog || {})
      .filter(([key]) => key !== 'ISM_PMI')
      .map(([key, v]) => [key, key + ' · ' + (key === 'PAYEMS' ? '非农就业总量' : v[1])]),
  )
  const { d, notice } = useLab<VintageData>(
    { section: 'vintage', series: k, asof },
    String(useRevision(board ? String(board.snapshots[k]?.fetched) : undefined)),
  )
  const rows = d?.points.filter((r) => r[0] >= since(asof, months)) || []
  const row = rows.find((r) => r[0] === ob) || rows.at(-1)
  return (
    <section className="mx-panel">
      <div className="rs-row">
        <b>时点查询</b>
        <Pick
          label="历史序列"
          names={{ [k]: k, ...names }}
          value={k}
          on={(series) => update({ series, ob: '' })}
        />
        <input
          type="date"
          aria-label="版本截止日"
          value={asof}
          min="1900-01-01"
          max={today()}
          onChange={(e) => {
            if (e.target.value) update({ asof: e.target.value })
          }}
        />
        <button onClick={() => update({ asof: today() })}>今天</button>
        <Range value={months} on={(months) => update({ months })} windows={[12, 36, 60, 120]} />
      </div>
      <p>
        按 ALFRED
        版本日期截至所选日。日内时序未知，回测从次日使用。初值指首次可核验版本，版本链覆盖范围外仅展示时点值。
      </p>
      {notice}
      {d && (
        <>
          <div className="rs-row">
            <span className="mx-id">{d.code}</span>
            <small>
              {d.frequency} · {d.units} · 抓取 {date(d.fetched)} {d.stale ? ' · 旧缓存' : ''}
            </small>
            <Link url={d.url} />
          </div>
          {row ? (
            <>
              <Plot
                dates={rows.map((r) => r[0])}
                lines={[
                  { name: '截至 ' + asof, data: rows.map((r) => r[1]) },
                  { name: '初值', data: rows.map((r) => r[2][0]?.[1] ?? null), type: 'scatter' },
                ]}
              />
              <div className="rs-row">
                <b>{row[0]} · 版本变更</b>
                <small>数值未变的发布可能不产生新版本</small>
              </div>
              <div className="mx-chain">
                {row[2].map(([day, v], i) => (
                  <div key={day}>
                    <small>
                      {day} · {i ? '修订' : '首次'}
                    </small>
                    <strong>{fmt(v)}</strong>
                  </div>
                ))}
                {!row[2].length && <small>未取得完整版本链</small>}
              </div>
              <Table
                names={['观测日', '公布排期 ET', '首版日期', '初值', '当时版本日', '时点值', '累计修订']}
              >
                {[...rows].reverse().map(([day, v, list]) => {
                  const first = list[0],
                    official = first && d.official?.[first[0]]
                  return (
                    <tr key={day} className={day === row[0] ? 'mx-chosen' : ''}>
                      <td>
                        <button onClick={() => update({ ob: day })}>{day}</button>
                      </td>
                      <td title={official?.[1]}>
                        {official
                          ? et(official[0]) + (official[1].includes('常规') ? ' *' : '')
                          : '不可用'}
                      </td>
                      <td>{first?.[0] || '—'}</td>
                      <td>{fmt(first?.[1])}</td>
                      <td>{list.at(-1)?.[0] || '—'}</td>
                      <td>{fmt(v)}</td>
                      <td>{first ? signed(v - first[1], 4) : '—'}</td>
                    </tr>
                  )
                })}
              </Table>
              <p>
                * 常规时刻，仅作排期参考。点击观测日展开版本链。版本库抓取{' '}
                {d.versionFetched ? date(d.versionFetched) : '不可用'}。
              </p>
            </>
          ) : (
            <p>此时点和窗口没有可核验的观测</p>
          )}
        </>
      )}
    </section>
  )
}
type Signal = {
  state: string
  cut: string
  obs: string
  dates: Names
  values: Record<string, N>
  gy: N[]
  iy: N[]
  g: N
  i: N
  avg: N
  fc: N
  unemployment: N
}
type Month = Signal & {
  date: string
  changes: Record<string, N>
  corr: Record<string, N>
  forward: Record<string, N>
  ret: Record<string, N>
}
type Study = Assets & { live: Signal; rows: Month[]; factors: Names; window: number }
const regimes = ['Goldilocks', 'Reflation', 'Deflation', 'Stagflation']
const states = [
  '增长加速 · 通胀减速',
  '增长加速 · 通胀加速',
  '增长减速 · 通胀减速',
  '增长减速 · 通胀加速',
]
function Cycle({ d, filters }: Page<'cycle'> & { d: Study }) {
  const { months, snap, what, update } = filters
  const rows = d.rows.slice(-months),
    v = rows.find((x) => x.date === snap) || d.live
  const signals: [string, string, N, number, string][] = [
    ['三个月平均新增非农', 'PAYEMS', v.avg, 1, '千人'],
    ['三个月失业率变化', 'UNRATE', v.unemployment, -1, '百分点'],
    ['四周金融条件变化', 'NFCI', v.fc, -1, '点'],
  ]
  const label = (x: N, sign: number) =>
    !x || !v.g ? '待确认' : x * sign * v.g > 0 ? '支持增长方向' : '相反信号'
  const support = signals.filter(([, , x, sign]) => label(x, sign) === '支持增长方向').length
  const against = signals.filter(([, , x, sign]) => label(x, sign) === '相反信号').length
  const pending = signals.length - support - against
  return (
    <section className="mx-panel">
      <div className="rs-row">
        <b>增长与通胀动量</b>
        <Pick
          names={{
            '': '最新双指标',
            ...Object.fromEntries([...rows].reverse().map((x) => [x.date, x.date])),
          }}
          value={v === d.live ? '' : snap}
          on={(snap) => update({ snap })}
          label="决策时点"
        />
        <small className="rs-end">
          可知截止 {v.cut} · 共同观测月 {v.obs?.slice(0, 7) || '—'}
        </small>
      </div>
      <div className="mx-phase">
        <div className="mx-impact">
          <strong>{states[regimes.indexOf(v.state)] || '增长与通胀方向待确认'}</strong>
          {regimes.includes(v.state) && <span>{v.state}</span>}
          <small className="rs-end">
            辅助证据　{support} 项支持　{against} 项相反{pending > 0 && '　' + pending + ' 项待确认'}
          </small>
        </div>
        <div className="mx-evidence">
          <p>
            工业产出同比　{num(v.gy[1])} → {num(v.gy[0])}%　{move(v.g)} 个百分点
          </p>
          <p>
            季调 CPI 同比　{num(v.iy[1])} → {num(v.iy[0])}%　{move(v.i)} 个百分点
          </p>
        </div>
        <small>
          与三个月前的同比增速比较。Deflation 指双减速，价格水平未必下降。缺值或零动量不分类。
        </small>
        <details>
          <summary>四种周期分类</summary>
          {regimes.map((r, j) => (
            <div key={r}>
              {r}　{states[j]}
            </div>
          ))}
        </details>
      </div>
      <Table names={['辅助证据', '观测日', '变化或均值', '与增长方向比较']}>
        {signals.map(([labelText, k, x, sign, u]) => (
          <tr key={k}>
            <td>
              {labelText} · {k}
            </td>
            <td>{v.dates[k] || '—'}</td>
            <td>
              {signed(x, 3)} {u}
            </td>
            <td className={label(x, sign) === '相反信号' ? 'gold' : ''}>{label(x, sign)}</td>
          </tr>
        ))}
      </Table>
      <p>
        就业增加、失业率下降和金融条件放松支持增长走强，反向变化支持走弱。辅助证据不覆盖主轴判断，全部由规则计算。
      </p>
      <div className="rs-row">
        <Pick
          names={{ both: '双轴动量', g: '增长动量', i: '通胀动量' }}
          value={what}
          on={(what) => update({ what })}
          label="周期指标"
        />
        <Range value={months} on={(months) => update({ months })} windows={[12, 24, 36, 60, 72]} />
      </div>
      <Plot
        dates={rows.map((x) => x.date)}
        lines={(['g', 'i'] as const)
          .filter((k) => what === 'both' || k === what)
          .map((k) => ({
            name: (k === 'g' ? '增长' : '通胀') + '动量 · 百分点',
            data: rows.map((x) => x[k]),
          }))}
      />
      <details>
        <summary>按月复核周期与辅助指标</summary>
        <Table names={['月末', '周期', '增长动量', '通胀动量', '新增非农均值', 'NFCI 变化']}>
          {[...rows].reverse().map((x) => (
            <tr key={x.date}>
              <td>
                <button onClick={() => update({ snap: x.date })}>{x.date}</button>
              </td>
              <td>{x.state}</td>
              <td>{move(x.g)}</td>
              <td>{move(x.i)}</td>
              <td>{num(x.avg)}</td>
              <td>{signed(x.fc, 3)}</td>
            </tr>
          ))}
        </Table>
      </details>
      {trace(d)}
    </section>
  )
}
function Markets({
  revision,
  filters,
  benchmark,
}: Page<'markets'> & { revision: string; benchmark: Filters['cycle'] }) {
  const { n, months, factor, ticker, mode, update } = filters
  const { d, notice } = useLab<Study>({ section: 'markets', window: n }, revision)
  if (!d) return notice
  if (!d.market || !d.rows.length)
    return (
      <div className="mx-panel">
        {notice}未连接可用的本地全复权行情与交易日历，无法分析资产表现。{trace(d)}
      </div>
    )
  const rows = d.rows.slice(-months),
    last = rows.at(-1)!,
    keys = Object.keys(d.assets)
  const names = Object.fromEntries(keys.map((k) => [k, k + ' · ' + d.assets[k]]))
  function cumulative(k: string) {
    let total: N = 1
    return rows.map((x) => {
      const v = x.ret[k]
      total = total == null || v == null ? null : total * (1 + v / 100)
      return total === null ? null : (total - 1) * 100
    })
  }
  function mean(k: string, state: string) {
    const a = rows
      .filter((x) => x.state === state)
      .map((x) => x.forward[k])
      .filter((v): v is number => v != null)
    return a.length ? num(a.reduce((x, y) => x + y, 0) / a.length) + '% · ' + a.length : '—'
  }
  return (
    <section className="mx-panel">
      {notice}
      <div className="rs-row">
        <Pick names={d.factors} value={factor} on={(factor) => update({ factor })} label="宏观因子" />
        <Pick names={names} value={ticker} on={(ticker) => update({ ticker })} label="资产" />
        <Pick
          names={{ 6: '6 月滚动', 12: '12 月滚动', 24: '24 月滚动', 36: '36 月滚动' }}
          value={String(n)}
          on={(s) => update({ n: +s })}
          label="相关窗口"
        />
        <Range value={months} on={(months) => update({ months })} windows={[12, 24, 36, 60, 72]} />
      </div>
      <div className="mx-impact">
        <strong>
          {d.factors[factor]} × {ticker}
        </strong>
        <span>
          {n} 个月滚动相关　{move(last.corr[factor + ticker])}
        </span>
        <small className="rs-end">截至 {last.date} · 同期相关不代表因果</small>
      </div>
      <Stats
        items={[
          [last.date + ' · ' + ticker + ' %', move(last.ret[ticker])],
          ['窗口累计 %', move(cumulative(ticker).at(-1))],
          [d.factors[factor] + ' 变化', move(last.changes[factor])],
          ['宏观可知截止', last.cut],
        ]}
      />
      <div className="rs-row">
        <button
          className={mode === 'rolling' ? 'selected' : ''}
          onClick={() => update({ mode: 'rolling' })}
        >
          滚动相关与月收益
        </button>
        <button className={mode === 'gains' ? 'selected' : ''} onClick={() => update({ mode: 'gains' })}>
          累计收益对比
        </button>
        <small className="rs-end">ETF 代理 · 全复权月末收盘</small>
      </div>
      <Plot
        dates={rows.map((x) => x.date)}
        lower={false}
        lines={
          mode === 'rolling'
            ? [
                {
                  name: d.factors[factor] + ' × ' + ticker,
                  data: rows.map((x) => x.corr[factor + ticker] ?? null),
                },
                {
                  name: ticker + ' 月收益 %',
                  type: 'bar',
                  axis: 1,
                  data: rows.map((x) => x.ret[ticker] ?? null),
                },
              ]
            : [ticker, ...keys.filter((k) => k !== ticker)].map((k) => ({
                name: k + ' %',
                data: cumulative(k),
              }))
        }
      />
      <p>
        使用月末交易日前一天已知的最新宏观读数，比较其月度变化与同期 ETF 月收益。Pearson
        相关需连续完整样本和非零方差。累计收益从窗口首月的上月末起算。
      </p>
      <h3>宏观因子相关矩阵 · {last.date}</h3>
      <Table names={['资产代理', ...Object.values(d.factors), '月收益 %']}>
        {keys.map((k) => (
          <tr key={k} className={k === ticker ? 'mx-chosen' : ''}>
            <td>
              <button onClick={() => update({ ticker: k })}>{names[k]}</button>
            </td>
            {Object.keys(d.factors).map((f) => {
              const v = last.corr[f + k]
              return (
                <td
                  key={f}
                  style={{
                    background:
                      v == null
                        ? ''
                        : (v > 0 ? 'rgba(35,160,145,' : 'rgba(220,80,103,') + Math.abs(v) * 0.58 + ')',
                  }}
                >
                  {num(v)}
                </td>
              )
            })}
            <td>{move(last.ret[k])}</td>
          </tr>
        ))}
      </Table>
      <h3>工业产出与 CPI 动量 · 次月平均收益与样本数</h3>
      <Table names={['ETF', ...regimes]}>
        {keys.map((k) => (
          <tr key={k}>
            <td>{names[k]}</td>
            {regimes.map((r) => (
              <td key={r}>{mean(k, r)}</td>
            ))}
          </tr>
        ))}
      </Table>
      <p>
        使用月末已知的工业产出与 CPI 同比动量分组，独立于宏观环境模型。仅纳入已结束且两端都有报价的次月。
      </p>
      <details>
        <summary>查看双指标动量与历史分组</summary>
        <Cycle d={d} filters={benchmark} />
      </details>
      <details>
        <summary>查看月度样本</summary>
        <Table
          names={['日期', '可知截止', '观测日', '因子值', '月变化', '收益 %', '相关', '双指标分组']}
        >
          {[...rows].reverse().map((x) => (
            <tr key={x.date}>
              <td>{x.date}</td>
              <td>{x.cut}</td>
              <td>{x.dates[factor]}</td>
              <td>{num(x.values[factor], 3)}</td>
              <td>{move(x.changes[factor])}</td>
              <td>{move(x.ret[ticker])}</td>
              <td>{num(x.corr[factor + ticker])}</td>
              <td>{x.state}</td>
            </tr>
          ))}
        </Table>
      </details>
      {trace(d)}
    </section>
  )
}
export function MacroLab({
  tab,
  filters,
  ...props
}: Props & { tab: number; filters: Filters; publication: number }) {
  const { board } = props
  const revision =
    String(props.publication) +
    '/' +
    useRevision(
      board &&
        [board.calendarAt, board.pollAt, ...Object.values(board.snapshots).map((x) => x.fetched)].join(
          '/',
        ),
    )
  const environmentRevision = useRevision(
    board &&
      [
        board.climate?.at,
        board.pollAt,
        board.calendarAt,
        !!(board.macroProgress?.error || board.macroProgress?.interrupted),
      ].join('/'),
  )
  const marketRevision = useRevision(board && String(board.climate?.at))
  if (tab === 1) return <Calendar filters={filters.events} revision={revision} />
  if (tab === 2) return <Rates filters={filters.rates} {...props} revision={revision} />
  if (tab === 3) return <Vintage filters={filters.vintage} {...props} />
  return tab === 4 ? (
    <Suspense fallback={<Loading variant="page" label="读取宏观环境" />}>
      <Environment
        filters={filters.environment}
        choose={props.choose}
        progress={board?.macroProgress}
        stamp={marketRevision}
        revision={environmentRevision}
        climate={board?.climate}
        snapshots={board?.snapshots}
        catalog={board?.catalog || {}}
      />
    </Suspense>
  ) : (
    <Markets filters={filters.markets} revision={revision} benchmark={filters.cycle} />
  )
}
