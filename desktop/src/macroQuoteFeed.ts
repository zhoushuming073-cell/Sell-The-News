import { useEffect, useLayoutEffect, useState } from 'react'
import { watchQuotes } from './platform/quoteStream'
import { api } from './researchShared'
import type { Price } from './macroReport'

export type Tick = {
  state: 'open' | 'closed' | 'stale'
  symbol: string
  date: string
  observed: number
  oldestObserved?: number
  value: number
  bid: number
  ask: number
  source: string
  note: string
  url: string
}
type TickStatus = 'connecting' | 'idle' | 'snapshot' | 'stream' | 'offline' | 'limited'
type Frame = {
  at: number
  status: TickStatus
  quotes: Record<string, Tick>
  streamed?: string[]
  retryAt?: number
}
type Packet = Frame | { at: number; gold: Price }
const nowSec = () => Date.now() / 1000
export function useQuoteFeed(enabled: boolean) {
  const [frame, setFrame] = useState<Frame>()
  const [gold, spot] = useState<{ at: number; price: Price }>()
  const [now, clock] = useState(nowSec)
  // React can restore a retained panel long after its last tick. Re-age the
  // packet before paint instead of waiting for the first interval.
  useLayoutEffect(() => {
    if (enabled) clock(nowSec())
  }, [enabled])
  useEffect(() => {
    if (!enabled) return
    let disposed = false,
      stop: (() => void) | undefined,
      heartbeat = 0
    const ping = () => {
      if (document.hidden || disposed || !stop) return
      api('macro_subscribe').catch(() => {
        /* Restarted worker will receive next lease. */
      })
    }
    async function start() {
      try {
        const unlisten = await watchQuotes<Packet>('stn:macro-quote', (packet) => {
          const at = nowSec()
          if (
            disposed ||
            document.hidden ||
            !packet ||
            !Number.isFinite(packet.at) ||
            packet.at > at + 2
          )
            return
          if ('gold' in packet) {
            const price = packet.gold
            const obs = price?.observed
            if (
              price?.key !== 'XAU' ||
              !obs ||
              !Number.isFinite(obs) ||
              obs > at + 2 ||
              !Number.isFinite(price.value) ||
              price.value == null ||
              price.value <= 0
            )
              return
            spot((prev) => {
              const prior = prev?.price.observed ?? 0
              if (prev && prev.at <= at + 2 && (obs < prior || (obs === prior && packet.at <= prev.at)))
                return prev
              return { price, at: packet.at }
            })
          } else if (packet.quotes) {
            setFrame((prev) => (prev && prev.at <= at + 2 && prev.at > packet.at ? prev : packet))
          }
          clock(at)
        })
        if (disposed) {
          unlisten()
          return
        }
        stop = unlisten
        ping()
        heartbeat = window.setInterval(ping, 25000)
      } catch {
        if (!disposed) setFrame({ at: nowSec(), status: 'offline', quotes: {} })
      }
    }
    function visibility() {
      if (document.hidden) setFrame(undefined)
      else {
        clock(nowSec())
        ping()
      }
    }
    void start()
    const age = window.setInterval(() => {
      if (!document.hidden) clock(nowSec())
    }, 3000)
    document.addEventListener('visibilitychange', visibility)
    return () => {
      disposed = true
      stop?.()
      window.clearInterval(age)
      window.clearInterval(heartbeat)
      document.removeEventListener('visibilitychange', visibility)
    }
  }, [enabled])
  const status = frame && (now - frame.at > 40 || frame.at > now + 2) ? 'offline' : frame?.status
  function quote(code: string): Tick | undefined {
    if (!enabled) return
    const q = frame?.quotes[code]
    if (
      !q ||
      !Number.isFinite(q.value) ||
      q.value <= 0 ||
      !Number.isFinite(q.observed) ||
      q.observed > now + 2 ||
      now - q.observed > 5 * 86400
    )
      return
    if (q.state === 'closed') return q
    const first = q.oldestObserved ?? q.observed
    if (
      q.state !== 'open' ||
      (status !== 'stream' && status !== 'snapshot') ||
      !Number.isFinite(first) ||
      now - first > 90 ||
      first > q.observed ||
      q.observed - first > 45
    )
      return { ...q, state: 'stale' }
    return q
  }
  function streamed(code: string) {
    return enabled && status === 'stream' && (frame?.streamed?.includes(code) ?? true)
  }
  return {
    now,
    quote,
    streamed,
    status: enabled ? status : undefined,
    spot: enabled ? gold?.price : undefined,
  }
}
export type Feed = ReturnType<typeof useQuoteFeed>
