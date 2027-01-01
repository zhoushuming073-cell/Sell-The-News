// Exercise the actual React application with an isolated Tauri event bridge. No external data.
import assert from 'node:assert/strict'
import { chromium } from 'playwright-core'
import { createServer, preview } from 'vite'
import { installFixture } from './desktop-fixture.mjs'

function installQuotes() {
  const api = window.__TAURI_INTERNALS__,
    original = api.invoke,
    callbacks = new Map()
  let eventHandler = 0,
    next = 0
  api.transformCallback = (fn) => {
    callbacks.set(++next, fn)
    return next
  }
  window.__TAURI_EVENT_PLUGIN_INTERNALS__ = { unregisterListener: (_, id) => callbacks.delete(id) }
  window.requests = []
  window.stockPacket = (values = {}) => {
    const sub = window.requests.at(-1)
    const at = Date.now() / 1000
    const quotes = Object.fromEntries(
      sub.symbols.map((symbol, i) => [
        symbol,
        {
          close: (values.price ?? 121.15) + i,
          previous: 118.2,
          ws: i === 0 && !!values.ws,
          base: '2026-12-30',
          ts: at - (values.age ?? 1),
          time: '2026-12-31 15:18:21 美东',
        },
      ]),
    )
    callbacks.get(eventHandler)?.({
      payload: {
        at,
        id: sub.id,
        feed: 'iex',
        label: '盘中',
        state: 'open',
        start: at - 1000,
        end: at + 3600,
        quotes,
        ...values,
      },
    })
  }
  api.invoke = async (cmd, input) => {
    if (cmd === 'plugin:event|listen' && input.event === 'stn:stock-quote') {
      eventHandler = input.handler
      return eventHandler
    }
    if (cmd === 'plugin:event|unlisten') return
    if (cmd === 'research' && input.op === 'stock_subscribe') {
      window.requests.push(input.data)
      if (input.data.symbols.length) {
        if (!callbacks.has(eventHandler)) throw Error('subscription before listener')
        window.stockPacket(window.closedMarket ? { state: 'closed', label: '休市', age: 12000 } : {})
      }
      return true
    }
    return original(cmd, input)
  }
}

const prod = !!process.env.UI_PRODUCTION
const server = prod
  ? await preview({ preview: { host: '127.0.0.1', port: 0 }, logLevel: 'error' })
  : await createServer({
      server: { host: '127.0.0.1', port: 0, hmr: false },
      logLevel: 'error',
    })
let browser
try {
  if (!prod) await server.listen()
  browser = await chromium.launch(
    process.env.CHROME_PATH ? { executablePath: process.env.CHROME_PATH } : { channel: 'chrome' },
  )
  const page = await browser.newPage({ viewport: { width: 1280, height: 800 } })
  page.setDefaultTimeout(4500)
  await page.clock.install()
  const errors = []
  page.on('pageerror', (e) => errors.push(e.message))
  page.on('console', (e) => {
    if (e.type() === 'error') errors.push(e.text())
  })
  await page.addInitScript({
    content: [installFixture, installQuotes].map((fn) => '(' + fn.toString() + ')();').join('\n'),
  })
  const button = (name) => page.getByRole('button', { name, exact: true })
  const send = (data) => page.evaluate((values) => window.stockPacket(values), data)
  const live = page.locator('.stock-source[data-live=true]')
  const source = page.locator('.stock-source')
  const last = () => page.evaluate(() => window.requests.at(-1))
  const checkViewport = async (width, height) => {
    await page.setViewportSize({ width, height })
    await page.evaluate(
      () => new Promise((res) => requestAnimationFrame(() => requestAnimationFrame(res))),
    )
    const overflowing = await page.evaluate(() =>
      Array.from(
        document.querySelectorAll(
          '.market-body,.headline,.quote-title,.period-controls,.watch,.watch-row,.hot100-group-list,.hot100-group-row',
        ),
      )
        .filter((e) => e.clientWidth && e.scrollWidth > e.clientWidth + 1)
        .map((e) => [e.className, e.clientWidth, e.scrollWidth]),
    )
    assert.deepEqual(overflowing, [])
    if (process.env.UI_SCREENSHOTS)
      await page.screenshot({ path: process.env.UI_SCREENSHOTS + '/stock-' + width + '.png' })
  }
  await page.goto(server.resolvedUrls.local[0])
  await live.waitFor()
  assert.equal((await last()).symbols[0], 'AAPL')
  assert((await last()).symbols.length > 2 && (await last()).symbols.length < 32)
  const candles = await page.locator('.ohlc').innerText()
  assert.match(await live.innerText(), /IEX 单场 · 实时/)
  assert.match(await live.getAttribute('title'), /最近成交快照/)
  await send({ price: 121.18, ws: true, streamCount: 12 })
  assert.match(await live.getAttribute('title'), /推送成交.*已订阅 12 只/)
  assert.match(await live.innerText(), /实时推送/)
  await page.locator('.quote-title [data-roll=up]').first().waitFor()
  await send({ price: 121.12 })
  await page.locator('.quote-title [data-roll=down]').first().waitFor()
  await send({ id: 'obsolete', price: 9999 })
  assert.equal(
    await page
      .locator('.quote-title .rp-number')
      .innerText()
      .then((text) => text.replace(/\s/g, '')),
    '121.12',
  )
  await send({ price: 121.08, age: 3 })
  assert.equal(await page.locator('.quote-title [data-roll]').count(), 0)
  assert.match(await page.locator('.quote-title .rp-number').textContent(), /121.08/)
  await send({ age: 61 })
  await source.filter({ hasText: '旧价' }).waitFor()
  assert.equal(await page.locator('.quote-title .rp-glyph').count(), 0)
  await send({ state: 'open', label: '盘中', feed: 'sip', age: 0 })
  await live.filter({ hasText: 'SIP 全市场' }).waitFor()
  await send({ state: 'closed', label: '休市', age: 15000 })
  await source.filter({ hasText: '休市' }).waitFor()
  assert.equal(await live.count(), 0)
  assert.equal(await page.locator('.ohlc').innerText(), candles)
  assert.equal(await page.locator('.watch .rp-glyph').count(), 0)
  await page.evaluate(() => {
    window.closedMarket = true
  })
  await checkViewport(1280, 800)
  await checkViewport(840, 540)
  await page.locator('.watch-columns button').click()
  await page.waitForFunction(() => window.requests.at(-1)?.symbols.length === 1)
  assert.match(await page.locator('.watch-columns').innerText(), /日收盘/)
  await page.locator('.watch-columns button').click()
  await page.waitForFunction(() => window.requests.at(-1)?.symbols.length > 1)
  await page.locator('[data-symbol=MSFT] .watch-row').click()
  await page.waitForFunction(() => window.requests.at(-1)?.symbols[0] === 'MSFT')
  await button('热度100').click()
  await page.locator('.hot100-group-row').last().scrollIntoViewIfNeeded()
  await page.waitForFunction(() => window.requests.at(-1)?.symbols.includes('TEST100'))
  assert((await last()).symbols.length < 40)
  assert.equal((await last()).symbols[0], 'MSFT')
  await checkViewport(1024, 665)
  await button('历史回放').click()
  await page.locator('.modal input').fill('2026-11-25')
  await button('开始回放').click()
  await page.locator('.replay-list-note').waitFor()
  await page.waitForFunction(() => window.requests.at(-1)?.symbols.length === 0)
  assert.equal(await source.count(), 0)
  await button('查看自选历史行情').click()
  assert.equal(await page.locator('.watch .rp-number').count(), 0)
  // Stop just one data source. A replay date and its chart must change together,
  // even when the chart is ready long before the watchlist (or vice versa).
  const current = page.locator('.market-message.replay button').first()
  const quote = page.locator('[data-symbol=MSFT] .watch-row')
  const whenReady = async (date) => {
    await page.locator('.chart-wrap[aria-busy=false] .ohlc').filter({ hasText: date }).waitFor()
    assert.equal(await current.innerText(), date)
    await page.locator('.watch[aria-busy=false] [data-symbol=MSFT] .watch-row').waitFor()
    assert.match(await quote.getAttribute('title'), new RegExp(date))
  }
  await whenReady('2026-11-25')
  await page.evaluate(
    () => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))),
  )
  await page.evaluate(() => {
    const api = window.__TAURI_INTERNALS__,
      invoke = api.invoke
    window.replayCovers = 0
    const chart = document.querySelector('.chart-wrap')
    // The chart node might stay mounted but be cleared for a frame. Sample
    // its painted candle layer as well as watching for opaque DOM overlays.
    const sample = document.createElement('canvas')
    sample.width = 180
    sample.height = 100
    const ctx = sample.getContext('2d', { willReadFrequently: true })
    function painted(canvas) {
      if (
        !canvas?.isConnected ||
        !canvas.width ||
        !canvas.height ||
        !canvas.getClientRects().length ||
        getComputedStyle(canvas).visibility !== 'visible'
      )
        return false
      ctx.clearRect(0, 0, 180, 100)
      ctx.drawImage(canvas, 0, 0, 180, 100)
      const pixels = ctx.getImageData(0, 0, 180, 100).data
      let color = 0
      for (let i = 0; i < pixels.length; i += 4)
        if (pixels[i + 3] > 80 && Math.abs(pixels[i] - pixels[i + 1]) > 40 && ++color > 10) return true
      return false
    }
    const canvas = Array.from(chart.querySelectorAll('.host canvas'))
      .sort((a, b) => b.width * b.height - a.width * a.height)
      .find(painted)
    if (!canvas) throw Error('Replay started without a painted candle layer')
    const frames = { count: 0, empty: 0 }
    let raf
    function inspect() {
      frames.count++
      if (!painted(canvas)) frames.empty++
      raf = requestAnimationFrame(inspect)
    }
    inspect()
    window.finishPaintCheck = () => {
      cancelAnimationFrame(raf)
      return frames
    }
    new MutationObserver((records) => {
      for (const r of records)
        for (const n of r.addedNodes) if (n.matches?.('.date-cover')) window.replayCovers++
    }).observe(chart, { childList: true })
    api.invoke = async (cmd, input) => {
      const result = await invoke(cmd, input)
      if (cmd === window.holdReplay) {
        window.holdReplay = null
        await new Promise((resolve, reject) => {
          window.finishReplay = (fail) => {
            window.finishReplay = null
            if (fail) reject(new Error('模拟历史读取失败'))
            else resolve()
          }
        })
      }
      return result
    }
  })
  const block = async (cmd, key) => {
    await page.evaluate((name) => {
      window.holdReplay = name
    }, cmd)
    await page.keyboard.press(key)
    await page.waitForFunction(() => !!window.finishReplay)
  }
  const finish = (fail = false) => page.evaluate((f) => window.finishReplay(f), fail)
  const checkHeld = async (date) => {
    const actual = await page.evaluate(() => ({
      date: document.querySelector('.market-message.replay button')?.innerText,
      chartHidden: document.querySelector('.price-chart').inert,
      covers: window.replayCovers,
      spot: !!document.querySelector('.stock-source'),
    }))
    assert.deepEqual(actual, { date, chartHidden: false, covers: 0, spot: false })
    assert.match(await quote.getAttribute('title'), new RegExp(date))
    assert.match(await page.locator('.ohlc').innerText(), new RegExp(date))
  }
  await block('quotes', 'ArrowRight')
  // A late quote can't hold back a valid chart or show the previous close.
  await page.locator('.chart-wrap[aria-busy=false] .ohlc').filter({ hasText: '2026-11-26' }).waitFor()
  assert.equal(await current.innerText(), '2026-11-26')
  assert.equal(await page.locator('.watch').getAttribute('aria-busy'), 'true')
  assert.doesNotMatch(await quote.getAttribute('title'), /2026-11-25/)
  assert.equal(await page.evaluate(() => window.replayCovers), 0)
  await finish()
  await whenReady('2026-11-26')
  await block('bars', 'ArrowLeft')
  await checkHeld('2026-11-26')
  await finish()
  await whenReady('2026-11-25')
  await page.evaluate(() => {
    window.holdReplay = 'bars'
  })
  await current.click()
  await page.locator('.modal input').fill('2026-11-20')
  await button('前往该日').click()
  // The dialog closes under the mouse. Move off the chart so OHLC reports
  // the final bar, not the bar under the crosshair.
  await page.mouse.move(20, 20)
  await page.waitForFunction(() => !!window.finishReplay)
  await page.locator('.ohlc').filter({ hasText: '2026-11-25' }).waitFor()
  await checkHeld('2026-11-25')
  await finish()
  await whenReady('2026-11-20')
  await current.click()
  await page.locator('.modal input').fill('2026-11-25')
  await button('前往该日').click()
  await page.mouse.move(20, 20)
  await whenReady('2026-11-25')
  // A selected destination takes precedence over an unfinished arrow key.
  await block('bars', 'ArrowRight')
  await current.click()
  await page.locator('.modal input').fill('2026-11-23')
  await button('前往该日').click()
  await page.mouse.move(20, 20)
  await whenReady('2026-11-23')
  await finish()
  await checkHeld('2026-11-23')
  await block('bars', 'ArrowRight')
  await current.click()
  await button('前往该日').click()
  await page.mouse.move(20, 20)
  await whenReady('2026-11-23')
  await finish()
  await checkHeld('2026-11-23')
  await page.keyboard.press('ArrowRight')
  await whenReady('2026-11-24')
  await page.keyboard.press('ArrowRight')
  await whenReady('2026-11-25')
  await page.evaluate(
    () => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))),
  )
  const paint = await page.evaluate(() => window.finishPaintCheck())
  assert(paint.count > 3)
  assert.equal(paint.empty, 0)
  console.log('✓ replay paint samples', paint)
  await block('bars', 'ArrowRight')
  await finish(true)
  await page.getByRole('alert').filter({ hasText: '模拟历史读取失败' }).waitFor()
  await checkHeld('2026-11-25')
  await block('quotes', 'ArrowRight')
  await finish(true)
  await page.locator('.watch-error').waitFor()
  await page.locator('.ohlc').filter({ hasText: '2026-11-26' }).waitFor()
  await button('重试').click()
  await whenReady('2026-11-26')
  await block('bars', 'ArrowRight')
  assert.equal(await page.evaluate(() => window.replayCovers), 0)
  await button('退出回放').click()
  await source.waitFor()
  await finish()
  await page.locator('.chart-wrap[aria-busy=false] .ohlc').filter({ hasText: '2026-12-31' }).waitFor()
  assert.equal(await current.count(), 0)
  await send({ error: '行情服务限流' })
  await page.locator('.stock-status').filter({ hasText: '行情服务限流' }).waitFor()
  assert.equal(await source.count(), 0)
  assert.match(await page.locator('.watch-columns').innerText(), /延迟 SIP|缓存 SIP/)
  await send({ age: 2 })
  await live.waitFor()
  await page.clock.fastForward(13_000)
  await source.filter({ hasText: '连接超时' }).waitFor()
  assert.equal(await live.count(), 0)
  assert.deepEqual(errors, [])
  console.log('✓ stock quotes, source, rolling prices, visible rows, replay, recovery, widths')
} finally {
  await browser?.close()
  await server.close()
}
