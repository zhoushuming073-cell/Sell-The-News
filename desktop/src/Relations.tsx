import { Loading } from './Loading'
import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { Download, Upload, Trash2, Plus } from 'lucide-react'
import { relationshipLayout } from './relationshipLayout'
import { Dialog } from './Dialogs'
import { useTask, Card, Link } from './researchShared'
type Edge = { src: string; dst: string; kind: string; evidence: string }
type Graph = {
  symbol: string
  component: string[]
  upstream: string[]
  downstream: string[]
  target: string
  path: string[]
  edges: Edge[]
  related: [string, number][]
}
const relationKinds = ['供货', '竞争', '合作', '持股'] as const
const relationSource = (evidence: string) => evidence.match(/https:\/\/\S+/)?.[0] || ''
const relationNote = (evidence: string) => evidence.replace(/\s+https:\/\/\S+/, '').trim()
function Diagram({ d, focus }: { d: Graph; focus: (symbol: string) => void }) {
  const { nodes, positions, links, height } = relationshipLayout(d)
  const grouped = new Map<string, typeof links>()
  for (const edge of links) {
    const key = edge.src + '-' + edge.dst
    grouped.set(key, [...(grouped.get(key) || []), edge])
  }
  return (
    <>
      {nodes.length < d.component.length && (
        <small>
          图中显示 {nodes.length} / {d.component.length} 个节点，优先展示查询路径和直接关系。
        </small>
      )}
      <div className="rs-diagram">
        <svg
          viewBox={'0 0 760 ' + height}
          style={{ maxHeight: height + 40 }}
          role="group"
          aria-label={d.symbol + ' 企业关系图'}
        >
          <defs>
            <marker
              id="rs-arrow"
              viewBox="0 0 10 10"
              refX="9"
              refY="5"
              markerWidth="6"
              markerHeight="6"
              orient="auto"
            >
              <path d="M 0 0 L 10 5 L 0 10 z" fill="var(--app-accent)" />
            </marker>
          </defs>
          {[...grouped.entries()].map(([key, edges]) => {
            const edge = edges[0]
            const from = positions.get(edge.src)!,
              to = positions.get(edge.dst)!
            const supply = edges.some((e) => e.kind === '供货')
            const same = from.x === to.x
            const reverse = grouped.has(edge.dst + '-' + edge.src)
            const midX = (from.x + to.x) / 2,
              midY = (from.y + to.y) / 2
            const cx =
              midX + (same ? (from.x < 380 ? -1 : 1) * (reverse && from.y > to.y ? -1 : 1) * 130 : 0)
            const cy = midY + (reverse && !same ? (from.x < to.x ? 42 : -42) : 0)
            const len = Math.hypot(to.x - cx, to.y - cy) || 1
            const r = edge.dst === d.symbol ? 34 : 28
            const endX = to.x + ((cx - to.x) * r) / len,
              endY = to.y + ((cy - to.y) * r) / len
            return (
              <g key={key} className={supply ? 'rs-diagram-supply' : 'rs-diagram-other'}>
                <title>{edges.map((e) => e.src + ' · ' + e.kind + ' · ' + e.dst).join('，')}</title>
                <path
                  className="rs-connection"
                  d={'M' + from.x + ' ' + from.y + ' Q' + cx + ' ' + cy + ' ' + endX + ' ' + endY}
                  markerEnd={supply ? 'url(#rs-arrow)' : undefined}
                />
                <text x={(midX + cx) / 2} y={(midY + cy) / 2 - 5} textAnchor="middle">
                  {edges.map((e) => e.kind).join(' · ')}
                </text>
              </g>
            )
          })}
          {nodes.map((name) => {
            const point = positions.get(name)!,
              center = name === d.symbol
            return (
              <g
                key={name}
                className={center ? 'rs-diagram-focus' : 'rs-diagram-node'}
                role={center ? undefined : 'button'}
                tabIndex={center ? undefined : 0}
                aria-label={center ? undefined : '查看 ' + name + ' 的关系'}
                onClick={() => {
                  if (!center) focus(name)
                }}
                onKeyDown={(e) => {
                  if (!center && (e.key === 'Enter' || e.key === ' ')) {
                    e.preventDefault()
                    focus(name)
                  }
                }}
              >
                <circle cx={point.x} cy={point.y} r={center ? 34 : 28} />
                <text
                  x={point.x}
                  y={point.y + 4}
                  textAnchor="middle"
                  style={{ fontSize: Math.min(13, 72 / name.length) }}
                >
                  {name}
                </text>
              </g>
            )
          })}
        </svg>
      </div>
    </>
  )
}
export default function Relations({
  active,
  symbol,
  context,
  onSymbol,
  onVerify,
}: {
  active: boolean
  symbol: string
  context?: { symbol: string }
  onSymbol: (symbol: string) => void
  onVerify: (symbol: string) => void
}) {
  const [code, edit] = useState(symbol),
    [target, goal] = useState('')
  const [kindFilter, filterKind] = useState('全部'),
    [query, search] = useState('')
  const [showComposer, toggleComposer] = useState(false)
  const importInput = useRef<HTMLInputElement>(null)
  const [transferNotice, setTransferNotice] = useState('')
  const [edge, set] = useState<Edge>({ src: symbol, dst: '', kind: '供货', evidence: '' })
  const [pending, confirmEdge] = useState<Edge>()
  const [importing, setImporting] = useState(false)
  const t = useTask<Graph>('graph')
  const busy = t.busy || importing
  const root = code.trim().toUpperCase()
  const goalCode = target.trim().toUpperCase()
  // Reads can supersede one another. Mutations and imports retain their exclusive lock.
  const viewKey = JSON.stringify([root, goalCode])
  const locked = importing || (t.busy && !t.requestKey)
  const querying = t.busy && t.requestKey === viewKey
  const notice = !t.requestKey || t.requestKey === viewKey ? t.notice : null
  const view = (symbol: string, target = '') =>
    t.run({ symbol, target, action: 'view' }, JSON.stringify([symbol, target]))
  const matches = t.data && t.data.symbol === root && t.data.target === goalCode
  const d = matches ? t.data : undefined
  const read = (action = 'view', e?: Edge) => {
    if (!root || (action === 'view' ? locked || querying : busy)) return
    setTransferNotice('')
    confirmEdge(undefined)
    return action === 'view'
      ? view(root, goalCode)
      : t.run({ symbol: root, target: goalCode, action, ...e })
  }
  useEffect(() => {
    if (d && active) onSymbol(d.symbol)
  }, [d])
  const allEdges = d?.edges || []
  const visibleEdges = allEdges.filter((e) => {
    const text = `${e.src} ${e.dst} ${e.kind} ${e.evidence}`.toLowerCase()
    return (
      (kindFilter === '全部' || e.kind === kindFilter) &&
      (!query.trim() || text.includes(query.trim().toLowerCase()))
    )
  })
  const supply = allEdges.filter((e) => e.kind === '供货').length
  const selectedNode = d?.symbol || code.trim().toUpperCase() || symbol
  function focusCompany(next: string) {
    if (locked) return
    edit(next)
    goal('')
    setTransferNotice('')
    void view(next)
  }
  function exportRelations() {
    const payload = JSON.stringify(
      {
        version: 1,
        exportedAt: new Date().toISOString(),
        center: selectedNode,
        edges: allEdges,
      },
      null,
      2,
    )
    const url = URL.createObjectURL(new Blob([payload], { type: 'application/json' }))
    const link = document.createElement('a')
    link.href = url
    link.download = `sell-the-news-relations-${selectedNode}.json`
    link.click()
    URL.revokeObjectURL(url)
    setTransferNotice(`已导出 ${allEdges.length} 条关系`)
  }
  async function importRelations(file: File) {
    if (busy || !d) return
    setImporting(true)
    setTransferNotice('')
    confirmEdge(undefined)
    try {
      if (file.size > 2 * 1024 * 1024) throw Error('导入文件不能超过 2 MB')
      const raw = JSON.parse(await file.text())
      const edges = Array.isArray(raw) ? raw : raw?.edges
      if (!Array.isArray(edges) || !edges.length) throw new Error('文件中没有关系记录')
      if (edges.length > 1000) throw Error('单次最多导入 1000 条关系')
      const next = edges.map((item) => ({
        src: String(item?.src || '')
          .trim()
          .toUpperCase(),
        dst: String(item?.dst || '')
          .trim()
          .toUpperCase(),
        kind: String(item?.kind || ''),
        evidence: String(item?.evidence || '').trim(),
      }))
      const result = await t.run({
        symbol: selectedNode,
        target: goalCode,
        action: 'import',
        edges: next,
      })
      if (result) setTransferNotice(`已导入 ${next.length} 条关系，重复键已更新`)
    } catch (error) {
      setTransferNotice(`导入失败 · ${String(error).replace(/^Error: /, '')}`)
    } finally {
      setImporting(false)
      if (importInput.current) importInput.current.value = ''
    }
  }
  const applied = useRef<typeof context>(undefined)
  const entering = useRef(true)
  useLayoutEffect(() => {
    if (!active) {
      entering.current = true
      return
    }
    if (locked) return
    if (context && context !== applied.current) {
      applied.current = context
      edit(context.symbol)
      goal('')
      setTransferNotice('')
      confirmEdge(undefined)
      set((e) => (!e.dst && !e.evidence ? { ...e, src: context.symbol } : e))
      void view(context.symbol)
    } else if (entering.current && (!t.data || matches)) read()
    entering.current = false
  }, [active, context, locked])
  return (
    <>
      <form
        className="rs-row rs-relations-toolbar"
        onSubmit={(e) => {
          e.preventDefault()
          read()
        }}
      >
        <input
          disabled={locked}
          required
          value={code}
          aria-label="中心公司"
          placeholder="中心公司"
          onChange={(e) => edit(e.target.value.toUpperCase())}
        />
        <input
          disabled={locked}
          value={target}
          aria-label="下游目标代码"
          placeholder="下游目标（可选）"
          onChange={(e) => goal(e.target.value.toUpperCase())}
        />
        <button className="primary" disabled={locked || querying || !root}>
          查询关系
        </button>
        <button
          type="button"
          className="rs-end"
          disabled={busy || (!!t.data && !d)}
          onClick={() => {
            if (!edge.dst && !edge.evidence) set({ ...edge, src: selectedNode })
            toggleComposer(true)
          }}
        >
          <Plus size={15} />
          维护关系
        </button>
        <button
          type="button"
          disabled={busy || !d}
          title="在同行与产业链中核对披露、生效日和来源"
          onClick={() => onVerify(selectedNode)}
        >
          供货核验
        </button>
        <input
          ref={importInput}
          hidden
          type="file"
          accept="application/json,.json"
          onChange={(event) => {
            const file = event.target.files?.[0]
            if (file) void importRelations(file)
          }}
        />
      </form>
      {!showComposer &&
        (querying && !d ? <Loading label={root + ' · 正在读取企业关系…'} variant="chart" /> : notice)}
      {transferNotice && (
        <div role="status" className="rs-note">
          {transferNotice}
        </div>
      )}
      {t.data && !matches && !busy && !showComposer && (
        <div className="rs-row rs-note">
          {!notice && '点击「查询关系」应用当前代码。'}
          <button
            type="button"
            onClick={() => {
              edit(t.data!.symbol)
              goal(t.data!.target)
              setTransferNotice('')
              void view(t.data!.symbol, t.data!.target)
            }}
          >
            返回 {t.data.symbol} 关系网络
          </button>
        </div>
      )}
      {d && (
        <>
          <Card className="rs-relation-network">
            <div className="rs-relation-section-head">
              <b>{d.symbol} · 关系网络</b>
              <small>
                网络 {d.component.length} 个节点　全库 {allEdges.length} 条记录 · 供货线索 {supply} 条
              </small>
            </div>
            <div className="rs-relation-paths">
              <div>
                <small>上游</small>
                <strong>{d.upstream.join(' · ') || '暂无记录'}</strong>
              </div>
              <div>
                <small>下游</small>
                <strong>{d.downstream.join(' · ') || '暂无记录'}</strong>
              </div>
              {d.target && (
                <div>
                  <small>最短供货路径</small>
                  <strong>{d.path.join(' → ') || '未连通'}</strong>
                </div>
              )}
            </div>
            {d.component.length > 1 ? (
              <Diagram d={d} focus={focusCompany} />
            ) : (
              <div className="rs-relation-empty">
                暂未记录与该公司的关系。点击「维护关系」添加带来源的记录。
              </div>
            )}
          </Card>
          <Card className="rs-relation-leads">
            <div className="rs-relation-section-head">
              <b>新闻共同提及 · {d.related.length}</b>
              <small>仅作为线索，不计入供货关系</small>
            </div>
            <div className="rs-tags">
              {d.related.length ? (
                d.related.map(([s, n]) => (
                  <button
                    key={s}
                    type="button"
                    onClick={() => {
                      set({ src: d.symbol, dst: s, kind: '供货', evidence: '' })
                      toggleComposer(true)
                    }}
                  >
                    {s} · {n} 次共同提及
                  </button>
                ))
              ) : (
                <span className="rs-muted">暂无共同提及</span>
              )}
            </div>
          </Card>
        </>
      )}
      {showComposer && (
        <Dialog title="维护关系" close={() => toggleComposer(false)}>
          <div className="rs-relation-editor">
            <p>供货方向按供应商 → 客户填写。请同时提供可以核对的依据。</p>
            <div className="rs-row">
              {(['src', 'kind', 'dst'] as const).map((k) =>
                k === 'kind' ? (
                  <select
                    key={k}
                    aria-label="关系类型"
                    value={edge.kind}
                    onChange={(e) => set({ ...edge, kind: e.target.value })}
                  >
                    {relationKinds.map((value) => (
                      <option key={value}>{value}</option>
                    ))}
                  </select>
                ) : (
                  <input
                    key={k}
                    aria-label={k === 'src' ? '起点代码' : '终点代码'}
                    value={edge[k]}
                    placeholder={k === 'src' ? '起点代码' : '终点代码'}
                    onChange={(e) => set({ ...edge, [k]: e.target.value.toUpperCase() })}
                  />
                ),
              )}
            </div>
            <input
              className="rs-wide"
              aria-label="关系依据"
              value={edge.evidence}
              maxLength={500}
              placeholder="依据或来源链接（必填） · 建议包含 SEC、公告或公司原文链接"
              onChange={(e) => set({ ...edge, evidence: e.target.value })}
            />
            <small>
              相同起点、终点和类型的记录会被更新。供货线索需在「供货核验」中核实后才参与研究计算。
            </small>
            {t.notice}
            <div className="rs-row">
              <div className="rs-end" />
              <button
                className="primary"
                disabled={
                  t.busy ||
                  !edge.src.trim() ||
                  !edge.dst.trim() ||
                  !edge.evidence.trim() ||
                  edge.src.trim() === edge.dst.trim()
                }
                onClick={() => {
                  const next = edge.src.trim().toUpperCase()
                  edit(next)
                  goal('')
                  t.run({ ...edge, symbol: next, target: '', action: 'add' }).then((x) => {
                    if (x) {
                      set({ ...edge, src: next, dst: '', evidence: '' })
                      filterKind('全部')
                      search('')
                      toggleComposer(false)
                    }
                  })
                }}
              >
                保存关系
              </button>
            </div>
          </div>
        </Dialog>
      )}
      {d && (
        <Card className="rs-relation-ledger">
          <div className="rs-relation-section-head">
            <b>关系台账</b>
            <div className="rs-row rs-end">
              <button type="button" disabled={busy || !d || !allEdges.length} onClick={exportRelations}>
                <Download size={14} />
                导出
              </button>
              <button type="button" disabled={busy} onClick={() => importInput.current?.click()}>
                <Upload size={14} />
                导入
              </button>
            </div>
            <span className="rs-status-pill">
              显示 {visibleEdges.length} / {allEdges.length}
            </span>
          </div>
          <div className="rs-row rs-relations-filters">
            <input
              value={query}
              aria-label="搜索关系台账"
              placeholder="搜索公司、关系或依据"
              onChange={(e) => search(e.target.value)}
            />
            <select
              aria-label="筛选关系类型"
              value={kindFilter}
              onChange={(e) => filterKind(e.target.value)}
            >
              <option>全部</option>
              {relationKinds.map((value) => (
                <option key={value}>{value}</option>
              ))}
            </select>
          </div>
          {visibleEdges.length ? (
            visibleEdges.map((e) => {
              const source = relationSource(e.evidence)
              return (
                <div className="rs-relation-row" key={[e.src, e.dst, e.kind].join(':')}>
                  <button
                    disabled={busy}
                    className="rs-relation-name"
                    type="button"
                    onClick={() => {
                      confirmEdge(undefined)
                      set(e)
                      toggleComposer(true)
                    }}
                  >
                    <strong>
                      {e.src} <span>{e.kind}</span> {e.dst}
                    </strong>
                    <small>{relationNote(e.evidence) || '未填写文字依据'}</small>
                  </button>

                  {source && <Link url={source} />}
                  <button
                    className="rs-delete"
                    type="button"
                    aria-label={
                      pending === e ? '确认删除' : '删除关系 ' + e.src + ' ' + e.kind + ' ' + e.dst
                    }
                    title="删除关系"
                    disabled={busy}
                    onClick={() => {
                      if (pending === e) {
                        read('remove', e)
                        confirmEdge(undefined)
                      } else confirmEdge(e)
                    }}
                  >
                    {pending === e ? '确认删除' : <Trash2 size={16} />}
                  </button>
                </div>
              )
            })
          ) : (
            <div className="rs-relation-empty">暂无匹配的关系记录。</div>
          )}
        </Card>
      )}
    </>
  )
}
