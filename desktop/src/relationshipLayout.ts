export interface RelationshipNetwork {
  symbol: string
  component: string[]
  upstream: string[]
  downstream: string[]
  path: string[]
  edges: { src: string; dst: string; kind: string }[]
}

// Prioritize the requested path and direct neighbors before the rest of a large component.
// Sorting the component by ticker and then slicing could previously remove its own center.
export function relationshipLayout(d: RelationshipNetwork) {
  const component = new Set(d.component)
  const adjacent = d.edges.flatMap(({ src, dst }) =>
    src === d.symbol ? [dst] : dst === d.symbol ? [src] : [],
  )
  const nodes = [
    ...new Set([d.symbol, ...d.path, ...adjacent, ...d.component].filter((s) => component.has(s))),
  ].slice(0, 40)
  const left: string[] = [],
    right: string[] = [],
    other: string[] = []
  for (const node of nodes.slice(1)) {
    if (d.upstream.includes(node)) left.push(node)
    else if (d.downstream.includes(node)) right.push(node)
    else other.push(node)
  }
  for (const node of other) (left.length <= right.length ? left : right).push(node)
  const height = Math.max(left.length, right.length, 3) * 74
  const positions = new Map<string, { x: number; y: number }>([[d.symbol, { x: 380, y: height / 2 }]])
  for (const side of [left, right]) {
    side.forEach((node, i) =>
      positions.set(node, {
        x: side === left ? 115 : 645,
        y: height / 2 + (i - (side.length - 1) / 2) * 74,
      }),
    )
  }
  const links = d.edges.filter((e) => positions.has(e.src) && positions.has(e.dst))
  return { nodes, positions, links, height }
}
