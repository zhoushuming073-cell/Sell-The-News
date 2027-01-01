import { useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import {
  createSeriesMarkers,
  CandlestickSeries,
  ColorType,
  CrosshairMode,
  TickMarkType,
  HistogramSeries,
  LineSeries,
  createChart,
  type UTCTimestamp,
  type Time,
} from 'lightweight-charts'
import { Star } from 'lucide-react'
import {
  periods,
  widthOf,
  windows,
  palette,
  change,
  price,
  exact,
  average,
  dayName,
  type Settings,
} from './model'
import type { Frame } from './useMarket'

// Use exchange clock labels on a UTC axis so macOS locale cannot move the session.
function chartTime(t: string): Time {
  return t.includes('T') ? ((Date.parse(t + 'Z') / 1000) as UTCTimestamp) : t
}
export function terminal(el: HTMLDivElement, minute: boolean, onPaint?: () => void) {
  const chart = createChart(el, {
    autoSize: true,
    layout: {
      background: { type: ColorType.Solid, color: '#0d1012' },
      textColor: '#a1aab1',
      fontFamily: '-apple-system, system-ui',
      fontSize: 12,
      attributionLogo: true,
      panes: { separatorColor: '#292f33', enableResize: false },
    },
    grid: { vertLines: { color: '#1a1f22' }, horzLines: { color: '#202529' } },
    rightPriceScale: {
      borderColor: '#2b3237',
      scaleMargins: { top: 0.065, bottom: 0.06 },
      minimumWidth: 70,
    },
    timeScale: {
      borderColor: '#2b3237',
      timeVisible: minute,
      secondsVisible: false,
      rightOffset: 4,
      barSpacing: 8,
      minBarSpacing: 1.3,
      shiftVisibleRangeOnNewBar: false,
      tickMarkFormatter: (time: Time, kind: TickMarkType) => {
        if (typeof time !== 'string') return null
        if (kind === TickMarkType.Year) return time.slice(0, 4)
        return kind === TickMarkType.Month ? time.slice(0, 7) : time.slice(5)
      },
    },
    crosshair: {
      mode: CrosshairMode.Normal,
      vertLine: { color: '#718078', labelBackgroundColor: '#39463e' },
      horzLine: { color: '#718078', labelBackgroundColor: '#39463e' },
    },
    localization: { locale: 'zh-CN', dateFormat: 'yyyy-MM-dd' },
  })
  const candles = chart.addSeries(CandlestickSeries, { borderVisible: false })
  const lines = palette.map((color) =>
    chart.addSeries(LineSeries, {
      color,
      lineWidth: 1,
      priceLineVisible: false,
      lastValueVisible: false,
      crosshairMarkerRadius: 3,
    }),
  )
  const volume = chart.addSeries(
    HistogramSeries,
    { priceFormat: { type: 'volume' }, priceLineVisible: false, lastValueVisible: false },
    1,
  )
  chart.panes()[0].setStretchFactor(3.4)
  chart.panes()[1].setStretchFactor(1)
  volume.priceScale().applyOptions({ scaleMargins: { top: 0.24, bottom: 0 } })
  // WebKit may pause animation frames while a window is covered, even though
  // input, IPC and DOM updates continue. Confirm a real series paint rather
  // than assuming that a changed title means that the canvas has caught up.
  let pending: number | undefined
  let disposed = false
  const painted = () => {
    if (pending === undefined) return
    window.clearTimeout(pending)
    pending = undefined
    if (onPaint)
      queueMicrotask(() => {
        if (!disposed) onPaint()
      })
  }
  const observer = { draw: painted }
  const views = [{ renderer: () => observer }]
  candles.attachPrimitive({ paneViews: () => views })
  const watchPaint = () => {
    // Keep the first deadline even during repeated keydown events.
    if (pending !== undefined) return
    pending = window.setTimeout(() => {
      if (disposed || !el.clientWidth || !el.clientHeight) {
        pending = undefined
        return
      }
      // Lightweight Charts flushes pending draws synchronously before copying
      // its own canvas. Only use this fallback if no normal paint arrived.
      // Never export or retain the buffer, especially on retina displays.
      const copy = chart.takeScreenshot(false, true)
      copy.width = copy.height = 0
      painted()
    }, 100)
  }
  candles.subscribeDataChanged(watchPaint)
  function dispose() {
    disposed = true
    window.clearTimeout(pending)
    candles.unsubscribeDataChanged(watchPaint)
    chart.remove()
  }
  return { chart, candles, lines, volume, dispose }
}
export type Overlay = {
  entry: string
  exit: string
  buy: number
  sell: number
  levels: { time: string; stop: number | null; take: number | null }[]
}
type Props = {
  overlay?: Overlay
  controls?: ReactNode
  stock?: ReactNode
  quoteStatus?: string
  suspended?: boolean
  frame: Frame
  prefs: Settings
  more: () => void
  setReplayAt?: (date: string) => void
  star: (s: string) => void
  toggle: (n: number) => void
  range: (s: string) => void
}
export function ChartHeadline({
  symbol,
  prefs,
  star,
  controls,
  children,
}: Pick<Props, 'prefs' | 'star' | 'controls'> & { symbol: string; children: ReactNode }) {
  const active = prefs.watch.includes(symbol)
  return (
    <section className="headline">
      <div className="quote-title">
        <h1>{symbol}</h1>
        <button
          className={active ? 'gold' : ''}
          title={active ? '移出自选' : '加入自选'}
          aria-label={active ? '移出自选' : '加入自选'}
          aria-pressed={active}
          onClick={() => star(symbol)}
        >
          <Star size={16} fill={active ? 'currentColor' : 'none'} />
        </button>
        {children}
      </div>
      {controls}
    </section>
  )
}

export function Chart(props: Props) {
  const { frame, prefs, star, toggle } = props
  const { bars, symbol, period, cut, mode } = frame
  const minute = !!widthOf(period)
  const { red, ma } = prefs
  const host = useRef<HTMLDivElement>(null)
  const view = useRef<ReturnType<typeof terminal> | null>(null)
  const previous = useRef<Frame | undefined>(undefined)
  // The chart applies range changes at paint time. If a cache hit and its
  // refresh land in one frame, the intermediate axis still points at the
  // old replay dates. Keep the intended window until it was actually drawn.
  const pendingRange = useRef<{ from: number; to: number } | null>(null)
  const moveWindow = (from: number, to: number) => {
    pendingRange.current = { from, to }
    view.current?.chart.timeScale().setVisibleLogicalRange({ from, to })
  }
  const latest = useRef(props)
  latest.current = props
  const [hover, point] = useState<number>()
  const averages = useMemo(() => windows.map((n) => average(bars, n)), [bars])
  const last = bars.at(-1)
  const i = hover !== undefined && bars[hover] ? hover : bars.length - 1
  const b = bars[i]
  const delta = change(last?.close ?? 0, bars.at(-2)?.close)
  const reset = () => {
    const v = view.current
    if (!v) return
    v.candles.priceScale().setAutoScale(true)
    v.volume.priceScale().setAutoScale(true)
    const n = latest.current.frame.bars.length
    const visible = Math.min(n, Math.max(38, Math.floor((host.current!.clientWidth - 70) / 8.25)))
    if (n) moveWindow(n - visible - 0.5, n + 4)
  }
  useLayoutEffect(() => {
    // A rolling full page changes dates without necessarily changing logical
    // indices. Also refresh the footer on completed data paints.
    const v = terminal(host.current!, minute, () => {
      pendingRange.current = null
      reportRange()
    })
    view.current = v
    let raf = 0
    v.chart.subscribeCrosshairMove((p) =>
      point(p.time && p.logical !== undefined ? Number(p.logical) : undefined),
    )
    function reportRange() {
      cancelAnimationFrame(raf)
      const { frame: f, range, more } = latest.current
      const r = v.chart.timeScale().getVisibleLogicalRange()
      if (!r || !f.bars.length) {
        range('—')
        return
      }
      const first = f.bars[Math.max(0, Math.ceil(r.from))],
        end = f.bars[Math.min(f.bars.length - 1, Math.floor(r.to))]
      range(
        first && end
          ? first.time.replace('T', ' ') + ' – ' + (end.finish || end.time).replace('T', ' ')
          : '—',
      )
      if (r.from < 64 && f.more && host.current?.clientWidth) more()
    }
    const updateRange = () => {
      cancelAnimationFrame(raf)
      raf = requestAnimationFrame(reportRange)
    }
    v.chart.timeScale().subscribeSizeChange(updateRange)
    v.chart.timeScale().subscribeVisibleLogicalRangeChange(updateRange)
    v.chart.timeScale().subscribeVisibleTimeRangeChange(updateRange)
    return () => {
      cancelAnimationFrame(raf)
      v.dispose()
      view.current = null
      previous.current = undefined
      pendingRange.current = null
    }
  }, [minute])
  useLayoutEffect(() => {
    const v = view.current!,
      prev = previous.current
    const r = pendingRange.current ?? v.chart.timeScale().getVisibleLogicalRange()
    if (!bars.length) pendingRange.current = null
    const same =
      prev &&
      prev.extended === frame.extended &&
      prev.period === period &&
      prev.symbol === symbol &&
      prev.catalog === frame.catalog
    const up = red ? '#ff6876' : '#19d4aa',
      down = red ? '#19d4aa' : '#ff6876'
    const precision = bars.some((b) => b.low < 1) ? 4 : 2
    v.candles.applyOptions({
      upColor: up,
      downColor: down,
      wickUpColor: up,
      wickDownColor: down,
      priceFormat: { type: 'price', precision, minMove: 10 ** -precision },
    })
    v.candles.setData(bars.map((b) => ({ ...b, time: chartTime(b.time) })))
    v.volume.setData(
      bars.map((b) => ({
        time: chartTime(b.time),
        value: b.volume,
        color: (b.close >= b.open ? up : down) + (b.session && b.session !== 'regular' ? '66' : 'bf'),
      })),
    )
    v.lines.forEach((line, j) =>
      line.setData(
        averages[j].flatMap((value, k) =>
          value === undefined ? [] : [{ time: chartTime(bars[k].time), value }],
        ),
      ),
    )
    v.chart.clearCrosshairPosition()
    point(undefined)
    if (!same || !r || !prev.bars.length) reset()
    else {
      const shift = bars.length - prev.bars.length
      const move = cut !== prev.cut
      if (move || prev.mode !== mode) {
        v.candles.priceScale().setAutoScale(true)
        v.volume.priceScale().setAutoScale(true)
      }
      const to = move ? bars.length + 4 : r.to + shift
      if (bars.length) moveWindow(to - (r.to - r.from), to)
    }
    previous.current = frame
  }, [bars, red, averages, period, symbol, cut, mode, frame])
  useLayoutEffect(() => {
    view.current!.lines.forEach((l, j) => l.applyOptions({ visible: ma.includes(windows[j]) }))
  }, [ma, minute])
  const shade = useRef<HTMLDivElement>(null)
  useLayoutEffect(() => {
    const v = view.current!,
      tr = props.overlay
    if (!tr) return
    const scale = v.chart.timeScale(),
      start = bars.findIndex((b) => b.time === tr.entry),
      end = bars.findIndex((b) => b.time === tr.exit)
    if (start < 0 || end < 0) return
    const marks = createSeriesMarkers(v.candles, [
      {
        time: tr.entry,
        position: 'belowBar',
        color: '#24dcba',
        shape: 'arrowUp',
        text: '买 ' + exact(tr.buy),
      },
      {
        time: tr.exit,
        position: 'aboveBar',
        color: '#ff7287',
        shape: 'arrowDown',
        text: '卖 ' + exact(tr.sell),
      },
    ])
    const levels = (['stop', 'take'] as const).map((k) => {
      const line = v.chart.addSeries(LineSeries, {
        color: k === 'stop' ? '#f37889' : '#46cfac',
        title: k === 'stop' ? '止损' : '止盈',
        lineStyle: 2,
        lineWidth: 2,
        priceLineVisible: false,
        pointMarkersVisible: tr.levels.length === 1,
      })
      line.setData(tr.levels.flatMap((l) => (l[k] != null ? [{ time: l.time, value: l[k] }] : [])))
      return line
    })
    function paint() {
      const band = shade.current
      if (!band) return
      // Lightweight Charts rejects fractional indices. Extend the two candle centers
      // by half the current spacing so a same-day round trip still spans one candle.
      const entry = scale.timeToCoordinate(bars[start].time)
      const exit = scale.timeToCoordinate(bars[end].time)
      if (entry === null || exit === null) {
        band.style.width = '0px'
        return
      }
      const half = scale.options().barSpacing / 2
      const width = scale.width()
      const left = Math.min(width, Math.max(0, entry - half))
      const right = Math.min(width, exit + half)
      band.style.left = left + 'px'
      band.style.width = Math.max(0, right - left) + 'px'
      band.style.bottom = scale.height() + 'px'
    }
    scale.setVisibleLogicalRange({ from: Math.max(0, Math.min(start - 10, end - 55)), to: end + 5 })
    scale.subscribeVisibleLogicalRangeChange(paint)
    scale.subscribeSizeChange(paint)
    paint()
    return () => {
      if (view.current === v) {
        scale.unsubscribeVisibleLogicalRangeChange(paint)
        scale.unsubscribeSizeChange(paint)
        marks.detach()
        levels.forEach((l) => v.chart.removeSeries(l))
      }
    }
  }, [props.overlay, bars])
  // Only the market chart can change the replay date. Trade reviews remain read-only.
  const canReplay = !!props.setReplayAt
  useEffect(() => {
    const element = host.current
    const v = view.current
    if (!element || !v || period !== 'day' || !canReplay) return
    const onContextMenu = (event: MouseEvent) => {
      const rect = element.getBoundingClientRect()
      const x = event.clientX - rect.left
      const scale = v.chart.timeScale()
      if (x < 0 || x >= scale.width() || event.clientY - rect.top >= v.chart.panes()[0].getHeight())
        return
      const logical = scale.coordinateToLogical(x)
      const bar = logical == null ? undefined : latest.current.frame.bars[Math.round(logical)]
      if (!bar) return
      event.preventDefault()
      latest.current.setReplayAt?.(bar.time.slice(0, 10))
    }
    element.addEventListener('contextmenu', onContextMenu)
    return () => element.removeEventListener('contextmenu', onContextMenu)
  }, [period, canReplay])
  return (
    <main
      inert={props.suspended}
      aria-hidden={props.suspended}
      className={minute ? 'price-chart minute-chart' : 'price-chart'}
    >
      <ChartHeadline symbol={symbol} prefs={prefs} star={star} controls={props.controls}>
        {props.stock ?? (
          <>
            <small className="close-label" title="本地历史 K 线 · 美元">
              {minute ? periods[period] : periods[period] + '线'}收盘
            </small>
            <strong className={delta.tone} title="美元 · 当前周期收盘价">
              {price(last?.close)}
            </strong>
            <b className={delta.tone} title={periods[period] + '线相对上一根收盘价'}>
              {delta.diff && <span>{delta.diff}</span>}
              {delta.pct}
            </b>
            {props.quoteStatus ? (
              <small className="stock-status">{props.quoteStatus}</small>
            ) : (
              <small className="quote-unit">{minute ? '未复权' : 'USD'}</small>
            )}
          </>
        )}
      </ChartHeadline>
      <section className="ohlc">
        {props.stock && <span className="stock-archive">历史 K 线</span>}
        {b && (
          <>
            <span>
              {b.finish
                ? b.time.replace('T', ' ') + '–' + b.finish.slice(11) + ' ET'
                : b.time + ' (周' + dayName(b.time) + ')'}
            </span>
            {(
              [
                ['开', b.open],
                ['高', b.high],
                ['低', b.low],
                ['收', b.close],
              ] as const
            ).map(([k, val]) => (
              <span key={k}>
                {k}{' '}
                <em title={exact(val)} className={change(val, bars[i - 1]?.close).tone}>
                  {price(val)}
                </em>
              </span>
            ))}
          </>
        )}
      </section>
      <section className="averages">
        {windows.map((n, j) => (
          <button
            key={n}
            aria-pressed={ma.includes(n)}
            title={(ma.includes(n) ? '隐藏' : '显示') + n + '周期均线'}
            onClick={() => toggle(n)}
          >
            <i style={{ background: palette[j] }} /> MA{n}{' '}
            {ma.includes(n) && <span>{price(averages[j][i])}</span>}
          </button>
        ))}
        {b?.session && (
          <span className="micro">
            <em className={b.session === 'regular' ? '' : 'gold'}>
              {{ pre: '盘前', regular: '常规', post: '盘后' }[b.session]}
            </em>
            {b.observed !== b.expected && (
              <strong className="gold">
                缺线 {b.observed}/{b.expected}
              </strong>
            )}
            <span>VWAP {b.vwap == null ? '—' : exact(b.vwap)}</span>
            <span>{b.trades?.toLocaleString() ?? '—'} 笔</span>
          </span>
        )}
        {!minute && period !== 'day' && b && (
          <span className="hint">
            {cut && b === last ? '截至回放日 · ' : ''}
            {b.days} 日 · 完整性未知
          </span>
        )}
      </section>
      <div className="plot">
        <div ref={host} className="host" />
        {props.overlay && <div className="trade-holding" aria-hidden="true" ref={shade} />}
        {b ? (
          <span className="vol">
            成交量{' '}
            <em className={b.close >= b.open ? 'up' : 'down'}>{b.volume.toLocaleString('en-US')}</em>
          </span>
        ) : (
          <div className="empty">该口径与日期范围内无有效行情</div>
        )}
      </div>
    </main>
  )
}
