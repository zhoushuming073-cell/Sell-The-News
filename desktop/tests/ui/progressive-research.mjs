import assert from 'node:assert/strict'
import { chromium } from 'playwright-core'
import { progressiveServer } from './progressive-server.mjs'
import { installFixture } from './desktop-fixture.mjs'
import { installDesk, installAgent, installReports } from './research-fixture.mjs'
import { installIntegrated } from './quant-fixture.mjs'

// Suspend responses explicitly, so a passing assertion proves ordering independently
// of the host's speed. Only the in-memory desktop fixture ever receives a command.
function suspendRequests() {
  const invoke = window.__TAURI_INTERNALS__.invoke
  const gates = (window.gates = {})
  window.hold = (key) => {
    const gate = (gates[key] = { count: 0 })
    gate.promise = new Promise((resolve) => {
      gate.release = resolve
    })
  }
  window.__TAURI_INTERNALS__.invoke = async (command, input = {}) => {
    const { op, data: d = {} } = input
    if (command !== 'research') return invoke(command, input)
    const key = op === 'integrated' ? [d.op, d.action].filter(Boolean).join('.') : op
    const gate = gates[key + ':' + (d.symbol || d.via)] || gates[key]
    if (gate) {
      gate.count++
      const failure = await gate.promise
      if (failure) throw Error(failure)
    }
    const result = await invoke(command, input)
    if (op === 'feed') {
      result.items = [
        { ...result.items[0], headline: undefined, title: '筛选结果 ' + (d.via || '全部') },
      ]
    }
    if (op === 'earnings') {
      result.name = d.symbol + ' 财报公司'
      if (d.refresh) result.fetched++
    }
    if (key === 'desk.status' && window.breakRuntime) {
      Object.defineProperty(result, 'models', {
        get() {
          throw Error('模拟运行中心渲染异常')
        },
      })
    }
    if (key === 'desk.brief') {
      result.slot = d.slot || '实时'
      result.archive = [{ slot: '前一交易日' }]
      result.flags[0].flags = [result.slot + '风险']
    }
    return result
  }
}
const server = await progressiveServer()
let browser
try {
  browser = await chromium.launch(
    process.env.CHROME_PATH ? { executablePath: process.env.CHROME_PATH } : { channel: 'chrome' },
  )
  const page = await browser.newPage({ viewport: { width: 1120, height: 760 } })
  page.setDefaultTimeout(6500)
  const errors = []
  page.on('pageerror', (e) => {
    errors.push(e.message)
    console.error(e)
  })
  page.on('console', (e) => {
    if (e.type() === 'error' && !e.text().includes('模拟运行中心渲染异常')) {
      errors.push(e.text())
      console.error(e.text())
    }
  })
  const preload = [
    installFixture,
    installDesk,
    installAgent,
    installIntegrated,
    installReports,
    suspendRequests,
  ]
  await page.addInitScript({ content: preload.map((f) => '(' + f.toString() + ')();').join('\n') })
  const hold = (...keys) => page.evaluate((names) => names.forEach(window.hold), keys)
  const waiting = (key) => page.waitForFunction((name) => window.gates[name]?.count > 0, key)
  const release = async (key, failure) => {
    await waiting(key)
    await page.evaluate(
      ([name, error]) => {
        window.gates[name].release(error)
        delete window.gates[name]
      },
      [key, failure],
    )
  }
  const current = page.locator('.rs-content > [data-section]:visible')
  const button = (name) => current.getByRole('button', { name, exact: true })
  const tab = (name) => page.locator('.rs-pages').getByRole('button', { name, exact: true }).click()
  const jump = async (text) => {
    await page.keyboard.press('Meta+k')
    const query = page.getByRole('dialog').getByLabel('搜索代码或功能')
    await query.fill(text)
    await query.press('Enter')
    await page.locator('.veil').waitFor({ state: 'hidden' })
    await page.locator('.rs-pages [aria-pressed=true]').filter({ hasText: text }).waitFor()
  }
  await page.goto(server.resolvedUrls.local[0])
  await page.locator('.watch-row small').first().waitFor()
  await hold('agent.board')
  await jump('自选总览')
  await waiting('agent.board')
  if (process.env.UI_SCREENSHOTS)
    await page.screenshot({ path: process.env.UI_SCREENSHOTS + '/research-pending.png' })
  await current.getByLabel('筛选代码').fill('AAP')
  assert.equal(await current.locator('tbody tr').count(), 1)
  await button('AAPL').click()
  await current.getByLabel('公司研究笔记').waitFor()
  assert.match(await current.innerText(), /权重 —/)
  await current.getByLabel('公司研究笔记').fill('保留草稿')
  await tab('预测复盘')
  await current.locator('.rv-kpis').waitFor()
  await tab('波段研究')
  await current.locator('.rv-grid').first().waitFor()
  await release('agent.board', '模拟总览超时')
  await current
    .getByRole('alert')
    .getByText(/模拟总览超时/)
    .waitFor()
  await current.locator('.rv-grid').first().waitFor()
  await tab('个股评分')
  assert.equal(await current.getByLabel('公司研究笔记').inputValue(), '保留草稿')
  await button('重试').click()
  await current.getByText('权重 20%').first().waitFor()
  await hold('agent.detail:MSFT')
  await current.getByLabel('选择研究公司').selectOption('MSFT')
  await waiting('agent.detail:MSFT')
  await current.getByText(/自选总览 · /).waitFor()
  assert.equal(await current.getByLabel('公司研究笔记').count(), 0)
  await current.getByLabel('选择研究公司').selectOption('NVDA')
  await current.getByLabel('公司研究笔记').waitFor()
  await release('agent.detail:MSFT')
  assert.equal(await current.getByLabel('公司研究笔记').inputValue(), 'NVDA 已保存笔记')
  console.log('✓ tracking files, board fallback, independent review and swing reads, drafts')

  await current.getByLabel('公司研究笔记').fill('NVDA 草稿')
  await jump('实时新闻')
  await hold('agent.detail:NVDA')
  await jump('个股评分')
  await waiting('agent.detail:NVDA')
  assert.equal(await current.getByLabel('公司研究笔记').inputValue(), 'NVDA 草稿')
  await current.locator('.ag-factor:visible').first().waitFor()
  await release('agent.detail:NVDA')

  await hold('desk.study')
  await jump('事件复盘')
  await waiting('desk.study')
  await current.getByLabel('复盘内容').selectOption('历史与回测')
  await current.getByText(/冻结第一份时点特征/).waitFor()
  await release('desk.study', '事件复盘单独失败')
  await current.getByLabel('复盘内容').selectOption('事件研究')
  await current
    .getByRole('alert')
    .getByText(/事件复盘单独失败/)
    .waitFor()

  await hold('desk.overview', 'desk.assignments')
  await jump('研究问答')
  await waiting('desk.overview')
  await waiting('desk.assignments')
  const question = current.getByLabel('向本地研究员提问')
  await question.fill('研究草稿')
  assert(await button('开始研究').isDisabled())
  await release('desk.assignments')
  await current.locator('.dk-qa-actions button.primary:enabled').waitFor()
  await release('desk.overview', '档案读取异常')
  await current.getByText(/档案读取异常/).waitFor()
  assert.equal(await question.inputValue(), '研究草稿')
  await hold('desk.chatHistory')
  await tab('对话 Agent')
  await waiting('desk.chatHistory')
  await current.locator('.ca-intro button').first().click()
  const chat = current.getByLabel('给对话 Agent 发送任务')
  assert.match(await chat.inputValue(), /自选新闻/)
  await release('desk.chatHistory')
  await current.locator('.ca-settings:enabled').waitFor()
  assert.match(await chat.inputValue(), /自选新闻/)
  await tab('研究问答')
  assert.equal(await question.inputValue(), '研究草稿')
  await tab('对话 Agent')
  assert.match(await chat.inputValue(), /自选新闻/)
  console.log('✓ independent history, model assignment, evidence and chat input')

  await hold('feed')
  await jump('实时新闻')
  await waiting('feed')
  await button('采集状态').click()
  await button('任务分配').waitFor()
  await release('feed')
  await current.getByText('筛选结果 全部').waitFor()
  await hold('feed:SEC')
  await current.getByLabel('新闻渠道').selectOption('SEC')
  await waiting('feed:SEC')
  assert.equal(await current.locator('.nw-title').count(), 0)
  await current.getByLabel('新闻渠道').selectOption('BIS')
  await current.getByText('筛选结果 BIS').waitFor()
  await release('feed:SEC')
  assert.equal(await current.getByText('筛选结果 SEC').count(), 0)

  await hold('wire')
  await tab('事件时间线')
  await waiting('wire')
  await current.locator('.ix-title').first().waitFor()
  assert(await button('刷新事件时间线').isEnabled())
  await release('wire', '来源单独失败')
  await current.getByText(/来源单独失败/).waitFor()
  await current.locator('.ix-title').first().waitFor()
  await hold('news_intel.timeline')
  await button('显示更多').click()
  await waiting('news_intel.timeline')
  await current.locator('.ix-title').first().waitFor()
  await release('news_intel.timeline')
  await tab('市场简报')
  await current.getByText('实时风险').waitFor()
  await hold('desk.brief')
  await current.getByLabel('历史简报').selectOption('前一交易日')
  await waiting('desk.brief')
  assert.equal(await current.getByText('实时风险').count(), 0)
  assert.equal(await current.getByLabel('历史简报').inputValue(), '前一交易日')
  await release('desk.brief')
  await current.getByText('前一交易日风险').waitFor()
  console.log('✓ filtered news, independent source health, expanded timelines and dated briefings')

  await hold('earnings')
  await jump('企业财报')
  await waiting('earnings')
  await button('新闻与关系').click()
  await current.locator('.er-story').waitFor()
  await button('AI 解读').click()
  await current.getByText('其他财报解读').waitFor()
  await button('新闻与关系').click()
  await release('earnings')
  await current.locator('.er-company h3').waitFor()
  assert.equal(await button('新闻与关系').getAttribute('aria-pressed'), 'true')
  await button('业绩概览').click()
  await current.getByLabel('指标报告期').selectOption('2')
  await hold('earnings')
  await button('刷新财报').click()
  await waiting('earnings')
  assert.equal(await current.getByLabel('指标报告期').inputValue(), '2')
  await release('earnings')
  await current.locator('.er-progress:visible').waitFor({ state: 'hidden' })
  assert.equal(await current.getByLabel('指标报告期').inputValue(), '2')
  await hold('earnings:AAPL')
  await current.getByLabel('公司代码').fill('AAPL')
  await button('查询 SEC').click()
  await waiting('earnings:AAPL')
  assert.equal(await current.locator('.er-company h3').count(), 0)
  await current.getByLabel('公司代码').fill('MSFT')
  await button('查询 SEC').click()
  await current.getByText('MSFT 财报公司').waitFor()
  await release('earnings:AAPL')
  assert.equal(await current.locator('.er-company h3').innerText(), 'MSFT 财报公司')
  console.log('✓ earnings navigation and local context precede SEC data, report period survives refresh')

  const moduleGate = Promise.withResolvers()
  const industryModule = /\/Industry(?:\.tsx|-[\w-]+\.js)(?:\?.*)?$/
  let moduleRequested = false
  await page.route(industryModule, async (route) => {
    moduleRequested = true
    await moduleGate.promise
    await route.continue()
  })
  await hold('industry.read')
  await tab('同行与产业链')
  await current.getByLabel('研究代码').waitFor()
  await current.locator('.rw-evidence>summary').click()
  await button('修订').waitFor()
  assert.equal(await current.getByText('行业比较与传导').count(), 0)
  assert(moduleRequested, 'Expected a deferred Industry module')
  moduleGate.resolve()
  await waiting('industry.read')
  await release('industry.read', '模拟行业单独失败')
  await current.getByText(/模拟行业单独失败/).waitFor()
  await button('修订').waitFor()
  await button('读取已存池').click()
  await current.locator('.rw-cards').waitFor()
  await hold('industry.read')
  await button('历史时点').click()
  await current.getByLabel('研究时点（美东）').fill('2025-02-04T09:15')
  await button('应用').click()
  await waiting('industry.read')
  assert.equal(await current.locator('.rw-cards').count(), 0)
  await release('industry.read')
  await current.locator('.rw-cards').waitFor()
  assert(await button('保存比较池').isDisabled())
  await jump('盘前情绪')
  await current.locator('.rw-cards').waitFor()
  const dated = await current.locator('.rw-body .rw-line small').first().innerText()
  assert.match(dated, /纽约/)
  await hold('regime')
  await button('刷新快照').click()
  await waiting('regime')
  assert.equal(await current.locator('.rw-body .rw-line small').first().innerText(), dated)
  await release('regime', '刷新失败')
  await current.getByText(/显示上次盘前快照/).waitFor()
  assert.equal(await current.locator('.rw-cards').count(), 1)
  console.log('✓ lazy tool body, supply and industry isolation, ET cutoff and dated snapshot fallback')
  await hold('graph:MSFT')
  await jump('企业关系')
  await waiting('graph:MSFT')
  await current.getByLabel('中心公司').fill('AAPL')
  assert(await button('维护关系').isDisabled())
  await button('查询关系').click()
  await current.getByText('AAPL · 关系网络').waitFor()
  await release('graph:MSFT')
  assert.equal(await current.getByLabel('中心公司').inputValue(), 'AAPL')
  await jump('因子选股')
  await button('训练并排名').click()
  const saveRank = button('存为 LEAN 策略与预设')
  await saveRank.waitFor()
  await hold('rank')
  await button('训练并排名').click()
  await waiting('rank')
  assert(await saveRank.isDisabled())
  await current.getByText('2026-12-30 · 5 日预测').waitFor()
  await release('rank', '模拟训练失败')
  await current.getByText('模拟训练失败').waitFor()
  assert(await saveRank.isDisabled())
  await current.getByLabel('预测周期').selectOption('20')
  assert.equal(await saveRank.count(), 0)
  assert.equal(await current.getByText('模拟训练失败').count(), 0)
  console.log('✓ superseded company graph and guarded ranking export')
  await page.evaluate(() => {
    window.breakRuntime = true
  })
  await jump('运行中心')
  await current.locator('.rs-report-failed').waitFor()
  await tab('任务分配')
  await current.locator('.dk-header').waitFor()
  assert.equal(await current.locator('.rs-report-failed').count(), 0)
  console.log('✓ a failed report does not block its sibling in the same pane')
  assert.deepEqual(errors, [])
} finally {
  await browser?.close()
  await server?.close()
}
