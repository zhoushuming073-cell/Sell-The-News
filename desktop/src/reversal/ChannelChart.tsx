import { useEffect, useEffectEvent, useLayoutEffect, useMemo, useRef, useState } from 'react'
import type { CSSProperties, MouseEvent, PointerEvent } from 'react'
import { ChevronDown, Maximize2, PenLine, FlagTriangleRight, X } from 'lucide-react'
import type { IPrimitivePaneRenderer, ISeriesPrimitive, Logical } from 'lightweight-charts'
import { terminal } from '../Chart'
import { average, palette, price, windows } from '../model'
import './chart.css'

export type Candle = {
  date: string
  open: number
  high: number
  low: number
  close: number
  volume: number
}
export type Line = { start: string; end: string; a: number; b: number }
export type Drawing = { lower?: Line; upper?: Line; buys?: { date: string; score?: number }[] }
export type ChartProps = {
  bars: Candle[]
  day: string
  red: boolean
  ma?: number[]
  symbol: string
  v0: number[] | null
  v18: number[] | null
  initialRail?: 'v0' | 'v18'
  onMode?: (mode: Mode) => void
  archive?: Drawing | null
  signal?: boolean
  blind: boolean
  disabled?: boolean
  drawing: Drawing
  onChange: (next: Drawing) => void
  onCut: (date: string) => void
}
type Mode = 'v0' | 'v18' | 'manual' | 'bare' | 'legacy'
type Edge = 'lower' | 'upper'
type Rail = Edge | 'mid'
type Tool = Edge | 'buy'
type Point = { index: number; value: number }
type Segment = { start: number; end: number; a: number; b: number; slope?: number }
type Tracks = Partial<Record<Rail, Segment>>
type Projection = {
  x: number
  spacing: number
  top: number
  step: number
  width: number
  height: number
}
type Grab = { side: Edge; part: 'a' | 'b' | 'line'; original: Segment; y: number; id: number }
const rails: Rail[] = ['upper', 'mid', 'lower']
const edges: Edge[] = ['upper', 'lower']
const label = { upper: '上沿', mid: '中线', lower: '下沿' }
const color = { upper: '#89b9ff', mid: '#a6afb9', lower: '#feb365' }
const positive = (v: number) => Number.isFinite(v) && v > 0

function at(r: Segment, i: number) {
  // V1's fitted centre need not equal the mean of its two boundaries.
  if (r.slope !== undefined) return r.b * Math.exp(((i - r.end) * r.slope) / 39)
  return r.a + ((r.b - r.a) * (i - r.start)) / (r.end - r.start)
}
function manual(bars: Candle[], end: number, drawing: Drawing) {
  const result: Tracks = {}
  for (const side of edges) {
    const line = drawing[side]
    if (!line) continue
    const start = bars.findIndex((b) => b.date === line.start),
      stop = bars.findIndex((b) => b.date === line.end)
    if (start >= 0 && stop > start && stop <= end && positive(line.a) && positive(line.b)) {
      result[side] = { start, end: stop, a: line.a, b: line.b }
    }
  }
  return middle(result)
}
function middle(pair: Tracks): Tracks {
  const { upper, lower } = pair
  if (!upper || !lower) return pair
  const start = Math.max(upper.start, lower.start),
    end = Math.max(upper.end, lower.end)
  const mean = (i: number) => (at(upper, i) + at(lower, i)) / 2
  return { ...pair, mid: { start, end, a: mean(start), b: mean(end) } }
}

function machine(mode: Mode, end: number, v0: number[] | null, v18: number[] | null): Tracks {
  if (end < 39) return {}
  const start = end - 39
  if (mode === 'v0' && v0?.length === 4 && v0.every(positive)) {
    return middle({
      lower: { start, end, a: v0[0], b: v0[1] },
      upper: { start, end, a: v0[2], b: v0[3] },
    })
  }
  if (
    mode === 'v18' &&
    v18?.length === 4 &&
    v18.slice(0, 3).every(positive) &&
    Number.isFinite(v18[3])
  ) {
    const slope = v18[3]
    const curve = (b: number) => ({ start, end, a: b * Math.exp(-slope), b, slope })
    return { lower: curve(v18[0]), mid: curve(v18[1]), upper: curve(v18[2]) }
  }
  return {}
}
function currentMode(props: ChartProps): Mode {
  if (props.blind || props.drawing.lower || props.drawing.upper) return 'manual'
  if (props.initialRail === 'v18' && props.v18) return 'v18'
  return props.v0 ? 'v0' : props.v18 ? 'v18' : 'manual'
}
function lineBetween(a: Point, b: Point): Segment | undefined {
  if (a.index === b.index) return
  const [first, last] = a.index < b.index ? [a, b] : [b, a]
  return { start: first.index, end: last.index, a: first.value, b: last.value }
}
function parallelThrough(line: Segment, point: Point): Segment {
  const offset = point.value - at(line, point.index)
  return { ...line, a: line.a + offset, b: line.b + offset }
}
function move(grab: Grab, dy: number): Segment {
  const {
    part,
    original: { a, b, start, end },
  } = grab
  return { start, end, a: part === 'b' ? a : a + dy, b: part === 'a' ? b : b + dy }
}
function errorOf(pair: Tracks, end: number) {
  const { upper, lower } = pair
  for (const edge of edges) {
    const r = pair[edge]
    if (r && (!positive(r.a) || !positive(r.b) || !positive(at(r, end)))) return '线的价格需大于零'
  }
  if (upper && lower) {
    const start = Math.max(upper.start, lower.start)
    if ([start, end].some((i) => at(upper, i) <= at(lower, i))) return '上沿需高于下沿'
  }
  return ''
}
function sameView(a: Projection | null, b: Projection) {
  return (
    a &&
    a.x === b.x &&
    a.spacing === b.spacing &&
    a.top === b.top &&
    a.step === b.step &&
    a.width === b.width &&
    a.height === b.height
  )
}

// Draw an editable overlay on precisely the same price pane as the market workspace.
// The chart's paint hook also runs after a vertical price-axis drag or pane resize,
// neither of which is guaranteed to fire visible-logical-range notifications.
function useTerminal(
  symbol: string,
  bars: Candle[],
  red: boolean,
  tracks: Tracks,
  periods: number[] | null,
) {
  const host = useRef<HTMLDivElement>(null)
  const view = useRef<ReturnType<typeof terminal> | null>(null)
  const [projection, project] = useState<Projection | null>(null)
  const live = useRef({ tracks, length: bars.length })
  const request = useRef<(() => void) | null>(null)
  const fitted = useRef<{ from: number; to: number; width: number } | null>(null)
  const fitDates = (v: ReturnType<typeof terminal>, length: number) => {
    const scale = v.chart.timeScale()
    const width = scale.width()
    if (!length || !width) return
    const gutter = Math.max(1, (32 * length) / Math.max(240, width - 64))
    const range = { from: 0.5 - gutter, to: length + gutter - 1.5 }
    fitted.current = { ...range, width }
    scale.setVisibleLogicalRange(range)
  }
  const fit = () => {
    const v = view.current
    if (!v || !bars.length) return
    v.candles.priceScale().setAutoScale(true)
    v.volume.priceScale().setAutoScale(true)
    fitDates(v, bars.length)
  }
  useLayoutEffect(() => {
    const v = terminal(host.current!, false)
    v.chart.timeScale().applyOptions({ lockVisibleTimeRangeOnResize: true })
    view.current = v
    const scale = v.chart.timeScale()
    // Preserve room for the month labels after resizing a fitted chart.
    // A user's own zoom or pan is left alone.
    const resize = (width: number) => {
      const frame = fitted.current
      if (!width || width === frame?.width) return
      const now = scale.getVisibleLogicalRange()
      if (frame && now && (Math.abs(now.from - frame.from) > 0.2 || Math.abs(now.to - frame.to) > 0.2))
        return
      fitDates(v, live.current.length)
    }
    scale.subscribeSizeChange(resize)
    let last: Projection | null = null
    const renderer: IPrimitivePaneRenderer = {
      draw(target) {
        target.useMediaCoordinateSpace(({ mediaSize: { width, height } }) => {
          if (!width || height < 2) return
          const x = scale.logicalToCoordinate(0 as Logical),
            next = scale.logicalToCoordinate(1 as Logical)
          const top = v.candles.coordinateToPrice(0),
            bottom = v.candles.coordinateToPrice(height - 1)
          if (
            x === null ||
            next === null ||
            top === null ||
            bottom === null ||
            next <= x ||
            bottom >= top
          )
            return
          const p = {
            x,
            spacing: next - x,
            top: Number(top),
            step: (top - bottom) / (height - 1),
            width,
            height,
          }
          if (!sameView(last, p)) {
            last = p
            project(p)
          }
        })
      },
    }
    const views = [{ renderer: () => renderer }]
    const primitive: ISeriesPrimitive = {
      paneViews: () => views,
      attached({ requestUpdate }) {
        request.current = requestUpdate
      },
      autoscaleInfo(left, right) {
        const { tracks, length } = live.current
        let minValue = Infinity,
          maxValue = -Infinity
        for (const rail of rails) {
          const line = tracks[rail]
          if (!line) continue
          const from = Math.max(left, line.start),
            to = Math.min(right, length - 1)
          if (from > to) continue
          for (const i of [from, to]) {
            const value = at(line, i)
            if (!positive(value)) continue
            minValue = Math.min(minValue, value)
            maxValue = Math.max(maxValue, value)
          }
        }
        // Keep the cutoff chip and buy triangles clear of the editable endpoints.
        return {
          priceRange: minValue < Infinity ? { minValue, maxValue } : null,
          margins: { above: 13, below: 6 },
        }
      },
    }
    v.candles.attachPrimitive(primitive)
    return () => {
      scale.unsubscribeSizeChange(resize)
      fitted.current = null
      request.current = null
      previous.current = null
      v.candles.detachPrimitive(primitive)
      v.dispose()
      view.current = null
    }
  }, [])
  useLayoutEffect(() => {
    live.current = { tracks, length: bars.length }
    request.current?.()
  }, [tracks, bars.length])
  // Use only the candles supplied to this pane. A blind card must never retain
  // points from a previous reveal, even in a hidden series on the time scale.
  const averages = useMemo(() => {
    if (!periods) return null
    const rows = bars.map((bar) => ({ ...bar, time: bar.date, days: 1 }))
    return windows.map((n) => (periods.includes(n) ? average(rows, n) : undefined))
  }, [bars, periods])
  const previous = useRef<{ symbol: string; bars: Candle[]; red: boolean; ma: string } | null>(null)
  useLayoutEffect(() => {
    const v = view.current!,
      prior = previous.current
    const same =
      prior?.symbol === symbol &&
      prior.bars.length === bars.length &&
      bars.every((b, i) => {
        const q = prior.bars[i]
        return (
          b.date === q.date &&
          b.open === q.open &&
          b.high === q.high &&
          b.low === q.low &&
          b.close === q.close &&
          b.volume === q.volume
        )
      })
    const ma = periods?.join(',') ?? ''
    if (ma !== (prior?.ma ?? '') || (ma && !same)) {
      v.lines.forEach((line, j) => {
        const data = averages?.[j]?.flatMap((value, k) =>
          value === undefined ? [] : [{ time: bars[k].date, value }],
        )
        line.setData(data ?? [])
      })
    }
    previous.current = { symbol, bars, red, ma }
    if (same && red === prior?.red) return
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
    v.candles.setData(bars.map((b) => ({ ...b, time: b.date })))
    v.volume.setData(
      bars.map((b) => ({
        time: b.date,
        value: b.volume,
        color: (b.close >= b.open ? up : down) + 'bf',
      })),
    )
    if (!same) {
      v.chart.clearCrosshairPosition()
      fit()
    }
  }, [symbol, bars, red, averages, periods])
  return { host, projection, fit, averages }
}

type EditControls = Pick<ChartProps, 'drawing' | 'onChange' | 'disabled'> & { dismiss: () => void }
function Annotations({ drawing, onChange, disabled, dismiss }: EditControls) {
  const buys = drawing.buys ?? []
  const menu = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const outside = (event: globalThis.PointerEvent) => {
      if (
        menu.current &&
        event.target instanceof Node &&
        !menu.current.parentElement?.contains(event.target)
      )
        dismiss()
    }
    document.addEventListener('pointerdown', outside)
    return () => document.removeEventListener('pointerdown', outside)
  }, [dismiss])
  return (
    <div ref={menu} className="cc-edits" role="group" aria-label="人工标记">
      <div>
        <b>人工标记</b>
        <button type="button" title="关闭" aria-label="关闭人工标记" onClick={dismiss}>
          <X size={14} />
        </button>
      </div>
      {edges.map(
        (edge) =>
          drawing[edge] && (
            <div key={edge}>
              <span style={{ color: color[edge] }}>{label[edge]}</span>
              <span>
                {drawing[edge].start.slice(5)} → {drawing[edge].end.slice(5)}
              </span>
              <button
                type="button"
                disabled={disabled}
                aria-label={'移除' + label[edge]}
                title={'移除' + label[edge]}
                onClick={() => {
                  const next = { ...drawing }
                  delete next[edge]
                  onChange(next)
                }}
              >
                <X size={13} />
              </button>
            </div>
          ),
      )}
      {!buys.length && !drawing.upper && !drawing.lower && <p>还没有人工线或买点</p>}
      {buys.length > 0 && <p>买点强度 0–100，留空表示未评分</p>}
      {buys.map((mark) => (
        <div key={mark.date}>
          <span>{mark.date}</span>
          <input
            type="number"
            min={0}
            max={100}
            step="any"
            placeholder="未评分"
            aria-label={mark.date + ' 买点强度'}
            key={mark.date + '-' + mark.score}
            disabled={disabled}
            defaultValue={mark.score ?? ''}
            onKeyDown={(e) => {
              e.stopPropagation()
              if (e.key === 'Enter') e.currentTarget.blur()
              if (e.key === 'Escape') {
                e.currentTarget.value = String(mark.score ?? '')
                e.currentTarget.blur()
              }
            }}
            onBlur={(e) => {
              const el = e.currentTarget
              if (!el.validity.valid || disabled) {
                el.value = String(mark.score ?? '')
                return
              }
              const score = el.value === '' ? undefined : el.valueAsNumber
              if (score !== mark.score)
                onChange({
                  ...drawing,
                  buys: buys.map((b) =>
                    b.date !== mark.date
                      ? b
                      : score === undefined
                        ? { date: b.date }
                        : { date: b.date, score },
                  ),
                })
            }}
          />
          <button
            type="button"
            title="移除买点"
            aria-label={'移除 ' + mark.date + ' 买点'}
            disabled={disabled}
            onClick={() => onChange({ ...drawing, buys: buys.filter((b) => b.date !== mark.date) })}
          >
            <X size={13} />
          </button>
        </div>
      ))}
    </div>
  )
}

export default function ChannelChart(props: ChartProps) {
  const { day, symbol, red, v0, v18, blind, disabled, onChange, onCut } = props
  const bars = useMemo(
    () => (blind ? props.bars.filter((b) => b.date <= day) : props.bars),
    [props.bars, blind, day],
  )
  const end = bars.findIndex((b) => b.date === day),
    last = bars.length - 1
  const [mode, show] = useState<Mode>(() => currentMode(props))
  const archiveVisible = mode === 'legacy' && !blind && !!props.archive
  const drawing = archiveVisible ? props.archive! : props.drawing
  useLayoutEffect(() => {
    props.onMode?.(mode)
  }, [mode, props.onMode])
  const [source, setSource] = useState<'v0' | 'v18' | null>(null)
  const [tool, choose] = useState<Tool | null>(null)
  const [start, setStart] = useState<Point | null>(null)
  const [grab, setGrab] = useState<Grab | null>(null)
  const [preview, sketch] = useState<Segment | undefined>(undefined)
  const [hover, setHover] = useState<number | undefined>(undefined)
  const hovered = useRef<number | undefined>(undefined)
  function point(index: number | undefined) {
    hovered.current = index
    setHover(index)
  }
  const [menu, expand] = useState(false)
  const [hint, tell] = useState('')
  const layer = useRef<SVGSVGElement>(null)
  const canEdit = !disabled && end >= 0 && !archiveVisible
  const hasV0 = end >= 39 && !blind && !!v0,
    hasV18 = end >= 39 && !blind && !!v18
  // The other side of a machine channel stays available for the next drag.
  // It is never submitted as a correction until the user actually edits it.
  const guide =
    mode === 'manual' && source && !blind
      ? drawing.lower && !drawing.upper
        ? 'upper'
        : drawing.upper && !drawing.lower
          ? 'lower'
          : null
      : null
  const tracks = useMemo(() => {
    if (mode === 'manual' || mode === 'legacy') {
      const pair = manual(bars, end, drawing)
      if (!guide || !source) return pair
      const ref = machine(source, end, v0, v18)[guide]
      if (!ref) return pair
      // A hand-drawn channel has straight edges even when guided by log rails.
      return middle({ ...pair, [guide]: { ...ref, slope: undefined } })
    }
    if (blind) return {}
    return machine(mode, end, v0, v18)
  }, [mode, bars, end, drawing, v0, v18, blind, guide, source])
  const [showMA, setShowMA] = useState(false)
  const periods = props.ma?.length ? props.ma : windows
  const {
    host,
    projection: p,
    fit,
    averages,
  } = useTerminal(symbol, bars, red, tracks, showMA ? periods : null)
  const reset = () => {
    choose(null)
    setStart(null)
    sketch(undefined)
    setGrab(null)
    tell('')
  }
  const select = (m: Mode) => {
    reset()
    expand(false)
    setSource(null)
    show(m)
  }
  useLayoutEffect(() => {
    select(currentMode(props))
    point(undefined)
  }, [day, symbol, blind, props.initialRail, hasV0, hasV18])
  useLayoutEffect(() => {
    if (disabled) reset()
  }, [disabled])
  useLayoutEffect(() => {
    if ((mode === 'v0' && !hasV0) || (mode === 'v18' && !hasV18)) show('manual')
  }, [mode, hasV0, hasV18])
  const lineKey = drawing.lower || drawing.upper ? symbol + '/' + day : ''
  const priorLines = useRef(lineKey)
  useLayoutEffect(() => {
    if (!lineKey && priorLines.current === symbol + '/' + day && mode === 'manual') {
      const available = source === 'v0' ? hasV0 : source === 'v18' ? hasV18 : false
      select(source && available ? source : currentMode(props))
    }
    priorLines.current = lineKey
  }, [lineKey, symbol, day, mode, source, hasV0, hasV18])
  useEffect(() => {
    if (!hint) return
    const timer = window.setTimeout(() => tell(''), 2800)
    return () => window.clearTimeout(timer)
  }, [hint])

  function toggleTool(next: Tool) {
    reset()
    expand(false)
    choose(tool === next ? null : next)
  }
  const side = grab?.side ?? (tool === 'buy' ? null : tool)
  const parallel =
    mode === 'manual' && tool && tool !== 'buy' && !tracks[tool] && !start
      ? tracks[tool === 'upper' ? 'lower' : 'upper']
      : undefined
  useEffect(() => {
    if (!parallel) return
    const clearPreview = (e: KeyboardEvent) => {
      if (e.key === 'Shift') sketch(undefined)
    }
    window.addEventListener('keyup', clearPreview)
    return () => window.removeEventListener('keyup', clearPreview)
  }, [parallel])
  const draft = side && preview ? middle({ ...tracks, [side]: preview }) : tracks
  const invalid = errorOf(draft, end)
  const pos = (e: MouseEvent) => {
    if (!p || !layer.current) return
    const rect = layer.current.getBoundingClientRect()
    const x = e.clientX - rect.left,
      y = e.clientY - rect.top
    if (x < 0 || x >= p.width || y < 0 || y >= p.height) return
    const index = Math.round((x - p.x) / p.spacing)
    if (index >= 0 && index <= last) return { index, value: p.top - p.step * y }
  }
  const cursor = (e: PointerEvent) => {
    const q = pos(e)
    point(q?.index)
    if (!canEdit || !p) return
    if (grab && grab.id === e.pointerId) sketch(move(grab, (grab.y - e.clientY) * p.step))
    else if (tool && start) sketch(q && q.index <= end ? lineBetween(start, q) : undefined)
    else if (parallel)
      sketch(e.shiftKey && q && q.index <= end ? parallelThrough(parallel, q) : undefined)
  }
  function persist(edge: Edge, line: Segment) {
    if (!canEdit) return
    const message = errorOf({ ...tracks, ...manual(bars, end, drawing), [edge]: line }, end)
    if (message) {
      tell(message)
      sketch(undefined)
      return
    }
    const other = edge === 'lower' ? 'upper' : 'lower'
    if (drawing[other]) setSource(null)
    else if (mode === 'v0' || mode === 'v18') setSource(mode)
    const { start, end: stop, a, b } = line
    reset()
    show('manual')
    if (!drawing[other] && tracks[other]) tell('仅保存手改线 · 参考线可继续拖动')
    else if (mode === 'v18') tell('已另存为人工直线，可切回 1.8 原轨')
    onChange({ ...drawing, [edge]: { start: bars[start].date, end: bars[stop].date, a, b } })
  }
  function mark(index: number) {
    if (!canEdit || !bars[index] || index > end) {
      tell('只能标记截止日及之前的买点')
      return
    }
    const date = bars[index].date
    const buys = drawing.buys ?? []
    const existing = buys.some((b) => b.date === date)
    const next = existing
      ? buys.filter((b) => b.date !== date)
      : [...buys, { date }].sort((a, b) => a.date.localeCompare(b.date))
    reset()
    onChange({ ...drawing, buys: next })
    tell(date.slice(5) + (existing ? ' · 已移除买点' : ' · 已标买点，可在标记列表中评分'))
  }
  function tap(e: PointerEvent) {
    if (!tool || !canEdit || e.button !== 0) return
    e.preventDefault()
    const q = pos(e)
    if (!q || q.index > end || !positive(q.value)) {
      tell('请点击截止日及之前的 K 线')
      return
    }
    if (tool === 'buy') {
      mark(q.index)
      return
    }
    if (parallel && e.shiftKey) {
      persist(tool, parallelThrough(parallel, q))
      return
    }
    if (!start) {
      sketch(undefined)
      setStart(q)
      tell('')
      return
    }
    const segment = lineBetween(start, q)
    if (!segment) {
      tell('请选择另一个交易日')
      return
    }
    persist(tool, segment)
  }
  function begin(e: PointerEvent, edge: Edge, part: Grab['part']) {
    const original = tracks[edge]
    if (!original || !canEdit || tool || e.button !== 0 || !layer.current) return
    e.preventDefault()
    layer.current.setPointerCapture(e.pointerId)
    setGrab({ original, part, y: e.clientY, side: edge, id: e.pointerId })
    tell('')
  }
  function release(e: PointerEvent) {
    if (!grab || grab.id !== e.pointerId || !p) return
    setGrab(null)
    sketch(undefined)
    const delta = grab.y - e.clientY
    if (Math.abs(delta) >= 1) persist(grab.side, move(grab, delta * p.step))
  }
  function cut(e: MouseEvent) {
    e.preventDefault()
    e.stopPropagation()
    const q = pos(e)
    if (!q || disabled) return
    reset()
    if (e.shiftKey && q.index === 0) {
      tell('当前显示范围内没有更早的交易日')
      return
    }
    onCut(bars[q.index - (e.shiftKey ? 1 : 0)].date)
  }
  const shortcut = useEffectEvent((e: KeyboardEvent) => {
    if (
      e.isComposing ||
      e.defaultPrevented ||
      e.ctrlKey ||
      e.altKey ||
      e.metaKey ||
      !host.current?.getClientRects().length ||
      document.querySelector('dialog[open], [aria-modal="true"]') ||
      (e.target instanceof Element && e.target.closest('input,select,textarea,[contenteditable]'))
    )
      return
    if (e.key === 'Escape' && (tool || menu || grab)) {
      e.preventDefault()
      reset()
      expand(false)
    }
    if (
      !tool &&
      !grab &&
      !menu &&
      canEdit &&
      e.key.toLowerCase() === 'b' &&
      hovered.current !== undefined &&
      !e.repeat
    ) {
      e.preventDefault()
      mark(hovered.current)
    }
  })
  useEffect(() => {
    const key = (e: KeyboardEvent) => shortcut(e)
    window.addEventListener('keydown', key)
    return () => window.removeEventListener('keydown', key)
  }, [])
  const i = hover !== undefined && bars[hover] ? hover : end
  const b = bars[i]
  const future = end >= 0 && last > end
  const marked = (drawing.buys ?? []).flatMap((buy) => {
    const index = bars.findIndex((b) => b.date === buy.date)
    return index >= 0 && index <= end ? [{ ...buy, index }] : []
  })
  const Xat = (index: number) => (p ? p.x + index * p.spacing : 0)
  const Yat = (value: number) => (p ? (p.top - value) / p.step : 0)
  const note =
    invalid ||
    hint ||
    (grab
      ? (grab.part === 'line' ? '整体平移' : '调整倾斜度') + ' · 松开保存'
      : tool === 'buy'
        ? '点 K 线标记或移除买点 · Esc 取消'
        : parallel
          ? '点第一点 · Shift + 单击画平行线'
          : tool
            ? label[tool] + ' · ' + (start ? '点第二点' : '点第一点') + ' · Esc 取消'
            : tracks.upper || tracks.lower
              ? '拖端点调斜率 · 拖线平移 · 右键回溯'
              : '两点画线 · B 标买点 · 右键回溯')
  const tX = Xat(end)
  const hasMark = marked.some((m) => m.index === end)
  const modelMark = !!props.signal && !blind && mode !== 'bare' && !archiveVisible && end >= 0
  const buying = tool === 'buy'

  function path(r: Segment, from: number, to: number) {
    if (from > to) return ''
    const points = []
    const step = r.slope === undefined ? Math.max(1, to - from) : 1
    for (let j = from; j <= to; j += step) points.push(Xat(j) + ',' + Yat(at(r, j)))
    return points.join(' ')
  }
  return (
    <section className="channel-chart" aria-label={symbol + ' 日线与通道'}>
      <div className="cc-tools">
        <label className="cc-picker">
          <select
            aria-label="显示轨道"
            value={mode}
            onChange={(e) => {
              select(e.target.value as Mode)
              e.currentTarget.blur()
            }}
          >
            {hasV0 && <option value="v0">V0 通道</option>}
            {hasV18 && <option value="v18">1.8 原轨</option>}
            <option value="manual">
              {props.drawing.upper || props.drawing.lower ? '人工线' : '自主画线'}
            </option>
            {props.archive && !blind && <option value="legacy">旧标注</option>}
            <option value="bare">裸 K 线</option>
          </select>
          <ChevronDown size={12} />
        </label>
        {edges.map((edge) => (
          <button
            key={edge}
            type="button"
            disabled={!canEdit}
            onClick={() => toggleTool(edge)}
            aria-pressed={tool === edge}
            title={'点两次画' + label[edge] + '，Esc 取消'}
          >
            <PenLine size={14} color={color[edge]} />
            {label[edge]}
          </button>
        ))}
        <button
          type="button"
          disabled={!canEdit}
          title="点 K 线标记或移除买点，悬停按 B 快速切换"
          aria-pressed={buying}
          onClick={() => toggleTool('buy')}
        >
          <FlagTriangleRight size={14} color="#c7f36a" />
          买点
        </button>
        <button
          type="button"
          aria-label="日线均线"
          aria-pressed={showMA}
          title={
            (showMA ? '隐藏' : '显示') + periods.map((n) => 'MA' + n).join('、') + ' · 仅使用图内历史'
          }
          onClick={() => setShowMA((visible) => !visible)}
        >
          MA
        </button>
        <div className="cc-chooser">
          <button
            type="button"
            title="编辑买点强度或移除标记"
            aria-label="人工标记列表"
            aria-expanded={menu}
            onClick={() => {
              reset()
              expand(!menu)
            }}
          >
            标记 {marked.length + Number(!!drawing.upper) + Number(!!drawing.lower)}{' '}
            <ChevronDown size={12} />
          </button>
          {menu && (
            <Annotations
              drawing={drawing}
              onChange={onChange}
              disabled={!canEdit}
              dismiss={() => expand(false)}
            />
          )}
        </div>
        <button
          type="button"
          className="cc-fit"
          title="还原图表范围"
          aria-label="还原图表范围"
          onClick={fit}
        >
          <Maximize2 size={14} />
        </button>
      </div>
      <div className={averages ? 'cc-values cc-with-ma' : 'cc-values'}>
        {b && (
          <>
            <span>{b.date}</span>
            {(
              [
                ['开', b.open],
                ['高', b.high],
                ['低', b.low],
                ['收', b.close],
              ] as const
            ).map(([name, value]) => (
              <span key={name}>
                {name}{' '}
                <b
                  className={
                    value > bars[i - 1]?.close ? 'up' : value < bars[i - 1]?.close ? 'down' : ''
                  }
                >
                  {price(value)}
                </b>
              </span>
            ))}
            <span className="cc-volume">量 {b.volume?.toLocaleString('en-US')}</span>
            {averages && (
              <span className="cc-averages">
                {averages.map(
                  (series, j) =>
                    series && (
                      <span key={windows[j]} style={{ color: palette[j] }}>
                        MA{windows[j]} <b>{price(series[i])}</b>
                      </span>
                    ),
                )}
              </span>
            )}
          </>
        )}
      </div>
      <div
        className="cc-plot"
        onPointerMove={cursor}
        onPointerLeave={() => {
          if (!grab) {
            point(undefined)
            sketch(undefined)
          }
        }}
        onContextMenuCapture={cut}
      >
        <div ref={host} className="cc-terminal" />
        {p && end >= 0 && (
          <svg
            ref={layer}
            className="cc-layer"
            width={p.width}
            height={p.height}
            aria-label="可编辑通道线"
            onPointerUp={release}
            onPointerCancel={() => reset()}
            onLostPointerCapture={() => {
              setGrab(null)
              sketch(undefined)
            }}
            style={{ cursor: grab ? 'ns-resize' : undefined }}
          >
            {future && (
              <rect
                x={tX + p.spacing / 2}
                y={0}
                width={Math.max(0, p.width - tX - p.spacing / 2)}
                height={p.height}
                fill="#75b8ff"
                opacity=".095"
              />
            )}
            <line
              x1={tX}
              x2={tX}
              y1={0}
              y2={p.height}
              stroke={modelMark ? '#f3cd76' : '#929ba5'}
              strokeDasharray="4 4"
              strokeWidth={modelMark ? 1.5 : 1}
              opacity={modelMark ? 0.9 : 0.6}
            />
            {rails.map((side) => {
              const r = draft[side]
              if (!r) return null
              const middle = side === 'mid'
              const ink = invalid && !middle ? '#ff727d' : color[side]
              const canGrab = canEdit && !tool && side !== 'mid'
              const solid = path(r, r.start, r.end)
              return (
                <g key={side} className="cc-track" data-rail={side}>
                  <polyline
                    fill="none"
                    points={solid}
                    stroke={ink}
                    strokeWidth={middle ? 1.15 : 1.8}
                    strokeDasharray={
                      middle ? '6 5' : guide === side && side !== grab?.side ? '9 3' : undefined
                    }
                  />
                  {r.end < last && (
                    <polyline
                      fill="none"
                      points={path(r, r.end, last)}
                      stroke={ink}
                      strokeDasharray={middle ? '3 5' : '5 4'}
                      strokeWidth={middle ? 1 : 1.6}
                      opacity=".82"
                    />
                  )}
                  {canGrab && (
                    <polyline
                      fill="none"
                      className="cc-hit"
                      points={path(r, r.start, end)}
                      stroke="transparent"
                      strokeWidth={13}
                      onPointerDown={(e) => begin(e, side, 'line')}
                    >
                      <title>{'拖动平移' + label[side] + ' · 另存为人工直线'}</title>
                    </polyline>
                  )}
                </g>
              )
            })}
            {start && (
              <circle
                cx={Xat(start.index)}
                cy={Yat(start.value)}
                r={4}
                stroke="#101316"
                strokeWidth={1.4}
                fill={side ? color[side] : '#fff'}
              />
            )}
            {modelMark && !hasMark && (
              <path
                d="M-5 9 L0 1 L5 9 Z"
                className="cc-model-buy"
                fill="#f3cd76"
                transform={
                  'translate(' + tX + ',' + Math.min(p.height - 10, Yat(bars[end].low) + 3) + ')'
                }
              />
            )}
            {marked.map((m) => (
              <g
                key={m.date}
                className="cc-buy"
                transform={
                  'translate(' +
                  Xat(m.index) +
                  ',' +
                  Math.min(p.height - 12, Yat(bars[m.index].low) + 3) +
                  ')'
                }
              >
                <path
                  d="M-6 7 L0 0 L6 7 H2 V11 H-2 V7 Z"
                  fill="#c7f36a"
                  stroke="#111417"
                  strokeWidth="1"
                />
                {!tool && (
                  <circle
                    style={{ pointerEvents: 'all', cursor: 'pointer' }}
                    cy={6}
                    r={7}
                    fill="transparent"
                    onClick={() => expand(true)}
                  >
                    <title>
                      {m.date +
                        ' 人工买点 · ' +
                        (m.score == null ? '未评分' : m.score + ' 分') +
                        ' · 点击编辑'}
                    </title>
                  </circle>
                )}
              </g>
            ))}
            {edges.map((edge) => {
              const r = draft[edge]
              if (!r) return null
              return (['a', 'b'] as const).map((part) => (
                <g
                  key={edge + part}
                  transform={
                    'translate(' + Xat(part === 'a' ? r.start : r.end) + ',' + Yat(r[part]) + ')'
                  }
                  className="cc-handle"
                  data-edge={edge}
                  data-end={part}
                >
                  <circle r={3.4} stroke={color[edge]} strokeWidth={1.6} fill="#111417" />
                  {canEdit && !tool && (
                    <circle
                      className="cc-hit"
                      r={9}
                      fill="transparent"
                      onPointerDown={(e) => begin(e, edge, part)}
                    >
                      <title>
                        {'拖动' + label[edge] + (part === 'a' ? '起点' : '终点') + '调整倾斜度'}
                      </title>
                    </circle>
                  )}
                </g>
              ))
            })}
            {tX >= 0 && tX <= p.width && (
              <g transform={'translate(' + Math.max(2, Math.min(tX - 29, p.width - 64)) + ',1)'}>
                <rect width={62} height={16} rx={3} fill="#151a1e" opacity=".92" />
                <text
                  x={31}
                  textAnchor="middle"
                  y={12}
                  fontSize={10.5}
                  fill={modelMark ? '#f3cd76' : '#b6bec5'}
                >
                  {modelMark ? '信号 ' : '截至 '}
                  {day.slice(5)}
                </text>
              </g>
            )}
            {tool && (
              <>
                {hover !== undefined && (
                  <line
                    x1={Xat(hover)}
                    x2={Xat(hover)}
                    y1={0}
                    y2={p.height}
                    stroke={hover > end ? '#f67880' : '#96a6b3'}
                    strokeWidth="1"
                    strokeDasharray="3 4"
                  />
                )}
                <rect
                  width={p.width}
                  height={p.height}
                  fill="transparent"
                  className="cc-target"
                  onPointerDown={tap}
                  style={{ cursor: hover !== undefined && hover > end ? 'not-allowed' : 'crosshair' }}
                />
              </>
            )}
          </svg>
        )}
        {end < 0 && <span className="cc-empty">截止日暂无日线</span>}
      </div>
      <div className="cc-legend">
        {rails.map((rail) => {
          const r = draft[rail]
          if (!r) return null
          return (
            <span
              key={rail}
              style={{ '--ink': color[rail] } as CSSProperties}
              className={'cc-key cc-' + rail}
            >
              {guide === rail ? '参考' : ''}
              {label[rail]} <b>{i >= r.start ? price(at(r, i)) : '—'}</b>
            </span>
          )
        })}
        <small
          className={invalid ? 'cc-error' : ''}
          title={note + ' · Shift + 右键只看该日之前'}
          role="status"
        >
          {note}
        </small>
      </div>
    </section>
  )
}
