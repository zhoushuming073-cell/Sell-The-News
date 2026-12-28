import test from 'node:test'
import assert from 'node:assert/strict'
import { average, dayName, change, findSymbols } from '../src/model.ts'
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
