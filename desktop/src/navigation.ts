import type { Page } from './lab/types'

export const workspaces = ['market', 'lab', 'research', 'reversal'] as const
export type Workspace = (typeof workspaces)[number]
export const workspaceNames = {
  market: '行情',
  lab: '回测实验室',
  research: '研究中心',
  reversal: '反转研究室',
} as const

// The sidebar, page strip and command palette all resolve to these same pages.
// IDs consumed by the local agent remain stable when a display name changes.
export const researchPages = {
  智能研究: [
    ['对话 Agent', 'desk', '对话 Agent', '聊天 指令 偏好 记忆助手 标题快译 chat'],
    ['研究问答', 'desk', '研究问答', '反证 证据问答 模板 常用任务'],
    ['材料分析', 'material', '材料分析', 'AI 问答 财报解读 材料问答 粘贴原文'],
  ],
  自选跟踪: [
    ['自选总览', 'tracking', '自选总览', '研究 Agent 评级列表'],
    ['个股评分', 'tracking', '个股评分', '企业档案 评分归因 研究笔记'],
    ['预测复盘', 'tracking', '预测复盘', '逐股权重'],
    ['波段研究', 'tracking', '波段研究', '影子验证'],
    ['跟踪设置', 'tracking', '跟踪设置', '动态权重 自动研判 自选监测'],
  ],
  新闻情报: [
    ['实时新闻', 'news', '实时新闻', '快讯 news 新闻流'],
    ['事件时间线', 'intel', '事件时间线', '情报台 事件检索 新闻事件'],
    ['个股记忆', 'intel', '个股记忆', '记忆检索 记忆摘要 企业记忆'],
    ['市场简报', 'desk', '市场简报', '日报'],
    ['数据源健康', 'health', '来源健康', '来源健康 采集日志 采集控制 补抓 订阅'],
  ],
  公司研究: [
    ['公司档案', 'desk', '公司档案', '个股档案'],
    ['企业财报', 'earnings', '企业财报', '财务报表 申报 SEC 财报研究'],
    ['公司估值', 'tools', '公司估值', '估值与预期 DCF 目标价'],
    ['一致预期', 'tools', '一致预期', '盈利预期 EPS 营收预测'],
    ['事件链', 'desk', '事件链', '公司事件 催化剂'],
    ['企业关系', 'relations', '企业关系', '关系网络 关系图 关系台账'],
    ['同行与产业链', 'tools', '同行与产业链', '同行比较 行业比较与传导 供货核验 产业链传导'],
  ],
  宏观经济: [
    ['全景监测', 'macro', '全景监测', 'FRED 宏观总览'],
    ['经济日历', 'macro', '经济日历', '发布日历 预期差'],
    ['利率曲线', 'macro', '利率曲线', '期限利差'],
    ['历史版本', 'macro', '历史版本', 'ALFRED'],
    ['宏观周期', 'macro', '宏观环境', '宏观周期 经济周期 经济环境 衰退概率 经济收缩 信用周期'],
    ['跨资产', 'macro', '跨资产', '相关矩阵'],
    ['盘前与宏观', 'tools', '盘前情绪', '盘前情绪 市场情绪与宏观环境 VIX'],
  ],
  量化研究: [
    ['量化复盘', 'desk', '事件复盘', '交易复盘 事件研究 事件回测'],
    ['每日评分', 'tools', '单日信号', '研究工具 每日买卖强度 单日预测 支撑位 压力位'],
    ['机器学习', 'rank', '因子选股', 'Qlib LightGBM 横截面排名'],
  ],
  模型管理: [
    ['任务分配', 'desk', '任务分配', '模型分工 2B 9B 自动解读 模型分配 标题翻译'],
    ['运行中心', 'desk', '运行中心', '推理队列 本地模型 Ollama 模型状态'],
  ],
} as const
export type Section = keyof typeof researchPages
type Entry = (typeof researchPages)[Section][number]
export type ResearchPage = Entry[0]
export type ResearchModule = Entry[1]
export type ResearchPageFor<M extends ResearchModule> = Extract<
  Entry,
  readonly [string, M, string, string]
>[0]
export type ResearchLink = { page: ResearchPage }
export const sectionGroups = [
  ['智能研究', '自选跟踪'],
  ['新闻情报', '公司研究', '宏观经济', '量化研究'],
] as const satisfies readonly (readonly Section[])[]
const allResearch = (Object.keys(researchPages) as Section[]).flatMap((section) =>
  researchPages[section].map(([page, module, label, aliases]) => ({
    section,
    page,
    module,
    label,
    aliases,
  })),
)
export function researchItem(page: string) {
  return allResearch.find((item) => item.page === page)
}
export const macroPages = researchPages.宏观经济
  .filter(([, module]) => module === 'macro')
  .map(([page]) => page)
export const reversalTabs = ['市场监测', '买点复盘', '每日学习', '模型中心', '标注记录']
export const labNames: Record<Page, string> = {
  搭建: '策略搭建',
  策略: '策略库',
  回测: '回测配置',
  任务: '任务记录',
  结果: '绩效分析',
  对比: '多组对比',
  实验: '参数实验',
  组合: '纸面组合',
}
const resultViews = ['交易明细', '逐日回放', '审计', '风险报告', '源码快照'] as const
export type LabLink = {
  page: Page
  resultView?: (typeof resultViews)[number]
  model?: '1.8' | '1.9' | 'both' | 'either'
  channelRange?: {
    scope: 'market' | 'watch'
    start: string
    end: string
    panel?: 'history' | 'monitor'
    filter?: string
    direction?: string
    search?: string
    watch?: string[]
  }
}
export type Location =
  | { workspace: 'market'; group: 'watch' | 'hot100' }
  | { workspace: 'research'; link: ResearchLink }
  | ({ workspace: 'lab' } & LabLink)
  | {
      workspace: 'reversal'
      page: number
      trade?: { symbol: string; day: string; pool: 'market' | 'fixed'; revision?: string }
    }
  | { workspace: 'settings' }
export type Destination = Location & { title: string; aliases?: string }

export const destinations: Destination[] = [
  { title: '自选', workspace: 'market', group: 'watch', aliases: '自选股 watchlist' },
  { title: '热度100', workspace: 'market', group: 'hot100', aliases: '热度榜 每日热度 hot100 排行榜' },
  ...allResearch.map(({ page, section, label, aliases }): Destination => ({
    title: label,
    aliases: [page === label ? '' : page, aliases, researchPages[section][0][0] === page ? section : '']
      .join(' ')
      .trim(),
    workspace: 'research',
    link: { page },
  })),
  ...(Object.keys(labNames) as Page[]).map((page): Destination => ({
    title: labNames[page],
    workspace: 'lab',
    page,
    aliases:
      page === '搭建'
        ? '可视化回测 无代码 V1.8 V1.9 通道策略 双模型'
        : page === '任务'
          ? '历史记录 已完成任务'
          : page === '结果'
            ? [...resultViews, '每日持仓'].join(' ')
            : undefined,
  })),
  ...reversalTabs.map((title, page): Destination => ({ title, workspace: 'reversal', page })),
  { title: '设置与数据检查', workspace: 'settings', aliases: '行情目录 数据同步 涨跌颜色 快捷键' },
]
export function pathName(route: Destination) {
  if (route.workspace === 'settings') return '客户端'
  if (route.workspace === 'research') return researchItem(route.link.page)!.section
  return workspaceNames[route.workspace]
}
function normalize(text: string) {
  return text.toLowerCase().replace(/\s+/g, '')
}
export function findDestinations(term: string) {
  const q = normalize(term)
  if (!q)
    return ['热度100', '实时新闻', '对话 Agent', '回测配置'].map((title) =>
      destinations.find((d) => d.title === title)!,
    )
  const resultView = q === '每日持仓' ? '逐日回放' : resultViews.find((name) => name === q)
  return destinations
    .map((d) => {
      const title = normalize(d.title)
      const scope = d.workspace === 'settings' ? '' : workspaceNames[d.workspace]
      const score =
        title === q
          ? 0
          : title.startsWith(q)
            ? 1
            : title.includes(q)
              ? 2
              : normalize(d.aliases || '').includes(q)
                ? 3
                : normalize(scope + pathName(d) + title).includes(q)
                  ? 4
                  : -1
      return { d, score }
    })
    .filter(({ score }) => score >= 0)
    .sort((a, b) => a.score - b.score)
    .map(({ d }): Destination =>
      resultView && d.workspace === 'lab' && d.page === '结果'
        ? { ...d, title: resultView, resultView }
        : d,
    )
}
