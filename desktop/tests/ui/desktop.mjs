import assert from 'node:assert/strict'
import fs from 'node:fs/promises'
import path from 'node:path'
import { chromium } from 'playwright-core'
import { createServer, preview } from 'vite'
import { verifyResearch } from './research.mjs'
import { installFixture } from './desktop-fixture.mjs'
import { installDesk, installAgent, installReports } from './research-fixture.mjs'
import { installIntegrated } from './quant-fixture.mjs'
import { mockEnvironment } from './macro-environment-fixture.mjs'
import { mockEarnings } from './macro-earnings-fixture.mjs'
import { mockMarkets } from './macro-markets-fixture.mjs'

const out = process.env.UI_SCREENSHOTS
if (out) await fs.mkdir(out, { recursive: true })
const production = process.env.UI_PRODUCTION === '1'
const server = production
  ? await preview({ preview: { host: '127.0.0.1', port: 0 }, logLevel: 'error' })
  : await createServer({
      server: { host: '127.0.0.1', port: 0, hmr: false },
      logLevel: 'error',
    })
let browser
try {
  if (!production) await server.listen()
  browser = await chromium.launch(
    process.env.CHROME_PATH ? { executablePath: process.env.CHROME_PATH } : { channel: 'chrome' },
  )
  const page = await browser.newPage({ viewport: { width: 1280, height: 800 } })
  page.setDefaultTimeout(5000)
  const errors = []
  const requests = []
  page.on('request', (r) => requests.push(r.url()))
  page.on('pageerror', (e) => {
    errors.push(e.message)
    console.warn(e.stack?.slice(0, 460))
  })
  page.on('console', (e) => {
    if (e.type() === 'error') {
      errors.push(e.text().slice(0, 240))
      console.warn(errors.at(-1))
    }
  })
  // One preload preserves order between the WebView backend and the research adapters.
  const preload = [installFixture, installDesk, installAgent, installReports, installIntegrated]
  const models = [mockMarkets, mockEarnings, mockEnvironment]
    .map((fn) => 'window.' + fn.name + ' = ' + fn.toString() + ';')
    .join('\n')
  await page.addInitScript({
    content: models + preload.map((fn) => '(' + fn.toString() + ')();').join('\n'),
  })
  const button = (name) => page.getByRole('button', { name, exact: true })
  const press = (k) => page.keyboard.press(k)
  async function noAnnotationTools() {
    const chart = page.locator('.price-chart:visible')
    assert.equal(await chart.count(), 1)
    assert.equal(
      await chart.getByText(/^(重置|重置缩放|划线|强度|买入标记|自动通道|清除自动|保存|清除)$/).count(),
      0,
    )
    assert.equal(
      await chart
        .locator('.reset,.annotation-tools,.annotation-hint,[aria-label="形态标注工具"]')
        .count(),
      0,
    )
    assert.equal(await chart.getByRole('spinbutton').count(), 0)
  }
  const check = async (name, selector, full = true) => {
    await page.locator(selector).first().waitFor({ state: 'visible' })
    for (const [width, height] of full
      ? [
          [1440, 900],
          [1024, 665],
          [840, 540],
          [1280, 800],
        ]
      : [[1280, 800]]) {
      await page.setViewportSize({ width, height })
      await page.evaluate(
        () =>
          new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => resolve()))),
      )
      if (out)
        await page.screenshot({
          path: path.join(out, name + '-' + width + '.png'),
          animations: 'disabled',
        })
      const problems = await page.evaluate(() => {
        const selectors = [
          '.app-bar',
          '.workspace-surface:not([hidden])',
          '.market-groups',
          '.headline',
          '.period-controls',
          '.watch',
          '.rs-layout',
          '.rs-scroll',
          '.rs-rail',
          '.lab',
          '.lab-body',
          '.lab-content',
          '.rvtabs',
          '.reversal-studio',
          '.rs-main',
          '.rs-pages',
          '.rs-content',
          '.mc',
          '.mc-evidence',
          '.mc-toolbar',
          '.mc-summary',
          '.mc-tape',
          '.mc-tape button',
          '.rw-filter',
          '.dk-header',
          '.ca-compose',
          '.modal',
        ]
        const present = selectors
          .flatMap((s) => Array.from(document.querySelectorAll(s)))
          .filter((el) => el.clientWidth)
        return present.flatMap((el) => {
          const rect = el.getBoundingClientRect()
          return rect.left < -1 || rect.right > innerWidth + 1 || el.scrollWidth > el.clientWidth + 1
            ? [[el.className, el.clientWidth, el.scrollWidth, rect.right]]
            : []
        })
      })
      assert.deepEqual(
        problems,
        [],
        name + ' @ ' + width + ' horizontal overflow ' + JSON.stringify(problems),
      )
      assert.equal(await page.locator('.surface-error:visible,.rs-report-failed:visible').count(), 0)
      assert.equal(await page.locator('.app-bar nav [aria-current]').count(), 1)
      if (await page.locator('.rs-rail:visible').count()) {
        assert.equal(await page.locator('.rs-rail [aria-current]').count(), 1, name)
        assert.equal(await page.locator('.rs-pages [aria-pressed=true]').count(), 1, name)
        assert.equal(await page.locator('.rs-content > [data-section]:visible').count(), 1, name)
      }
    }
    console.log('✓', name)
  }
  const jump = async (query) => {
    await press('Meta+k')
    const field = page.getByRole('dialog').getByLabel('搜索代码或功能')
    await field.fill(query)
    await field.press('Enter')
    await page.locator('.veil').waitFor({ state: 'hidden' })
  }
  await page.goto(server.resolvedUrls.local[0])
  await check('market', '.watch-row small')
  assert(
    !requests.some((url) => /EChart|chart-renderer|ChatAgent|\/News-|\/Editor-/.test(url)),
    'market loaded offscreen features',
  )
  await noAnnotationTools()
  for (const key of ['b', 'l', 'Shift']) await press(key)
  await page.locator('.price-chart .host').click({ modifiers: ['Shift'], position: { x: 120, y: 100 } })
  await noAnnotationTools()
  await page.locator('.averages button').first().click()
  assert.equal(await page.locator('.averages button').first().getAttribute('aria-pressed'), 'false')
  await button('折叠行情分组').click()
  await button('展开行情分组').click()
  await button('热度100').click()
  await check('hot', '.hot100-group-row')
  assert.equal(await page.locator('.hot100-group-row').first().locator('b').innerText(), '—')
  const ranks = page.locator('.hot100-group-row .hot100-group-name em')
  assert.deepEqual(
    await ranks.allTextContents(),
    Array.from({ length: 100 }, (_, i) => String(i + 1)),
  )
  await ranks.last().scrollIntoViewIfNeeded()
  assert(
    await ranks.last().evaluate((el) => {
      const list = el.closest('.hot100-group-list').getBoundingClientRect()
      const rank = el.getBoundingClientRect()
      return rank.top >= list.top && rank.bottom <= list.bottom
    }),
  )
  await button('历史回放').click()
  await page.locator('.modal input').fill('2026-11-25')
  await button('开始回放').click()
  await check('replay', '.replay-list-note')
  assert.equal(await page.locator('.hot100-group-list:visible').count(), 0)
  await press('ArrowRight')
  await page.getByText('2026-11-26', { exact: true }).first().waitFor()
  await button('查看自选历史行情').click()
  assert.equal(await page.locator('.watch-row small').count(), 0)
  await button('退出回放').click()
  await page.locator('.watch-row small').first().waitFor()
  await page.locator('.price-chart .host').click({ button: 'right', position: { x: 150, y: 110 } })
  await button('退出回放').click()
  await page.getByLabel('分钟周期').selectOption('m5')
  await check('minute', '.minute-chart .micro')
  await noAnnotationTools()
  await press('Meta+k')
  const search = page.getByRole('dialog').getByLabel('搜索代码或功能')
  for (const [word, expected] of [
    ['news', '实时新闻'],
    ['chat', '对话 Agent'],
    ['hot100', '热度100'],
    ['ollama', '运行中心'],
  ]) {
    await search.fill(word)
    assert((await page.locator('.results .focus').innerText()).includes(expected), word)
  }
  await search.fill('')
  await button('移出自选 AAPL').click()
  assert(await search.evaluate((el) => el === document.activeElement))
  await press('Escape')
  await button('添加自选').click()
  const addField = page.getByRole('dialog').getByLabel('输入证券代码')
  await addField.fill('NVDA')
  assert.equal(await button('移出自选 NVDA').count(), 0)
  await page.getByRole('dialog').getByText('已在自选 · 查看').first().waitFor()
  await addField.fill('AAPL')
  assert.equal(await button('加入自选 AAPL').count(), 0)
  await press('Escape')
  await button('日线').click()
  await page.waitForSelector('.price-chart:not([inert]):not(.minute-chart)')
  await page.evaluate(() => {
    window.failPeriod = 'week'
    window.failSymbol = 'MSFT'
  })
  await button('周线').click()
  await page.locator('.market-message [title="关闭提示"]').click()
  await page.locator('.date-cover').waitFor()
  assert.equal(await page.locator('.price-chart[inert]').count(), 1)
  await button('返回 AAPL 日线').click()
  await page.locator('.date-cover').waitFor({ state: 'hidden' })
  await jump('MSFT')
  await page
    .locator('.date-cover')
    .getByText(/无法显示 MSFT/)
    .waitFor()
  await button('返回 AAPL 日线').click()
  await page.locator('.date-cover').waitFor({ state: 'hidden' })
  await page.evaluate(() => {
    window.failPeriod = null
    window.failSymbol = null
  })
  await button('设置与数据检查').click()
  await check('settings', '.modal .setting', false)
  assert.equal(await page.evaluate(() => window.calls.some((c) => c[0] === 'audit')), false)
  await page.getByText('行情覆盖与质量检查').click()
  await page.getByText(/异常 0/).waitFor()
  await press('Escape')
  await button('搜索证券或功能').click()
  await check('search', '.results .focus', false)
  await press('Escape')
  await jump('NVDA')
  await page.locator('.headline h1').getByText('NVDA').waitFor()
  await press('Meta+3')
  await check('desk', '.ca-settings')
  const question = page.getByLabel('给对话 Agent 发送任务')
  await question.fill('保留草稿，暂不提交')
  await press('Meta+2')
  await check('lab', '.lab .config')
  await press('Meta+3')
  assert.equal(await question.inputValue(), '保留草稿，暂不提交')
  await jump('模型分工')
  await check('assignments', '.dk-header')
  await jump('实时新闻')
  await check('news', '.nw-title')
  await jump('个股记忆')
  await check('memory', '.ix-fact')
  await jump('情报台')
  await check('timeline', '.ix-title')
  const events = page.locator('.ix-event:visible')
  const firstEvent = events.first()
  assert.equal(await firstEvent.locator('.ix-incomplete').innerText(), '缺原文证据')
  await firstEvent.locator('.ix-title').click()
  await firstEvent.getByText('披露阶段不明 · 缺逐字正文证据', { exact: true }).waitFor()
  assert.equal(await firstEvent.locator('.ix-incomplete').count(), 0)
  await firstEvent.locator('.ix-title').click()
  await events.nth(1).getByText('修订或多事项，核对全文 +1', { exact: true }).waitFor()
  assert(await page.locator('.ix-filters select:visible').evaluate((el) => el.clientHeight >= 30))
  await jump('企业关系')
  await check('relations', '.rs-relation-network')
  await button('维护关系').click()
  await page.getByLabel('终点代码').fill('MSFT')
  assert(await button('保存关系').isDisabled())
  await press('Escape')
  const center = page.getByLabel('中心公司')
  await center.fill('FAIL')
  await button('查询关系').click()
  await page.getByText(/模拟关系读取失败/).waitFor()
  assert.equal(await page.locator('.rs-relation-network:visible').count(), 0)
  assert(await button('供货核验').isDisabled())
  await button('返回 NVDA 关系网络').click()
  await page.locator('.rs-diagram-node').first().click()
  await page.getByText('TSM · 关系网络').waitFor()
  await jump('研究 Agent')
  await check('tracking', '.ag-kpis')
  await jump('材料分析')
  await page.getByPlaceholder(/粘贴新闻或财报/).waitFor()
  await press('Meta+4')
  await check('reversal', '.rvtabs')
  await jump('参数实验')
  const candidate = page.locator('.study-form input[name=x]')
  await candidate.fill('9, 88')
  await jump('任务记录')
  await check('runs', '.lab .lab-tasks')
  await jump('参数实验')
  assert.equal(await candidate.inputValue(), '9, 88')
  await jump('绩效分析')
  await check('performance', '.lab .lab-plot canvas:visible')
  if (production) assert(requests.some((url) => url.includes('chart-renderer-')))
  assert(
    await page
      .locator('.lab .lab-plot canvas:visible')
      .first()
      .evaluate((el) => el.clientHeight > 100 && el.clientWidth > 350),
  )
  await jump('每日持仓')
  await page.locator('.result-tabs button[aria-pressed=true]').filter({ hasText: '逐日回放' }).waitFor()
  assert.equal(await button('每日持仓').count(), 0)
  await jump('交易明细')
  await page.locator('.result-tabs button[aria-pressed=true]').filter({ hasText: '交易明细' }).waitFor()
  await page.locator('.lab tbody tr').filter({ hasText: '2026-12-21' }).first().click()
  await check('trade-review', '.review .price-chart .host canvas:visible')
  await noAnnotationTools()
  assert.equal(await page.locator('.review .price-chart h1').innerText(), 'SPY')
  const holding = page.locator('.review .trade-holding')
  await holding.waitFor()
  const span = await holding.evaluate((el) => el.getBoundingClientRect().width)
  assert(span > 20)
  await page
    .locator('.review .price-chart .host')
    .click({ button: 'right', position: { x: 150, y: 100 } })
  await button('卖出日 5分').click()
  await page.locator('.review .minute-chart .micro').waitFor()
  await noAnnotationTools()
  assert.equal(await holding.count(), 0)
  await button('‹ 返回交易').click()
  await page.locator('.lab tbody tr').filter({ hasText: '2026-12-30' }).first().click()
  await holding.waitFor()
  const sameDay = await holding.evaluate((el) => el.getBoundingClientRect().width)
  assert(sameDay >= 1 && sameDay < span / 3)
  await button('‹ 返回交易').click()
  await press('Meta+1')
  assert.equal(await button('退出回放').count(), 0)
  assert.equal(await page.locator('.headline:visible h1').innerText(), 'NVDA')
  await jump('对话 Agent')
  await check('desk-again', '.ca-settings', false)
  const company = page.getByLabel('智能研究股票')
  assert.equal(await company.inputValue(), 'TSM')
  assert.equal(await question.inputValue(), '')
  await company.selectOption('NVDA')
  assert.equal(await question.inputValue(), '保留草稿，暂不提交')
  await verifyResearch({ page, check, jump })
  await jump('每日热度')
  await page.locator('.hot100-group-row').first().waitFor()
  assert(!(await page.evaluate(() => window.calls.some((c) => c[0] === 'chart_annotations'))))
  assert.deepEqual(errors, [])
  console.log('✓ shortcuts, replay, dialogs, chart cleanup, draft preservation, cross-workspace links')
} finally {
  await browser?.close()
  await server.close()
}
