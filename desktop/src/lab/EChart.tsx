import { memo, useEffect, useRef } from 'react'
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
import { num, pct } from './types'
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
export type PlotProps = {
  dates: string[]
  lines: Series[]
  percent?: boolean
  lower?: boolean
}
function sameData<T>(a: T[], b: T[]) {
  return a === b || (a.length === b.length && a.every((v, i) => v === b[i]))
}
function samePlot(a: PlotProps, b: PlotProps) {
  return (
    a.percent === b.percent &&
    a.lower === b.lower &&
    a.lines.length === b.lines.length &&
    sameData(a.dates, b.dates) &&
    a.lines.every((line, i) => {
      const other = b.lines[i]
      return (
        line === other ||
        (line.name === other.name &&
          line.type === other.type &&
          line.axis === other.axis &&
          line.color === other.color &&
          sameData(line.data, other.data))
      )
    })
  )
}
export const Plot = memo(function Plot({ dates, lines, percent = false, lower = true }: PlotProps) {
  const el = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const element = el.current!
    let chart: ReturnType<typeof echarts.init> | undefined
    const multi = lines.some((l) => l.axis)
    const axes = multi ? [0, 1] : [0]
    const money = (v: number) => num(v)
    const layout = { left: 90, right: 28 }
    const fmt = (n: number) => ((n === 1 ? lower : percent) ? pct : money)
    function render() {
      if (!element.clientWidth || !element.clientHeight) return
      if (chart) {
        if (chart.getWidth() !== element.clientWidth || chart.getHeight() !== element.clientHeight)
          chart.resize()
        return
      }
      chart = echarts.init(element, undefined, { renderer: 'canvas' })
      chart.setOption({
        animation: false,
        color: ['#c7f36a', '#f1c65b', '#83d5b5', '#68c7a1', '#f17b86', '#a6b5a1', '#e0a96b', '#b9cf86'],
        textStyle: { fontFamily: '-apple-system, sans-serif', color: '#a6acae' },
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
          backgroundColor: '#171a1d',
          borderColor: '#404849',
          textStyle: { color: '#eff1ee' },
          axisPointer: { type: 'cross' },
        },
        legend: {
          type: 'scroll',
          left: 14,
          top: 5,
          textStyle: { color: '#c1c7c4' },
          itemWidth: 18,
          itemHeight: 8,
        },
        xAxis: axes.map((i) => ({
          gridIndex: i,
          type: 'category',
          data: dates,
          boundaryGap: !!lines[0]?.type,
          axisLine: { lineStyle: { color: '#303436' } },
          axisLabel: { show: !multi || !!i, color: '#979e9f', hideOverlap: true },
        })),
        yAxis: axes.map((i) => ({
          gridIndex: i,
          type: 'value',
          scale: !lines.some((l) => (l.axis || 0) === i && l.type === 'bar'),
          splitNumber: i ? 2 : 4,
          splitLine: { lineStyle: { color: '#222729' } },
          axisLabel: { formatter: fmt(i), color: '#a5adae', hideOverlap: true },
        })),
        dataZoom: [
          { type: 'inside', xAxisIndex: axes },
          {
            type: 'slider',
            xAxisIndex: axes,
            height: 20,
            bottom: 7,
            borderColor: '#303536',
            backgroundColor: '#141719',
            textStyle: { color: '#cad0cf' },
            fillerColor: 'rgba(199,243,106,0.09)',
            dataBackground: { lineStyle: { color: '#8b9982' }, areaStyle: { color: '#424a40' } },
            selectedDataBackground: { lineStyle: { color: '#a9bf93' }, areaStyle: { color: '#626f59' } },
            handleStyle: { color: '#a6af9c', borderColor: '#7c8773' },
            moveHandleStyle: { color: '#7c8773' },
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
    }
    // A delayed import can finish after the workspace was hidden. Wait for a measurable container.
    const observer = new ResizeObserver(render)
    observer.observe(element)
    render()
    return () => {
      observer.disconnect()
      chart?.dispose()
    }
  }, [dates, lines, percent, lower])
  return <div className="lab-plot" ref={el} />
}, samePlot)
