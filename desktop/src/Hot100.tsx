import { useEffect } from 'react'
import { Loading } from './Loading'
import { RefreshCw } from 'lucide-react'
import { useTask } from './researchShared'
import { SpotPrice, fresh, spotTitle, useVisibleStocks, type Book } from './StockQuotes'
import { change } from './model'
import './hot100.css'

export type Hot100Row = {
  rank: number
  symbol: string
  company: string
  price: number | null
  day: number | null
  week: number | null
  month: number | null
  dollarVolume: number | null
}
export type Hot100Data = {
  source: string
  fetched: number
  asOf?: string | null
  stale?: boolean
  cached?: boolean
  error?: string
  items: Hot100Row[]
}
const hotPercent = (value: number | null) =>
  value == null ? '—' : `${value > 0 ? '+' : ''}${value.toFixed(2)}%`
const hotDollar = (value: number | null) => {
  if (value == null) return '—'
  const units = [
    [1e12, 'T'],
    [1e9, 'B'],
    [1e6, 'M'],
    [1e3, 'K'],
  ] as const
  const unit = units.find(([size]) => value >= size)
  return unit ? `$${(value / unit[0]).toFixed(2)}${unit[1]}` : `$${value.toFixed(0)}`
}

export default function Hot100Group({
  active,
  selected,
  choose,
  book,
  subscribe,
  report,
  cached,
  remember,
}: {
  active: boolean
  selected: string
  choose: (symbol: string) => void
  book?: Book
  subscribe: boolean
  report: (symbols: string) => void
  cached?: Hot100Data
  remember: (data: Hot100Data) => void
}) {
  const t = useTask<Hot100Data>('hot100')
  const data = t.data || cached
  useEffect(() => {
    if (t.data) remember(t.data)
  }, [t.data, remember])
  useEffect(() => {
    if (!active) return
    const fetched = data?.fetched || 0
    if (!fetched || Date.now() / 1000 - fetched > 6 * 3600) void t.run({})
  }, [active])
  const rows = data?.items || []
  const list = useVisibleStocks(subscribe, rows.map((row) => row.symbol).join(','), report)
  return (
    <div className="hot100-group">
      <div className="hot100-group-head" title={data?.source || 'PerpScreen'}>
        <small role="status">
          {t.busy
            ? data
              ? '刷新中…'
              : '正在获取榜单…'
            : t.notice
              ? data
                ? '刷新失败 · 旧榜单'
                : '读取失败'
              : data?.stale
                ? '刷新失败 · 旧缓存'
                : data?.cached || (cached && !t.data)
                  ? '本地缓存'
                  : data
                    ? '已更新'
                    : '等待数据'}
          {data?.asOf ? ` · ${data.asOf}` : ''}
        </small>
        <button
          type="button"
          title="刷新每日热度100"
          aria-label="刷新每日热度100"
          disabled={t.busy}
          onClick={() => void t.run({ refresh: true })}
        >
          <RefreshCw size={14} className={t.busy ? 'spin' : ''} />
        </button>
      </div>
      {!t.busy &&
        (t.notice || (data?.error && <div className="hot100-group-state warning">{data.error}</div>))}
      {rows.length > 0 ? (
        <>
          <div className="hot100-group-columns" aria-hidden="true">
            <span>排名　代码</span>
            <span>{book ? book.source + ' / 日涨跌' : '日涨跌 / 成交额'}</span>
          </div>
          <div className="hot100-group-list" ref={list}>
            {rows.map((row) => {
              const spot = book?.quotes[row.symbol]
              const delta = spot && change(spot.close, spot.previous)
              return (
                <button
                  type="button"
                  key={row.symbol}
                  data-symbol={row.symbol}
                  aria-current={selected === row.symbol || undefined}
                  className={selected === row.symbol ? 'hot100-group-row current' : 'hot100-group-row'}
                  onClick={() => choose(row.symbol)}
                  title={
                    `${row.symbol} · ${row.company} · 榜单成交额 ${hotDollar(row.dollarVolume)}` +
                    (book ? ' · ' + spotTitle(book, spot) : '')
                  }
                >
                  <span className="hot100-group-name">
                    <em>{row.rank}</em>
                    <strong>{row.symbol}</strong>
                    <small>
                      {book && spot
                        ? fresh(book, spot)
                          ? spot.time.slice(11, 19) + ' ET'
                          : (book.state === 'closed' ? '' : '旧 ') + spot.time.slice(5, 16)
                        : row.company}
                    </small>
                  </span>
                  <span className="hot100-group-metrics">
                    {book ? (
                      <>
                        <b className={delta?.tone}>
                          <SpotPrice book={book} symbol={row.symbol} />
                        </b>
                        <small className={delta?.tone}>{delta?.pct || '—'}</small>
                      </>
                    ) : (
                      <>
                        <b className={row.day ? (row.day > 0 ? 'up' : 'down') : ''}>
                          {hotPercent(row.day)}
                        </b>
                        <small>{hotDollar(row.dollarVolume)}</small>
                      </>
                    )}
                  </span>
                </button>
              )
            })}
          </div>
        </>
      ) : t.busy ? (
        <Loading label="读取排名与成交额" />
      ) : (
        !t.notice &&
        !data?.error && <div className="hot100-group-state">暂无榜单数据，点击右上角刷新。</div>
      )}
    </div>
  )
}
