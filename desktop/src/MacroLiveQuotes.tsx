import { useState } from 'react'
import type { Tick, Feed } from './macroQuoteFeed'
import { quoteTime } from './macroShared'
import { RollingPrice } from './RollingPrice'
import { Link } from './researchShared'
import { num, delta, tone, type Price } from './macroReport'

const quoteLabel = (q: Tick, feed: Feed, key: string) =>
  q.state === 'closed' ? '休市' : q.state !== 'open' ? '滞后' : feed.streamed(key) ? '推送' : '快照'
const money = (n: number) => '$' + num(n)

export function CryptoStrip({ feed }: { feed: Feed }) {
  const items = ['BTCUSD', 'ETHUSD'].flatMap((key) => {
    const q = feed.quote(key)
    return q ? [{ q, label: quoteLabel(q, feed, key) }] : []
  })
  const failure = feed.status === 'limited' ? '限流' : feed.status === 'offline' ? '断线' : ''
  if (!items.length && !failure) return null
  const common =
    items.length && items.every((item) => item.label === items[0].label) ? items[0].label : ''
  const status = failure || common
  return (
    <div className="mc-crypto" aria-label="数字资产指示报价">
      <span className="mc-stream-label" data-connected={status === '推送'}>
        <i />
        {status && status + ' · '}CFD
      </span>
      {items.map(({ q, label }) => (
        <span
          key={q.symbol}
          data-state={q.state}
          title={q.source + ' · ' + quoteTime(q.observed) + ' 美东 · ' + q.note}
        >
          {q.symbol.replace(/USD$/, '')}
          <RollingPrice
            value={q.value}
            observed={q.observed}
            text={money(q.value)}
            identity={q.symbol + q.date + q.source}
            live={q.state === 'open'}
          />
          {status !== label && <em>{label}</em>}
        </span>
      ))}
    </div>
  )
}

const referenceChoices: Record<string, string> = {
  XAU: '仅现货快照',
  DXY: '仅日估算',
  DCOILWTICO: '仅现货日值',
}
const preferenceKey = 'macro.reference-only.'
export function useQuotePreference() {
  const [pinned, set] = useState<Set<string>>(() => {
    try {
      return new Set(
        Object.keys(referenceChoices).filter((k) => localStorage.getItem(preferenceKey + k) === '1'),
      )
    } catch {
      return new Set()
    }
  })
  function change(code: string, reference: boolean) {
    set((before) => {
      const next = new Set(before)
      if (reference) next.add(code)
      else next.delete(code)
      return next
    })
    try {
      if (reference) localStorage.setItem(preferenceKey + code, '1')
      else localStorage.removeItem(preferenceKey + code)
    } catch {
      // Private storage is optional. The current view still honors the selection.
    }
  }
  return { pinned, change }
}

// Live instruments and official references never share a price baseline or an animation.
function primaryQuote(price: Price, feed: Feed) {
  const key = price.key
  if (!referenceChoices[key]) return
  const direct = feed.quote(key)
  if (direct?.state === 'open') return direct
  if (key === 'DXY') {
    const estimate = feed.quote('DXY6')
    if (estimate?.state === 'open') return estimate
  }
  // Keep the closed DXY/WTI print with its date. Gold has separate 30-second reference snapshots.
  if (key !== 'XAU' && direct?.state === 'closed') return direct
}

export function ReferenceChoice({
  price,
  choice,
}: {
  price: Price
  choice: ReturnType<typeof useQuotePreference>
}) {
  const key = price.key
  if (!referenceChoices[key]) return null
  const pinned = choice.pinned.has(key)
  return (
    <div className="mc-quote-choice">
      <span>报价显示</span>
      <div role="group" aria-label={price.title + '报价偏好'}>
        <button type="button" aria-pressed={!pinned} onClick={() => choice.change(key, false)}>
          盘中优先
        </button>
        <button type="button" aria-pressed={pinned} onClick={() => choice.change(key, true)}>
          {referenceChoices[key]}
        </button>
      </div>
      <small>
        {key === 'XAU'
          ? '盘中优先显示黄金 CFD 中间价，休市或断流时显示现货参考价。'
          : key === 'DXY'
            ? '依次查看美元指数 CFD、盘中六币估算和日参考汇率估算。'
            : '盘中展示 WTI 原油 CFD，现货日值单独列出。'}
      </small>
    </div>
  )
}

export function QuoteTile({
  price: p,
  feed,
  pressed,
  select,
  live,
  preview,
  referenceOnly,
}: {
  price: Price
  referenceOnly: boolean
  feed: Feed
  pressed: boolean
  select: () => void
  live: boolean
  preview?: boolean
}) {
  const dayQuote = p.key !== 'XAU'
  const isIndex = p.key === 'DXY'
  const q = live && !referenceOnly ? primaryQuote(p, feed) : undefined
  const estimated = q?.symbol === 'DXY6'
  const title = q && !dayQuote ? '黄金' : p.title
  const quoteAge = p.observed != null ? feed.now - p.observed : Infinity
  const spot = live && !dayQuote && !q && quoteAge >= -2 && quoteAge <= 90 && p.value != null
  const expired = live && !dayQuote && (quoteAge > 3600 || quoteAge < -2)
  const value = q?.value ?? (expired ? null : p.value)
  const moving = live && (spot || q?.state === 'open')
  const price =
    value == null
      ? '—'
      : p.key === 'XAU' || p.key === 'DCOILWTICO'
        ? money(value)
        : num(value, q && isIndex ? 3 : 2) + (p.unit === '%' ? '%' : '')
  const tag = q
    ? estimated
      ? '六币估算'
      : isIndex
        ? 'DXY · CFD'
        : !dayQuote
          ? 'XAU · CFD'
          : 'CFD'
    : !dayQuote
      ? !live
        ? '归档'
        : spot
          ? '30 秒快照'
          : expired
            ? '待补'
            : '缓存'
      : isIndex
        ? 'DXY 估算'
        : '日值'
  const shown =
    preview && value == null
      ? '待更新'
      : q
        ? q.state === 'closed'
          ? q.date.slice(5)
          : quoteTime(q.observed).slice(11)
        : expired
          ? '—'
          : p.stale
            ? '已过期'
            : p.observed
              ? quoteTime(p.observed).slice(spot ? 11 : 5)
              : p.date?.slice(5) || '待补'
  const tooltip = q
    ? q.source + ' · ' + quoteTime(q.observed) + ' 美东 · ' + q.note
    : p.source +
      ' · ' +
      (p.observed ? quoteTime(p.observed) + ' 美东' : p.date || '无观测') +
      ' · 相对前一可用观测'
  return (
    <button
      type="button"
      aria-pressed={pressed}
      disabled={preview && value == null}
      title={title + ' · ' + tooltip}
      onClick={select}
    >
      <span>
        {title}
        {tag !== '日值' && (!preview || value != null) && <em data-active={moving}>{tag}</em>}
      </span>
      <strong>
        <RollingPrice
          value={value ?? NaN}
          observed={q?.observed ?? p.observed ?? NaN}
          text={price}
          identity={(q?.source ?? p.source) + (q?.symbol ?? p.key) + (q?.date ?? p.date)}
          live={moving}
        />
      </strong>
      <span>
        <small>
          {tag === '日值' && p.date ? '日值 ' : ''}
          {shown}
        </small>
        {q ? (
          <small>{quoteLabel(q, feed, estimated ? 'DXY6' : p.key)}</small>
        ) : (
          !expired &&
          p.change != null && <small className={tone(p.change)}>{delta(p.change, p.deltaUnit)}</small>
        )}
      </span>
    </button>
  )
}

export function Intraday({ price, feed }: { price: Price; feed: Feed }) {
  const items = (price.key === 'DXY' ? ['DXY', 'DXY6'] : [price.key]).flatMap((k) => {
    const q = feed.quote(k)
    return q ? [{ q, k }] : []
  })
  if (!items.length) return null
  return (
    <div className="mc-indicative" aria-label="盘中报价依据">
      {items.map(({ q, k }) => {
        const digits = price.key === 'DCOILWTICO' ? 3 : price.key === 'XAU' ? 2 : 4
        return (
          <section key={q.symbol}>
            <div className="rs-row">
              <b>{q.source}</b>
              <Link url={q.url} />
              <small>
                {quoteLabel(q, feed, k)} · {quoteTime(q.observed)} 美东
              </small>
              <strong className="rs-end">
                <RollingPrice
                  value={q.value}
                  observed={q.observed}
                  text={num(q.value, digits)}
                  identity={q.symbol + q.date + q.source}
                  live={q.state === 'open'}
                />
              </strong>
              <small>
                {q.oldestObserved ? '估算区间' : '买 / 卖'}　{num(q.bid, digits)} / {num(q.ask, digits)}
              </small>
            </div>
            <small>{q.note}</small>
          </section>
        )
      })}
    </div>
  )
}
