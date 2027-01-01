import { memo, useLayoutEffect, useRef } from 'react'
import './rolling-price.css'

type Props = { value: number; text: string; identity: string; live: boolean; observed: number }

// Place zero is the units digit. Align to the decimal point so $999.98 →
// $1,000.01 keeps the dollar sign, separators and decimals independent.
function places(text: string) {
  const point = text.indexOf('.')
  let place = (point < 0 ? text : text.slice(0, point)).replace(/\D/g, '').length
  return Array.from(text).map((c) => ({ c, key: /[0-9]/.test(c) ? --place : null }))
}

function stopRoll(el: HTMLElement) {
  el.getAnimations?.().forEach((animation) => {
    animation.onfinish = null
    animation.cancel()
  })
  delete el.dataset.before
  delete el.dataset.roll
}

function Digits({ value, text, observed }: Pick<Props, 'value' | 'text' | 'observed'>) {
  const ref = useRef<HTMLSpanElement>(null)
  const prior = useRef({ value, text, observed })
  useLayoutEffect(() => {
    const prev = prior.current
    prior.current = { value, text, observed }
    if (!ref.current) return
    // A cancelled or corrected print may restore an earlier price. It isn't a new tick.
    if (observed < prev.observed) {
      ref.current.querySelectorAll<HTMLElement>('[data-roll]').forEach(stopRoll)
      return
    }
    if (
      !Number.isFinite(value) ||
      !Number.isFinite(prev.value) ||
      prev.text === text ||
      value === prev.value ||
      document.hidden ||
      window.matchMedia('(prefers-reduced-motion: reduce)').matches
    )
      return
    const old = new Map(
      places(prev.text)
        .filter((s) => s.key != null)
        .map((s) => [s.key, s.c]),
    )
    const up = value > prev.value
    for (const el of ref.current.querySelectorAll<HTMLElement>('[data-place]')) {
      const before = old.get(Number(el.dataset.place))
      if (before === el.textContent || typeof el.animate !== 'function') continue
      stopRoll(el)
      el.dataset.before = before || ''
      el.dataset.roll = up ? 'up' : 'down'
      const move = up ? 1 : -1
      const highlight = up ? 'var(--up)' : 'var(--down)'
      const anim = el.animate(
        [
          {
            transform: 'translateY(' + move * 100 + '%)',
            color: highlight,
            easing: 'cubic-bezier(.26,.67,.31,1)',
          },
          { transform: 'translateY(0)', color: highlight, offset: 0.58 },
          { transform: 'translateY(0)', color: highlight, offset: 0.75 },
          { transform: 'translateY(0)', color: 'inherit' },
        ],
        { duration: 510, easing: 'linear' },
      )
      anim.onfinish = () => {
        delete el.dataset.before
        delete el.dataset.roll
      }
    }
  }, [value, text, observed])
  return (
    <span ref={ref} className="rp-number" role="img" aria-label={text}>
      {places(text).map(({ c, key }, i) =>
        key === null ? (
          <span key={'fixed' + i} className="rp-fixed" aria-hidden="true">
            {c}
          </span>
        ) : (
          <span key={key} className="rp-window" aria-hidden="true">
            <span className="rp-glyph" data-place={key}>
              {c}
            </span>
          </span>
        ),
      )}
    </span>
  )
}

export const RollingPrice = memo(function RollingPrice({
  value,
  text,
  identity,
  live,
  observed,
}: Props) {
  if (!live || !Number.isFinite(value) || !Number.isFinite(observed))
    return <span className="rp-number">{text}</span>
  return <Digits key={identity} value={value} text={text} observed={observed} />
})
