import type { Result, Run, RunManifest, Trade } from './types'

export type SignalReview = (
  symbol: string,
  day: string,
  pool: 'market' | 'fixed',
  revision?: string,
) => void

// A signal-enabled script can place ordinary orders too. Verify the original
// filled entry before taking a reviewer to a signal chart, never the exit ticker.
export function signalForTrade(
  t: Trade,
  res: Pick<Result, 'days' | 'orders' | 'audit'>,
  config: Pick<Run['config'], 'signals' | 'signalSource'>,
  snapshot?: RunManifest['channels'],
) {
  const audit = res.audit?.channels
  const source = snapshot?.scope ?? audit?.scope ?? config.signalSource
  if (!config.signals || !audit || (source !== 'market' && source !== 'watch')) return
  if (
    (snapshot && snapshot.fingerprint !== audit.fingerprint) ||
    (audit.scope && audit.scope !== source) ||
    (config.signalSource && config.signalSource !== source)
  )
    return
  const day = t.signal
  if (
    typeof day !== 'string' ||
    !/^\d{4}-\d{2}-\d{2}$/.test(day) ||
    day >= t.entryDate ||
    !/^[A-Z][A-Z0-9.-]{0,14}$/.test(t.symbol) ||
    (snapshot && (day < snapshot.start || day > snapshot.end))
  )
    return
  const i = res.days.findIndex((x) => x.date === t.entryDate)
  if (i < 1 || res.days[i - 1].date !== day) return
  // Early snapshots did not include entryOrder. In those reports accept only
  // a unique matching purchase at the recorded entry price and quantity.
  const matches = res.orders.filter(
    (o) =>
      (t.entryOrder != null
        ? o.id === t.entryOrder
        : Number.isFinite(t.entry) &&
          o.fill === t.entry &&
          Number(t.entryQty) > 0 &&
          o.qty === t.entryQty) &&
      o.status === '成交' &&
      Number(o.qty) > 0 &&
      o.symbol === t.symbol &&
      o.date === t.entryDate,
  )
  const order = matches[0]
  if (matches.length !== 1 || order.kind !== 'channel' || order.phase !== 'open' || order.signal !== day)
    return
  const revision = snapshot?.revision
  return {
    symbol: t.symbol,
    day,
    pool: source === 'market' ? ('market' as const) : ('fixed' as const),
    revision: typeof revision === 'string' && revision.trim() ? revision.trim() : undefined,
  }
}
