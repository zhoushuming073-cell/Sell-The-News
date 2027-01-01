import assert from 'node:assert/strict'
import { researchPages } from '../../src/navigation.ts'

export async function verifyResearch({ page, check, jump }) {
  const root = '.rs-content > [data-section]:not([hidden])'
  const current = page.locator(root)
  const tabs = page.locator('.rs-pages')
  const button = (text) => current.getByRole('button', { name: text, exact: true })
  const tab = (name) => tabs.getByRole('button', { name, exact: true })
  const area = (name) => page.locator('.rs-rail').getByRole('button', { name, exact: true })
  const waitForValue = (locator, value) =>
    locator.evaluate(
      (el, wanted) =>
        new Promise((resolve, reject) => {
          const end = performance.now() + 4000
          function verify() {
            if (el.value === wanted) return resolve()
            if (performance.now() > end) return reject(Error('Expected ' + wanted + ', got ' + el.value))
            requestAnimationFrame(verify)
          }
          verify()
        }),
      value,
    )
  const cases = [
    ['研究问答', 'questions', '.dk-ask'],
    ['材料分析', 'material', '.rs-material-input'],
    ['个股评分', 'score', '[aria-label="公司研究笔记"]'],
    ['预测复盘', 'review', '.rv-kpis'],
    ['波段研究', 'swing', '.rv-grid'],
    ['跟踪设置', 'track-settings', '.ag-job'],
    ['市场简报', 'brief', '[aria-label="历史简报"]'],
    ['来源健康', 'health', '.ob-config'],
    ['公司档案', 'company', '.dk-report-title'],
    ['企业财报', 'earnings', '.er-panel'],
    ['公司估值', 'valuation', '.rw-cards strong'],
    ['一致预期', 'estimates', '.rw table tbody tr'],
    ['事件链', 'events', '[aria-label="查找事件链"]'],
    ['同行与产业链', 'industry', '.rw-cards strong'],
    ['全景监测', 'overview', '.mx-series .lab-plot canvas'],
    ['经济日历', 'calendar', '.mx-consensus'],
    ['利率曲线', 'rates', '.mx-kpis'],
    ['历史版本', 'vintage', '.mx-id'],
    ['宏观环境', 'cycle', '.mx-phase'],
    ['跨资产', 'assets', '.mx-kpis'],
    ['盘前情绪', 'regime', '.rw-cards strong'],
    ['事件复盘', 'study', '[aria-label="复盘内容"]'],
    ['单日信号', 'daily', '.daily-grid'],
    ['因子选股', 'ranking', '[aria-label="股票池"]'],
    ['运行中心', 'models', '.dk-model'],
  ]
  const previous = [
    '对话 Agent',
    '自选总览',
    '任务分配',
    '实时新闻',
    '事件时间线',
    '个股记忆',
    '企业关系',
  ]
  assert.deepEqual(
    [...previous, ...cases.map(([title]) => title)].sort(),
    Object.values(researchPages)
      .flat()
      .map(([, , label]) => label)
      .sort(),
  )
  for (const [title, name, selector] of cases) {
    await jump(title)
    await tab(title).waitFor()
    assert.equal(await tab(title).getAttribute('aria-pressed'), 'true', title)
    // Multiple macro studies may now be retained. A KPI in a hidden curve
    // must never satisfy a check for the visible cross-asset report.
    const macro = ['overview', 'calendar', 'rates', 'vintage', 'cycle', 'assets'].includes(name)
    await check(name, root + (macro ? ' .mx:visible ' : ' ') + selector)
    if (macro) assert.equal(await current.locator('.mx:visible').count(), 1, title)
    assert.deepEqual(
      await current.locator('.rs-error:visible,.dk-error:visible,[role=alert]:visible').allInnerTexts(),
      [],
      title,
    )
    if (title === '材料分析') {
      await current.getByText('Ollama · Qwen3.5 2B', { exact: true }).waitFor()
      const text = current.getByLabel('待分析材料')
      await text.fill('模拟公司披露季度业绩。')
      await button('本地分析').click()
      await current.getByText('已提取公司业绩', { exact: true }).waitFor()
      await text.fill('未提交的新材料')
      assert.equal(await current.locator('.rs-material-result').count(), 0)
    } else if (title === '个股评分') {
      const note = current.getByLabel('公司研究笔记')
      await note.fill(' 仓位笔记草稿\n')
      await button('保存笔记').click()
      await waitForValue(note, '仓位笔记草稿')
      await note.fill('保留未保存内容')
    } else if (title === '公司估值') {
      const wacc = current.getByLabel('WACC %')
      await wacc.fill('13.7')
      await button('同步 SEC').click()
      await current.getByText(/已保留未保存的假设/).waitFor()
      assert.equal(await wacc.inputValue(), '13.7')
      await current.getByLabel('研究代码').fill('MSFT')
      assert(await current.locator('.rw-body').evaluate((n) => n.inert))
      await button('撤销更改').click()
      assert.equal(await wacc.inputValue(), '13.7')
    } else if (title === '同行与产业链') {
      await current.locator('.rw-evidence>summary').click()
      await button('修订').click()
      assert.equal(await current.getByLabel('核验状态').inputValue(), 'verified')
      await current.getByLabel('原文依据').fill('修订了时间和证据')
      assert.equal(await current.getByLabel('核验状态').inputValue(), 'pending')
      const peers = current.getByPlaceholder('用逗号或空格分隔')
      await peers.fill('MSFT, IBM')
      await button('保存关系版本').click()
      await current.getByText('已保存供货关系版本').waitFor()
      await current.getByText(/同行名单或申报口径已更改/).waitFor()
      assert.equal(await peers.inputValue(), 'MSFT, IBM')
      assert.equal(await current.locator('.rw-cards').count(), 0)
    } else if (title === '历史版本') {
      await current.getByLabel('历史序列').selectOption('DGS10')
      await current.getByLabel('版本截止日').fill('2026-10-15')
    } else if (title === '宏观环境') {
      const boxes = current.locator('.mc-tape button')
      assert.equal(await boxes.count(), 6)
      assert.match(await boxes.nth(0).innerText(), /黄金现货/)
      assert.match(await boxes.nth(1).innerText(), /10 年期美债/)
      assert.match(await boxes.nth(2).innerText(), /DXY/)
      await button('更多行情').click()
      assert.equal(await boxes.count(), 12)
      await boxes.nth(8).click()
      await current
        .locator('.mc-instrument')
        .getByText(/DTWEXBGS/)
        .waitFor()
      await button('收起行情').click()
      assert.equal(await boxes.count(), 6)
      assert.equal(await current.locator('.mc-instrument').count(), 0)
      await boxes.first().click()
      const spot = current.getByRole('slider', { name: '黄金现货 最近可用观测' })
      assert.match(await current.getByLabel('CFTC 期货持仓').innerText(), /-1,500 手/)
      assert.equal(await current.getByLabel('10 年期国债拍卖').count(), 0)
      await spot.press('ArrowLeft')
      assert.equal(await spot.getAttribute('aria-valuenow'), '2')
      await current.locator('.mc-ticks').getByText('每日').click()
      assert.equal(await spot.getAttribute('aria-valuemax'), '2')
      await boxes.nth(1).click()
      assert.match(await current.getByLabel('10 年期国债拍卖').innerText(), /4\.165%/)
      assert.match(await current.getByLabel('CFTC 期货持仓').innerText(), /收益率通常与价格反向/)
      await boxes.nth(2).click()
      await current.locator('.mc-instrument').waitFor()
      await boxes.nth(2).click()
      await current.locator('.mc-topics button').filter({ hasText: '核心 PCE' }).click()
      await current.getByText('核心 PCE · 3 月年化', { exact: true }).first().waitFor()
      await current.locator('.mc-topics button').first().click()
      await button('重点监测').click()
      await check('priority', root + ' .mc-monitor .mc-grid tr')
      assert.equal(await current.locator('.mc-monitor tbody tr').count(), 20)
      await button('只看缺口').first().click()
      assert((await current.locator('.mc-monitor tbody tr').count()) < 20)
      await button('市场与行业').click()
      await check('macromarkets', root + ' .mmkt-view .mmkt-pulse')
      await current.getByLabel('敏感度证券代码').fill('SNDK')
      await button('重新估计').click()
      await page.waitForFunction(() =>
        window.quantCalls.some((i) => i.section === 'macroMarkets' && i.symbol === 'SNDK'),
      )
      await button('盈利与估值').click()
      await check('macroearnings', root + ' .me-panel .me-table')
      await button('环境判断').click()
      await current.getByLabel('宏观回放日期').fill('2020-04-30')
      await button('日终回放').click()
      await current.getByText('收缩待确认', { exact: true }).first().waitFor()
      assert.match(await boxes.first().innerText(), /—/)
      await boxes.nth(1).click()
      assert.equal(await current.getByLabel('CFTC 期货持仓').count(), 0)
      assert.equal(await current.getByLabel('10 年期国债拍卖').count(), 0)
      await boxes.nth(1).click()
      assert.equal(await current.locator('.mc-evidence .mc-fact-name button').count(), 0)
      await button('返回最新').click()
      await current.locator('.mc-history').waitFor()
      assert.match(await current.getByLabel('最终方向确认检验').innerText(), /70\.0%/)
      await current.getByLabel('回放模型').selectOption('curve')
      const slider = current.getByRole('slider', { name: '选择月末回放时点' })
      await slider.press('Home')
      assert.equal(await slider.getAttribute('aria-valuenow'), '0')
      await button('回放此月').click()
      await button('返回最新').click()
      await current.locator('.mc-evidence .mc-fact-name button').first().waitFor()
    } else if (title === '盘前情绪') {
      await current.getByText('录入外部盘前报价').click()
      assert.equal(
        await current.locator('select[name=symbol]').inputValue(),
        await current.getByLabel('研究代码').inputValue(),
      )
      await tab('历史版本').click()
      assert.equal(await current.getByLabel('历史序列').inputValue(), 'DGS10')
      assert.equal(await current.getByLabel('版本截止日').inputValue(), '2026-10-15')
    } else if (title === '因子选股') {
      const pool = current.getByLabel('股票池')
      const train = button('训练并排名')
      const symbols = (await pool.inputValue()).split(' ')
      assert.equal(symbols.length, 31)
      assert(!symbols.includes('AAPL'), 'AAPL removed during market test should not be in the pool')
      await train.click()
      const save = button('存为 LEAN 策略与预设')
      await save.waitFor()
      await pool.fill('INVALID')
      assert(await train.isDisabled())
      assert.equal(await save.count(), 0)
    } else if (title === '运行中心') {
      assert.equal(await current.getByRole('switch', { name: '自动解读' }).count(), 0)
      await tab('任务分配').click()
      const auto = current.getByRole('switch', { name: '自动解读' })
      await auto.waitFor()
      assert.equal(await auto.count(), 1)
      await auto.click()
      await current.locator('.dk-auto[aria-checked=true]').waitFor()
    }
  }
  await area('智能研究').click()
  assert.equal(await current.getByLabel('待分析材料').inputValue(), '未提交的新材料')
  await tab('材料分析').press('Home')
  await current.getByLabel('给对话 Agent 发送任务').waitFor()
  await area('自选跟踪').click()
  await tab('个股评分').click()
  assert.equal(await current.getByLabel('公司研究笔记').inputValue(), '保留未保存内容')
  await jump('企业关系')
  const center = current.getByLabel('中心公司')
  await center.fill('XYZ')
  await button('查询关系').click()
  await current.getByText('XYZ · 关系网络').waitFor()
  await tab('公司档案').click()
  await page.getByText('XYZ 暂无自选研究档案').waitFor()
  assert.equal(await page.locator('.dk-report-title:visible').count(), 0)
  await page.getByLabel('选择已跟踪公司').selectOption('MSFT')
  await current.locator('.dk-report-title').waitFor()
  assert.equal(await current.getByLabel('智能研究股票').inputValue(), 'MSFT')
  await tab('企业关系').click()
  await current.getByText('MSFT · 关系网络').waitFor()
  await button('供货核验').click()
  await current.locator('.rw-evidence[open]').waitFor()
  assert.match(await current.locator('.rw-evidence>summary').innerText(), /MSFT/)
  assert.equal(await current.getByLabel('研究代码').inputValue(), 'MSFT')
  console.log('✓ All 32 research pages, selection, unsaved edits, model controls and archive labels')
}
