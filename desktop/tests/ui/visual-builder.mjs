import assert from 'node:assert/strict'
import { chromium } from 'playwright-core'
import { installFixture } from './desktop-fixture.mjs'
import { progressiveServer } from './progressive-server.mjs'

function installBuilder() {
  const invoke = window.__TAURI_INTERNALS__.invoke
  const strategies = []
  const presets = []
  const history = []
  window.callsVisual = []
  window.snapshot = '1356789700000023'
  window.__TAURI_INTERNALS__.invoke = async (cmd, input) => {
    if (cmd === 'reversal' && input.op === 'info') {
      const sample = {
        created: '2026-12-31',
        revision: 'test',
        source: 'test',
        rows: 10,
        symbols: ['NVDA', 'MRNA'],
        quarantined: 0,
      }
      return {
        catalog: {
          market: {
            ...sample,
            days: ['2016-01-04', '2026-01-02', '2026-08-03', '2026-10-20', '2026-12-31'],
          },
          fixed: { ...sample, days: ['2026-06-01', '2026-08-03', '2026-10-20', '2026-12-31'] },
        },
        tags: {},
        state: { mode: 'base', total: 0, pending: 0 },
        progress: {},
      }
    }
    if (cmd === 'reversal' && ['rounds', 'board'].includes(input.op))
      return { rows: [], count: 0, totals: {}, size: 0, completed: 0, mode: 'base' }
    if (cmd !== 'lab') return invoke(cmd, input)
    const { op, data } = input
    window.callsVisual.push({ op, data: structuredClone(data) })
    if (op === 'channel_catalog') {
      const dynamic = data.signalSource === 'market'
      if (dynamic && location.search.includes('missing')) return { ready: false, note: '模拟字典缺失' }
      return {
        priceAdjustment: dynamic ? 'asof_raw' : 'all',
        ready: true,
        symbols: dynamic ? ['MRNA', 'NVDA', 'TSLA'] : ['MRNA', 'NVDA'],
        days: dynamic ? 4 : 149,
        rows: dynamic ? 12 : 14900,
        start: dynamic ? '2016-01-04' : '2026-06-01',
        end: '2026-12-31',
        v18: 71,
        v19: 90,
        both: 7,
        note: '研究回放',
        fingerprint: window.snapshot,
      }
    }
    if (op === 'save') {
      const s = {
        ...data,
        id: 'auto' + strategies.length,
        version: 1,
        updated: '2027-01-01',
        check: { issues: [], params: {}, imports: [] },
      }
      strategies.push(s)
      return s
    }
    if (op === 'preset') {
      const p = { ...data, id: 'plan' + presets.length }
      const s = strategies.find((s) => s.id === p.strategyId)
      if (s) s.check.params = p.config.params
      presets.push(p)
      return p
    }
    if (op === 'list') {
      const state = await invoke(cmd, input)
      return {
        ...state,
        strategies: [...strategies, ...state.strategies],
        presets,
        runs: [...history, ...state.runs],
      }
    }
    if (op === 'submit') {
      if (window.holdSubmit)
        await new Promise((resolve) => {
          window.releaseSubmit = resolve
        })
      const base = (await invoke(cmd, { op: 'list', data: {} })).runs[0]
      return data.items.map((item) => {
        const id = 'task' + history.length
        history.push({
          ...base,
          ...item,
          id,
          status: '完成',
          strategyId: item.id,
          metrics: { ...base.metrics, observations: 149, openUtilization: 0.45, utilization: 0.4 },
          manifest: { pointInTime: { calendar: true }, channels: { fingerprint: 'frozen-channels' } },
        })
        return id
      })
    }
    if (op === 'compact') return { periods: { months: {}, years: {} }, curve: { '2026-08-20': 0.01 } }
    if (op === 'result') {
      const r = await invoke(cmd, input)
      return {
        ...r,
        trades: [
          ...r.trades,
          {
            symbol: 'MRNA',
            signal: '2026-08-19',
            entryOrder: 1,
            entryDate: '2026-08-20',
            exitDate: '2026-08-20',
            entry: 60,
            exit: 62,
            qty: 20,
            entryQty: 20,
            days: 1,
            net: 40,
            ret: 2 / 60,
          },
        ],
        metrics: { ...r.metrics, openUtilization: 0.45, utilization: 0.4 },
        audit: {
          channels: {
            fingerprint: 'frozen-channels',
            days: 149,
            rows: 14900,
            symbols: 100,
            covered: 14000,
            missing: 500,
            noQuote: 400,
            scaled: 152,
            skippedOpen: 1,
            entered: 1,
            midExits: 1,
            sameDayExits: 1,
          },
          protection: { checked: 1, sameDayExits: 1, midExits: 1, timeouts: 0, conflicts: 0 },
          execution: {
            days: 149,
            fills: 2,
            openUtilization: 0.45,
            maxOpenExposure: 0.91,
            staleDays: 0,
            staleSymbols: [],
            terminalStale: 0,
            maxStaleValue: 0,
            maxCashError: 0,
            maxNavError: 0,
            maxFeeError: 0,
            checkedPrices: 2,
            checkedOpenEntries: 1,
            checkedBracketExits: 1,
          },
        },
        orders: [
          {
            id: 1,
            date: '2026-08-20',
            symbol: 'MRNA',
            kind: 'channel',
            status: '成交',
            signal: '2026-08-19',
            reason: '通道入场 1.9',
            phase: 'open',
            qty: 20,
            fill: 60,
            factors: { score: 89, model: '1.9', openingLimit: 61.99, nextMiddle: 62 },
          },
          {
            id: 2,
            date: '2026-08-20',
            symbol: 'MRNA',
            kind: 'guard',
            status: '成交',
            signal: '2026-08-19',
            reason: '触中线',
            phase: 'range',
            qty: -20,
            fill: 62,
            factors: { age: 1, mid: 62, take: 62 },
          },
          {
            id: 3,
            date: '2026-08-21',
            symbol: 'NVDA',
            kind: 'channel',
            status: '取消',
            signal: '2026-08-20',
            reason: '开盘达到中线或超过限价',
            factors: { score: 90, model: '1.8', openingLimit: 85, nextMiddle: 85.01 },
          },
        ],
      }
    }
    return invoke(cmd, input)
  }
}

const server = await progressiveServer()
let browser
try {
  browser = await chromium.launch(
    process.env.CHROME_PATH ? { executablePath: process.env.CHROME_PATH } : { channel: 'chrome' },
  )
  const page = await browser.newPage({ viewport: { width: 1280, height: 800 } })
  const errors = []
  page.setDefaultTimeout(8000)
  page.on('pageerror', (e) => errors.push(e.message))
  await page.addInitScript({
    content: [installFixture, installBuilder].map((fn) => '(' + fn.toString() + ')();').join('\n'),
  })
  await page.goto(server.resolvedUrls.local[0])
  const button = (name) => page.getByRole('button', { name, exact: true })
  const input = (name) => page.getByLabel(name, { exact: true })
  const calls = (key) =>
    page.evaluate((k) => window.callsVisual.filter((x) => x.op === k).map((x) => x.data), key)
  async function shot(name) {
    if (process.env.UI_SCREENSHOTS)
      await page.screenshot({ path: process.env.UI_SCREENSHOTS + '/' + name + '.png' })
  }
  await button('回测实验室').click()
  await page.getByText(/12 条判断/).waitFor()
  assert.equal(await button('动态美股').getAttribute('aria-pressed'), 'true')
  assert(await input('限制 Beta').isChecked())
  assert.equal(await input('Beta >').inputValue(), '2')
  assert.equal((await calls('submit')).length, 0)
  assert.deepEqual(
    (await calls('channel_catalog')).map((d) => d.signalSource),
    ['market'],
  )
  await page.getByText(/按当日原价及当时已知/).waitFor()
  await input('限制 Beta').uncheck()
  await button('原 100 股').click()
  await page.getByText(/14,900 条判断/).waitFor()
  await page.getByText(/全复权信号/).waitFor()
  assert(!(await input('限制 Beta').isChecked()))
  assert(await button('开始回测').isEnabled())
  assert.equal((await calls('save')).length, 0)
  assert.equal((await calls('submit')).length, 0)
  await shot('desk')
  await button('查看源码').click()
  await page
    .getByText(/def on_close/)
    .first()
    .waitFor()
  await page.keyboard.press('Escape')
  await page.locator('.veil').waitFor({ state: 'hidden' })
  await input('V1.8 反弹分 ≥').fill('')
  assert(await button('开始回测').isDisabled())
  await button('V1.9').click()
  assert(await button('开始回测').isEnabled())
  await button('两版共识').click()
  await input('限制 Beta').check()
  await input('Beta >').fill('2.3')
  await input('最长持有日').fill('7')
  await input('严格高于').check()
  for (const [width, height] of [
    [1440, 900],
    [1280, 800],
    [1040, 720],
    [840, 540],
    [740, 510],
  ]) {
    await page.setViewportSize({ width, height })
    await page.waitForTimeout(100)
    const overflow = await page.evaluate(() =>
      [...document.querySelectorAll('.vb,.vb-wrap,.vb-scroll,.vb-models button,.vb-foot,.vb-toolbar')]
        .filter((x) => x.scrollWidth - x.clientWidth > 2)
        .map((x) => [x.className, x.scrollWidth, x.clientWidth]),
    )
    assert.deepEqual(overflow, [])
    await shot('width-' + width)
  }
  await page.setViewportSize({ width: 1280, height: 800 })
  await input('通道方向').selectOption('range')
  assert(await button('开始回测').isDisabled())
  await input('通道方向').selectOption('down')
  await button('两版对比').click()
  await button('取消').click()
  assert.equal((await calls('save')).length, 0)
  assert.equal((await calls('submit')).length, 0)
  await button('两版对比').click()
  await button('确认运行').click()
  await page.locator('.lab-tasks').waitFor()
  const submitted = (await calls('submit'))[0]
  assert.equal(submitted.confirmed, true)
  assert.equal(submitted.items.length, 2)
  assert.equal(submitted.items[0].channelCatalog, '1356789700000023')
  assert.equal(submitted.items[0].group, submitted.items[1].group)
  assert.deepEqual(
    submitted.items.map((x) => x.config.params.source),
    ['1.8', '1.9'],
  )
  for (const { config: c } of submitted.items) {
    assert(c.signals && c.dayProtection)
    assert.equal(c.signalSource, 'watch')
    assert.deepEqual(c.symbols, ['MRNA', 'NVDA'])
    assert.equal(c.params.direction, 'down')
    assert.equal(c.maxDays, 7)
    assert.equal(c.params.skip_mid, true)
    assert.equal(c.params.take_mid, true)
    assert.equal(c.params.use_beta, true)
    assert.equal(c.params.min_beta, 2.3)
    assert.equal(c.params.strict19, true)
  }
  await button('绩效分析').click()
  await page.getByText(/不能视为独立样本外结果/).waitFor()
  await page.getByText(/次开超限跳过 1 笔/).waitFor()
  await page.locator('.results-page canvas').first().waitFor()
  await shot('result')
  await button('成交核验').click()
  await page.getByText('开盘达到中线或超过限价').waitFor()
  await shot('execution')
  await input('核验类别').selectOption('次开超限')
  assert.equal(await page.locator('.execution-audit tbody tr').count(), 1)
  assert.equal(await page.locator('.execution-audit td').filter({ hasText: 'NVDA' }).count(), 1)
  await button('清空筛选').click()
  await input('筛选核验记录').fill('mrna')
  assert.equal(await page.locator('.execution-audit tbody tr').count(), 2)
  await page.locator('.audit-link').click()
  await page.getByText('与封存清单一致').waitFor()
  await page.getByText('交易与账户复核').waitFor()
  await shot('audit')
  await button('交易明细').click()
  await page.getByPlaceholder('证券代码').fill('MRNA')
  await page.locator('.results-page td').filter({ hasText: 'MRNA' }).first().click()
  await button('复核信号图').waitFor()
  assert.match(await button('复核信号图').getAttribute('title'), /MRNA 在 2026-08-19/)
  await button('‹ 返回交易').click()
  await page.getByPlaceholder('证券代码').fill('SPY')
  await page.locator('.results-page td').filter({ hasText: 'SPY' }).first().click()
  assert.equal(await button('复核信号图').count(), 0)
  await button('多组对比').click()
  await button('最近一组 V1.8 / V1.9').click()
  await button('指标').click()
  await page.getByText(/同一份信号快照/).waitFor()
  await button('回测配置').click()
  await input('回测策略').selectOption('auto0')
  await page.getByText(/字典。调用 ctx.channel_entry/).waitFor()
  await shot('code-config')
  await input('为 on_close 提供当日信号').uncheck()
  assert(await button('开始回测').isDisabled())
  await input('为 on_close 提供当日信号').check()
  await button('采用覆盖日期与股票池').click()
  assert(await button('开始回测').isEnabled())
  await button('策略搭建').click()
  assert.equal(await input('最长持有日').inputValue(), '7')
  await button('动态美股').click()
  await page.getByText(/12 条判断/).waitFor()
  assert.equal(await input('开始日期').inputValue(), '2016-01-04')
  await page.getByText(/形态最早可从 03-30 识别/).waitFor()
  await shot('early-market')
  await input('开始日期').fill('2026-12-28')
  assert.equal(await page.getByText(/形态最早可从 03-30 识别/).count(), 0)
  await button('指定子集').click()
  await page.locator('.vb textarea').fill('TSLA GGG')
  assert(await button('开始回测').isDisabled())
  await page.locator('.vb textarea').fill('TSLA')
  await button('全库选股').click()
  await page.evaluate(() => (window.holdSubmit = true))
  await button('开始回测').click()
  await page.getByText(/确认后才封存/).waitFor()
  await button('确认运行').click()
  await page.getByText(/正在封存信号并核对行情/).waitFor()
  await shot('freezing')
  await page.evaluate(() => {
    window.holdSubmit = false
    window.releaseSubmit()
  })
  await page.locator('.lab-tasks').waitFor()
  const market = (await calls('submit'))[1].items[0].config
  assert(market.market)
  assert.deepEqual(market.symbols, [])
  assert.equal(market.signalSource, 'market')
  await button('策略搭建').click()
  await button('动量轮动').click()
  assert.equal(await input('回看交易日').inputValue(), '20')
  await button('开始回测').click()
  await button('确认运行').click()
  await page.locator('.lab-tasks').waitFor()
  const rotate = (await calls('submit'))[2].items[0].config
  assert.equal(rotate.signals, false)
  assert.equal(rotate.market, false)
  assert.equal(rotate.frequency, 'month')
  await button('策略搭建').click()
  await button('通道选股').click()
  await page.getByText(/12 条判断/).waitFor()
  await button('开始回测').click()
  await page.evaluate(() => {
    window.snapshot = 'revised'
  })
  await button('确认运行').click()
  await page.getByText(/信号版本发生变化/).waitFor()
  assert.equal((await calls('submit')).length, 3)
  await page.goto(server.resolvedUrls.local[0] + '?launch')
  await button('反转研究室').click()
  await input('截止交易日').fill('2026-10-20')
  await input('提示类型').selectOption('v19')
  await input('筛选方向').selectOption('down')
  await button('策略回测').click()
  await page.locator('.vb-stamp').waitFor()
  assert.equal(await input('开始日期').inputValue(), '2026-01-02')
  assert.equal(await input('结束日期').inputValue(), '2026-10-20')
  assert.equal(await button('动态美股').getAttribute('aria-pressed'), 'true')
  assert.equal(await button('V1.9').getAttribute('aria-pressed'), 'true')
  assert.equal(await input('通道方向').inputValue(), 'down')
  assert.equal(await input('选股时机').inputValue(), 'all')
  await input('限制 Beta').uncheck()
  await input('最长持有日').fill('9')
  await shot('monitor-route')
  await button('反转研究室').click()
  await button('买点复盘').click()
  await input('股票池').selectOption('fixed')
  await input('截止交易日').fill('2026-10-20')
  await input('开始交易日').fill('2026-08-03')
  await input('提示类型').selectOption('consensus')
  await input('筛选方向').selectOption('up')
  await button('策略回测').click()
  await page.getByText(/14,900 条判断/).waitFor()
  assert.equal(await input('开始日期').inputValue(), '2026-08-03')
  assert.equal(await input('结束日期').inputValue(), '2026-10-20')
  assert.equal(await button('原 100 股').getAttribute('aria-pressed'), 'true')
  assert.equal(await button('两版共识').getAttribute('aria-pressed'), 'true')
  assert.equal(await input('通道方向').inputValue(), 'up')
  assert.equal(await input('选股时机').inputValue(), 'first')
  assert.equal(await input('最长持有日').inputValue(), '9')
  assert(!(await input('限制 Beta').isChecked()))
  assert.equal((await calls('submit')).length, 0)
  await shot('rounds-route')
  await button('保存预设').click()
  await button('确定').click()
  await page.getByText(/已保存「两版共识/).waitFor()
  await input('限制 Beta').check()
  await input('最长持有日').fill('21')
  await button('动态美股').click()
  await input('读取搭建预设').selectOption('plan0')
  await page.getByText(/14,900 条判断/).waitFor()
  assert.equal(await input('开始日期').inputValue(), '2026-08-03')
  assert.equal(await input('最长持有日').inputValue(), '9')
  assert(!(await input('限制 Beta').isChecked()))
  assert.equal((await calls('submit')).length, 0)
  await button('反转研究室').click()
  await button('买点复盘').click()
  await input('提示类型').selectOption('split')
  await input('筛选方向').selectOption('down')
  await input('搜索股票').fill('RNA')
  await button('策略回测').click()
  await page.getByText(/来自买点复盘/).waitFor()
  assert.equal(await input('选股时机').inputValue(), 'splitFirst')
  assert.equal(await input('通道方向').inputValue(), 'down')
  assert.equal(await page.locator('.vb textarea').inputValue(), 'MRNA')
  assert(await button('两版对比').isDisabled())
  await button('开始回测').click()
  await page.getByText(/下行通道 · 单一首发/).waitFor()
  await button('取消').click()
  await button('反转研究室').click()
  await button('市场监测').click()
  await input('提示类型').selectOption('strict')
  await button('策略回测').click()
  await page.getByText(/来自市场监测/).waitFor()
  assert.equal(await button('V1.9').getAttribute('aria-pressed'), 'true')
  assert.equal(await input('选股时机').inputValue(), 'all')
  assert.equal(await input('通道方向').inputValue(), 'all')
  assert(await input('严格高于').isChecked())
  assert.equal(await input('形态分 >').inputValue(), '80')
  assert.equal(await input('买点分 >').inputValue(), '80')
  assert.equal(await page.locator('.vb textarea').count(), 0)
  await shot('strict-route')
  await button('反转研究室').click()
  await input('提示类型').selectOption('lost')
  await button('策略回测').click()
  await page.getByText(/通道变化与个人偏好仅供观察/).waitFor()
  assert.equal((await calls('submit')).length, 0)
  await page.goto(server.resolvedUrls.local[0] + '?missing')
  await button('回测实验室').click()
  await page.getByText(/动态字典暂不可用/).waitFor()
  await page.getByText(/14,900 条判断/).waitFor()
  assert.equal(await button('原 100 股').getAttribute('aria-pressed'), 'true')
  assert(await input('限制 Beta').isChecked())
  assert.equal((await calls('submit')).length, 0)
  await button('反转研究室').click()
  await input('提示类型').selectOption('v18')
  await button('策略回测').click()
  await page.getByRole('alert').filter({ hasText: '模拟字典缺失' }).waitFor()
  assert.equal(await button('动态美股').getAttribute('aria-pressed'), 'true')
  assert(await button('开始回测').isDisabled())
  assert.equal((await calls('submit')).length, 0)
  assert.deepEqual(errors, [])
  console.log(
    '✓ Strategy builder, approval, two-template run, scope, channel filters, rotation, snapshot pinning',
  )
} finally {
  await browser?.close()
  await server.close()
}
