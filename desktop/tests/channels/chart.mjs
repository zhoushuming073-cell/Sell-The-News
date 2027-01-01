// Standalone component test. No desktop state, credential store, or external data.
import assert from 'node:assert/strict'
import { chromium } from 'playwright-core'
import { progressiveServer } from '../ui/progressive-server.mjs'

const server = await progressiveServer()
let browser
try {
  browser = await chromium.launch(
    process.env.CHROME_PATH ? { executablePath: process.env.CHROME_PATH } : { channel: 'chrome' },
  )
  const page = await browser.newPage({ viewport: { width: 740, height: 448 }, deviceScaleFactor: 2 })
  const errors = []
  page.on('pageerror', (e) => {
    errors.push(e.message)
    console.error(e.message)
  })
  page.on('console', (msg) => {
    if (msg.type() === 'error') console.error(msg.text())
  })
  page.setDefaultTimeout(5000)
  await page.goto(server.resolvedUrls.local[0] + 'tests/channels/chart.html')
  const get = (s) => page.locator(s)
  const btn = (name) => page.getByRole('button', { name, exact: true })
  const settle = () =>
    page.evaluate(
      () =>
        new Promise((resolve) =>
          requestAnimationFrame(() => requestAnimationFrame(() => requestAnimationFrame(resolve))),
        ),
    )
  const screenshot = async (tag) => {
    if (process.env.CHART_SCREENSHOTS)
      await page.screenshot({ path: process.env.CHART_SCREENSHOTS + '/' + tag + '.png', scale: 'css' })
  }
  const edit = async (v) => {
    await page.evaluate((value) => window.change(value), v)
    await settle()
  }
  const result = () => page.evaluate(() => window.result)
  const center = async (selector) => {
    const box = await get(selector).boundingBox()
    assert.ok(box)
    return { x: box.x + box.width / 2, y: box.y + box.height / 2 }
  }
  const drag = async (p, dy) => {
    await page.mouse.move(p.x, p.y)
    await page.mouse.down()
    await page.mouse.move(p.x, p.y + dy, { steps: 5 })
    await page.mouse.up()
    await settle()
  }
  const upper = '.cc-handle[data-edge=upper][data-end=b]'
  const lower = '.cc-handle[data-edge=lower][data-end=b]'
  const first = '.cc-handle[data-edge=lower][data-end=a]'
  await get(lower).waitFor()
  await settle()
  const candles = await page.evaluate(() => window.candles)
  const ma = btn('日线均线')
  const maValues = get('.cc-averages > span')
  const average = (n, index, multiple) => {
    if (index + 1 < n) return '—'
    const sum = candles.slice(index + 1 - n, index + 1).reduce((sum, b) => sum + b.close * multiple, 0)
    return (sum / n).toFixed(2)
  }
  const checkMA = async (periods, index, multiple = 1) => {
    await settle()
    assert.deepEqual(
      await maValues.allTextContents(),
      periods.map((n) => 'MA' + n + ' ' + average(n, index, multiple)),
    )
    assert.equal(
      await get('.cc-values').evaluate(
        (n) => n.scrollWidth <= n.clientWidth && n.scrollHeight <= n.clientHeight,
      ),
      true,
    )
  }
  assert.equal(await get('.cc-track').count(), 3)
  assert.equal(await get('.cc-model-buy').count(), 1)
  await screenshot('default')
  assert.equal(await ma.getAttribute('aria-pressed'), 'false')
  assert.equal(await maValues.count(), 0)
  await ma.click()
  await checkMA([5, 20, 60], 65)
  await screenshot('ma')
  await edit({ ma: [20] })
  await checkMA([20], 65)
  await edit({ ma: [] })
  await checkMA([5, 20, 60], 65)
  const startOfChannel = await center(first)
  await page.mouse.move(startOfChannel.x, startOfChannel.y)
  await checkMA([5, 20, 60], 26)
  await ma.click()
  await settle()
  assert.equal(await maValues.count(), 0)
  assert.equal((await result()).edits, 0)
  const point = await center(lower)
  const zero = await center(first)
  // Target a candle centre, not the exact boundary between two sessions.
  const move = { x: zero.x + ((point.x - zero.x) * 20) / 39, y: (point.y + zero.y) / 2 }
  await drag(point, -8)
  let { drawing, edits } = await result()
  assert.equal(edits, 1)
  assert.equal(drawing.lower.a, 100)
  assert.ok(drawing.lower.b > 109 && drawing.lower.b < 115)
  assert.equal(drawing.upper, undefined)
  assert.match(await get('.cc-upper').innerText(), /参考上沿/)
  assert.equal(await get('.cc-upper b').innerText(), '125.00')
  const before = drawing.lower
  const a = await center(first),
    b = await center(lower)
  await drag({ x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 }, 7)
  drawing = (await result()).drawing
  assert.ok(drawing.lower.a < before.a)
  assert.ok(Math.abs(drawing.lower.b - before.b - (drawing.lower.a - before.a)) < 1e-9)
  assert.equal((await result()).edits, 2)
  await drag(await center(upper), 180)
  assert.equal((await result()).edits, 2)
  assert.match(await get('.cc-legend').innerText(), /上沿需高于下沿/)
  await btn('上沿').click()
  await page.mouse.click(move.x, move.y - 36)
  await page.keyboard.press('Escape')
  assert.equal((await result()).edits, 2)
  await btn('下沿').click()
  await page.mouse.click(point.x, point.y - 1)
  await page.mouse.click(zero.x, zero.y + 2)
  drawing = (await result()).drawing
  assert.equal(drawing.lower.start, candles[26].date)
  assert.equal(drawing.lower.end, candles[65].date)
  assert.equal((await result()).edits, 3)
  assert.equal((await result()).drawing.upper, undefined)
  await drag(await center(upper), -4)
  assert.ok((await result()).drawing.upper.b > 125)
  assert.doesNotMatch(await get('.cc-upper').innerText(), /参考上沿/)
  await btn('买点').click()
  await page.mouse.click(move.x, move.y - 12)
  await settle()
  drawing = (await result()).drawing
  assert.equal(drawing.buys.length, 1)
  assert.equal(drawing.buys[0].score, undefined)
  const mark = drawing.buys[0].date
  assert.equal(mark, candles[46].date)
  await btn('人工标记列表').click()
  await get('.cc-edits input').fill('0')
  await page.keyboard.press('Enter')
  await settle()
  assert.equal((await result()).drawing.buys[0].score, 0)
  await get('.cc-edits input').fill('75')
  await page.keyboard.press('Enter')
  await settle()
  assert.equal((await result()).drawing.buys[0].score, 75)
  await screenshot('marks')
  await btn('关闭人工标记').click()
  await page.mouse.move(zero.x, zero.y)
  await page.keyboard.press('b')
  assert.equal((await result()).drawing.buys.length, 2)
  await page.keyboard.press('b')
  assert.equal((await result()).drawing.buys.length, 1)
  await page.mouse.click(move.x, move.y, { button: 'right' })
  assert.equal((await result()).cut, mark)
  await page.keyboard.down('Shift')
  await page.mouse.click(move.x, move.y, { button: 'right' })
  await page.keyboard.up('Shift')
  assert.equal((await result()).cut, candles[candles.findIndex((d) => d.date === mark) - 1].date)
  await get('.cc-picker select').selectOption('v18')
  await page.mouse.move(10, 10)
  await settle()
  assert.equal(await get('.cc-mid b').innerText(), '119.00')
  await screenshot('v18')
  await edit({ drawing: {} })
  await drag(await center(lower), -5)
  assert.ok((await result()).drawing.lower.b > 110)
  assert.equal((await result()).drawing.upper, undefined)
  assert.equal(await get('.cc-upper b').innerText(), '126.00')
  // A parent undo of the only edit restores the original reference rails.
  await edit({ drawing: {} })
  assert.equal(await get('.cc-picker select').inputValue(), 'v18')
  assert.equal(await get('.cc-mid b').innerText(), '119.00')
  await page.evaluate(() => window.change({ bars: window.candles }))
  await settle()
  assert.ok(await get('.cc-layer > rect').count())
  assert.equal(await get('.cc-model-buy').count(), 1)
  await screenshot('reveal')
  const history = await center(lower)
  const count = (await result()).edits
  await btn('买点').click()
  await page.mouse.click(history.x + 24, history.y - 8)
  await settle()
  assert.equal((await result()).edits, count)
  await page.keyboard.press('Escape')
  await ma.click()
  await checkMA([5, 20, 60], 65)
  const spacing = (history.x - (await center(first)).x) / 39
  await page.mouse.move(history.x + spacing * 10, history.y - 8)
  await checkMA([5, 20, 60], 75)
  await page.mouse.move(10, 10)
  await edit({ blind: true, drawing: {} })
  await checkMA([5, 20, 60], 65)
  await edit({ day: candles[18].date })
  await checkMA([5, 20, 60], 18)
  // Even the canvas pixels and date scale must match a true prefix-only view.
  const frame = await get('.cc-terminal').screenshot({ scale: 'css' })
  await edit({ bars: candles.slice(0, 19) })
  await checkMA([5, 20, 60], 18)
  const prefix = await get('.cc-terminal').screenshot({ scale: 'css' })
  assert.ok(frame.equals(prefix), 'blind frame still depends on future candles')
  await edit({ bars: candles, day: candles[65].date })
  await ma.click()
  await settle()
  assert.equal(await get('.cc-track').count(), 0)
  assert.equal(await get('.cc-model-buy').count(), 0)
  assert.equal(await get('.cc-layer > rect').count(), 0)
  assert.equal(await get('.cc-picker select option').count(), 2)
  await btn('下沿').click()
  await page.mouse.click(move.x, move.y - 10)
  await page.mouse.click(point.x, point.y - 5)
  assert.equal((await result()).edits, count + 1)
  assert.ok(!(await result()).drawing.upper)
  await btn('上沿').click()
  assert.match(await get('.cc-legend').innerText(), /平行线/)
  await page.keyboard.down('Shift')
  await page.mouse.move(move.x, move.y - 65)
  await settle()
  assert.equal((await result()).edits, count + 1)
  assert.equal(await get('.cc-track').count(), 3)
  await page.keyboard.up('Shift')
  await settle()
  assert.equal(await get('.cc-track').count(), 1)
  await page.keyboard.down('Shift')
  await page.mouse.click(move.x, move.y - 65)
  await page.keyboard.up('Shift')
  await settle()
  assert.equal((await result()).edits, count + 2)
  const pair = (await result()).drawing
  assert.equal(pair.upper.start, pair.lower.start)
  assert.equal(pair.upper.end, pair.lower.end)
  assert.ok(pair.upper.a > pair.lower.a)
  assert.ok(Math.abs(pair.upper.a - pair.lower.a - (pair.upper.b - pair.lower.b)) < 1e-9)
  await edit({ blind: false, red: true, drawing: {}, disabled: true })
  await page.setViewportSize({ width: 460, height: 300 })
  await settle()
  await screenshot('small')
  assert.ok(await btn('上沿').isDisabled())
  assert.equal(await get('.cc-hit').count(), 0)
  assert.equal(await get('.cc-tools').evaluate((n) => n.scrollWidth <= n.clientWidth), true)
  assert.equal(await get('.cc-plot').evaluate((n) => n.clientHeight > 200), true)
  const smallLast = await center(lower)
  const smallFirst = await center(first)
  const firstX = smallFirst.x - ((smallLast.x - smallFirst.x) * 26) / 39
  assert.ok(firstX >= 28 && firstX <= 37, 'resizing must keep the first month tick readable')
  await ma.click()
  await checkMA([5, 20, 60], 65)
  await screenshot('ma-small')
  assert.equal(await get('.cc-tools').evaluate((n) => n.scrollWidth <= n.clientWidth), true)
  assert.equal(await get('.cc-plot').evaluate((n) => n.clientHeight > 200), true)
  await edit({ v0: null, v18: null, signal: false, disabled: false })
  assert.equal(await get('.cc-handle').count(), 0)
  // Cover each responsive breakpoint with six-digit prices and large volume.
  await edit({
    bars: candles.map((b) => ({
      date: b.date,
      open: b.open * 5000,
      high: b.high * 5000,
      low: b.low * 5000,
      close: b.close * 5000,
      volume: b.volume * 1000,
    })),
  })
  for (const width of [460, 590, 729, 730, 809, 810, 929, 930]) {
    await page.setViewportSize({ width, height: 300 })
    await checkMA([5, 20, 60], 65, 5000)
  }
  await page.evaluate(() => window.change({ bars: [], v0: null, v18: null, day: '2026-12-31' }))
  await settle()
  assert.equal(await get('.cc-layer').count(), 0)
  assert.deepEqual(errors, [])
  console.log('Reversal chart passed, ' + (await result()).edits + ' completed changes')
} finally {
  await browser?.close()
  await server.close()
}
