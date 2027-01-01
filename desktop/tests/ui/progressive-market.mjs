import assert from 'node:assert/strict'
import { chromium } from 'playwright-core'
import { installFixture } from './desktop-fixture.mjs'
import { progressiveServer } from './progressive-server.mjs'

function delayBridge() {
  const api = window.__TAURI_INTERNALS__
  const original = api.invoke
  const params = new URLSearchParams(location.search)
  // Production reads a rolling 200-candle window. Moving ahead changes every
  // date but not the length, auto-scale setting or visible logical indices.
  const full = params.has('rolling')
  const tradingDays = []
  if (full) {
    for (let i = 349; i >= 0; i--) {
      const d = new Date(Date.UTC(2026, 11, 31 - i))
      if (d.getUTCDay() % 6 === 0) continue
      const time = d.toISOString().slice(0, 10)
      const close = 140 + (tradingDays.length % 17) + 0.37
      tradingDays.push({
        time,
        close,
        open: close - 1,
        high: close + 1,
        low: close - 2,
        days: 1,
        volume: 100000 + i,
      })
    }
    window.axisLabels = []
    const text = CanvasRenderingContext2D.prototype.fillText
    CanvasRenderingContext2D.prototype.fillText = function (label, ...args) {
      if (this.canvas.closest('.price-chart .host') && /\.37$/.test(label))
        window.axisLabels.push(String(label))
      return text.call(this, label, ...args)
    }
    window.forcedPaints = new Set()
    const draw = CanvasRenderingContext2D.prototype.drawImage
    CanvasRenderingContext2D.prototype.drawImage = function (source, ...args) {
      if (!this.canvas.isConnected && source.closest?.('.price-chart .host')) {
        window.forcedPaints.add(this.canvas)
      }
      return draw.call(this, source, ...args)
    }
  }
  const held = new Set((params.get('slow') || '').split(','))
  window.pending = {}
  window.counts = {}
  window.chartReads = []
  window.saves = 0
  window.failMinute = false
  api.invoke = async (cmd, input = {}) => {
    const key =
      cmd === 'lab' && input.op === 'intraday' ? (input.data.catalog ? 'minutes' : 'intraday') : cmd
    window.counts[key] = (window.counts[key] || 0) + 1
    if (cmd === 'preferences') {
      if (input.settings) window.saves++
      if (params.has('badprefs') && !input.settings) throw Error('模拟偏好读取失败')
    }
    if (cmd === 'research' && input.op === 'market_sync') return { mode: 'external' }
    if (key === 'minutes' && window.failMinute) throw Error('模拟分钟库中断')
    if (cmd === 'bars') window.chartReads.push(input.symbol)
    if (full && cmd === 'bars')
      return tradingDays
        .filter((b) => b.time <= input.until && (!input.before || b.time < input.before))
        .slice(-input.limit)
    if (full && cmd === 'step')
      return input.forward
        ? tradingDays.find((b) => b.time > input.at).time
        : tradingDays.findLast((b) => b.time < input.at).time
    const gate = cmd === 'bars' && held.has('bars:' + input.symbol) ? 'bars:' + input.symbol : key
    if (held.delete(gate)) {
      await new Promise((resolve, reject) => {
        window.pending[gate] = (fail) => {
          delete window.pending[gate]
          if (fail) reject(new Error('模拟 ' + key + ' 失败'))
          else resolve()
        }
      })
    }
    if (key === 'intraday') {
      const all = await original(cmd, input)
      const data = input.data
      if (data.step === 1) return all.filter((bar) => bar.finish > data.until).slice(0, 1)
      return all.filter((bar) => bar.finish <= data.until)
    }
    return original(cmd, input)
  }
  window.hold = (key) => held.add(key)
}
const server = await progressiveServer()
let browser
try {
  browser = await chromium.launch(
    process.env.CHROME_PATH ? { executablePath: process.env.CHROME_PATH } : { channel: 'chrome' },
  )
  const page = await browser.newPage({ viewport: { width: 1024, height: 680 } })
  page.setDefaultTimeout(7000)
  const errors = []
  page.on('pageerror', (e) => errors.push(e.message))
  page.on('console', (msg) => {
    if (msg.type() === 'error') errors.push(msg.text())
  })
  await page.addInitScript({
    content: [installFixture, delayBridge].map((fn) => '(' + fn.toString() + ')();').join('\n'),
  })
  const button = (name) => page.getByRole('button', { name, exact: true })
  const watch = page.locator('[data-symbol=AAPL] .watch-row')
  const open = (search = '') => page.goto(server.resolvedUrls.local[0] + '?' + search)
  const hold = (key) => page.evaluate((key) => window.hold(key), key)
  const blocked = (key) => page.waitForFunction((key) => !!window.pending[key], key)
  const release = (key, fail = false) =>
    page.evaluate(([key, fail]) => window.pending[key](fail), [key, fail])
  const counts = () => page.evaluate(() => window.counts)
  const minutePicker = page.getByLabel('分钟周期')
  const settled = page.locator('.chart-wrap[aria-busy=false] .price-chart:not([inert]) .ohlc')
  const paint = () =>
    page.evaluate(() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r))))

  await open('slow=minutes,quotes')
  await blocked('minutes')
  await blocked('quotes')
  await settled.filter({ hasText: '2026-12-31' }).waitFor()
  assert.equal(await minutePicker.isDisabled(), true)
  assert.equal(await button('历史回放').isEnabled(), true)
  assert.equal(await page.locator('.watch').getAttribute('aria-busy'), 'true')
  await release('quotes')
  await watch.filter({ hasText: '53.90' }).waitFor()
  await release('minutes')
  await page.waitForFunction(() => !document.querySelector('[aria-label="分钟周期"]').disabled)
  await paint()
  assert.equal((await counts()).bars, 1)
  assert.equal((await counts()).quotes, 1)
  await hold('quotes')
  await page.locator('[data-symbol=MSFT] .watch-row').hover()
  await button('移除 MSFT').click()
  await blocked('quotes')
  assert.match(await watch.innerText(), /53\.90/)
  assert.equal(await watch.getAttribute('data-pending'), null)
  assert.equal((await counts()).bars, 1)
  await release('quotes')
  await page.locator('.watch[aria-busy=false]').waitFor()
  await hold('quotes')
  await page.getByLabel('价格口径').selectOption('split')
  await blocked('quotes')
  assert.doesNotMatch(await watch.innerText(), /53\.90/)
  assert.equal(await watch.getAttribute('data-pending'), 'true')
  await release('quotes')
  await watch.filter({ hasText: '53.90' }).waitFor()

  await open('slow=bars')
  await blocked('bars')
  await watch.filter({ hasText: '53.90' }).waitFor()
  assert.equal(await page.locator('.date-cover h1').innerText(), 'AAPL')
  assert.equal(await page.locator('.date-cover strong').innerText(), '53.90')
  assert.equal(await page.locator('.date-cover .stn-placeholder-plot').count(), 1)
  if (process.env.UI_SCREENSHOTS)
    await page.screenshot({ path: process.env.UI_SCREENSHOTS + '/market-pending.png' })
  await page.locator('[data-symbol=MSFT] .watch-row').click()
  await settled.waitFor()
  assert.equal(await page.locator('.headline:visible h1').innerText(), 'MSFT')
  await release('bars', true)
  await paint()
  assert.equal(await page.locator('.market-message.warning').count(), 0)
  assert.equal((await counts()).quotes, 1)
  await hold('bars')
  await button('周线').click()
  await blocked('bars')
  await button('月线').click()
  await settled.waitFor()
  await release('bars')
  await paint()
  assert.equal(await button('月线').getAttribute('aria-pressed'), 'true')
  assert.match(await page.locator('.quote-title:visible').innerText(), /月线收盘/)
  console.log(
    '✓ Market first paint in both orders, no duplicate pulls, late symbol and period isolation',
  )

  await open()
  await settled.waitFor()
  const choose = (s) => page.locator('[data-symbol="' + s + '"] .watch-row').click()
  await hold('bars:MSFT')
  await hold('bars:NVDA')
  await choose('MSFT')
  await blocked('bars:MSFT')
  await choose('NVDA')
  await blocked('bars:NVDA')
  await choose('AMZN')
  await choose('TSLA')
  await choose('META')
  assert.deepEqual(await page.evaluate(() => window.chartReads), ['AAPL', 'MSFT', 'NVDA'])
  await release('bars:NVDA')
  await settled.waitFor()
  assert.deepEqual(await page.evaluate(() => window.chartReads), ['AAPL', 'MSFT', 'NVDA', 'META'])
  await release('bars:MSFT')
  await hold('bars:AAPL')
  await choose('AAPL')
  await blocked('bars:AAPL')
  assert.equal(await page.locator('.headline:visible h1').innerText(), 'AAPL')
  assert.equal(await page.locator('.date-cover').count(), 0)
  assert.match(await page.locator('.ohlc').innerText(), /2026-12-31/)
  await release('bars:AAPL')
  await settled.waitFor()
  await button('热度100').click()
  await page.locator('.hot100-group-row').first().waitFor()
  await page.locator('.market-groups button').first().click()
  await button('热度100').click()
  await page.locator('.hot100-group-row').first().waitFor()
  assert.equal(await page.evaluate(() => window.calls.filter((x) => x[1] === 'hot100').length), 1)
  console.log(
    '✓ Fast switching skips intermediate reads, cached snapshots stay scoped, hot list survives group changes',
  )

  await open('badprefs=1')
  await settled.waitFor()
  await page.getByRole('alert').filter({ hasText: '临时设置' }).waitFor()
  assert.equal(await button('历史回放').isEnabled(), true)
  await button('周线').click()
  await settled.waitFor()
  assert.equal(await page.evaluate(() => window.saves), 0)

  await open()
  await minutePicker.selectOption('m5')
  await page.locator('.minute-chart .micro').waitFor()
  await button('历史回放').click()
  await page.locator('.modal input').fill('2026-12-31T10:05')
  await button('开始回放').click()
  await settled.filter({ hasText: '10:05' }).waitFor()
  await page.waitForFunction(() =>
    document.querySelector('[data-symbol=AAPL] .watch-row').title.includes('2026-12-30'),
  )
  const reads = (await counts()).quotes
  const minuteReads = (await counts()).intraday
  await hold('intraday')
  await page.keyboard.press('ArrowRight')
  await blocked('intraday')
  assert.equal(await page.locator('.date-cover').count(), 0)
  assert.match(await page.locator('.market-message.replay').innerText(), /10:05/)
  await release('intraday')
  await settled.filter({ hasText: '11:05' }).waitFor()
  assert.equal((await counts()).quotes, reads)
  assert.equal((await counts()).intraday, minuteReads + 1)
  await page.keyboard.press('ArrowLeft')
  await settled.filter({ hasText: '10:05' }).waitFor()
  await page.evaluate(() => {
    window.failMinute = true
  })
  await button('设置与数据检查').click()
  await page.getByRole('dialog').getByRole('button', { name: '刷新', exact: true }).click()
  await page.keyboard.press('Escape')
  await settled.filter({ hasText: '2026-12-30' }).waitFor()
  assert.match(await page.locator('.market-message.replay').innerText(), /2026-12-30/)
  assert.equal(await page.locator('.stock-source').count(), 0)
  assert.equal(await button('日线').getAttribute('aria-pressed'), 'true')
  assert.deepEqual(errors, [])
  console.log(
    '✓ Failed preferences stay read-only, minute stepping reuses the prior close, catalog loss keeps replay',
  )

  await open('rolling=1')
  await settled.waitFor()
  await button('历史回放').click()
  await page.locator('.modal input').fill('2026-12-03')
  await button('开始回放').click()
  await page.mouse.move(18, 18)
  async function paintedDay(date) {
    await page.waitForFunction(
      (d) => document.querySelector('.chart-wrap[aria-busy=false] .ohlc')?.textContent.includes(d),
      date,
      { polling: 20 },
    )
    const result = await page
      .waitForFunction(
        (d) => {
          const range = document.querySelector('.visible-range')?.textContent.trim()
          const title = document.querySelector('.quote-title strong')?.textContent.trim()
          const axis = window.axisLabels.at(-1)
          return range?.endsWith(d) && title && title === axis && { date: d, title, axis, range }
        },
        date,
        { polling: 20, timeout: 1500 },
      )
      .catch(() => null)
    if (!result) {
      const actual = await page.evaluate(() => ({
        range: document.querySelector('.visible-range')?.textContent,
        title: document.querySelector('.quote-title strong')?.textContent,
        axis: window.axisLabels.slice(-4),
        calls: window.chartReads.length,
      }))
      assert.fail(
        'Expected actual chart axis and visible range for ' + date + ' ' + JSON.stringify(actual),
      )
    }
    return (await result.jsonValue()).title
  }
  await paintedDay('2026-12-03')
  await page.keyboard.press('ArrowRight')
  const friday = await paintedDay('2026-12-04')
  await page.keyboard.press('ArrowRight')
  assert.notEqual(await paintedDay('2026-12-07'), friday)
  await page.keyboard.press('ArrowLeft')
  assert.equal(await paintedDay('2026-12-04'), friday)
  console.log('✓ Actual candle price axis and visible dates track a full rolling page across a weekend')
  // A covered Mac WebView can receive key input and fetched data while its
  // animation-frame callbacks are suspended. The canvas must catch up too.
  await paint()
  await page.evaluate(() => {
    const original = window.requestAnimationFrame,
      cancel = window.cancelAnimationFrame
    const queue = new Map()
    let id = -1
    window.requestAnimationFrame = (fn) => {
      queue.set(--id, fn)
      return id
    }
    window.cancelAnimationFrame = (n) => (n < 0 ? queue.delete(n) : cancel(n))
    window.resumeDrawing = () => {
      window.requestAnimationFrame = original
      window.cancelAnimationFrame = cancel
      for (const fn of queue.values()) original(fn)
      window.resumeDrawing = undefined
    }
  })
  assert.equal(await page.evaluate(() => window.forcedPaints.size), 0)
  await page.keyboard.press('ArrowRight')
  assert.notEqual(await paintedDay('2026-12-07'), friday)
  await page.keyboard.press('ArrowLeft')
  assert.equal(await paintedDay('2026-12-04'), friday)
  const copies = await page.evaluate(() => Array.from(window.forcedPaints, (c) => c.width * c.height))
  assert.deepEqual(copies, [0, 0])
  await page.evaluate(() => window.resumeDrawing())
  await paint()
  await button('退出回放').click()
  await paintedDay('2026-12-31')
  assert.equal(await page.evaluate(() => window.forcedPaints.size), 2)
  assert.deepEqual(errors, [])
  console.log('✓ Stalled animation frames do not leave the prior close painted on the right axis')
} finally {
  await browser?.close()
  await server.close()
}
