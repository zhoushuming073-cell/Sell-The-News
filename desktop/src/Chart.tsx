import { useLayoutEffect, useMemo, useRef, useState } from 'react'
import {
  createSeriesMarkers,
  CandlestickSeries,
  ColorType,
  CrosshairMode,
  HistogramSeries,
  LineSeries,
  createChart,
  type UTCTimestamp,
  type Time,
  type Logical,
} from 'lightweight-charts'
import { RotateCcw, Star } from 'lucide-react'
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
function terminal(el: HTMLDivElement, minute: boolean) {
  const chart = createChart(el, {
    autoSize: true,
    layout: {
      background: { type: ColorType.Solid, color: '#0b0f16' },
      textColor: '#b5becd',
      fontFamily: '-apple-system, system-ui',
      fontSize: 12,
      attributionLogo: true,
      panes: { separatorColor: '#303746', enableResize: false },
    },
    grid: { vertLines: { color: '#1c2330' }, horzLines: { color: '#1f2733' } },
    rightPriceScale: {
      borderColor: '#293141',
      scaleMargins: { top: 0.065, bottom: 0.06 },
      minimumWidth: 70,
    },
    timeScale: {
      borderColor: '#293141',
      timeVisible: minute,
      secondsVisible: false,
      rightOffset: 4,
      barSpacing: 8,
      minBarSpacing: 1.3,
      shiftVisibleRangeOnNewBar: false,
      tickMarkFormatter: (time: Time) => (typeof time === 'string' ? time : null),
    },
    crosshair: {
      mode: CrosshairMode.Normal,
      vertLine: { color: '#8798ac', labelBackgroundColor: '#37547c' },
      horzLine: { color: '#8798ac', labelBackgroundColor: '#37547c' },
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
  return { chart, candles, lines, volume }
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
  frame: Frame
  prefs: Settings
  more: () => void
  star: (s: string) => void
  toggle: (n: number) => void
  range: (s: string) => void
}
export function Chart(props: Props) {
  const { frame, prefs, star, toggle } = props
  const { bars, symbol, period, cut, mode } = frame
  const minute = !!widthOf(period)
  const { red, ma, watch } = prefs
  const host = useRef<HTMLDivElement>(null)
  const view = useRef<ReturnType<typeof terminal> | null>(null)
  const previous = useRef<Frame | undefined>(undefined)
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
    if (n) v.chart.timeScale().setVisibleLogicalRange({ from: n - visible - 0.5, to: n + 4 })
  }
  useLayoutEffect(() => {
    const v = terminal(host.current!, minute)
    view.current = v
    let raf = 0
    v.chart.subscribeCrosshairMove((p) =>
      point(p.time && p.logical !== undefined ? Number(p.logical) : undefined),
    )
    const updateRange = () => {
      cancelAnimationFrame(raf)
      raf = requestAnimationFrame(() => {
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
        if (r.from < 64 && f.more) more()
      })
    }
    v.chart.timeScale().subscribeSizeChange(updateRange)
    v.chart.timeScale().subscribeVisibleLogicalRangeChange(updateRange)
    v.chart.timeScale().subscribeVisibleTimeRangeChange(updateRange)
    return () => {
      cancelAnimationFrame(raf)
      v.chart.remove()
      view.current = null
      previous.current = undefined
    }
  }, [minute])
  useLayoutEffect(() => {
    const v = view.current!,
      prev = previous.current
    const ts = v.chart.timeScale(),
      r = ts.getVisibleLogicalRange()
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
      if (bars.length) ts.setVisibleLogicalRange({ from: to - (r.to - r.from), to })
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
      const a = scale.logicalToCoordinate((start - 0.5) as Logical),
        b = scale.logicalToCoordinate((end + 0.5) as Logical)
      if (a === null || b === null) return
      band.style.left = Math.max(0, a) + 'px'
      band.style.width = Math.max(0, Math.min(b, scale.width()) - Math.max(0, a)) + 'px'
    }
    scale.setVisibleLogicalRange({ from: Math.max(0, Math.min(start - 10, end - 55)), to: end + 5 })
    scale.subscribeVisibleLogicalRangeChange(paint)
    scale.subscribeSizeChange(paint)
    paint()
    return () => {
      if (view.current) {
        scale.unsubscribeVisibleLogicalRangeChange(paint)
        scale.unsubscribeSizeChange(paint)
        marks.detach()
        levels.forEach((l) => v.chart.removeSeries(l))
      }
    }
  }, [props.overlay, bars])
  const active = watch.includes(symbol)
  return (
    <main className={minute ? 'minute-chart' : ''}>
      <section className="headline">
        <h1>{symbol}</h1>
        <button
          className={active ? 'gold' : ''}
          title={active ? '移出自选' : '加入自选'}
          onClick={() => star(symbol)}
        >
          <Star size={20} fill={active ? 'currentColor' : 'none'} />
        </button>
        <i />
        <strong className={delta.tone}>{price(last?.close)}</strong>
        <b className={delta.tone}>
          {delta.diff}　{delta.pct}
        </b>
        <small>USD {minute && ' · ' + periods[period] + '涨跌 · 未复权'}</small>
        <button className="reset" onClick={reset} title="重置缩放">
          <RotateCcw size={16} />
          重置
        </button>
      </section>
      <section className="ohlc">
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
                {k} <em className={change(val, bars[i - 1]?.close).tone}>{exact(val)}</em>
              </span>
            ))}
            <span>
              量 <em>{b.volume.toLocaleString('en-US')}</em>
            </span>
          </>
        )}
      </section>
      <section className="averages">
        {windows.map((n, j) => (
          <label key={n} style={{ color: palette[j] }}>
            <input type="checkbox" checked={ma.includes(n)} onChange={() => toggle(n)} />
            MA{n} {ma.includes(n) ? price(averages[j][i]) : ''}
          </label>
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
            <span>{b.trades?.toLocaleString()} 笔</span>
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
        {props.overlay && (
          <div
            ref={shade}
            style={{
              position: 'absolute',
              background: '#4487ff24',
              zIndex: 2,
              top: 0,
              bottom: 25,
              pointerEvents: 'none',
            }}
          />
        )}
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
