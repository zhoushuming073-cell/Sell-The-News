import test from 'node:test'
import assert from 'node:assert/strict'
import { initial, matchesSelection, average, dayName, change, findSymbols } from '../src/model.ts'
test('均线不补零，后续暴涨不影响历史值', () => {
  const rows = [1, 2, 3, 4, 5, 6, 999].map((close) => ({ close }))
  assert.deepEqual(average(rows, 5).slice(0, 6), [undefined, undefined, undefined, undefined, 3, 4])
  assert.equal(average(rows, 60).at(-1), undefined)
})
test('日期与机器时区无关，按前收计算涨幅', () => {
  assert.equal(dayName('2024-01-31'), '三')
  assert.equal(change(12, 10).pct, '+20.00%')
  assert.equal(change(12).pct, '—')
})
test('代码短语优先前缀', () =>
  assert.deepEqual(findSymbols(['AAPL', 'META', 'TA'], 'ta'), ['TA', 'META']))
test('美元报价涨跌额精度', () => {
  assert.equal(change(123.25, 123.75).diff, '-0.50')
  assert.equal(change(0.125, 0.124).diff, '+0.001')
})

test('只显示与当前证券、截止时间和复权匹配的行情', () => {
  const f = { ...initial, cut: '' }
  assert.equal(matchesSelection(f, initial, ''), true)
  assert.equal(matchesSelection(f, initial, '2026-12-01'), false)
  for (const other of [{ symbol: 'NVDA' }, { period: 'month' }, { mode: 'split' }]) {
    assert.equal(matchesSelection(f, { ...initial, ...other }, ''), false)
  }
})
test('分钟行情忽略日线复权选项，按实际时段隔离', () => {
  const f = { ...initial, cut: '2026-12-01T15:00', period: 'm5', extended: true }
  const chosen = { ...f, mode: 'split' }
  assert.equal(matchesSelection(f, chosen, f.cut), true)
  assert.equal(matchesSelection({ ...f, mode: 'split' }, chosen, f.cut), false)
  assert.equal(matchesSelection(f, { ...chosen, extended: false }, f.cut), false)
})
