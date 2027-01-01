import { invoke } from '@tauri-apps/api/core'
import { useEffect, useLayoutEffect, useState, useRef } from 'react'
import {
  initial,
  matchesSelection,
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
  more: boolean
  readAt: string
  catalog: Catalog
}
type WatchPage = { catalog: Catalog; key: string; scope: string; rows: Quote[]; error?: string }

function quoteQuery(catalog: Catalog, selection: Selection, watch: string[]) {
  const { period, mode, cut } = selection
  // A minute replay may never show a close from later in the same session.
  const until = widthOf(period) && cut ? dayBefore(cut) : cut || catalog.latest
  const scope = JSON.stringify([mode, until])
  const key = JSON.stringify([scope, watch])
  return {
    key,
    scope,
    async read(): Promise<WatchPage> {
      try {
        const rows = watch.length ? await invoke<Quote[]>('quotes', { mode, symbols: watch, until }) : []
        return { catalog, scope, key, rows }
      } catch (e) {
        return { catalog, scope, key, rows: [], error: String(e) }
      }
    },
  }
}

async function readFrame(
  catalog: Catalog,
  selection: Selection,
  started = performance.now(),
): Promise<Frame> {
  const { mode, symbol, period, extended, cut } = selection
  const bars = widthOf(period)
    ? await minuteBars(catalog, symbol, period, cut || catalog.minute!.last + 'T23:59', extended)
    : await invoke<Bar[]>('bars', {
        mode,
        symbol,
        period,
        until: cut || catalog.latest,
        before: null,
        limit: take,
      })
  return {
    ...selection,
    started,
    catalog,
    bars,
    more: bars.length === take,
    readAt: new Date().toTimeString().slice(0, 8),
  }
}

// Every native chart query owns a DuckDB connection. Let a second selection
// overtake a slow first one, and discard superseded work before dispatching it.
function chartReader() {
  let running = 0
  let latest: (() => Promise<void>) | undefined
  async function start(read: () => Promise<void>) {
    running++
    try {
      await read()
    } finally {
      running--
      if (latest) {
        const next = latest
        latest = undefined
        void start(next)
      }
    }
  }
  return (read: () => Promise<void>) => {
    if (running < 2) void start(read)
    else latest = read
    return () => {
      if (latest === read) latest = undefined
    }
  }
}

type Sync = {
  live?: {
    status?: string
    received: number
    total?: number
    covered?: number
    done?: number
    finished?: number
    quotes: Record<string, { close: number; previous?: number; base?: string; time: string }>
  }
  mode: 'busy' | 'ready' | 'paused' | 'error' | 'external'
  label: string
  daily?: string
  minute?: string
  next?: number
  checked?: number
  pending?: string
  total?: number
  completed?: number
  batches?: number
}
let writing = Promise.resolve()
export function useMarket() {
  const [sync, setSync] = useState<Sync>()
  const checking = useRef(false)
  const connectingRef = useRef(false)
  const [prefs, set] = useState(initial)
  // Minute metadata can take seconds to verify. Keep the daily catalog's identity
  // stable so completing that check cannot reset the chart or repeat a daily query.
  const [sources, setSources] = useState<{ daily: Catalog; complete?: Catalog }>()
  const daily = sources?.daily
  const catalog = sources?.complete ?? daily
  const checkingMinutes = !!daily && !sources?.complete
  const [cut, seek] = useState('')
  const [frame, show] = useState<Frame>()
  const [scheduleRead] = useState(chartReader)
  const recent = useRef(new Map<string, Frame>())
  const [error, fail] = useState('')
  const [readingBars, loading] = useState(false)
  const [stepping, setStepping] = useState(false)
  const pending = readingBars || stepping
  const [connecting, connectingNow] = useState(false)
  const [ready, start] = useState(false)
  const [settingsError, warnSettings] = useState('')
  const [timings, measure] = useState({ first: 0, switches: [] as number[] })
  const lastSymbol = useRef('')
  const generation = useRef(0)
  const older = useRef(0)
  const [watchPage, publishQuotes] = useState<WatchPage>()
  const stagedQuotes = useRef<
    { catalog: Catalog; key: string; request: Promise<WatchPage> } | undefined
  >(undefined)
  const [quotesAttempt, retryQuotes] = useState(0)
  const transition = useRef(0)
  const { symbol, period, watch, extended } = prefs
  const minute = !!widthOf(period)
  const chartBusy = pending || (connecting && (minute || !checkingMinutes))
  const syncingMinutes = sync?.mode === 'busy' && !!sync.pending && !cut
  const mode = minute ? 'raw' : prefs.mode
  const source = minute ? sources?.complete : daily
  const selection = { mode, period, symbol, extended, cut }
  const query = daily && quoteQuery(daily, selection, watch)
  // Editing membership does not invalidate the other rows at this same
  // cutoff. Never carry a quote across a publication, date or adjustment.
  const quotes =
    watchPage?.catalog === daily && watchPage?.scope === query?.scope ? watchPage : undefined
  const quotesPending = !quotes || quotes.key !== query?.key
  const frameMismatch =
    !!frame && (!matchesSelection(frame, prefs, cut) || frame.catalog.path !== catalog?.path)
  const previousSource = !!frame && !frameMismatch && frame.catalog !== source
  const canRestore =
    !!frame &&
    frame.catalog.path === catalog?.path &&
    (widthOf(frame.period) ? !!catalog.minute : catalog.modes.some((x) => x.mode === frame.mode))
  function restoreFrame() {
    if (!canRestore || !frame) return
    fail('')
    set((p) => ({
      ...p,
      symbol: frame.symbol,
      period: frame.period,
      mode: widthOf(frame.period) ? p.mode : frame.mode,
      extended: frame.extended ?? p.extended,
    }))
    seek(frame.cut)
  }
  const change = (v: Partial<Settings>) => {
    if (v.period && cut && !!widthOf(v.period) !== minute) seek(minute ? dayBefore(cut) : cut + 'T23:59')
    set((p) => ({ ...p, ...v }))
  }
  async function connect(choose = false) {
    if (connectingRef.current) return false
    ++transition.current
    setStepping(false)
    connectingRef.current = true
    connectingNow(true)
    fail('')
    try {
      const c = await invoke<Catalog | null>('connect', { choose })
      if (!c) return false
      generation.current++
      recent.current.clear()
      setSources({ daily: c })
      set((p) => ({
        ...p,
        mode: c.modes.some((s) => s.mode === p.mode) ? p.mode : c.modes[0].mode,
        symbol: widthOf(p.period) || c.symbols.includes(p.symbol) ? p.symbol : c.symbols[0],
      }))
      if (choose) seek('')
      const complete = { ...c }
      try {
        complete.minute = await invoke<Catalog['minute']>('lab', {
          op: 'intraday',
          data: { catalog: true },
        })
      } catch (e) {
        complete.minuteError = String(e)
      }
      if (!complete.minute) {
        set((p) =>
          widthOf(p.period)
            ? {
                ...p,
                period: 'day',
                symbol: c.symbols.includes(p.symbol) ? p.symbol : c.symbols[0],
              }
            : p,
        )
        // Losing the minute catalog is not an instruction to end replay.
        seek((t) => (t.includes('T') ? dayBefore(t) : t))
      }
      setSources({ daily: c, complete })
      return true
    } catch (e) {
      fail(String(e))
      return false
    } finally {
      connectingRef.current = false
      connectingNow(false)
    }
  }
  useEffect(() => {
    invoke<Settings | null>('preferences', { settings: null })
      .then((saved) => {
        if (saved) set({ ...initial, ...saved })
      })
      .catch((e) => warnSettings(String(e)))
      .finally(() => {
        start(true)
        return connect()
      })
  }, [])
  const previousSync = useRef('')
  const lastLoad = useRef(0)
  const [publication, publish] = useState(0)
  const latest = useRef({ catalog, connect, cut, watch })
  latest.current = { catalog, connect, cut, watch }
  const repeat = useRef(false)
  async function checkSync() {
    if ((import.meta as ImportMeta & { env: Record<string, string> }).env.VITE_REVERSAL_PREVIEW) return
    if (checking.current) {
      repeat.current = true
      return
    }
    checking.current = true
    try {
      const x = await invoke<Sync>('research', {
        op: 'market_sync',
        data: { symbols: latest.current.cut ? [] : latest.current.watch },
      })
      setSync(x)
      const current = latest.current,
        c = current.catalog
      if (x.mode === 'external') {
        previousSync.current = ''
        return
      }
      if (x.mode === 'busy') {
        previousSync.current = 'busy'
        return
      }
      if (x.mode !== 'ready' || connectingRef.current || current.cut) return
      const fingerprint = x.daily + '/' + x.minute
      const mismatch = !c || !!c.minuteError || c.latest !== x.daily || c.minute?.last !== x.minute
      if (
        previousSync.current === 'busy' ||
        (previousSync.current && fingerprint !== previousSync.current) ||
        mismatch
      ) {
        if (Date.now() - lastLoad.current < 25000) return
        lastLoad.current = Date.now()
        if (!(await current.connect())) return
        publish((x) => x + 1)
      }
      previousSync.current = fingerprint
    } catch {
      setSync({ mode: 'error', label: '暂时无法查询行情服务' })
    } finally {
      checking.current = false
      if (repeat.current) {
        repeat.current = false
        void checkSync()
      }
    }
  }
  useEffect(() => {
    if (!ready) return
    let done = false,
      timer: number
    async function poll() {
      await checkSync()
      if (!done) timer = window.setTimeout(poll, previousSync.current === 'busy' ? 15000 : 60000)
    }
    poll()
    return () => {
      done = true
      clearTimeout(timer)
    }
  }, [ready, catalog?.path, !!cut, watch])
  useEffect(() => {
    if (ready && !settingsError)
      writing = writing
        .then(() => invoke<void>('preferences', { settings: prefs }))
        .catch((e) => fail(String(e)))
  }, [prefs, ready, settingsError])

  // The watchlist and chart have different dependencies. Publish either as soon
  // as it arrives; a slow or failed quote read must not blank a valid chart.
  useLayoutEffect(() => {
    const staged = stagedQuotes.current
    stagedQuotes.current = undefined
    if (!daily || !query || !quotesPending) return
    let stale = false
    const request = staged?.catalog === daily && staged.key === query.key ? staged.request : query.read()
    request.then((page) => {
      if (!stale) publishQuotes(page.error && quotes ? { ...page, rows: quotes.rows } : page)
    })
    return () => {
      stale = true
    }
  }, [daily, query?.key, quotesAttempt])

  useLayoutEffect(() => {
    ++transition.current
    setStepping(false)
  }, [source, symbol, period, mode, cut, watch, extended])

  useLayoutEffect(() => {
    const id = ++generation.current
    if (!source || (minute && syncingMinutes)) {
      loading(false)
      return
    }
    // Stepping has already committed the chart and its target date.
    if (frame?.catalog === source && matchesSelection(frame, prefs, cut)) {
      loading(false)
      return
    }
    loading(true)
    fail('')
    // First page only, session-local and tied to the exact catalog. Never
    // borrow a latest-market chart for a historical cut, even transiently.
    const started = performance.now()
    const key = JSON.stringify([symbol, period, mode, !!extended])
    const saved = !cut && recent.current.get(key)
    if (saved && saved.catalog === source) show({ ...saved, started })
    return scheduleRead(async () => {
      try {
        const page = await readFrame(source, selection, started)
        if (id !== generation.current) return
        if (!cut) {
          const pages = recent.current
          pages.delete(key)
          if (pages.size >= 8) pages.delete(pages.keys().next().value!)
          pages.set(key, page)
        }
        show(page)
      } catch (e) {
        if (id === generation.current) fail(String(e))
      } finally {
        if (id === generation.current) loading(false)
      }
    })
  }, [symbol, period, mode, source, cut, extended, minute && syncingMinutes])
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
    if (
      (minute && syncingMinutes) ||
      !frame?.more ||
      frameMismatch ||
      older.current === generation.current ||
      previousSource ||
      chartBusy ||
      error
    )
      return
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
        show((current) =>
          current === frame
            ? { ...frame, bars: [...rows, ...frame.bars], more: rows.length === take }
            : current,
        )
    } catch (e) {
      if (id === generation.current) fail(String(e))
    } finally {
      if (id === generation.current) older.current = 0
    }
  }
  async function step(forward: boolean, requested?: string) {
    // A deliberate date choice can supersede a slow keypress. Auto-repeat
    // still advances one completed candle at a time.
    if (
      !cut ||
      (chartBusy && !(requested && stepping)) ||
      !frame ||
      frameMismatch ||
      previousSource ||
      !source ||
      !daily
    )
      return
    const id = ++transition.current
    setStepping(true)
    fail('')
    const started = performance.now()
    try {
      // A weekend/holiday cut can be later than the last displayed candle.
      // Go back from the actual candle, not from the date typed in the picker.
      const last = frame.bars.at(-1)
      const previous = frame.bars.at(-2)
      let next = requested ?? (forward ? undefined : minute ? previous?.finish : previous?.time)
      let advanced: Bar | undefined
      if (!next && minute) {
        const [bar] = await minuteBars(
          source,
          symbol,
          period,
          forward ? cut : last?.finish || cut,
          extended,
          undefined,
          forward ? 1 : -1,
        )
        next = bar?.finish
        if (!next) throw forward ? '已到最后一根分钟线' : '已到最早一根分钟线'
        if (forward && last?.finish && bar.time >= last.finish && next > cut) advanced = bar
      }
      if (!next) {
        next = await invoke<string>('step', {
          symbol,
          period,
          mode,
          at: forward ? cut : last?.time || cut,
          forward,
        })
      }
      if (id !== transition.current) return
      // Read in parallel, but the chart alone controls when the clock can move.
      // Early quotes travel with the candles. Late quotes fill in only their own
      // cells through the keyed effect above, never blocking a replay step.
      const target = { ...selection, cut: next }
      const nextQuotes = quoteQuery(daily, target, watch)
      let page: WatchPage | undefined
      const request =
        query?.key === nextQuotes.key ? undefined : nextQuotes.read().then((value) => (page = value))
      // The minute seek already returned the entire next completed candle
      // from the very same stamped partition. Avoid a second Python scan.
      const data = advanced
        ? {
            ...frame,
            cut: next,
            started,
            readAt: new Date().toTimeString().slice(0, 8),
            bars: [...frame.bars.slice(1 - take), advanced],
            more: frame.more || frame.bars.length >= take,
          }
        : await readFrame(source, target, started)
      if (id !== transition.current) return
      if (!data.bars.length) throw new Error('目标时间暂无可用 K 线')
      if (page) publishQuotes(page)
      else if (request) stagedQuotes.current = { catalog: daily, key: nextQuotes.key, request }
      show(data)
      seek(next)
    } catch (e) {
      if (id === transition.current) fail(String(e))
    } finally {
      if (id === transition.current) setStepping(false)
    }
  }
  function jump(date: string) {
    if (!date || !cut || !frame || frameMismatch || previousSource || (chartBusy && !stepping)) {
      seek(date)
    } else if (date !== cut) {
      void step(false, date)
    } else if (stepping) {
      ++transition.current
      setStepping(false)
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
    ready,
    settingsError,
    canRestore,
    chartBusy,
    checkingMinutes,
    quotes,
    quotesPending,
    retryQuotes: () => {
      publishQuotes((prev) => prev && { ...prev, key: '', error: undefined })
      retryQuotes((n) => n + 1)
    },
    syncingMinutes,
    frameMismatch,
    previousSource,
    restoreFrame,
    sync,
    checkSync,
    publication,
    timings,
    prefs,
    change,
    catalog,
    frame,
    cut,
    seek: jump,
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
