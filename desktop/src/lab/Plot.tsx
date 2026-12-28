import { useEffect, useRef } from 'react'
import * as echarts from 'echarts/core'
import { LineChart, BarChart, ScatterChart } from 'echarts/charts'
import {
  GridComponent,
  TooltipComponent,
  LegendComponent,
  DataZoomComponent,
  AxisPointerComponent,
} from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import { num, pct, type Result, type Run } from './types'
import { useState } from 'react'
echarts.use([
  LineChart,
  BarChart,
  ScatterChart,
  GridComponent,
  TooltipComponent,
  LegendComponent,
  DataZoomComponent,
  AxisPointerComponent,
  CanvasRenderer,
])
export type Series = {
  name: string
  data: (number | null)[]
  type?: 'line' | 'bar' | 'scatter'
  color?: string
  axis?: number
}
export function Plot({
  dates,
  lines,
  percent = false,
  lower = true,
}: {
  dates: string[]
  lines: Series[]
  percent?: boolean
  lower?: boolean
}) {
  const el = useRef<HTMLDivElement>(null)
  const signature = JSON.stringify([dates, lines, percent, lower])
  useEffect(() => {
    const chart = echarts.init(el.current!, undefined, { renderer: 'canvas' })
    const multi = lines.some((l) => l.axis)
    const axes = multi ? [0, 1] : [0]
    const money = (v: number) => num(v)
    const layout = { left: 86, right: 36 }
    const fmt = (n: number) => ((n === 1 ? lower : percent) ? pct : money)
    chart.setOption({
      animation: false,
      color: ['#4b9fff', '#f7c464', '#a78bfa', '#1bcaa7', '#fa7184', '#78d4fa', '#ffa78a', '#b8d987'],
      textStyle: { fontFamily: '-apple-system, sans-serif', color: '#adbacb' },
      grid: multi
        ? [
            { ...layout, top: 44, bottom: '43%' },
            { ...layout, top: '62%', bottom: 60 },
          ]
        : [{ ...layout, top: 45, bottom: 60 }],
      axisPointer: { link: [{ xAxisIndex: 'all' }] },
      tooltip: {
        trigger: 'axis',
        renderMode: 'richText',
        backgroundColor: '#171f2e',
        borderColor: '#364259',
        textStyle: { color: '#e9edf6' },
        axisPointer: { type: 'cross' },
      },
      legend: {
        type: 'scroll',
        left: 14,
        top: 5,
        textStyle: { color: '#b9c7d9' },
        itemWidth: 18,
        itemHeight: 8,
      },
      xAxis: axes.map((i) => ({
        gridIndex: i,
        type: 'category',
        data: dates,
        boundaryGap: !!lines[0]?.type,
        axisLine: { lineStyle: { color: '#303a48' } },
        axisLabel: { show: !multi || !!i, color: '#91a1b7', hideOverlap: true },
      })),
      yAxis: axes.map((i) => ({
        gridIndex: i,
        type: 'value',
        scale: !lines.some((l) => (l.axis || 0) === i && l.type === 'bar'),
        splitNumber: i ? 2 : 4,
        splitLine: { lineStyle: { color: '#222c39' } },
        axisLabel: { formatter: fmt(i) },
      })),
      dataZoom: [
        { type: 'inside', xAxisIndex: axes },
        {
          type: 'slider',
          xAxisIndex: axes,
          height: 20,
          bottom: 7,
          borderColor: '#283348',
          backgroundColor: '#161f2d',
          textStyle: { color: '#c8d3e3' },
          handleSize: 14,
          brushSelect: false,
        },
      ],
      series: lines.map((l, i) => ({
        type: l.type || 'line',
        name: l.name,
        data: l.data,
        xAxisIndex: l.axis || 0,
        yAxisIndex: l.axis || 0,
        showSymbol: l.type === 'scatter' || dates.length === 1,
        symbolSize: 6,
        tooltip: { valueFormatter: fmt(l.axis || 0) },
        itemStyle: l.color ? { color: l.color } : undefined,
        lineStyle: { width: i ? 1.45 : 2 },
        areaStyle: (i === 0 || l.axis) && !l.type ? { opacity: 0.08 } : undefined,
      })),
    })
    const observer = new ResizeObserver(() => {
      if (el.current?.clientWidth) chart.resize()
    })
    observer.observe(el.current!)
    return () => {
      observer.disconnect()
      chart.dispose()
    }
  }, [signature])
  return <div className="lab-plot" ref={el} />
}
export function heat(v: number | undefined) {
  return {
    backgroundColor:
      v == null
        ? 'transparent'
        : (v < 0 ? 'rgba(239,77,102,' : 'rgba(23,194,154,') +
          Math.min(0.72, 0.08 + Math.abs(v) * 4) +
          ')',
  }
}
export function Analytics({ r, res }: { r: Run; res: Result }) {
  const [view, set] = useState('净值与回撤')
  const { days: d, trades: t, periods: p, distribution: h } = res
  const dates = d.map((x) => x.date)
  return (
    <>
      <div className="tabs sub">
        {['净值与回撤', '超额与日收益', '滚动风险', '仓位', '月度与年度', '收益分布', '交易波动'].map(
          (k) => (
            <button key={k} className={view === k ? 'on' : ''} onClick={() => set(k)}>
              {k}
            </button>
          ),
        )}
      </div>
      {view === '净值与回撤' && (
        <Plot
          dates={dates}
          lines={[
            { name: '策略资产', data: d.map((x) => x.equity) },
            ...[...new Set([r.config.benchmark, 'SPY', 'QQQ'])].map((k) => ({
              name: k,
              data: d.map((x) => x.bench[k] ?? null),
            })),
            { name: '水下回撤', data: d.map((x) => x.drawdown), axis: 1, color: '#ff7588' },
          ]}
        />
      )}
      {view === '超额与日收益' && (
        <Plot
          dates={dates}
          percent
          lines={[
            { name: '累计超额 · ' + r.config.benchmark, data: d.map((x) => x.excess) },
            { name: '日收益', data: d.map((x) => x.daily), axis: 1, type: 'bar' },
          ]}
        />
      )}
      {view === '滚动风险' &&
        (d.length < 63 ? (
          <p className="help">滚动窗口需要 63 个交易日。</p>
        ) : (
          <Plot
            dates={dates}
            lines={[
              { name: '63 日 Sharpe', data: d.map((x) => x.rolling) },
              { name: '63 日年化波动', data: d.map((x) => x.vol), axis: 1 },
            ]}
          />
        ))}
      {view === '仓位' && (
        <Plot
          dates={dates}
          percent
          lines={[
            { name: '持仓比例', data: d.map((x) => x.invested) },
            { name: '可用现金比例', data: d.map((x) => x.cashRatio) },
            { name: '应收股息比例', data: d.map((x) => x.receivableRatio ?? 0) },
          ]}
        />
      )}
      {view === '月度与年度' && (
        <>
          <div className="scroll">
            <table>
              <thead>
                <tr>
                  <th>月份</th>
                  {Array.from({ length: 12 }, (_, i) => (
                    <th key={i}>{i + 1}</th>
                  ))}
                  <th>全年</th>
                </tr>
              </thead>
              <tbody>
                {Object.entries(p.years).map(([yr, n]) => (
                  <tr key={yr}>
                    <td>{yr}</td>
                    {Array.from({ length: 12 }, (_, i) => {
                      const v = p.months[yr + '-' + String(i + 1).padStart(2, '0')]
                      return (
                        <td key={i} style={heat(v)}>
                          {pct(v)}
                        </td>
                      )
                    })}
                    <td>{pct(n)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <Plot
            dates={Object.keys(p.years)}
            percent
            lines={[{ name: '年度收益 · 区间内', data: Object.values(p.years), type: 'bar' }]}
          />
        </>
      )}
      {['收益分布', '交易波动'].includes(view) &&
        (!t.length ? (
          <p className="help">没有已平仓批次</p>
        ) : view === '收益分布' ? (
          <Plot
            dates={Object.keys(h)}
            lines={[{ name: '净收益率分布 · 笔数', data: Object.values(h), type: 'bar' }]}
          />
        ) : (
          <Plot
            dates={t.map((x, i) => [i + 1, x.symbol, x.exitDate].join(' '))}
            percent
            lines={[
              { name: 'MFE', data: t.map((x) => x.mfe), type: 'scatter', color: '#27cca7' },
              { name: 'MAE', data: t.map((x) => x.mae), type: 'scatter', color: '#fc7386' },
              { name: '净收益率', data: t.map((x) => x.ret), type: 'scatter' },
            ]}
          />
        ))}
    </>
  )
}
