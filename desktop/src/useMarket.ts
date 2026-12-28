import { invoke } from '@tauri-apps/api/core'
import { useEffect, useLayoutEffect, useState, useRef } from 'react'
import {
  initial,
  widthOf,
  type Period,
  type Catalog,
  type Settings,
  type Bar,
  type Quote,
} from './model'

const take = 200
const dayBefore = (t: string) =>
  new Date(Date.parse(t.slice(0, 10) + 'T00:00:00Z') - 86400000).toISOString().slice(0, 10)
export function minuteBars(
  catalog: Catalog,
  symbol: string,
  period: Period,
  until: string,
  extended = false,
  before?: string,
  step?: number,
) {
  if (!catalog.minute) throw Error('分钟行情未连接，请刷新')
  return invoke<Bar[]>('lab', {
    op: 'intraday',
    data: {
      stamp: catalog.minute.stamp,
      symbol,
      width: widthOf(period),
      until,
      extended,
      before,
      step,
      limit: take,
    },
  })
}
type Selection = Pick<Settings, 'symbol' | 'period' | 'mode'> & { cut: string; extended?: boolean }
export type Frame = Selection & {
  started: number
  bars: Bar[]
  quotes: Quote[]
  more: boolean
  readAt: string
  catalog: Catalog
}
let writing = Promise.resolve()
export function useMarket() {
  const [prefs, set] = useState(initial)
  const [catalog, setCatalog] = useState<Catalog>()
  const [cut, seek] = useState('')
  const [frame, show] = useState<Frame>()
  const [error, fail] = useState('')
  const [pending, loading] = useState(false)
  const [connecting, connectingNow] = useState(false)
  const [ready, start] = useState(false)
  const [timings, measure] = useState({ first: 0, switches: [] as number[] })
  const lastSymbol = useRef('')
  const generation = useRef(0)
  const older = useRef(0)
  const quoteCache = useRef<{ catalog: Catalog; key: string; rows: Quote[] } | null>(null)
  const { symbol, period, watch, extended } = prefs
  const minute = !!widthOf(period)
  const mode = minute ? 'raw' : prefs.mode
  const change = (v: Partial<Settings>) => {
    if (v.period && cut && !!widthOf(v.period) !== minute) seek(minute ? dayBefore(cut) : cut + 'T23:59')
    set((p) => ({ ...p, ...v }))
  }
  async function connect(choose = false) {
    connectingNow(true)
    fail('')
    try {
      const c = await invoke<Catalog | null>('connect', { choose })
      if (!c) return false
      try {
        c.minute = await invoke<Catalog['minute']>('lab', { op: 'intraday', data: { catalog: true } })
      } catch (e) {
        c.minuteError = String(e)
      }
      generation.current++
      quoteCache.current = null
      set((p) => ({
        ...p,
        mode: c.modes.some((s) => s.mode === p.mode) ? p.mode : c.modes[0].mode,
        period: widthOf(p.period) && !c.minute ? 'day' : p.period,
        symbol:
          (widthOf(p.period) && c.minute) || c.symbols.includes(p.symbol) ? p.symbol : c.symbols[0],
      }))
      if (choose || (!c.minute && minute)) seek('')
      setCatalog(c)
      return true
    } catch (e) {
      fail(String(e))
      return false
    } finally {
      connectingNow(false)
    }
  }
  useEffect(() => {
    invoke<Settings | null>('preferences', { settings: null })
      .then((saved) => {
        if (saved) set({ ...initial, ...saved })
        start(true)
      })
      .catch((e) => fail(String(e)))
      .finally(() => connect())
  }, [])
  useEffect(() => {
    if (ready)
      writing = writing
        .then(() => invoke<void>('preferences', { settings: prefs }))
        .catch((e) => fail(String(e)))
  }, [prefs, ready])

  useEffect(() => {
    if (!catalog) return
    const id = ++generation.current
    const until = minute && cut ? dayBefore(cut) : cut || catalog.latest
    const key = JSON.stringify([mode, watch, until])
    const cached = quoteCache.current
    const t = performance.now()
    const quotes =
      cached?.catalog === catalog && cached.key === key
        ? cached.rows
        : invoke<Quote[]>('quotes', { mode, symbols: watch, until })
    loading(true)
    fail('')
    Promise.all([
      minute
        ? minuteBars(catalog, symbol, period, cut || catalog.minute!.last + 'T23:59', extended)
        : invoke<Bar[]>('bars', { mode, symbol, period, until, before: null, limit: take }),
      quotes,
    ])
      .then(([bars, rows]) => {
        if (id !== generation.current) return
        quoteCache.current = { catalog, key, rows }
        show({
          extended,
          started: t,
          catalog,
          mode,
          symbol,
          period,
          cut,
          bars,
          quotes: rows,
          more: bars.length === take,
          readAt: new Date().toTimeString().slice(0, 8),
        })
      })
      .catch((e) => {
        if (id === generation.current) fail(String(e))
      })
      .finally(() => {
        if (id === generation.current) loading(false)
      })
  }, [symbol, period, mode, catalog, cut, watch, extended, minute])
  // Measure from WebView navigation / query start through the committed chart's next paint.
  useLayoutEffect(() => {
    if (!frame || frame.symbol === lastSymbol.current) return
    let job = requestAnimationFrame(() => {
      job = requestAnimationFrame(() => {
        const now = performance.now()
        lastSymbol.current = frame.symbol
        measure((prev) =>
          prev.first
            ? { ...prev, switches: [...prev.switches.slice(-4), Math.round(now - frame.started)] }
            : { first: Math.round(now), switches: [] },
        )
      })
    })
    return () => cancelAnimationFrame(job)
  }, [frame])
  async function more() {
    if (!frame?.more || older.current === generation.current || pending || connecting || error) return
    older.current = generation.current
    const id = generation.current
    try {
      const rows = widthOf(frame.period)
        ? await minuteBars(
            frame.catalog,
            frame.symbol,
            frame.period,
            frame.cut || frame.catalog.minute!.last + 'T23:59',
            frame.extended,
            frame.bars[0].time,
          )
        : await invoke<Bar[]>('bars', {
            mode: frame.mode,
            period: frame.period,
            symbol: frame.symbol,
            until: frame.cut || frame.catalog.latest,
            before: frame.bars[0].time,
            limit: take,
          })
      if (id === generation.current)
        show({ ...frame, bars: [...rows, ...frame.bars], more: rows.length === take })
    } catch (e) {
      if (id === generation.current) fail(String(e))
    } finally {
      if (id === generation.current) older.current = 0
    }
  }
  async function step(forward: boolean) {
    if (!cut || pending || connecting) return
    const id = generation.current
    loading(true)
    try {
      if (minute) {
        const edge = forward ? cut : frame?.bars.at(-1)?.finish || cut
        const [next] = await minuteBars(
          frame!.catalog,
          symbol,
          period,
          edge,
          extended,
          undefined,
          forward ? 1 : -1,
        )
        if (id === generation.current) {
          if (next?.finish) seek(next.finish)
          else fail(forward ? '已到最后一根分钟线' : '已到最早一根分钟线')
        }
        return
      }
      const d = await invoke<string>('step', { symbol, period, mode, at: cut, forward })
      if (id === generation.current) seek(d)
    } catch (e) {
      if (id === generation.current) fail(String(e))
    } finally {
      if (id === generation.current) loading(false)
    }
  }
  function star(s: string) {
    if (!watch.includes(s) && watch.length >= 512) {
      fail('最多可添加 512 只自选')
      return
    }
    change({ watch: watch.includes(s) ? watch.filter((x) => x !== s) : [...watch, s] })
  }
  return {
    timings,
    prefs,
    change,
    catalog,
    frame,
    cut,
    seek,
    step,
    more,
    star,
    connect,
    error,
    fail,
    connecting,
    pending,
  }
}
