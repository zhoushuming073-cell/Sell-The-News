import { invoke } from '@tauri-apps/api/core'
import { useEffect, useRef, useState } from 'react'
import { watchQuotes } from './platform/quoteStream'
import { change, price } from './model'
import { RollingPrice } from './RollingPrice'

type Trade = { close: number; previous?: number; base?: string; time: string; ts: number; ws?: boolean }
type Packet = {
  id: string
  feed: 'sip' | 'iex' | null
  state: 'pre' | 'post' | 'open' | 'closed' | 'unknown'
  label: string
  start?: number
  end?: number
  at: number
  streamCount?: number
  quotes: Record<string, Trade>
  error?: string
}
export type Book = Packet & { source: string; now: number }

// Observe rows within the scroller, including a small buffer so prices arrive while scrolling.
export function useVisibleStocks(active: boolean, members: string, report: (symbols: string) => void) {
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const root = ref.current
    if (!root || !active || !members) return
    const rows = Array.from(root.querySelectorAll<HTMLElement>('[data-symbol]'))
    const visible = new Set<Element>()
    const observer = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (entry.isIntersecting) visible.add(entry.target)
          else visible.delete(entry.target)
        }
        report(
          rows
            .filter((row) => visible.has(row))
            .map((row) => row.dataset.symbol)
            .join(','),
        )
      },
      { root, rootMargin: '105px 0px' },
    )
    for (const row of rows) observer.observe(row)
    return () => {
      observer.disconnect()
      report('')
    }
  }, [active, members, report])
  return ref
}

const maxAge = (p: Packet) => (p.state === 'closed' ? 650 : p.state === 'unknown' ? 45 : 12)
let revision = 0
export function useStockQuotes(active: boolean, symbol: string, visible: string) {
  const [shown, setShown] = useState(!document.hidden)
  const [packet, setPacket] = useState<Packet>()
  const [fault, setFault] = useState('')
  const [clock, setClock] = useState(0)
  useEffect(() => {
    const update = () => setShown(!document.hidden)
    document.addEventListener('visibilitychange', update)
    return () => document.removeEventListener('visibilitychange', update)
  }, [])
  const wanted =
    active && shown
      ? Array.from(new Set([symbol, ...visible.split(',')]))
          .filter((s) => /^[A-Z][A-Z0-9.-]{0,14}$/.test(s))
          .slice(0, 128)
          .join(',')
      : ''
  useEffect(() => {
    if (!wanted) {
      setPacket(undefined)
      setFault('')
      return
    }
    const id = 'market-' + Date.now() + '-' + ++revision
    let disposed = false,
      off: (() => void) | undefined,
      subscribed = false,
      received = false,
      heartbeat = 0
    const send = (symbols: string[]) =>
      invoke('research', { op: 'stock_subscribe', data: { id, symbols } })
    async function connect() {
      let retry = 30000
      try {
        if (!off) {
          off = await watchQuotes<Packet>('stn:stock-quote', (data) => {
            if (disposed || data.id !== id) return
            received = true
            setPacket((old) =>
              old?.id === data.id && old.at >= data.at && old.at <= Date.now() / 1000 + 2 ? old : data,
            )
            setFault('')
          })
        }
        if (disposed) {
          off()
          return
        }
        subscribed = true
        await send(wanted.split(','))
      } catch {
        if (!disposed) {
          setFault('行情连接中断')
          setPacket(undefined)
          retry = 5000
        }
      }
      if (!disposed) heartbeat = window.setTimeout(connect, retry)
    }
    const first = window.setTimeout(connect, 110)
    const timeout = window.setTimeout(() => {
      if (!received && !disposed) {
        setPacket(undefined)
        setFault('行情响应超时')
      }
    }, 12000)
    return () => {
      disposed = true
      clearTimeout(first)
      clearTimeout(timeout)
      clearTimeout(heartbeat)
      off?.()
      if (subscribed) void send([]).catch(() => {})
    }
  }, [wanted])

  // A stopped worker, a suspended laptop or a session boundary must expire the live badge
  // without relying on another quote to arrive.
  useEffect(() => {
    if (!packet || packet.error) return
    const now = Date.now() / 1000
    const ages = Object.values(packet.quotes)
      .map((q) => q.ts + 60)
      .filter((t) => t > now)
    const deadline = Math.min(packet.end ?? Infinity, packet.at + maxAge(packet), ...ages)
    if (deadline <= now) return
    const timer = window.setTimeout(
      () => setClock(Date.now()),
      Math.max(1, deadline * 1000 - Date.now() + 5),
    )
    return () => clearTimeout(timer)
  }, [packet, clock])
  if (!wanted) return {}
  if (!packet) return { status: fault || '正在连接行情…' }
  if (packet.error) return { status: packet.error }
  const now = Date.now() / 1000
  const timedOut = now - packet.at >= maxAge(packet)
  const source = packet.feed === 'iex' ? 'IEX 单场' : 'SIP 全市场'
  const book: Book = { ...packet, now, source }
  if (timedOut || now < packet.at - 2 || (packet.end && now >= packet.end)) {
    book.label = timedOut ? '连接超时' : '时段待核验'
    book.state = 'unknown'
  }
  return { book }
}

export function fresh(book: Book, q: Trade) {
  return (
    (book.state === 'open' || book.state === 'pre' || book.state === 'post') &&
    q.ts >= (book.start ?? Infinity) &&
    q.ts <= book.now + 2 &&
    book.now - q.ts < 60
  )
}
export function spotTitle(book: Book, q?: Trade) {
  const base = q?.base ? ' · 相对 ' + q.base + ' 同源收盘' : ' · 前收缺失'
  return (
    'Alpaca ' +
    book.source +
    ' · ' +
    book.label +
    (q
      ? ' · 最近成交 ' + q.time + base + (q.ws ? ' · 推送成交，同源快照校准' : ' · 最近成交快照')
      : ' · 暂无成交') +
    (book.state === 'open' && book.streamCount ? ' · 推送已订阅 ' + book.streamCount + ' 只' : '') +
    (book.feed === 'iex' ? ' · 仅 IEX 交易所，可能与全市场有价差' : '') +
    ' · 美元原价，K 线仍来自本地历史库'
  )
}
export function SpotPrice({ book, symbol }: { book: Book; symbol: string }) {
  const q = book.quotes[symbol]
  if (!q) return <>—</>
  return (
    <RollingPrice
      value={q.close}
      observed={q.ts}
      text={price(q.close)}
      identity={symbol + '-' + book.feed + '-' + q.time.slice(0, 10)}
      live={fresh(book, q)}
    />
  )
}
export function StockHeadline({ book, symbol }: { book: Book; symbol: string }) {
  const q = book.quotes[symbol]
  const delta = change(q.close, q.previous)
  const live = fresh(book, q)
  const label = live
    ? book.state === 'open'
      ? q.ws
        ? '实时推送'
        : '实时快照'
      : book.label + '快照'
    : book.state === 'unknown' || book.state === 'closed'
      ? book.label
      : book.label + ' · 旧价'
  const title = spotTitle(book, q)
  return (
    <>
      <strong className={delta.tone} title={title}>
        <SpotPrice book={book} symbol={symbol} />
      </strong>
      <b className={delta.tone} title={title}>
        {delta.diff && <span>{delta.diff}</span>}
        {delta.pct}
      </b>
      <small className="stock-source" data-live={live} title={title}>
        <span>
          {book.source} · {label}
        </span>
        <time>{live ? q.time.slice(11, 19) : q.time.slice(5, 19)} ET</time>
      </small>
    </>
  )
}
