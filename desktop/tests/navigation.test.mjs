import test from 'node:test'
import assert from 'node:assert/strict'
import {
  destinations,
  findDestinations,
  pathName,
  workspaces,
  researchPages,
  sectionGroups,
  researchItem,
  macroPages,
  reversalTabs,
} from '../src/navigation.ts'

test('all workspaces have distinct searchable destinations and valid links', () => {
  assert.deepEqual(workspaces, ['market', 'lab', 'research', 'reversal'])
  assert.equal(new Set(destinations.map((d) => d.title)).size, destinations.length)
  for (const d of destinations) {
    assert.deepEqual(findDestinations(d.title)[0], d)
    assert.ok(pathName(d))
    if (d.workspace === 'reversal') assert.equal(reversalTabs[d.page], d.title)
    if (d.workspace === 'research') {
      const item = researchItem(d.link.page)
      assert.equal(item.label, d.title)
      assert.equal(item.section, pathName(d))
    }
  }
})
test('previous labels, model aliases and common requests open the intended tool', () => {
  for (const [query, title] of [
    [' 研究agent ', '自选总览'],
    ['agent', '对话 Agent'],
    ['2 b', '任务分配'],
    ['9B', '任务分配'],
    ['数据同步', '设置与数据检查'],
    ['模型分工', '任务分配'],
    ['每日热度', '热度100'],
    ['偏好', '对话 Agent'],
    ['个股记忆', '个股记忆'],
    ['情报台', '事件时间线'],
    ['数据源健康', '来源健康'],
    ['研究工具', '单日信号'],
    ['机器学习', '因子选股'],
    ['盘前与宏观', '盘前情绪'],
    ['量化复盘', '事件复盘'],
    ['关系台账', '企业关系'],
    ['自动解读', '任务分配'],
    ['纸面', '纸面组合'],
    ['AI 问答', '材料分析'],
  ])
    assert.equal(findDestinations(query)[0].title, title, query)
  assert.deepEqual(findDestinations('AAPL'), [])
})
test('blank global search stays short and preserves direct access to core tasks', () => {
  assert.deepEqual(
    findDestinations('  ').map((d) => d.title),
    ['热度100', '实时新闻', '对话 Agent', '回测配置'],
  )
})

test('every research view has a single home, including the model status entry', () => {
  const sections = [...sectionGroups.flat(), '模型管理']
  assert.deepEqual(sections, Object.keys(researchPages))
  const items = Object.values(researchPages).flat()
  assert.equal(items.length, 32)
  assert.equal(new Set(items.map(([id]) => id)).size, items.length)
  assert.equal(destinations.filter((d) => d.workspace === 'research').length, items.length)
  for (const section of sections) {
    assert.equal(findDestinations(section)[0].link.page, researchPages[section][0][0])
    for (const [id, , label] of researchPages[section]) {
      assert.equal(findDestinations(id)[0].link.page, id)
      assert.equal(findDestinations(label)[0].link.page, id)
    }
  }
  assert.deepEqual(macroPages, ['全景监测', '经济日历', '利率曲线', '历史版本', '宏观周期', '跨资产'])
})

test('retired holdings and result shortcuts open the right pane without duplicate menu entries', () => {
  for (const [term, tab] of [
    ['每日持仓', '逐日回放'],
    ['交易明细', '交易明细'],
    ['审计', '审计'],
    ['源码快照', '源码快照'],
  ]) {
    const [result] = findDestinations(term)
    assert.equal(result.page, '结果')
    assert.equal(result.resultView, tab)
    assert.equal(findDestinations(term).length, 1)
  }
  assert.equal(findDestinations('绩效分析')[0].resultView, undefined)
})
