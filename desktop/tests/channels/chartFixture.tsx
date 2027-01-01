import React, { useState } from 'react'
import { createRoot } from 'react-dom/client'
import ChannelChart, {
  type Candle,
  type ChartProps,
  type Drawing,
} from '../../src/reversal/ChannelChart'
import '../../src/style.css'

const candles: Candle[] = []
for (let n = 0; candles.length < 76; n++) {
  const d = new Date(Date.UTC(2026, 2, 1 + n))
  if ([0, 6].includes(d.getUTCDay())) continue
  const k = candles.length,
    center = 102 + 0.22 * k + 6 * Math.sin(k * 0.31) + Math.sin(k * 2.9)
  const open = center + 0.7 * Math.cos(k * 0.7),
    close = center + Math.cos(k * 1.2)
  candles.push({
    date: d.toISOString().slice(0, 10),
    open,
    high: Math.max(open, close) + 1.3,
    low: Math.min(open, close) - 0.8,
    close,
    volume: Math.round((1 + Math.cos(k * 0.7) * 0.6) * (2 + (k % 4) * 0.5) * 1e6),
  })
}

declare global {
  interface Window {
    result: { drawing: Drawing; edits: number; cut?: string }
    change: (v: Partial<ChartProps>) => void
    candles: Candle[]
  }
}
window.candles = candles
window.result = { drawing: {}, edits: 0 }
function Fixture() {
  const [data, update] = useState<ChartProps>({
    bars: candles.slice(0, 66),
    day: candles[65].date,
    red: false,
    symbol: 'TEST',
    v0: [100, 109, 116, 125],
    v18: [110, 119, 126, 0.24],
    drawing: {},
    signal: true,
    blind: false,
    onCut: (cut) => {
      window.result.cut = cut
    },
    onChange: (drawing) => {
      window.result.drawing = drawing
      window.result.edits++
      update((prev) => ({ ...prev, drawing }))
    },
  })
  window.change = (v) => update((prev) => ({ ...prev, ...v }))
  return <ChannelChart {...data} />
}
createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <Fixture />
  </React.StrictMode>,
)
