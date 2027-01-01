import assert from 'node:assert/strict'
import test from 'node:test'
import { relationshipLayout } from '../src/relationshipLayout.ts'
test('non-alphabetical center, parallel relations and upstream nodes have separate positions', () => {
  const d = {
    symbol: 'B',
    component: ['A', 'B', 'C', 'D'],
    path: [],
    upstream: ['A'],
    downstream: ['C'],
    edges: [
      { src: 'A', dst: 'B', kind: '供货' },
      { src: 'A', dst: 'B', kind: '合作' },
      { src: 'B', dst: 'C', kind: '供货' },
    ],
  }
  const { positions, links } = relationshipLayout(d)
  assert.equal(links.length, 3)
  assert.equal(new Set([...positions.values()].map((p) => JSON.stringify(p))).size, 4)
  assert(positions.get('A').x < positions.get('B').x && positions.get('B').x < positions.get('C').x)
})
test('a component over the rendering cap retains its center, selected path and direct neighbors', () => {
  const d = {
    symbol: 'Z',
    component: [...Array.from({ length: 53 }, (_, i) => String(i)), 'Z'],
    path: ['Z', '51', '52'],
    upstream: [],
    downstream: ['51', '52'],
    edges: [
      { src: 'Z', dst: '50', kind: '合作' },
      { src: 'Z', dst: '51', kind: '供货' },
      { src: '51', dst: '52', kind: '供货' },
    ],
  }
  const { positions, nodes, links } = relationshipLayout(d)
  assert.equal(positions.size, 40)
  assert.deepEqual(nodes.slice(0, 4), ['Z', '51', '52', '50'])
  assert.equal(links.length, 3)
})
