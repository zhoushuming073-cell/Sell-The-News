import { lazy, Suspense, useEffect, useRef, useState } from 'react'
import { Loading } from '../Loading'
import type { PlotProps } from './EChart'
import { pct, type Result, type Run } from './types'
export type { PlotProps, Series } from './EChart'

export const loadPlot = () => import('./EChart')
const DeferredPlot = lazy(() => loadPlot().then((m) => ({ default: m.Plot })))

export function Plot(props: PlotProps) {
  const placeholder = useRef<HTMLDivElement>(null)
  const [ready, setReady] = useState(typeof IntersectionObserver === 'undefined')
  useEffect(() => {
    const element = placeholder.current
    if (!element || ready) return
    const observer = new IntersectionObserver(
      ([entry]) => {
        if (!entry.isIntersecting) return
        observer.disconnect()
        setReady(true)
      },
      { rootMargin: '160px' },
    )
    observer.observe(element)
    return () => observer.disconnect()
  }, [ready])
  const pending = (
    <div className="lab-plot" ref={placeholder} aria-label="图表">
      <Loading label="正在绘制图表…" variant="chart" />
    </div>
  )
  if (!ready) return pending
  return (
    <Suspense fallback={pending}>
      <DeferredPlot {...props} />
    </Suspense>
  )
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
export const chartViews = [
  '净值与回撤',
  '超额与日收益',
  '滚动风险',
  '仓位',
  '月度与年度',
  '收益分布',
  '交易波动',
]
export function Analytics({ r, res, view }: { r: Run; res: Result; view: string }) {
  const { days: d, trades: t, periods: p, distribution: h } = res
  const dates = d.map((x) => x.date)
  return (
    <>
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
            ...(d.some((x) => x.openInvested != null)
              ? [{ name: '开盘仓位', data: d.map((x) => x.openInvested ?? null) }]
              : []),
            { name: r.config.dayProtection ? '收盘仓位' : '持仓比例', data: d.map((x) => x.invested) },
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
