import assert from 'node:assert/strict'
import { chromium } from 'playwright-core'
import { progressiveServer } from './progressive-server.mjs'
import { installFixture } from './desktop-fixture.mjs'

// Hold individual WebView requests until the test has verified what can already be used.
function delayLab() {
  const invoke = window.__TAURI_INTERNALS__.invoke
  const books = [
    { id: 'a', name: '组合甲', capital: 100 },
    { id: 'b', name: '组合乙', capital: 200 },
  ]
  const gates = {}
  window.hold = (key) => {
    gates[key] = Promise.withResolvers()
  }
  window.release = (key, error) => {
    const gate = gates[key]
    delete gates[key]
    gate.resolve(error)
  }
  window.labRequests = []
  window.version = 1
  window.__TAURI_INTERNALS__.invoke = async (cmd, input) => {
    if (cmd !== 'lab') return invoke(cmd, input)
    const { op, data } = input
    const key = [op, data.action, data.id].filter(Boolean).join('/')
    window.labRequests.push(key)
    if (gates[key]) {
      const error = await gates[key].promise
      if (error) throw Error(error)
    }
    if (op === 'list') {
      const db = structuredClone(await invoke(cmd, input))
      const s = db.strategies[0]
      s.version = window.version
      if (s.version === 2) s.check.params = { span: 33 }
      db.presets = [
        {
          id: 'preset',
          name: '样本',
          strategyId: 'ma',
          config: { ...db.runs[0].config, capital: 34000 },
        },
      ]
      db.runs.push({
        ...db.runs[0],
        id: 'sim2',
        name: '第二次运行',
        metrics: { total: 0.37 },
        manifest: { pointInTime: { warning: '第二次审计提示' } },
      })
      db.runs.push({ ...db.runs[0], id: 'sim3', name: '第三次运行' })
      db.portfolios = books
      return db
    }
    if (op === 'import')
      return {
        name: '导入的草稿',
        project: { 'main.py': '# imported' },
        check: { issues: [], imports: [], params: {} },
      }
    if (op === 'check') return { issues: [], params: {}, imports: [] }
    if (op === 'snapshot') return { 'main.py': '# ' + data.id }
    if (op === 'compact')
      return {
        curve: { '2026-01-01': 0.25 },
        periods: { years: { 2026: 0.25 }, months: { '2026-01': 0.25 } },
      }
    if (op === 'paper') {
      if (data.action === 'list') return window.updatedBooks ? [books[1]] : books
      return { ...books.find((b) => b.id === data.id), risk: { ok: true } }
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
  page.setDefaultTimeout(10000)
  const errors = []
  page.on('pageerror', (e) => errors.push(e.message))
  page.on('console', (msg) => {
    if (msg.type() === 'error') errors.push(msg.text())
  })
  await page.addInitScript({
    content: [installFixture, delayLab].map((fn) => '(' + fn.toString() + ')();').join('\n'),
  })
  const hold = (...keys) => page.evaluate((keys) => keys.forEach(window.hold), keys)
  const release = (key, error) => page.evaluate(([k, e]) => window.release(k, e), [key, error])
  const requested = (key, n = 1) =>
    page.waitForFunction(([k, n]) => window.labRequests.filter((x) => x === k).length >= n, [key, n])
  const jump = async (text) => {
    await page.keyboard.press('Meta+k')
    const field = page.getByRole('dialog').getByLabel('搜索代码或功能')
    await field.fill(text)
    await field.press('Enter')
    await page.locator('.veil').waitFor({ state: 'hidden' })
  }
  const button = (name) => page.getByRole('button', { name, exact: true })
  const nav = (name) => page.locator('.lab-nav').getByRole('button', { name, exact: true }).click()
  const lab = page.locator('.lab-content')
  const visible = (text) => lab.getByText(text).first().waitFor()
  const code = Promise.withResolvers()
  const chart = Promise.withResolvers()
  await page.route(/\/Code(?:\.tsx|-[\w-]+\.js)(?:\?.*)?$/, async (route) => {
    await code.promise
    await route.continue()
  })
  await page.route(/\/EChart(?:\.tsx|-[\w-]+\.js)(?:\?.*)?$/, async (route) => {
    await chart.promise
    await route.continue()
  })
  await page.goto(server.resolvedUrls.local[0])
  await hold('init', 'list', 'paper/snapshot/a')
  await button('回测实验室').click()
  await requested('init')
  await visible('正在初始化本地回测引擎')
  await nav('任务记录')
  await lab.getByLabel('搜索任务').fill('模拟任务')
  assert.equal(await lab.getByText('尚无回测任务').count(), 0)
  await nav('纸面组合')
  assert.equal(
    await page.evaluate(
      () => window.labRequests.includes('list') || window.labRequests.includes('paper/list'),
    ),
    false,
  )
  await release('init')
  await requested('list')
  await requested('paper/snapshot/a')
  await visible('正在读取组合快照')
  await lab.getByText('组合乙').click()
  await visible('200.00')
  await release('paper/snapshot/a', '旧组合失败')
  await nav('策略库')
  await button('新建策略').click()
  await button('确定').click()
  const title = lab.getByLabel('策略名称')
  await title.fill('等待期间的新草稿')
  assert(await button('保存').isDisabled())
  assert(await button('配置回测').isDisabled())
  await nav('回测配置')
  await visible('引擎默认值')
  await visible('100,000.00 USD')
  if (process.env.UI_SCREENSHOTS)
    await page.screenshot({ path: process.env.UI_SCREENSHOTS + '/lab-defaults.png' })
  assert.equal(await button('开始回测').count(), 0)
  await release('list', '列表不可用')
  await visible('列表不可用')
  await button('重试').click()
  const capital = lab.getByLabel('初始资金 · USD')
  assert.equal(await capital.inputValue(), '34000')
  assert.equal(await page.evaluate(() => window.labRequests.filter((k) => k === 'init').length), 1)
  await capital.fill('80000')
  await nav('参数实验')
  const axis = lab.locator('input[name=x]')
  await axis.fill('8, 17')
  await nav('策略库')
  await visible('正在载入编辑器')
  assert.equal(await title.inputValue(), '等待期间的新草稿')
  assert(await button('保存').isEnabled())
  await lab.getByText('双均线交叉', { exact: true }).click()
  await button('确定').click()
  await visible('# Example')
  await title.fill('未保存的策略')
  await nav('任务记录')
  await visible('第二次运行')
  await nav('参数实验')
  assert.equal(await axis.inputValue(), '8, 17')
  await nav('回测配置')
  assert.equal(await capital.inputValue(), '80000')
  await page.evaluate(() => {
    window.version = 2
    window.dispatchEvent(new Event('research-strategy'))
  })
  assert.equal(await lab.getByLabel('span', { exact: true }).inputValue(), '33')
  await nav('策略库')
  assert.equal(await title.inputValue(), '未保存的策略')
  code.resolve()
  await lab.locator('.cm-content').waitFor()
  console.log('✓ Lab init order, defaults, independent portfolio, retry, version and draft preservation')

  await hold('result/sim1', 'manifest/sim1', 'snapshot/sim1', 'result/sim2')
  await nav('绩效分析')
  await requested('result/sim1')
  await requested('manifest/sim1')
  await visible('20.00%')
  await button('指标').click()
  await visible('120,000.00')
  await button('风险报告').click()
  await visible('16.60%')
  await lab.locator('.audit-link').click()
  await visible('回测依据')
  await visible('正在读取审计清单')
  await release('manifest/sim1')
  await visible('清单附件')
  await lab.getByLabel('更多记录').selectOption('源码快照')
  await requested('snapshot/sim1')
  await visible('正在读取源码快照')
  await nav('任务记录')
  await lab.locator('tr').filter({ hasText: '第二次运行' }).getByText('查看结果').click()
  await requested('result/sim2')
  await visible('37.00%')
  await release('result/sim1', '旧结果失败')
  await release('snapshot/sim1', '旧快照失败')
  await visible('第二次审计提示')
  await release('result/sim2', '明细不可用')
  await visible('明细不可用')
  await visible('37.00%')
  await button('重试').click()
  await visible('正在绘制图表')
  await lab.locator('.audit-link').click()
  await visible('实际样本')
  await lab.getByLabel('分析图表').selectOption('净值与回撤')
  chart.resolve()
  await lab.locator('.lab-plot canvas').first().waitFor()
  assert.equal(await lab.locator('.banner').count(), 0)
  assert.equal(await page.evaluate(() => window.labRequests.includes('manifest/sim2')), false)
  await jump('交易明细')
  await lab.locator('tbody tr').filter({ hasText: '2026-12-21' }).first().click()
  await lab.locator('.review canvas').first().waitFor()
  await button('‹ 返回交易').click()
  await jump('审计')
  await visible('回测依据')
  await button('指标').click()
  await jump('审计')
  await visible('实际样本')
  console.log('✓ Independent metrics, risk, manifest, snapshot, chart, retries and stale failures')

  await hold('compact/sim1')
  await nav('多组对比')
  await lab.getByRole('checkbox', { name: /测试策略/ }).check()
  assert.equal(await page.evaluate(() => window.labRequests.includes('compact/sim1')), false)
  await lab.getByRole('checkbox', { name: /第二次运行/ }).check()
  await requested('compact/sim2')
  await lab.locator('.lab-plot canvas').first().waitFor()
  await button('年收益').click()
  await visible('25.00%')
  await release('compact/sim1', '对比数据不可用')
  await visible('对比数据不可用')
  await visible('25.00%')
  await button('重试').click()
  await lab.getByText('25.00%').nth(1).waitFor()
  await button('指标').click()
  await lab.getByRole('checkbox', { name: /第三次运行/ }).check()
  await button('参数').click()
  await lab.getByText('digest').waitFor()
  assert.equal(await page.evaluate(() => window.labRequests.includes('compact/sim3')), false)
  await button('月收益').click()
  await requested('compact/sim3')
  console.log('✓ Comparison reads publish separately, skip unused reports and retry the failed run')

  await page.reload()
  await hold('list', 'paper/list', 'import')
  await button('回测实验室').click()
  await nav('策略库')
  await button('导入 .py').click()
  await requested('import')
  await nav('纸面组合')
  await requested('paper/list')
  await release('list')
  await visible('100.00')
  await release('paper/list', '旧列表失败')
  await page.evaluate(() => {
    window.updatedBooks = true
  })
  await lab.getByRole('button', { name: '刷新' }).click()
  await lab.getByText('组合甲').waitFor({ state: 'hidden' })
  await page.evaluate(() => {
    window.version = 2
    window.dispatchEvent(new Event('research-strategy'))
  })
  await requested('list', 2)
  await lab.locator('.lab-editor .lib').getByText('v2').waitFor({ state: 'attached' })
  assert.equal(await lab.getByText('组合甲').count(), 0)
  assert.equal(await lab.locator('.banner').count(), 0)
  await nav('策略库')
  await release('import')
  await visible('仅静态检查')
  assert.equal(await title.inputValue(), '导入的草稿')
  assert(await button('保存').isEnabled())

  await page.reload()
  await hold('list', 'paper/list')
  await button('回测实验室').click()
  await nav('纸面组合')
  await requested('paper/list')
  await release('paper/list', '独立列表失败')
  await visible('独立列表失败')
  await release('list')
  await visible('100.00')
  assert.equal(await lab.locator('.banner').count(), 0)
  assert.deepEqual(errors, [])
  console.log(
    '✓ Late native import, library fallback for slow and failed portfolio lists, refresh precedence',
  )
} finally {
  await browser?.close()
  await server.close()
}
