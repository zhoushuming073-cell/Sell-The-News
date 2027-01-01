import assert from 'node:assert/strict'
import { chromium } from 'playwright-core'
import { progressiveServer } from './progressive-server.mjs'
import { installFixture } from './desktop-fixture.mjs'
import { installDesk, installAgent, installReports } from './research-fixture.mjs'
import { installIntegrated } from './quant-fixture.mjs'

// Exercise the desktop shell, not a standalone card mount. Model scoring and
// persistence have separate integration tests. This fixture permits reads only.
function delayV7() {
  const bridge = window.__TAURI_INTERNALS__
  const invoke = bridge.invoke
  const requests = []
  const denied = []
  const gates = {}
  window.v7QA = {
    requests,
    denied,
    gates,
    hold(id, match) {
      const gate = { match }
      gate.promise = new Promise((resolve) => {
        gate.release = resolve
      })
      gates[id] = gate
    },
  }
  const end = '2026-12-31'
  const dates = ['2026-08-03', '2026-10-20', '2026-11-20', end]
  const source = (days) => ({
    days,
    created: end,
    revision: 'fixture-7',
    source: 'daily',
    rows: 2 * days.length,
    symbols: ['PAIR', 'SECOND'],
    quarantined: 0,
  })
  const catalog = {
    market: source(['2025-12-31', '2026-01-02', ...dates]),
    fixed: source(['2026-06-01', ...dates]),
  }
  const state = {
    mode: 'base',
    total: 0,
    examples: {},
    generation: 0,
    pending: 0,
    trained: null,
    auto: false,
  }
  const score = { shape: 82, entry: 77, v18: null, risk: 0, relevance: 0, structure: 0, timing: 0 }
  const model = {
    ...score,
    v0: [80, 82, 100, 102],
    v1: null,
    side: 'up',
    quality: null,
    pos: 0.15,
    passed: false,
    s18: false,
    s19: true,
    f18: false,
    f19: true,
    beta: 2.2,
    hit: null,
    brief: null,
    failed: null,
  }
  function rows({ op, pool, day, text }) {
    const symbols = text === 'NONE' ? [] : ['PAIR', pool === 'fixed' ? 'FIXED' : 'MARKET']
    const items = symbols.map((symbol) => ({
      ...model,
      symbol,
      adjusted: score,
      company: symbol,
      done: false,
      close: 85,
      ...(op === 'rounds' ? { day } : {}),
    }))
    const count = items.length
    return {
      rows: items,
      count,
      totals: { all: count, channel: count, first: count, consensus: 0 },
      size: count,
      completed: 0,
      mode: 'base',
    }
  }
  // The shared symbol and cutoff intentionally collide across the two pools.
  function card({ pool, day, symbol, blind }) {
    const at = Date.parse(day)
    const bars = Array.from({ length: 65 }, (_, i) => ({
      date: new Date(at - (64 - i) * 86400000).toISOString().slice(0, 10),
      open: 84 + (i % 10),
      high: 91 + (i % 10),
      low: 82 + (i % 10),
      close: 85 + (i % 10),
      volume: 500,
    }))
    return {
      symbol,
      day,
      company: pool === 'fixed' ? '固定池样本' : '动态池样本',
      bars,
      n: bars.length,
      future: [],
      stamp: 'sample',
      mode: 'base',
      model: blind ? null : model,
      review: { id: 0, blind_id: 0, seen: 0, aided: 0, stamp: 'sample', doc: {}, canUndo: false },
      personal: blind ? null : score,
      outcome: {},
      legacy: [],
    }
  }
  function reject(command) {
    denied.push(command)
    throw Error('Unexpected IPC in read-only V7 suite: ' + command)
  }
  bridge.invoke = async (cmd, input = {}) => {
    const { op, data: d } = input
    if (cmd === 'lab' && op === 'channel_catalog') {
      const fixed = d.signalSource === 'watch'
      const { days, symbols } = fixed ? catalog.fixed : catalog.market
      return {
        ready: true,
        start: days[0],
        end: days.at(-1),
        days: days.length,
        rows: days.length * symbols.length,
        symbols,
        fingerprint: 'qa-catalog',
        priceAdjustment: fixed ? 'all' : 'asof_raw',
        note: '',
        v18: 0,
        v19: 2,
        both: 0,
      }
    }
    if (cmd === 'lab' && !['init', 'list', 'intraday'].includes(op)) return reject(cmd + '/' + op)
    if (cmd !== 'reversal') return invoke(cmd, input)
    // Keep the background scheduler's initial tick pending until this isolated
    // WebView closes. Trigger notification events explicitly in the test.
    if (d?.op === 'tick' && d.manual === false) return new Promise(() => {})
    if (d?.version !== 7 || op !== d.op || !['info', 'board', 'rounds', 'card'].includes(op))
      return reject('reversal/' + d?.op)
    const request = {
      ...structuredClone(d),
      active: document.querySelector('.workspace-surface:not([hidden])')?.dataset.workspace,
    }
    requests.push(request)
    const gate = Object.values(gates).find(
      (slot) => !slot.request && Object.entries(slot.match).every(([key, value]) => d[key] === value),
    )
    if (gate) {
      gate.request = request
      const { error, value } = await gate.promise
      gate.done = true
      if (error) throw Error(error)
      if (value) return value
    }
    if (op === 'info') return { catalog, state, tags: {}, progress: { running: false } }
    if (op === 'card') return card(d)
    return rows(d)
  }
}

const server = await progressiveServer()
let browser
const code = Promise.withResolvers()
try {
  browser = await chromium.launch(
    process.env.CHROME_PATH ? { executablePath: process.env.CHROME_PATH } : { channel: 'chrome' },
  )
  const page = await browser.newPage({ viewport: { width: 1320, height: 820 } })
  page.setDefaultTimeout(15000)
  const errors = []
  page.on('pageerror', (e) => errors.push(e.message))
  page.on('console', (event) => {
    if (event.type() === 'error') errors.push(event.text().slice(0, 300))
  })
  const preload = [installFixture, installDesk, installAgent, installIntegrated, installReports, delayV7]
  await page.addInitScript({ content: preload.map((fn) => '(' + fn.toString() + ')();').join('\n') })
  // Works with both Vite development and UI_PRODUCTION=1 built chunks.
  const shell = /\/Reversal(?:\.tsx|-[\w-]+\.js)(?:\?.*)?$/
  await page.route(shell, async (route) => {
    await code.promise
    await route.continue()
  })
  await page.goto(server.resolvedUrls.local[0])
  const root = page.locator('[data-workspace="reversal"]')
  const lab = page.locator('[data-workspace="lab"]')
  const market = page.locator('[data-workspace="market"]')
  const research = page.locator('[data-workspace="research"]')
  const visible = page.locator('.workspace-surface:not([hidden])')
  const nav = (name) =>
    page.getByRole('navigation', { name: '主导航' }).getByRole('button', { name, exact: true })
  const button = (name) => root.getByRole('button', { name, exact: true })
  const field = (name) => root.getByLabel(name, { exact: true })
  const press = (key) => page.keyboard.press(key)
  const paint = () =>
    page.evaluate(
      () =>
        new Promise((resolve) =>
          requestAnimationFrame(() => requestAnimationFrame(() => resolve(true))),
        ),
    )
  const operations = () => page.evaluate(() => window.v7QA.requests)
  const hold = (id, match) => page.evaluate(([id, match]) => window.v7QA.hold(id, match), [id, match])
  const waiting = (id) => page.waitForFunction((id) => !!window.v7QA.gates[id]?.request, id)
  async function release(id, error, value) {
    await waiting(id)
    await page.evaluate(
      ([id, error, value]) => window.v7QA.gates[id].release({ error, value }),
      [id, error, value],
    )
    await page.waitForFunction((id) => window.v7QA.gates[id].done, id)
    await paint()
  }
  async function jump(name) {
    await press('Meta+k')
    const query = page.getByRole('dialog').getByLabel('搜索代码或功能')
    await query.fill(name)
    await query.press('Enter')
    await page.locator('.veil').waitFor({ state: 'hidden' })
  }
  async function active(name) {
    await page.locator('[data-workspace="' + name + '"]:visible').waitFor()
    assert.equal(await visible.count(), 1)
    assert.equal(await page.locator('.surface-error').count(), 0)
  }
  const refresh = () => page.evaluate(() => window.dispatchEvent(new Event('channels-updated')))
  async function caption(symbol, source, day = '2026-12-31') {
    await root.locator('.v7-caption strong').getByText(symbol, { exact: true }).waitFor()
    await root
      .locator('.v7-caption small')
      .filter({ hasText: day })
      .filter({ hasText: source })
      .waitFor()
  }
  async function noHiddenFeedback() {
    await press('k')
    await press('x')
    await refresh()
    await paint()
    assert.deepEqual(await page.evaluate(() => window.v7QA.denied), [])
  }

  // A hover may prefetch the shell, but it cannot open the workspace or start reads.
  await market.locator('.watch-row small').first().waitFor()
  const ticker = await market.locator('.headline h1').innerText()
  const chunk = page.waitForRequest(shell)
  await nav('反转研究室').hover()
  await chunk
  assert.equal(await root.count(), 0)
  assert.deepEqual(await operations(), [])
  await press('Meta+4')
  await root.getByText(/打开反转研究室/).waitFor()
  await press('Meta+1')
  await active('market')
  code.resolve()
  await root.locator('.rvtabs').waitFor({ state: 'attached' })
  assert.deepEqual(await operations(), [])
  console.log('✓ Desktop lazy V7 entry, no eager IPC and navigation while code is pending')

  // Simulate the previous protocol and then a late, failed information read.
  // The recovery signal must not start training, refresh the market or erase the shell.
  await hold('old-info', { op: 'info' })
  await nav('反转研究室').click()
  await waiting('old-info')
  await root.getByText('打开模型研究…').waitFor()
  await release('old-info', null, { jobs: [], runs: [] })
  await root
    .locator('.v7-banner')
    .filter({ hasText: /版本不匹配/ })
    .waitFor()
  await active('reversal')
  await hold('late-info', { op: 'info' })
  await refresh()
  await waiting('late-info')
  await hold('first-market', { op: 'board', pool: 'market' })
  await refresh()
  await waiting('first-market')
  await release('late-info', '旧版本查询失败')
  assert.equal(await root.locator('.v7-banner').count(), 0)
  await root.getByText('正在读取本地信号…').waitFor()

  // A pending board cannot displace the new pool. In turn, its pending
  // card cannot replace a card with an identical symbol and day in another pool.
  await hold('fixed-card', { op: 'card', pool: 'fixed', symbol: 'PAIR' })
  await field('股票池').selectOption('fixed')
  await waiting('fixed-card')
  await root.getByText('读取日线…').waitFor()
  await release('first-market')
  assert.equal(await root.locator('[data-symbol="MARKET"]').count(), 0)
  assert.equal(await root.locator('[data-symbol="FIXED"]').count(), 1)
  assert.equal((await operations()).filter((r) => r.op === 'card' && r.pool === 'market').length, 0)
  await field('股票池').selectOption('market')
  await caption('PAIR', '动态池样本')
  await release('fixed-card')
  await caption('PAIR', '动态池样本')
  assert.doesNotMatch(await root.innerText(), /固定池样本/)
  console.log('✓ V7 version mismatch recovery, stale metadata, board and same-symbol card isolation')

  // Responses can arrive in any order while the user rewinds or searches.
  await hold('old-day', { op: 'board', day: '2026-11-20' })
  await field('截止交易日').fill('2026-11-20')
  await waiting('old-day')
  await field('截止交易日').fill('2026-10-20')
  await caption('PAIR', '动态池样本', '2026-10-20')
  await release('old-day', '旧日期的失败消息')
  assert.doesNotMatch(await root.innerText(), /旧日期的失败消息/)
  await hold('bad-search', { op: 'board', text: 'TEST' })
  await field('搜索股票').fill('TEST')
  await release('bad-search', '查询暂不可用')
  await root.locator('.v7-blank').filter({ hasText: '查询暂不可用' }).waitFor()
  assert.equal(await root.locator('.v7-caption').count(), 0)
  await button('查看当日所有股票').click()
  await caption('PAIR', '动态池样本', '2026-10-20')
  await hold('bad-card', { op: 'card', symbol: 'MARKET' })
  await root.locator('[data-symbol="MARKET"]').click()
  await release('bad-card', '日线读取失败')
  await root.locator('.v7-blank').filter({ hasText: '日线读取失败' }).waitFor()
  await button('重试').click()
  await caption('MARKET', '动态池样本', '2026-10-20')
  assert.equal(await market.locator('.headline h1').innerText(), ticker)
  console.log('✓ Rewind, list failure, single-card retry and unchanged market selection')

  // Preserve drafts and ignore V7 keyboard shortcuts while its page is hidden.
  await hold('hidden', { op: 'board', sort: 'entry' })
  await field('排序').selectOption('entry')
  await waiting('hidden')
  await nav('研究中心').click()
  await active('research')
  const memo = research.getByLabel('给对话 Agent 发送任务')
  await memo.fill('尚未提交的研究草稿')
  await release('hidden', '迟到的后台查询')
  const count = (await operations()).length
  await nav('研究中心').focus()
  await noHiddenFeedback()
  await nav('回测实验室').click()
  await active('lab')
  const capital = lab.getByLabel('初始资金 · USD', { exact: true })
  await capital.fill('123456')
  await nav('回测实验室').focus()
  await noHiddenFeedback()
  await nav('行情').click()
  await active('market')
  await noHiddenFeedback()
  assert.equal((await operations()).length, count)
  assert.equal(await market.locator('.headline h1').innerText(), ticker)
  await press('Meta+4')
  await caption('MARKET', '动态池样本', '2026-10-20')
  assert.doesNotMatch(await root.innerText(), /迟到的后台查询/)
  const afterReturn = (await operations()).length
  await press('Meta+3')
  await active('research')
  // Repeat with a fully mounted, hidden card to exercise keyboard effect cleanup.
  assert.equal(await root.locator('.v7-caption strong').textContent(), 'MARKET')
  await nav('研究中心').focus()
  await noHiddenFeedback()
  assert.equal(await memo.inputValue(), '尚未提交的研究草稿')
  await press('Meta+2')
  await active('lab')
  await nav('回测实验室').focus()
  await noHiddenFeedback()
  assert.equal((await operations()).length, afterReturn)
  assert.equal(await capital.inputValue(), '123456')
  console.log('✓ Hidden workspaces do not react to V7 hotkeys, delayed responses or update events')

  // Switch via global search while a historical request is still in flight.
  await hold('past', { op: 'rounds', pool: 'market' })
  await jump('买点复盘')
  await waiting('past')
  await jump('每日学习')
  await root.locator('.v7-blind').waitFor()
  await release('past', '已离开复盘页')
  assert.doesNotMatch(await root.innerText(), /已离开复盘页/)
  await jump('买点复盘')
  await field('股票池').selectOption('fixed')
  await field('截止交易日').fill('2026-11-20')
  await field('开始交易日').fill('2026-08-03')
  await field('提示类型').selectOption('v19')
  await caption('PAIR', '固定池样本', '2026-11-20')
  await button('策略回测').click()
  await active('lab')
  await lab.getByText(/全复权信号/).waitFor()
  assert.equal(await lab.getByLabel('开始日期').inputValue(), '2026-08-03')
  assert.equal(await lab.getByLabel('结束日期').inputValue(), '2026-11-20')
  assert.equal(
    await lab.getByRole('button', { name: 'V1.9', exact: true }).getAttribute('aria-pressed'),
    'true',
  )
  assert.equal(await capital.inputValue(), '123456')
  await nav('研究中心').click()
  assert.equal(await memo.inputValue(), '尚未提交的研究草稿')
  await active('research')
  const check = await page.evaluate(() => ({
    denied: window.v7QA.denied,
    unreleased: Object.values(window.v7QA.gates).filter((g) => !g.done).length,
    hidden: window.v7QA.requests.filter((req) => req.active !== 'reversal'),
  }))
  assert.deepEqual(check, { denied: [], unreleased: 0, hidden: [] })
  assert.deepEqual(errors, [])
  console.log('✓ Search, panel handoff, scope, model, date range and preserved lab draft')
} finally {
  code.resolve()
  await browser?.close()
  await server.close()
}
