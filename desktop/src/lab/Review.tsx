import { useEffect, useState, useMemo } from 'react'
import { invoke } from '@tauri-apps/api/core'
import { Chart } from '../Chart'
import { minuteBars, type Frame, type useMarket } from '../useMarket'
import type { Bar, Mode } from '../model'
import { num, pct, type Trade, type Result, type RecordRow, type Day } from './types'
export type Market = ReturnType<typeof useMarket>
const labels: Record<string, string> = {
  date: '交易日',
  id: '单号',
  signal: '信号',
  entryDate: '买入日',
  exitDate: '卖出日',
  entry: '买价',
  exit: '卖价',
  symbol: '代码',
  qty: '数量',
  entryQty: '买入股数',
  weight: '仓位',
  fee: '费用',
  slip: '滑点',
  gross: '毛利',
  net: '净利',
  ret: '净收益率',
  mfe: 'MFE',
  mae: 'MAE',
  days: '持有日',
  reason: '原因',
  buyReason: '买入理由',
  sellReason: '卖出理由',
  factors: '因子',
  exitFactors: '离场因子',
  exitSignal: '卖出信号',
  phase: '成交时点',
  income: '股息',
  ambiguous: '路径不确定',
  split: '拆股系数',
  message: '内容',
  status: '状态',
  detail: '说明',
  kind: '类型',
  price: '价格',
  fill: '成交价',
  cash: '现金',
  basis: '成本',
  value: '市值',
  since: '建仓日',
  stale: '沿用估值',
  reference: '参考价',
}
function display(k: string, v: unknown) {
  if (v == null) return '—'
  if (typeof v === 'boolean') return v ? '是' : '否'
  if (typeof v === 'object') return JSON.stringify(v)
  if (typeof v === 'number')
    return ['ret', 'weight', 'mfe', 'mae'].includes(k)
      ? pct(v)
      : ['id', 'days'].includes(k)
        ? String(v)
        : num(v, 4)
  return String(v)
}
export function Rows({ rows, keys }: { rows: RecordRow[]; keys: string }) {
  const [n, more] = useState(200)
  const cols = keys.split(' ')
  return !rows.length ? (
    <div className="help">无记录</div>
  ) : (
    <>
      <table>
        <thead>
          <tr>
            {cols.map((k) => (
              <th key={k}>{labels[k] || k}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.slice(0, n).map((x, i) => (
            <tr key={i}>
              {cols.map((k) => (
                <td key={k}>{display(k, x[k])}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
      {rows.length > n && (
        <button onClick={() => more(n + 200)}>
          继续加载 · {n} / {rows.length}
        </button>
      )}
    </>
  )
}
const holdingKeys = 'symbol qty weight price basis value since stale'
const orderKeys =
  'date id symbol status signal kind qty price fill phase fee slip cash reason detail factors'
export function Ledger({ res, tab }: { res: Result; tab: string }) {
  const [i, set] = useState(res.days.length - 1),
    [q, find] = useState(''),
    [play, start] = useState(false)
  const d = res.days[i]
  useEffect(() => {
    if (!play) return
    if (i >= res.days.length - 1) {
      start(false)
      return
    }
    const t = setTimeout(() => set(i + 1), 700)
    return () => clearTimeout(t)
  }, [i, play])
  if (tab === '订单' || tab === '日志')
    return (
      <>
        <div className="tools">
          <input placeholder="搜索记录" value={q} onChange={(e) => find(e.target.value)} />
        </div>
        <div className="scroll">
          <Rows
            rows={(tab === '订单' ? res.orders : res.logs).filter(
              (o) => !q || JSON.stringify(o).toLowerCase().includes(q.toLowerCase()),
            )}
            keys={tab === '订单' ? orderKeys : 'date message'}
          />
        </div>
      </>
    )
  return (
    <>
      <div className="tools">
        <button disabled={!i} onClick={() => set(i - 1)}>
          上一日
        </button>
        <select value={i} onChange={(e) => set(+e.target.value)}>
          {res.days.map((x, k) => (
            <option key={k} value={k}>
              {x.date}
            </option>
          ))}
        </select>
        <button disabled={i === res.days.length - 1} onClick={() => set(i + 1)}>
          下一日
        </button>
        <input
          type="range"
          style={{ flex: 1 }}
          min="0"
          max={res.days.length - 1}
          value={i}
          onChange={(e) => set(+e.target.value)}
        />
        <button
          onClick={() => {
            if (i === res.days.length - 1) set(0)
            start(!play)
          }}
        >
          {play ? '暂停' : '播放'}
        </button>
      </div>
      <div className="scroll">
        <div className="tools">
          资产 {num(d.equity)}　可用现金 {num(d.cash)}　应收股息 {num(d.receivable ?? 0)}　持仓{' '}
          {pct(d.invested)}　当日 {pct(d.daily)}　{d.rebalance ? '调仓日' : '非调仓日'}
        </div>
        <Rows rows={d.holdings} keys={holdingKeys} />
        {tab === '逐日回放' && (
          <>
            <h4>候选与因子</h4>
            <Rows rows={d.candidates} keys="symbol factors" />
            <h4>策略决策</h4>
            <Rows rows={d.decisions} keys="symbol kind weight qty price reason factors" />
            <h4>当日订单事件</h4>
            <Rows rows={res.orders.filter((x) => x.date === d.date)} keys={orderKeys} />
            <h4>运行日志</h4>
            <Rows rows={res.logs.filter((x) => x.date === d.date)} keys="date message" />
          </>
        )}
      </div>
    </>
  )
}

function Linked({
  trade: t,
  mode,
  market: m,
  days,
  back,
}: {
  trade: Trade
  mode: Mode
  market: Market
  days: Day[]
  back: () => void
}) {
  const [zoom, zoomTo] = useState('')
  const [frame, set] = useState<Frame>(),
    [error, fail] = useState('')
  const overlay = useMemo(
    () => ({
      entry: t.entryDate,
      exit: t.exitDate,
      buy: t.entry,
      sell: t.exit,
      levels: days
        .filter((d) => d.date >= t.entryDate && d.date <= t.exitDate && d.levels[t.symbol])
        .map((d) => ({ time: d.date, ...d.levels[t.symbol] })),
    }),
    [days, t],
  )
  useEffect(() => {
    let ok = true
    async function read() {
      if (!m.catalog) throw Error('请先连接行情')
      if (zoom) {
        const all = await minuteBars(m.catalog, t.symbol, 'm5', zoom + 'T23:59')
        if (!ok) return
        const bars = all.filter((b) => b.time.startsWith(zoom))
        if (!bars.length) throw Error('该交易日无常规时段分钟线')
        set({
          bars,
          symbol: t.symbol,
          period: 'm5',
          mode: 'raw',
          cut: zoom + 'T23:59',
          more: false,
          catalog: m.catalog,
          quotes: [],
          started: 0,
          readAt: '',
        })
        return
      }
      let bars: Bar[] = []
      do {
        const chunk = await invoke<Bar[]>('bars', {
          symbol: t.symbol,
          mode,
          period: 'day',
          until: t.exitDate,
          before: bars[0]?.time || null,
          limit: 512,
        })
        if (!ok) return
        bars = [...chunk, ...bars]
        if (chunk.length < 512) break
      } while (bars[0].time >= t.entryDate)
      if (!bars.some((b) => b.time === t.entryDate) || bars.at(-1)?.time !== t.exitDate)
        throw Error('当前行情源缺少成交日，无法准确标记')
      set({
        bars,
        symbol: t.symbol,
        period: 'day',
        mode,
        cut: t.exitDate,
        more: false,
        catalog: m.catalog,
        quotes: [],
        started: 0,
        readAt: '',
      })
    }
    set(undefined)
    fail('')
    read().catch((e) => {
      if (ok) fail(String(e))
    })
    return () => {
      ok = false
    }
  }, [t, mode, m.catalog, zoom])
  const ma = m.prefs.ma
  return (
    <>
      <div className="tools">
        <button className="active" onClick={back}>
          ‹ 返回交易
        </button>
        <strong>{t.symbol}</strong>
        {t.entryDate} → {t.exitDate}　{pct(t.ret)}
        {m.catalog?.minute && (
          <>
            <button className={!zoom ? 'active' : ''} onClick={() => zoomTo('')}>
              日线
            </button>
            <button className={zoom === t.entryDate ? 'active' : ''} onClick={() => zoomTo(t.entryDate)}>
              买入日 5分
            </button>
            {t.exitDate !== t.entryDate && (
              <button className={zoom === t.exitDate ? 'active' : ''} onClick={() => zoomTo(t.exitDate)}>
                卖出日 5分
              </button>
            )}
          </>
        )}
        <small>
          {zoom ? '常规时段 · 日线成交无分钟定位' : '当前行情源 · 持有区间着色 · 保护线按日显示'}
        </small>
      </div>
      <div className="grow review">
        {frame ? (
          <Chart
            overlay={frame.period === 'day' ? overlay : undefined}
            frame={frame}
            prefs={m.prefs}
            star={m.star}
            toggle={(n) => m.change({ ma: ma.includes(n) ? ma.filter((x) => x !== n) : [...ma, n] })}
            range={() => {}}
            more={() => {}}
          />
        ) : (
          <p>{error || '读取行情…'}</p>
        )}
        <div className="scroll details">
          {Object.entries(t).map(([k, v]) => (
            <div key={k}>
              <small>{labels[k] || k}</small>
              {display(k, v)}
            </div>
          ))}
        </div>
      </div>
    </>
  )
}
export function Trades({ res, market, mode }: { res: Result; market: Market; mode: Mode }) {
  const [q, edit] = useState(''),
    [side, filter] = useState('全部'),
    [min, set] = useState(0),
    [sort, order] = useState('exitDate'),
    [desc, dir] = useState(true),
    [trade, pick] = useState<Trade>(),
    [n, more] = useState(200)
  const rows = res.trades
    .filter(
      (t) =>
        t.symbol.includes(q) &&
        t.days >= min &&
        (side === '全部' || (side === '盈利' ? t.net > 0 : side === '亏损' ? t.net < 0 : t.ambiguous)),
    )
    .sort(
      (a, b) =>
        (desc ? -1 : 1) *
        (typeof a[sort] === 'number'
          ? Number(a[sort]) - Number(b[sort])
          : String(a[sort]).localeCompare(String(b[sort]))),
    )
  if (trade)
    return (
      <Linked trade={trade} days={res.days} back={() => pick(undefined)} market={market} mode={mode} />
    )
  const keys =
    'symbol entryDate exitDate net ret days entry exit qty weight fee slip gross mfe mae signal buyReason sellReason ambiguous'.split(
      ' ',
    )
  return (
    <>
      <div className="tools">
        <input placeholder="证券代码" value={q} onChange={(e) => edit(e.target.value.toUpperCase())} />
        <select value={side} onChange={(e) => filter(e.target.value)}>
          {['全部', '盈利', '亏损', '路径不确定'].map((s) => (
            <option key={s}>{s}</option>
          ))}
        </select>
        最少持有{' '}
        <input
          style={{ width: 70 }}
          type="number"
          min={0}
          value={min}
          onChange={(e) => set(+e.target.value)}
        />{' '}
        日<small>{rows.length} 笔 · 点击表头排序，点击行查看行情</small>
      </div>
      <div className="scroll">
        <table>
          <thead>
            <tr>
              {keys.map((k) => (
                <th
                  key={k}
                  onClick={() => {
                    order(k)
                    dir(sort !== k || !desc)
                  }}
                >
                  {labels[k]}
                  {sort === k ? (desc ? ' ↓' : ' ↑') : ''}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.slice(0, n).map((t, i) => (
              <tr key={i} onClick={() => pick(t)} style={{ cursor: 'pointer' }}>
                {keys.map((k) => (
                  <td key={k} className={k === 'net' || k === 'ret' ? (t.net < 0 ? 'neg' : 'pos') : ''}>
                    {display(k, t[k])}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
        {rows.length > n && <button onClick={() => more(n + 200)}>继续加载</button>}
        {!rows.length && <p>无符合条件的平仓交易，期末资产包含未平仓持仓。</p>}
      </div>
    </>
  )
}
