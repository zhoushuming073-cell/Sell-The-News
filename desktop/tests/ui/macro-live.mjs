// Deterministic changes only in a simulated Tauri WebView. Never opens the app database.
import assert from 'node:assert/strict'
import { chromium } from 'playwright-core'
import { createServer, preview } from 'vite'
import { installFixture } from './desktop-fixture.mjs'
import { installDesk, installAgent, installReports } from './research-fixture.mjs'
import { installIntegrated } from './quant-fixture.mjs'
import { mockEnvironment } from './macro-environment-fixture.mjs'
import { mockEarnings } from './macro-earnings-fixture.mjs'
import { mockMarkets } from './macro-markets-fixture.mjs'

function bridge() {
  const api = window.__TAURI_INTERNALS__
  const original = api.invoke,
    callbacks = new Map()
  let seq = 0,
    handler
  api.transformCallback = (fn) => {
    callbacks.set(++seq, fn)
    return seq
  }
  window.__TAURI_EVENT_PLUGIN_INTERNALS__ = { unregisterListener: (_, n) => callbacks.delete(n) }
  window.sendMacro = (payload) => callbacks.get(handler)?.({ payload })
  window.listening = () => callbacks.has(handler)
  window.leases = 0
  window.holdBoard = true
  window.holdReport = true
  window.environmentReads = 0
  api.invoke = async (cmd, arg = {}) => {
    if (cmd === 'plugin:event|listen') {
      if (arg.event === 'stn:macro-quote') handler = arg.handler
      return arg.handler
    }
    if (cmd === 'plugin:event|unlisten') return
    if (cmd === 'research' && arg.op === 'stock_subscribe') return true
    if (cmd === 'research' && arg.op === 'macro_board' && window.holdBoard) {
      window.holdBoard = false
      const board = await original(cmd, arg)
      const recent = new Date(Date.now() - 86400000).toISOString().slice(0, 10)
      board.snapshots.DGS10 = { ...board.snapshots.DGS10, rows: [[recent, 4.12]] }
      board.snapshots.DFII10 = { ...board.snapshots.DFII10, rows: [['2001-01-02', 9.99]] }
      await new Promise((resolve) => {
        window.releaseBoard = resolve
      })
      return board
    }
    if (cmd === 'research' && arg.op === 'macro_lab' && arg.data.section === 'environment') {
      if (window.environmentError) throw Error('模拟环境刷新中断')
      if (!arg.data.refresh) window.environmentReads++
      if (window.holdReport) {
        window.holdReport = false
        await new Promise((resolve) => {
          window.releaseReport = resolve
        })
      }
    }
    if (cmd === 'research' && arg.op === 'macro_subscribe') {
      if (!callbacks.has(handler)) throw Error('missing listener')
      window.leases++
      return true
    }
    return original(cmd, arg)
  }
}
const prod = !!process.env.UI_PRODUCTION
const server = prod
  ? await preview({ preview: { host: '127.0.0.1', port: 0 }, logLevel: 'error' })
  : await createServer({ server: { host: '127.0.0.1', port: 0, hmr: false }, logLevel: 'error' })
let browser
try {
  if (!prod) await server.listen()
  browser = await chromium.launch(
    process.env.CHROME_PATH ? { executablePath: process.env.CHROME_PATH } : { channel: 'chrome' },
  )
  const page = await browser.newPage({
    viewport: { width: 1280, height: 840 },
    reducedMotion: 'no-preference',
  })
  const errors = []
  page.on('pageerror', (e) => errors.push(e.message))
  page.setDefaultTimeout(6500)
  await page.addInitScript({
    content:
      [mockMarkets, mockEarnings, mockEnvironment]
        .map((fn) => 'window.' + fn.name + ' = ' + fn.toString() + ';')
        .join('\n') +
      [installFixture, installDesk, installAgent, installReports, installIntegrated, bridge]
        .map((fn) => '(' + fn.toString() + ')();')
        .join('\n'),
  })
  await page.goto(server.resolvedUrls.local[0])
  await page.locator('.watch-row small').first().waitFor()
  await page.keyboard.press('Meta+k')
  const field = page.getByRole('dialog').getByLabel('搜索代码或功能')
  await field.fill('宏观环境')
  await field.press('Enter')
  const root = page.locator('.mc:visible')
  const boxes = root.locator('.mc-tape button')
  const gold = boxes.first()
  const dollar = boxes.nth(2)
  await page.waitForFunction(() => window.leases > 0)
  const start = await page.evaluate(() => Math.floor(Date.now() / 1000) - 30)
  let step = 0
  async function spot(value, age = 0) {
    const observed = start + ++step - age
    await page.evaluate(
      ({ observed, value }) => {
        const item = window.mockEnvironment().prices[0]
        window.sendMacro({ at: Date.now() / 1000, gold: { ...item, observed, value } })
      },
      { observed, value },
    )
    await page.waitForFunction(
      (value) =>
        document.querySelector('.mc-tape button strong')?.textContent ===
        '$' + value.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 }),
      value,
    )
  }
  async function packet(value, state = 'open', offset = 0, status = 'stream') {
    const at = Date.now() / 1000 + offset
    const observed = Math.floor(at) - 1
    const row = {
      observed,
      state,
      value,
      bid: value - 0.005,
      ask: value + 0.005,
      date: '2026-12-31',
      symbol: 'DXY',
      source: '模拟来源',
      url: 'https://example.com/',
      note: '模拟数据',
    }
    await page.evaluate((payload) => window.sendMacro(payload), {
      at,
      quotes: {
        DXY: row,
        BTCUSD: { ...row, symbol: 'BTCUSD', value: 98000.12 },
        ETHUSD: { ...row, symbol: 'ETHUSD', value: 3011.29 },
      },
      status,
    })
    await page.evaluate(() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r))))
  }
  // Neither a blocked catalog nor a slow model can hold back real-time quotes.
  await page.waitForFunction(() => !!window.releaseBoard && !!window.releaseReport)
  await spot(2997.54)
  await packet(102.13)
  assert.equal(await dollar.locator('strong').textContent(), '102.130')
  assert.equal(await root.locator('.mc-summary').count(), 0)
  await page.evaluate(() => window.releaseBoard())
  await boxes.nth(1).locator('strong').filter({ hasText: '4.12%' }).waitFor()
  assert.doesNotMatch(await boxes.nth(3).innerText(), /9\.99/)
  assert.match(await root.locator('.mc-summary').innerText(), /扩张占优/)
  assert.equal(await root.locator('.mc-evidence').count(), 0)
  await boxes.nth(1).click()
  assert.match(await root.locator('.mc-instrument').innerText(), /FRED.*日值缓存/)
  await boxes.nth(1).click()
  if (process.env.UI_SCREENSHOTS)
    await page.screenshot({ path: process.env.UI_SCREENSHOTS + '/macro-pending.png' })
  await page.evaluate(() => window.releaseReport())
  await root.locator('.mc-evidence').first().waitFor()
  assert.equal(await page.evaluate(() => window.environmentReads), 1)
  assert.equal(await page.evaluate(() => window.leases), 1)
  assert.equal(await gold.locator('strong').textContent(), '$2,997.54')
  assert.equal(await dollar.locator('strong').textContent(), '102.130')
  await spot(2997.54, 80)
  assert.equal(await gold.locator('strong').textContent(), '$2,997.54')
  await spot(3000)
  await page.waitForFunction(() => !document.querySelector('.mc-tape [data-roll]'))
  assert.equal(await gold.locator('[data-roll]').count(), 0)
  await spot(3000.01)
  const last = gold.locator('[data-place="-2"]')
  await last.locator('xpath=self::*[@data-roll="up"]').waitFor()
  assert.equal(await gold.locator('[data-roll]').count(), 1)
  const verify = async (dir) => {
    const result = await last.evaluate((el) => {
      const a = el.getAnimations()[0]
      a.pause()
      a.currentTime = 75
      const style = getComputedStyle(el)
      const sample = document.createElement('span')
      sample.style.color = 'var(--' + el.dataset.roll + ')'
      el.appendChild(sample)
      const expected = getComputedStyle(sample).color
      sample.remove()
      const old = getComputedStyle(el, '::before').content
      const v = { y: new DOMMatrix(style.transform).m42, col: style.color, expected, old }
      a.play()
      return v
    })
    assert(dir * result.y > 0, JSON.stringify(result))
    assert.equal(result.col, result.expected)
    assert.match(result.old, /[0-9]/)
  }
  await verify(1)
  await spot(3000)
  assert.equal(await last.getAttribute('data-roll'), 'down')
  await verify(-1)
  await spot(2999.99)
  assert.equal(await gold.locator('[data-roll="down"]').count(), 6)
  await spot(3000.0)
  assert.equal(await gold.locator('[data-roll="up"]').count(), 6)
  await page.waitForFunction(() => !document.querySelector('.mc-tape [data-roll]'))
  await spot(3000.001)
  assert.equal(await gold.locator('[data-roll]').count(), 0)
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await spot(3000.02)
  assert.equal(await gold.locator('[data-roll]').count(), 0)
  await page.emulateMedia({ reducedMotion: 'no-preference' })
  await packet(102.3, 'closed')
  await packet(102.3)
  assert.match(await dollar.innerText(), /CFD/)
  assert.equal(await dollar.locator('[data-roll]').count(), 0)
  await packet(102.31)
  assert.equal(await dollar.locator('[data-roll=up]').count(), 1)
  await packet(888, 'open', -100)
  assert.equal(await dollar.locator('strong').textContent(), '102.310')
  await packet(102.31, 'closed')
  assert.match(await dollar.innerText(), /休市/)
  assert.equal(await dollar.locator('[data-roll]').count(), 0)
  await packet(102.31, 'open', 0, 'offline')
  assert.match(await dollar.innerText(), /DXY 估算/)
  await packet(102.32)
  // A new packet for one instrument must not make another instrument look live.
  const send = async (quotes, status = 'stream', streamed = Object.keys(quotes), offset = 0) => {
    await page.evaluate(
      ({ quotes, status, streamed, offset }) =>
        window.sendMacro({
          at: Date.now() / 1000 + offset,
          quotes,
          status,
          streamed,
        }),
      { quotes, status, streamed, offset },
    )
    await page.evaluate(() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r))))
  }
  const tick = (symbol, value, seconds = 1) => ({
    symbol,
    source: '测试来源 ' + symbol,
    observed: Math.floor(Date.now() / 1000) - seconds,
    state: 'open',
    date: '2026-12-31',
    value,
    bid: value - 0.01,
    ask: value + 0.01,
    url: 'https://example.com/',
    note: '测试价格',
  })
  const crypto = root.locator('.mc-crypto')
  await send({}, 'limited')
  assert.match(await crypto.innerText(), /限流/)
  await send({}, 'offline')
  assert.match(await crypto.innerText(), /断线/)
  await send({ BTCUSD: tick('BTCUSD', 98000.12), ETHUSD: tick('ETHUSD', 3011.29, 600) })
  assert.match(await crypto.locator('[data-state=stale]').innerText(), /滞后/)
  assert.equal(await crypto.locator('[data-state=stale] .rp-glyph').count(), 0)
  assert.match(await crypto.locator('[data-state=open]').innerText(), /推送/)
  await send({ BTCUSD: tick('BTCUSD', 98000.13), ETHUSD: tick('ETHUSD', 3011.29) }, 'stream', ['BTCUSD'])
  assert.match(await crypto.locator('[data-state=open]').last().innerText(), /快照/)
  await send({
    DXY: tick('DXY', 995, 120),
    DXY6: { ...tick('DXY6', 106.234), oldestObserved: Date.now() / 1000 - 5 },
  })
  assert.match(await dollar.innerText(), /六币估算/)
  assert.equal(await dollar.locator('strong').textContent(), '106.234')
  await send({ DXY6: { ...tick('DXY6', 109.123), oldestObserved: Date.now() / 1000 - 54 } })
  assert.match(await dollar.innerText(), /DXY 估算/)
  const push = (price) => ({
    XAU: tick('XAUUSD', price),
    DXY: tick('DXY', 107.29),
    DCOILWTICO: tick('USOIL', 69.5),
  })
  await send(push(3003.47))
  assert.match(await gold.innerText(), /XAU · CFD/)
  assert.doesNotMatch(await gold.innerText(), /黄金现货/)
  assert.equal(await gold.locator('[data-roll]').count(), 0)
  await send(push(3003.48))
  assert.equal(await gold.locator('[data-roll=up]').count(), 1)
  await send(push(5020.01), 'stream', ['XAU'], 3600)
  assert.equal(await gold.locator('strong').textContent(), '$3,003.48')
  await gold.click()
  await root.getByRole('button', { name: '仅现货快照' }).click()
  assert.equal(await gold.locator('strong').textContent(), '$3,000.02')
  assert.equal(await gold.locator('[data-roll]').count(), 0)
  await page.evaluate(
    (observed) => {
      const p = window.mockEnvironment().prices[0]
      window.sendMacro({ at: Date.now() / 1000, gold: { ...p, observed, value: 2999.1 } })
    },
    start + step - 3,
  )
  await send(push(3004.5))
  assert.equal(await gold.locator('strong').textContent(), '$3,000.02')
  assert.equal(await dollar.locator('strong').textContent(), '107.290')
  await dollar.click()
  await root.getByRole('button', { name: '仅日估算' }).click()
  assert.match(await dollar.innerText(), /DXY 估算/)
  await root.getByRole('button', { name: '盘中优先' }).click()
  await root.getByRole('button', { name: '更多行情' }).click()
  const oil = boxes.nth(9)
  await oil.click()
  assert.match(await oil.innerText(), /CFD/)
  await root.getByRole('button', { name: '仅现货日值' }).click()
  assert.doesNotMatch(await oil.innerText(), /CFD/)
  await root.getByRole('button', { name: '盘中优先' }).click()
  await root.getByRole('button', { name: '收起行情' }).click()
  await gold.click()
  await send({
    ...push(3004.55),
    BTCUSD: tick('BTCUSD', 98000.12),
    ETHUSD: tick('ETHUSD', 3011.29, 600),
  })
  for (const width of [840, 1024, 1280, 1440]) {
    await page.setViewportSize({ width, height: 800 })
    await page.evaluate(() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r))))
    const overflow = await root
      .locator(
        '.mc-stamp,.mc-tape,.mc-tape button,.mc-crypto,.mc-quote-choice,.mc-indicative,.mc-indicative .rs-row',
      )
      .evaluateAll((els) =>
        els.filter((el) => el.scrollWidth > el.clientWidth + 1).map((el) => el.className),
      )
    assert.deepEqual(overflow, [])
  }
  await page.evaluate(() => {
    window.holdReport = true
    window.releaseReport = undefined
  })
  await root.getByLabel('宏观回放日期').fill('2020-04-30')
  await root.getByRole('button', { name: '日终回放' }).click()
  await root.locator('.mc-replay').waitFor()
  await page.waitForFunction(() => !window.listening())
  await page.waitForFunction(() => !!window.releaseReport)
  await packet(444)
  assert.equal(await root.locator('.mc-tape,.mc-summary,.mc-crypto').count(), 0)
  await page.evaluate(() => window.releaseReport())
  await root.locator('.mc-summary').first().waitFor()
  assert.equal(await root.locator('.mc-crypto,.mc-quote-choice').count(), 0)
  assert.equal(await root.locator('[data-roll]').count(), 0)
  assert.doesNotMatch(await dollar.innerText(), /CFD|444/)
  await root.getByRole('button', { name: '返回最新' }).click()
  await page.waitForFunction(() => window.listening())
  await send(push(3004.55))
  assert.doesNotMatch(await gold.innerText(), /CFD/)
  await gold.click()
  assert.equal(
    await root.getByRole('button', { name: '仅现货快照' }).getAttribute('aria-pressed'),
    'true',
  )
  await root.getByRole('button', { name: '盘中优先' }).click()
  assert.match(await gold.innerText(), /XAU · CFD/)
  await send({ ...push(3004.55), XAU: { ...tick('XAUUSD', 3004.55), state: 'closed' } })
  assert.doesNotMatch(await gold.innerText(), /CFD/)
  assert.equal(await gold.locator('[data-roll]').count(), 0)
  // Leaving a study releases subscriptions. A failed background refresh on
  // return must not remove the old, timestamped analysis or block a retry.
  await page.getByRole('button', { name: '全景监测', exact: true }).click()
  await page.waitForFunction(() => !window.listening())
  await page.evaluate(() => {
    window.environmentError = true
  })
  await page
    .getByRole('navigation', { name: '宏观经济视图' })
    .getByRole('button', { name: '宏观环境', exact: true })
    .click()
  await root.getByRole('alert').filter({ hasText: '保留上次快照' }).waitFor()
  assert(await root.locator('.mc-summary').first().isVisible())
  await page.evaluate(() => {
    window.environmentError = false
    window.holdReport = true
    window.releaseReport = undefined
  })
  await root.getByRole('button', { name: '重试', exact: true }).click()
  await page.waitForFunction(() => !!window.releaseReport)
  assert(await root.locator('.mc-summary').first().isVisible())
  await page.evaluate(() => window.releaseReport())
  await root.getByRole('alert').waitFor({ state: 'hidden' })
  await page.keyboard.press('Meta+1')
  await page.waitForFunction(() => !window.listening())
  assert.deepEqual(errors, [])
  console.log(
    '✓ live digit geometry, colors, decimal carry, reduced motion, stale quotes, closed, replay and widths',
  )
} finally {
  await browser?.close()
  await server.close()
}
