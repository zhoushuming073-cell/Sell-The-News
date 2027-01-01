import { useEffect, useRef, useState } from 'react'
import { api, Link } from './researchShared'
import { Loading } from './Loading'
import './macro-markets.css'

type N = number | null
type Series = {
  symbol: string
  name: string
  one: N
  month: N
  quarter: N
  relative: N
  realized: N
  level?: N
  path: N[]
}
type Breadth = {
  total: number
  line?: { net: number; path: number[]; minCoverage: number; maxCoverage: number } | null
  advance: number
  decline: number
  flat: number
  upVolume: number
  averages: { days: number; covered: number; above: number }[]
  yearly: number
  highs: number
  lows: number
}
type Fit = {
  symbol: string
  window: number
  dates: string[]
  samples: number
  start?: string
  end?: string
  message?: string
  rows: {
    code: string
    name: string
    shock: string
    beta: number
    low: number
    high: number
    path: N[]
  }[]
}
type Payload = {
  asof: string
  session: string
  ingested?: string
  stale: boolean
  message?: string
  breadth: Breadth | null
  volatility: { date: string; implied: number; realized: N; difference: N } | null
  ratios: Series[]
  indices: Series[]
  sectors: Series[]
  fit: Fit
  sources: {
    code: string
    latest: string | null
    since: string | null
    through: string | null
    vintage: string | null
  }[]
}
type Group = 'indices' | 'ratios' | 'sectors'
type Selection = { symbol: string; window: number; group: Group }
type View = { selection: Selection; remember: (patch: Partial<Selection>) => void; asof: string }

const number = (n: N, signed = false, digits = 2) =>
  n == null ? '—' : (signed && n > 0 ? '+' : '') + n.toFixed(digits)
const count = (n: number) => n.toLocaleString('zh-CN')
const percent = (n: N, signed = false) => (n == null ? '—' : number(n, signed) + '%')
const tone = (n: N) => (n == null || !n ? '' : n > 0 ? 'mx-up' : 'mx-down')
const aboveShare = (v?: Breadth['averages'][number]) => (v?.covered ? (100 * v.above) / v.covered : null)

function Spark({ values, dots = false }: { values: N[]; dots?: boolean }) {
  const valid = values.filter((v): v is number => v != null)
  if (!valid.length) return <>—</>
  const low = Math.min(...valid, 0)
  const span = Math.max(...valid, 0) - low || 1
  const y = (v: number) => 21 - (18 * (v - low)) / span
  const x = (i: number) => 3 + (74 * i) / Math.max(1, values.length - 1)
  const line = values
    .map((v, i) => (v == null ? '' : (values[i - 1] == null ? 'M' : 'L') + x(i) + ' ' + y(v)))
    .join(' ')
  return (
    <svg aria-hidden className="mmkt-spark" viewBox="0 0 80 24" width="80" height="24">
      <path d={'M0 ' + y(0) + 'h80'} stroke="var(--app-edge-strong)" strokeDasharray="3 2" />
      <path d={line} fill="none" stroke="currentColor" strokeWidth={1.5} />
      {dots &&
        values.map((v, i) =>
          v == null ? null : <circle key={i} cx={x(i)} cy={y(v)} r={1.9} fill="currentColor" />,
        )}
    </svg>
  )
}

function Pulse({ d }: { d: Payload }) {
  const equal = d.ratios.find((x) => x.symbol === 'RSP/SPY')
  const ma = d.breadth?.averages.find((x) => x.days === 50)
  const sectors = d.sectors.filter((x) => x.month != null)
  const v = d.volatility
  return (
    <div className="mmkt-pulse">
      <div>
        <small>RSP / SPY · 20 日</small>
        <strong className={tone(equal?.month ?? null)}>{percent(equal?.month ?? null, true)}</strong>
        <small>
          {equal?.month == null
            ? '等权数据待补'
            : equal.month > 0
              ? '等权领先市值加权'
              : equal.month < 0
                ? '等权落后市值加权'
                : '相对持平'}
        </small>
      </div>
      <div>
        <small>站上 50 日均线</small>
        <strong>{percent(aboveShare(ma))}</strong>
        <small>
          {ma?.covered ? count(ma.above) + ' / ' + count(ma.covered) + ' 只证券' : '等待完整窗口'}
        </small>
      </div>
      <div>
        <small>上涨行业 · 20 日</small>
        <strong>
          {sectors.length ? sectors.filter((x) => x.month! > 0).length + ' / ' + sectors.length : '—'}
        </strong>
        <small>按行业 ETF 统计</small>
      </div>
      <div>
        <small>VIX − 已实现波动</small>
        <strong>{v?.difference == null ? '—' : number(v.difference, true) + ' 点'}</strong>
        <small>{v?.date || '暂缺同日数据'}</small>
      </div>
    </div>
  )
}

function AdvanceLine({ d }: { d: Payload }) {
  const line = d.breadth?.line
  const spy = d.indices.find((row) => row.symbol === 'SPY')?.month
  if (!line) return null
  const divergence = spy != null && spy * line.net < 0
  return (
    <div className="mmkt-ad rs-row">
      <small>20 日涨跌家数线</small>
      <Spark values={line.path} />
      <span className={tone(line.net)}>
        {line.net > 0 ? '+' : ''}
        {count(line.net)} 家次
      </span>
      {spy != null && <span>SPY 同期 {percent(spy, true)}</span>}
      {divergence && <small className="gold">指数与市场广度背离</small>}
      <small className="rs-end">
        每日覆盖 {count(line.minCoverage)} 至 {count(line.maxCoverage)} 只
      </small>
    </div>
  )
}

function Participation({ b }: { b: Breadth | null }) {
  if (!b) return <p>相邻交易日的全复权行情不足，暂不计算市场广度。</p>
  return (
    <div className="mmkt-part">
      <div className="mmkt-line">
        <b>市场广度</b>
        <small>{count(b.total)} 只</small>
      </div>
      <div className="mmkt-line">
        <span className="mx-up">涨 {count(b.advance)}</span>
        <small>平 {count(b.flat)}</small>
        <span className="mx-down">跌 {count(b.decline)}</span>
      </div>
      <div className="mmkt-bar" aria-hidden>
        <i style={{ width: (b.advance / b.total) * 100 + '%' }} />
        <i style={{ width: (b.decline / b.total) * 100 + '%' }} />
      </div>
      <div className="mmkt-line">
        <small>上涨证券成交量占比</small>
        {percent(b.upVolume)}
      </div>
      {b.averages.map((m) => (
        <div
          className="mmkt-line mmkt-ma"
          key={m.days}
          title={'站上均线 ' + count(m.above) + ' 只 · 样本 ' + count(m.covered) + ' 只'}
        >
          <small>高于 {m.days} 日线</small>
          <div className="mmkt-bar" aria-hidden>
            {m.covered > 0 && <i style={{ width: aboveShare(m) + '%' }} />}
          </div>
          {percent(aboveShare(m))}
        </div>
      ))}
      <div className="mmkt-line mmkt-extreme">
        <small>新高 / 新低</small>
        <span>{b.yearly ? count(b.highs) + ' / ' + count(b.lows) : '—'}</span>
      </div>
      <small>252 日收盘新高低 · 样本 {count(b.yearly)} 只</small>
      <p>本机连续两日有成交的证券，含 ETF。各均线单独剔除缺期或重复记录。</p>
    </div>
  )
}

function Rotation({
  d,
  pick,
  group,
  show,
}: {
  d: Payload
  pick: (s: string) => void
  group: Group
  show: (g: Group) => void
}) {
  const pairs = group === 'ratios'
  return (
    <div className="mmkt-rotate">
      <div className="rs-row">
        <b>{group === 'indices' ? '指数表现' : pairs ? '风格强弱' : '行业轮动'}</b>
        <small>
          {pairs ? '价格比值的相对变化' : group === 'sectors' ? '按相对 SPY 排序' : '全复权收益'}
        </small>
        <select
          className="rs-end"
          aria-label="市场对照组"
          value={group}
          onChange={(e) => show(e.target.value as Group)}
        >
          <option value="indices">主要指数</option>
          <option value="sectors">11 个行业</option>
          <option value="ratios">风格比值</option>
        </select>
      </div>
      <div className="mx-grid">
        <table>
          <thead>
            <tr>
              {[
                '标的',
                '1 日',
                '20 日',
                '63 日',
                pairs ? '最新比值' : '相对 SPY · 20 日',
                ...(pairs ? [] : ['年化波动']),
                '63 日走势',
              ].map((name) => (
                <th key={name}>{name}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {d[group].map((r) => (
              <tr key={r.symbol}>
                <td>
                  {pairs ? (
                    r.symbol
                  ) : (
                    <button
                      type="button"
                      title={'查看 ' + r.symbol + ' 的宏观敏感度'}
                      onClick={() => pick(r.symbol)}
                    >
                      {r.symbol}
                    </button>
                  )}
                  <small>{r.name}</small>
                </td>
                {[r.one, r.month, r.quarter].map((x, i) => (
                  <td className={tone(x)} key={i}>
                    {percent(x, true)}
                  </td>
                ))}
                {pairs ? (
                  <td>{number(r.level ?? null, false, 4)}</td>
                ) : (
                  <>
                    <td className={tone(r.relative)}>{percent(r.relative, true)}</td>
                    <td>{percent(r.realized)}</td>
                  </>
                )}
                <td>
                  <Spark values={r.path} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <small>
        {pairs
          ? '正值代表分子相对跑赢分母。'
          : '点击代码可估计敏感度。相对变化按价格比值计算，年化波动取近 20 个交易日。'}
      </small>
    </div>
  )
}

function Betas({ fit }: { fit: Fit }) {
  if (fit.message)
    return (
      <p role="status">
        {fit.symbol} · {fit.message}
      </p>
    )
  return (
    <>
      <p>
        {fit.symbol} · {fit.start} 至 {fit.end} · {fit.window} 个交易日中 {fit.samples} 组完整观测。
        {fit.symbol === 'SPY'
          ? 'SPY 本身为研究对象，剔除市场项。'
          : '控制其他因子后，估计标的同期日收益率的变化。'}
      </p>
      <div className="mx-grid">
        <table>
          <thead>
            <tr>
              {['因子', '因子变动', '收益变化 · 百分点', '约 95% 区间', '方向', '滚动估计'].map(
                (name) => (
                  <th key={name}>{name}</th>
                ),
              )}
            </tr>
          </thead>
          <tbody>
            {fit.rows.map((r) => (
              <tr key={r.code}>
                <td>
                  {r.name}
                  <small>{r.code}</small>
                </td>
                <td>{r.shock}</td>
                <td>{number(r.beta, true, 3)}</td>
                <td>
                  {number(r.low, true, 3)} 至 {number(r.high, true, 3)}
                </td>
                <td>{r.low > 0 ? '同向' : r.high < 0 ? '反向' : <small>区间跨零</small>}</td>
                <td title={r.path.map((v, i) => fit.dates[i] + '  ' + number(v, true, 3)).join('\n')}>
                  <Spark values={r.path} dots />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <small>
        每 21 个交易日移动一次。区间来自 Huber 回归与 5 期 Newey–West
        修正，反映同期关联，不能用于推断因果或未来收益。
      </small>
    </>
  )
}

function Notes({ d }: { d: Payload }) {
  const v = d.volatility
  return (
    <details className="mmkt-notes">
      <summary>数据范围、版本与计算口径</summary>
      <p>
        全复权日线取本机当前版本，交易日不晚于 {d.session}。主要证券最近入库 {d.ingested || '未知'}{' '}
        美东。复权和行情修订可能晚于所选日期。未按当前股票名单反推历史样本。
      </p>
      <p>
        风格与行业表选取 ETF 代表相应资产。相对收益按两者全复权价格比的区间变化计算。
        市场广度覆盖连续两个交易日成交量均为正的本机证券，含基金等品种。涨跌家数线从零起算，
        每天累加上涨与下跌家数之差，同一证券可在不同日期重复计入。
      </p>
      <p>
        VIX 是约 30 天的期权隐含波动，已实现波动用 SPY 20 个交易日对数收益样本标准差乘以 √252 年化。
        {v &&
          '共同观测日 ' +
            v.date +
            '，VIX ' +
            number(v.implied) +
            '，年化已实现波动 ' +
            percent(v.realized) +
            '。'}
        隐含波动面向未来，已实现波动基于过去，差值只作对照。
      </p>
      <p>
        宏观输入在美东 {d.asof} 的 ALFRED
        版本截面上重建。日收益、美元与油价按简单百分比变化计算，实际利率和信用利差按基点变化。
        只比较相邻交易日的共同数据，缺值不补。窗口覆盖低于 80%、因子共线或拟合不稳定时暂停估计。
      </p>
      <div className="mx-grid">
        <table>
          <thead>
            <tr>
              {['来源', '最新观测', '对应版本', '档案起点', '核对至'].map((label) => (
                <th key={label}>{label}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {d.sources.map((s) => (
              <tr key={s.code}>
                <td>
                  {s.code} <Link url={'https://alfred.stlouisfed.org/series?seid=' + s.code} />
                </td>
                <td>{s.latest || '无可用版本'}</td>
                <td>{s.vintage || '—'}</td>
                <td>{s.since || '—'}</td>
                <td>{s.through || '—'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  )
}

function Display({ d, asof, selection, remember }: View & { d: Payload }) {
  const [symbol, setSymbol] = useState(d.fit.symbol)
  const [period, setPeriod] = useState(d.fit.window)
  const [fit, show] = useState<Fit>(d.fit)
  const [busy, wait] = useState(false)
  const [error, fail] = useState('')
  const serial = useRef(0)
  const panel = useRef<HTMLElement>(null)
  useEffect(
    () => () => {
      serial.current += 1
    },
    [],
  )
  async function estimate(ticker: string, size: number) {
    const id = ++serial.current
    const target = ticker.trim().toUpperCase()
    setSymbol(target)
    setPeriod(size)
    wait(true)
    fail('')
    try {
      const next = await api<Payload>('macro_lab', {
        section: 'macroMarkets',
        asof,
        symbol: target,
        window: size,
        only: 'fit',
      })
      if (serial.current !== id) return
      if (!next.fit || next.session !== d.session || next.asof !== d.asof)
        fail(next.message || '行情已更新，请重新打开本页核对日期。')
      else {
        show(next.fit)
        if (!next.fit.message) remember({ symbol: target, window: size })
      }
    } catch (e) {
      if (serial.current === id) fail(String(e))
    } finally {
      if (serial.current === id) wait(false)
    }
  }
  return (
    <section className="mmkt-view mx-panel">
      <div className="rs-row">
        <b>市场内部</b>
        <small>收盘 {d.session} · 美东</small>
        {d.stale && <small className="gold">本机行情滞后超过一周</small>}
        <small className="rs-end">{asof ? '历史重建 · ' : ''}本机全复权日线，可能含事后修订</small>
      </div>
      <Pulse d={d} />
      <AdvanceLine d={d} />
      <div className="mmkt-split">
        <Participation b={d.breadth} />
        <Rotation
          d={d}
          group={selection.group}
          show={(group) => remember({ group })}
          pick={(s) => {
            void estimate(s, period)
            panel.current?.scrollIntoView({ block: 'nearest' })
          }}
        />
      </div>
      <section className="mmkt-fit" ref={panel}>
        <form
          className="rs-row"
          onSubmit={(e) => {
            e.preventDefault()
            void estimate(symbol, period)
          }}
        >
          <b>条件敏感度</b>
          <input
            aria-label="敏感度证券代码"
            value={symbol}
            onChange={(e) => setSymbol(e.target.value.toUpperCase())}
            maxLength={15}
            spellCheck={false}
            autoComplete="off"
            placeholder="证券代码"
          />
          <select
            aria-label="敏感度窗口"
            value={period}
            onChange={(e) => setPeriod(Number(e.target.value))}
          >
            {[63, 126, 252].map((n) => (
              <option key={n} value={n}>
                {n} 个交易日
              </option>
            ))}
          </select>
          <button type="submit" disabled={busy || !symbol.trim()}>
            重新估计
          </button>
        </form>
        {busy ? (
          <p role="status">对齐宏观版本与相邻交易日…</p>
        ) : error ? (
          <p className="rs-error" role="alert">
            {error}
          </p>
        ) : (
          <Betas fit={fit} />
        )}
      </section>
      <Notes d={d} />
    </section>
  )
}

function Session({ asof, selection, remember, stamp }: View & { stamp?: number }) {
  const [received, set] = useState<{ value: Payload; stamp?: number }>()
  const data = received?.value
  const [revision, reload] = useState(0)
  const [error, fail] = useState('')
  useEffect(() => {
    let live = true
    fail('')
    api<Payload>('macro_lab', {
      section: 'macroMarkets',
      symbol: selection.symbol,
      window: selection.window,
      asof,
    })
      .then((next) => {
        if (live) set({ value: next, stamp })
      })
      .catch((e) => {
        if (live) fail(String(e))
      })
    return () => {
      live = false
    }
  }, [asof, revision, stamp])
  const notice = (error || (data && !data.session)) && (
    <div className="rs-row">
      <p>{error || data?.message || '当前没有可计算的本机全复权日线。'}</p>
      {error && data?.session && <small>保留上次收盘结果</small>}
      <button type="button" onClick={() => reload(revision + 1)}>
        重试
      </button>
    </div>
  )
  if (!data?.session)
    return notice || <Loading variant="page" label="核对本机成交、全复权价格与 ALFRED 历史版本" />
  return (
    <>
      {notice}
      <Display
        key={data.session + '/' + received?.stamp}
        d={data}
        asof={asof}
        selection={selection}
        remember={remember}
      />
    </>
  )
}

export default function MacroMarkets({ asof = '', stamp }: { asof?: string; stamp?: number }) {
  const [selection, setSelection] = useState<Selection>({ symbol: 'QQQ', window: 126, group: 'indices' })
  return (
    <Session
      key={asof || 'latest'}
      stamp={stamp}
      asof={asof}
      selection={selection}
      remember={(patch) => setSelection((prev) => ({ ...prev, ...patch }))}
    />
  )
}
