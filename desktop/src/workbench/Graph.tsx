import { useRef, useEffect } from 'react'
import * as e from 'echarts/core'
import { GraphChart } from 'echarts/charts'
import { CanvasRenderer } from 'echarts/renderers'
e.use([GraphChart, CanvasRenderer])
interface GraphData {
  error?: string
  nodes: { name: string; degree: number; up: number; down: number; hops: number | null }[]
  links: { source: string; target: string }[]
  edges: {
    id: number
    source: string
    available: string
    data: {
      supplier: string
      customer: string
      status: string
      evidence: string
      start: string
      end: string
    }
  }[]
}
const levels: Record<string, string> = { pending: '待核验', inferred: '模型推断', verified: '已核实' }
export function Graph({
  graph,
  sym,
  busy,
  add,
}: {
  graph: GraphData
  sym: string
  busy: boolean
  add: (p: object) => void
}) {
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!ref.current || !graph.nodes.length) return
    const chart = e.init(ref.current)
    chart.setOption({
      animation: false,
      series: [
        {
          type: 'graph',
          layout: 'circular',
          width: '58%',
          height: '68%',
          roam: true,
          data: graph.nodes.map((n) => ({
            name: n.name,
            symbolSize: 58 + Math.min(20, n.down * 4),
            itemStyle: {
              color: n.name === sym ? '#166cd4' : '#144845',
              borderColor: n.name === sym ? '#84beff' : '#49d6bd',
              borderWidth: 1.5,
            },
          })),
          links: graph.links,
          label: { show: true, color: 'white', fontWeight: 600 },
          edgeSymbol: ['none', 'arrow'],
          edgeSymbolSize: 11,
          lineStyle: { color: '#78b9fc', opacity: 0.87, width: 1.8, curveness: 0.08 },
        },
      ],
    })
    const ob = new ResizeObserver(() => chart.resize())
    ob.observe(ref.current)
    return () => {
      ob.disconnect()
      chart.dispose()
    }
  }, [graph, sym])
  return (
    <>
      <h2>供应链网络</h2>
      {graph.error && <p>{graph.error}</p>}
      <section>
        <h3>
          供应商 → 客户 <small>仅计入有效、已核实的关系</small>
        </h3>
        {graph.nodes.length ? (
          <>
            <div className="rw-net" ref={ref} />
            <table>
              <thead>
                <tr>
                  <th>公司</th>
                  <th>供应商</th>
                  <th>客户</th>
                  <th>度中心性</th>
                  <th>距 {sym} 的无向跳数</th>
                </tr>
              </thead>
              <tbody>
                {graph.nodes.map((n) => (
                  <tr key={n.name}>
                    <td>{n.name}</td>
                    <td>{n.up}</td>
                    <td>{n.down}</td>
                    <td>{n.degree.toFixed(3)}</td>
                    <td>{n.hops ?? '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </>
        ) : (
          <p>该时点尚无已核实的有效关系。请添加有公开来源的关系记录。</p>
        )}
      </section>
      <section>
        <h3>添加或更新关系</h3>
        <form
          onSubmit={(ev) => {
            ev.preventDefault()
            add(Object.fromEntries(new FormData(ev.currentTarget)))
          }}
        >
          <div className="rw-line">
            <label>
              供应商
              <input name="supplier" required />
            </label>
            <label>
              客户
              <input name="customer" defaultValue={sym} required />
            </label>
            <label>
              核验状态
              <select name="status">
                {Object.entries(levels).map(([k, v]) => (
                  <option key={k} value={k}>
                    {v}
                  </option>
                ))}
              </select>
            </label>
          </div>
          <div className="rw-line">
            <label>
              公开时间 · ET
              <input name="published" type="datetime-local" required />
            </label>
            <label>
              生效日
              <input type="date" name="start" required />
            </label>
            <label>
              失效日 · 可选
              <input type="date" name="end" />
            </label>
          </div>
          <label>
            来源网址
            <input name="source" type="url" required placeholder="https://" />
          </label>
          <label>
            原文证据
            <textarea required name="evidence" />
          </label>
          <button className="primary" disabled={busy}>
            保存关系版本
          </button>
          　<small>按录入时间可用，不回填历史。</small>
        </form>
      </section>
      <section>
        <h3>关系证据</h3>
        {graph.edges.map((r) => (
          <details key={r.id}>
            <summary>
              {r.data.supplier} → {r.data.customer} · {levels[r.data.status]} · {r.data.start} 至{' '}
              {r.data.end || '未注明'}
            </summary>
            <p>{r.data.evidence}</p>
            <p>{r.source}</p>
            <small>可用时间 {r.available}</small>
          </details>
        ))}
      </section>
    </>
  )
}
