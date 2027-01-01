import { memo, useCallback, useEffect, useMemo, useState, type ReactNode } from 'react'
import { ArrowUpRight, ChevronDown, ChevronUp } from 'lucide-react'
import { api, Link } from './researchShared'
import { useQuoteFeed } from './macroQuoteFeed'
import { CryptoStrip, QuoteTile, Intraday, ReferenceChoice, useQuotePreference } from './MacroLiveQuotes'
import { MarketReports } from './MacroPriceReports'
import { macroTime } from './macroShared'
import { type N, type Price, type Report, type Props, num, delta } from './macroReport'
function PriceDetail({
  price,
  close,
  choose,
}: {
  price: Price
  close: () => void
  choose?: Props['choose']
}) {
  const [index, hover] = useState<number>()
  const [period, setPeriod] = useState<'intraday' | 'daily'>('intraday')
  const samples = price.samples || []
  const intraday = samples.length > 1 && (period === 'intraday' || price.rows.length < 2)
  const data: [string, number][] = intraday ? samples.map(([s, v]) => [macroTime(s), v]) : price.rows
  const range = data.map((r) => r[1])
  const low = Math.min(...range),
    high = Math.max(...range)
  const step = 550 / Math.max(1, data.length - 1)
  const xs = data.map((_, i) =>
    intraday
      ? (550 * (samples[i][0] - samples[0][0])) /
        Math.max(1, samples[samples.length - 1][0] - samples[0][0])
      : step * i,
  )
  function nearest(x: number) {
    return xs.reduce((best, point, i) => (Math.abs(point - x) < Math.abs(xs[best] - x) ? i : best), 0)
  }
  const y = (v: number) => (high === low ? 38 : 73 - ((v - low) / (high - low)) * 68)
  const current = Math.min(index ?? data.length - 1, data.length - 1)
  return (
    <section className="mc-instrument">
      <div>
        <div className="rs-row">
          <b>
            {price.title} · {price.key}
          </b>
          <small>{price.unit}</small>
          <button className="rs-end" onClick={close}>
            收起
          </button>
        </div>
        <p>
          {price.source} <Link url={price.url} />
          {price.method && (
            <>
              　公式 <Link url={price.method} />
            </>
          )}
        </p>
        {['DXY', 'DCOILWTICO', 'XAU'].includes(price.key) && price.value != null && (
          <p>
            <strong>{num(price.value, price.key === 'DXY' ? 3 : 2)}</strong> {price.unit}　{price.date}
          </p>
        )}
        {price.note && <p>{price.note}</p>}
        {price.observed && <small>供应商更新时间 {macroTime(price.observed)} 美东</small>}
        {price.revisionAt && <p>财政部 XML 更新 {macroTime(price.revisionAt)} 美东</p>}
        {price.referenceDate && (
          <p>
            FRED 对照　{price.referenceDate}　{num(price.referenceValue)}%
          </p>
        )}
        {price.comparisonUrl && (
          <p>
            对照曲线 <Link url={price.comparisonUrl} />
          </p>
        )}
        {choose && (
          <button onClick={() => choose(price.key)}>
            {price.revisionAt ? '查看 FRED 对照' : '查看原始序列'} <ArrowUpRight size={14} />
          </button>
        )}
      </div>
      {data.length > 1 ? (
        <div>
          {samples.length > 1 && (
            <div className="mc-ticks">
              {price.rows.length > 1 &&
                (['intraday', 'daily'] as const).map((p) => (
                  <button
                    key={p}
                    aria-pressed={p === period}
                    onClick={() => {
                      hover(undefined)
                      setPeriod(p)
                    }}
                  >
                    {p === 'intraday' ? '日内' : '每日'}
                  </button>
                ))}
              <small>
                {intraday ? '美东日内 · 本机采样' : '美东每日末次记录'} · {data.length} 笔
              </small>
            </div>
          )}
          <div className="rs-row">
            <small>{data[current][0]}</small>
            <strong>
              {num(data[current][1], 3)} {price.unit}
            </strong>
            <small className="rs-end">
              {intraday
                ? '距首笔　' + delta(100 * (data[current][1] / data[0][1] - 1))
                : '20 期变化　' + delta(price.month, price.deltaUnit)}
            </small>
          </div>
          <svg
            role="slider"
            tabIndex={0}
            aria-label={price.title + ' 最近可用观测'}
            aria-valuemin={1}
            aria-valuemax={data.length}
            aria-valuenow={current + 1}
            aria-valuetext={data[current][0] + ' ' + num(data[current][1], 3) + price.unit}
            onKeyDown={(event) => {
              const next: Record<string, number> = {
                ArrowLeft: current - 1,
                ArrowRight: current + 1,
                Home: 0,
                End: data.length - 1,
              }
              if (!Object.hasOwn(next, event.key)) return
              event.preventDefault()
              hover(Math.min(data.length - 1, Math.max(0, next[event.key])))
            }}
            onBlur={() => hover(undefined)}
            viewBox="0 0 550 78"
            preserveAspectRatio="none"
            onMouseLeave={() => hover(undefined)}
            onMouseMove={(event) => {
              const rect = event.currentTarget.getBoundingClientRect()
              hover(nearest(((event.clientX - rect.left) / rect.width) * 550))
            }}
          >
            <path
              vectorEffect="non-scaling-stroke"
              fill="none"
              stroke="var(--app-accent)"
              strokeWidth="1.6"
              d={data
                .map(
                  (r, i) =>
                    (i === 0 || (intraday && samples[i][0] - samples[i - 1][0] > 900) ? 'M' : 'L') +
                    [xs[i], y(r[1])].join(','),
                )
                .join(' ')}
            />
            {intraday &&
              data.map((r, i) => (
                <circle
                  key={i}
                  cx={xs[i]}
                  cy={y(r[1])}
                  r={data.length < 40 ? 1.8 : 0.8}
                  fill="var(--app-accent)"
                />
              ))}
            <line
              x1={xs[current]}
              x2={xs[current]}
              y1="0"
              y2="78"
              stroke="var(--muted)"
              strokeDasharray="3 3"
            />
          </svg>
          <div className="rs-row">
            <small>{data[0][0]}</small>
            <small className="rs-end">{data.at(-1)![0]}</small>
          </div>
        </div>
      ) : (
        <p>
          {price.stale
            ? '最近观测已过期，暂停使用。'
            : data.length
              ? '本机尚未留存可比前值，暂不绘制走势。'
              : '该时点没有可用报价。'}
        </p>
      )}
    </section>
  )
}

type ProxyData = {
  session?: string
  stale: boolean
  ingested?: string
  items: { symbol: string; name: string; rows: [string, N][]; level: N; one: N; month: N; quarter: N }[]
}
const proxyMap: Record<string, string[]> = { XAU: ['GLD'], DGS10: ['IEF', 'TLT', 'SGOV'], DXY: ['UUP'] }

function FundCompare({ code, asof }: { code: string; asof: string }) {
  const [reply, load] = useState<{ data?: ProxyData; error?: boolean }>()
  useEffect(() => {
    let open = true
    api<ProxyData>('macro_lab', { section: 'macroMarkets', only: 'proxies', asof })
      .then((data) => {
        if (open) load({ data })
      })
      .catch(() => {
        if (open) load({ error: true })
      })
    return () => {
      open = false
    }
  }, [asof])
  const funds =
    reply?.data?.items?.filter((f) => proxyMap[code]?.includes(f.symbol) && f.level != null) || []
  if (!reply) return <small>正在读取 ETF 历史对照…</small>
  if (!funds.length) return <small>本机暂无同期 ETF 对照行情。</small>
  return (
    <div className="mc-funds">
      <div className="rs-row">
        <b>ETF 对照</b>
        <small>
          {reply.data?.session} · 本机全复权日线{reply.data?.stale ? ' · 行情滞后' : ''}
        </small>
      </div>
      {funds.map((f) => {
        const vs = f.rows.flatMap((r) => (r[1] == null ? [] : [r[1]]))
        const min = Math.min(...vs)
        const range = Math.max(...vs) - min
        const path = f.rows
          .map((r, i) =>
            r[1] == null
              ? ''
              : (i === 0 || f.rows[i - 1][1] == null ? 'M' : 'L') +
                (i * 240) / Math.max(1, f.rows.length - 1) +
                ',' +
                (range ? 42 - (39 * (r[1] - min)) / range : 22),
          )
          .join(' ')
        return (
          <div key={f.symbol} className="mc-fund-line">
            <div>
              <strong>{f.symbol}</strong>　{f.name}
            </div>
            <svg
              viewBox="0 0 240 46"
              preserveAspectRatio="none"
              aria-label={f.symbol + ' 最近交易日全复权走势'}
            >
              <path
                d={path}
                vectorEffect="non-scaling-stroke"
                fill="none"
                stroke="var(--app-accent)"
                strokeWidth="1.4"
              />
            </svg>
            <div>
              <small>1 日</small>
              {delta(f.one)}
            </div>
            <div>
              <small>20 日</small>
              {delta(f.month)}
            </div>
            <div>
              <small>63 日</small>
              {delta(f.quarter)}
            </div>
          </div>
        )
      })}
      <small>
        仅作事后对照，可能包含后续复权修订。
        {code === 'XAU'
          ? 'GLD 跟踪黄金，基金回报受费用与交易价格影响。'
          : code === 'DXY'
            ? 'UUP 持有美元指数期货，回报还受展期和抵押品收益影响。'
            : '债券 ETF 展示含分配的价格回报，收益率与债券价格通常反向变化。'}
      </small>
    </div>
  )
}

const Detail = memo(PriceDetail)
const Reports = memo(MarketReports)
const Funds = memo(FundCompare)

// Reserve the same six slots used by the full environment report. Before it
// arrives, only independently timestamped quotes and valid FRED daily cache
// entries are eligible. Historical views never call this path.
const core = [
  ['XAU', '黄金', '美元'],
  ['DGS10', '10 年期美债收益率', '%'],
  ['DXY', '美元指数', '点'],
  ['DFII10', '10 年实际利率', '%'],
  ['BAMLH0A0HYM2', '高收益债利差', '%'],
  ['VIXCLS', 'VIX 波动率', '点'],
] as const
function marketPreview(snapshots: Props['snapshots']): Price[] {
  const day = macroTime(Date.now() / 1000).slice(0, 10)
  const oldest = new Date(Date.parse(day) - 12 * 86400000).toISOString().slice(0, 10)
  return core.map(([key, title, unit]) => {
    const series = snapshots?.[key]
    const latest = series?.rows.at(-1)
    const valid = latest && latest[0] >= oldest && latest[0] <= day && Number.isFinite(latest[1])
    return {
      key,
      title,
      unit,
      date: valid ? latest[0] : null,
      value: valid ? latest[1] : null,
      source: valid ? 'FRED · ' + key + ' · 日值缓存' : '等待来源',
      url: valid ? 'https://fred.stlouisfed.org/series/' + key : '',
      stale: false,
      month: null,
      change: null,
      deltaUnit: '',
      rows: valid && series ? series.rows : [],
      note: valid && series?.failed ? '上次更新失败，显示已缓存的日值。' : undefined,
    }
  })
}

export function PriceTape({
  report,
  snapshots,
  choose,
  children,
}: {
  report?: Report
  snapshots?: Props['snapshots']
  choose: Props['choose']
  children: ReactNode
}) {
  const [selected, set] = useState('')
  const [more, expand] = useState(false)
  const live = report?.head.live ?? true
  const feed = useQuoteFeed(live)
  const prices = useMemo(() => report?.prices ?? marketPreview(snapshots), [report, snapshots])
  const choice = useQuotePreference()
  const dismiss = useCallback(() => set(''), [])
  const visible = useMemo(
    () =>
      (more ? prices : prices.slice(0, 6)).map((p) =>
        p.key === 'XAU' && feed.spot && (feed.spot.observed ?? 0) >= (p.observed ?? 0)
          ? { ...p, ...feed.spot }
          : p,
      ),
    [more, prices, feed.spot],
  )
  const item = visible.find((p) => p.key === selected)
  useEffect(() => {
    if (!item && selected) set('')
  }, [selected, item])
  return (
    <>
      <div className="mc-stamp">
        {children}
        <CryptoStrip feed={feed} />
        {prices.length > 6 && (
          <button type="button" aria-expanded={more} onClick={() => expand(!more)}>
            {more ? '收起行情' : '更多行情'}
            {more ? <ChevronUp size={13} /> : <ChevronDown size={13} />}
          </button>
        )}
      </div>
      <div className="mc-tape" aria-label="核心市场观测">
        {visible.map((p) => (
          <QuoteTile
            key={p.key}
            price={p}
            referenceOnly={choice.pinned.has(p.key)}
            feed={feed}
            live={live}
            preview={!report}
            pressed={selected === p.key}
            select={() => set(selected === p.key ? '' : p.key)}
          />
        ))}
      </div>
      {item && live && (
        <>
          <ReferenceChoice price={item} choice={choice} />
          <Intraday price={item} feed={feed} />
        </>
      )}
      {item && (report || item.value != null) && (
        <Detail
          key={item.key}
          price={item}
          close={dismiss}
          choose={live && !['DXY', 'XAU'].includes(item.key) ? choose : undefined}
        />
      )}
      {item && <Reports price={item} />}
      {item && report && proxyMap[item.key] && (
        <Funds
          key={item.key + report.head.asof}
          code={item.key}
          asof={report.head.live ? '' : report.head.asof}
        />
      )}
    </>
  )
}
