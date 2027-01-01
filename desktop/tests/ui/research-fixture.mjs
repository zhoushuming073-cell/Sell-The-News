export function installDesk() {
  const at = '2026-01-01T09:00:00Z'
  const tasks = [
    ['材料问答', '材料分析', '手动', '2B'],
    ['初筛', '新闻初筛', '新闻', '2B'],
    ['标题复核', '标题复核', '新闻', '9B'],
    ['持续跟踪', '个股记忆', '跟踪', '2B'],
    ['研究问答', '研究主答', '手动', '9B'],
    ['独立反证', '独立反证', '手动', '2B'],
  ].map(([id, name, group, t]) => ({
    id,
    name,
    group,
    default: t,
    detail: '自选新闻和已归档材料，结合原文核对关键信息',
  }))
  const assignments = (window.assignments = {
    tasks,
    enabled: false,
    agentEnabled: false,
    revision: 1,
    values: Object.fromEntries(tasks.map((t) => [t.id, t.default])),
  })
  const review = { total: 0, answers: 1, counts: {}, labels: ['事实准确', '有误'] }
  const model = { calls: 34, avgMs: 12500, cacheHits: 7, failed: 2, timeouts: 0 }
  const budget = { limit: 300, used: 42, breakdown: { 新闻: { share: 34, limit: 10, used: 2 } } }
  const sections = ['财务变化', '管理层指引', '风险措辞'].map((title) => ({
    title,
    items: [{ title: '研究材料', detail: '财报证据说明' }],
  }))
  const history = {
    preferences: ['现金流'],
    headlines: {
      enabled: true,
      tier: '9B',
      scope: 'watch',
      revision: 1,
      updated: at,
      pending: 0,
      done: 23,
      failed: 0,
      recent: [],
    },
    turns: [],
  }

  const previous = window.__TAURI_INTERNALS__.invoke
  window.__TAURI_INTERNALS__.invoke = async (cmd, input = {}) => {
    const { op, data: d = {} } = input
    if (cmd !== 'research' || op !== 'integrated' || d.op !== 'desk') return previous(cmd, input)
    const { action, symbol } = d
    window.calls.push([cmd, op, action])
    if (action === 'assignments' && window.fails.assignments) throw Error(window.fails.assignments)

    switch (action) {
      case 'assignments':
        return structuredClone(assignments)
      case 'assign':
        Object.assign(assignments, { values: d.values, revision: assignments.revision + 1 })
        return structuredClone(assignments)
      case 'automatic':
        assignments.enabled = d.value
        return { enabled: d.value }
      case 'status':
        return {
          online: true,
          pressure: '正常',
          loaded: [],
          assigned: assignments.values,
          enabled: assignments.enabled,
          agentEnabled: false,
          review,
          models: { '2B': model, '9B': model },
          budget: { '2B': budget, '9B': budget },
          degraded: [],
          recent: [],
          queue: { byPriority: {}, quick: 4, deep: 2, running: 3, retry: 1 },
          rules: 13,
          duplicates: 2,
        }
      case 'templates':
        return []
      case 'answers':
        return { items: [], review }
      case 'overview':
        if (window.readFailure) throw Error('模拟失败')
        return {
          symbol,
          score: 68,
          change: '上涨',
          at,
          flags: ['待查'],
          questions: ['业绩可持续吗？'],
          events: [],
          calendar: [],
          sections,
          memo: { text: '草稿笔记', at },
        }
      case 'chatHistory':
        return structuredClone(history)
      case 'brief':
        return {
          slot: '盘后',
          at,
          days: 1,
          symbols: 2,
          total: 0,
          incremental: 0,
          stories: [],
          calendar: [],
          archive: [],
          flags: [{ symbol: 'AAPL', flags: ['风险'] }],
          categories: {},
          changes: [],
          movers: [],
        }
      case 'study':
        return { symbol, labels: {}, features: {}, day: '2026-01-01', at, sections, stages: {} }
      case 'history':
        return { rows: [], labels: {}, stages: {} }
      case 'sync':
        return { documents: 4, exposures: 2, available: at }
      default:
        throw Error('unknown action: ' + action)
    }
  }
}
export function installAgent() {
  const orig = window.__TAURI_INTERNALS__.invoke
  window.extraCalls = []
  const at = new Date().toISOString(),
    keys = ['news', 'fund', 'valuation', 'macro', 'market', 'industry'],
    syms = ['AAPL', 'MSFT', 'NVDA', 'TSM', 'BRK.B'],
    weights = [20, 20, 20, 20, 10, 10]
  const keyed = (keys, val) =>
    Object.fromEntries(keys.map((k) => [k, typeof val === 'function' ? val(k) : val]))
  const per = (val) => keyed(['short', 'medium', 'long'], val)
  const rows = syms.map((symbol, i) => ({
    symbol,
    at,
    id: 100 + i,
    ratings: { overall: 52 + i, ...per({ value: 56 + i, coverage: 86, parts: keyed(keys, 1.5) }) },
    delta: 0.8,
    flags: ['信号分歧'],
    change: symbol + ' 最新变化',
    missing: [],
    day: '2026-12-30',
    price: 122 + i,
    positive: ['industry'],
    negative: ['valuation'],
    version: 'fixture',
    factors: keyed(keys, (k) => ({
      score: 0.5,
      available: at,
      confidence: 0.86,
      detail: symbol + ' ' + k + ' 公司经营证据',
    })),
    events: [],
  }))
  const board = (window.board = {
    rows,
    enabled: true,
    checked: at,
    last: { at, updates: syms, failures: [] },
    issue: '',
    worker: '正在监测',
    pending: 3,
    reviews: 0,
    automatic: true,
    learnOn: true,
    calls: 599,
    settled: 175,
    aiOn: true,
    secOn: true,
    weights: per(weights),
  })
  const notes = (window.notes = keyed(syms, (s) => s + ' 已保存笔记'))
  const options = {
    collect: true,
    official: true,
    rss: true,
    events: true,
    aliases: true,
    shadow: true,
    multiples: false,
    holdings: [],
    priority: ['AAPL'],
    feeds: {},
    burstUntil: 0,
  }
  const health = {
    options,
    active: true,
    heartbeat: at,
    stream: '已连接',
    pending: 12,
    major: 59,
    overlap: 43,
    modelRetries: 2,
    events: 457,
    total: 3560,
    rejected: 1,
    counts: { SEC: 500 },
    jobs: [
      {
        name: 'SEC',
        state: '正常',
        success: at,
        budget: 20,
        due: at,
        fail: 0,
        errorRate: 0,
        stale: false,
        gap: null,
      },
    ],
    timing: { 内部处理: { n: 73, mean: 0.9, p50: 1.2, p95: 2.3, p99: 7.8 } },
  }
  const timings = (window.timings = {})
  const fails = (window.fails = {})
  const wait = async (name) => {
    if (timings[name]) await new Promise((r) => setTimeout(r, timings[name]))
    if (fails[name]) throw Error(fails[name])
  }
  window.__TAURI_INTERNALS__.invoke = async (cmd, input = {}) => {
    const { op, data: d = {} } = input
    const { symbol, action, horizon } = d
    if (cmd === 'research') window.extraCalls.push({ op, ...d })
    if (cmd === 'research' && op === 'ask')
      return { model: 'qwen3.5:2b', text: '已提取公司业绩', truncated: false }
    if (cmd === 'research' && op === 'rank')
      return {
        signals: {},
        universe: d.pool.split(' '),
        date: '2026-12-30',
        horizon: d.horizon,
        train: 1280,
        test: 292,
        ic: 0.06,
        dates: { train: [], test: [], valid: [] },
        scores: [{ symbol: 'TSM', score: 0.83 }],
        factors: [],
        skipped: [],
      }

    if (cmd === 'research' && op === 'wire') {
      await wait(action)
      if (action === 'configure') options[d.name] = d.value
      return structuredClone(health)
    }
    if (cmd === 'research' && op === 'integrated' && d.op === 'agent') {
      await wait(action)
      const row = rows.find((r) => r.symbol === symbol)
      if (action === 'board') return structuredClone(board)
      if (action === 'memo') {
        notes[symbol] = d.text.trim()
      }
      if (['memo', 'detail', 'explain'].includes(action))
        return {
          snapshot: row,
          history: [
            { id: row.id, at, value: 55, change: '最新', reviewed: false },
            { id: 10, at, value: 43, change: '此前预测', reviewed: false },
          ],
          memo: { text: notes[symbol], at },
          sec: { at, status: '可用' },
        }
      if (action === 'history') return { ...row, id: 10, change: symbol + ' 旧记录' }
      if (action === 'refresh') return {}
      if (action === 'setting') {
        board[d.name] = d.value
        return {}
      }

      if (action === 'shadow')
        return {
          at,
          symbol,
          delta: 2.2,
          alerts: [],
          scores: keyed(keys, 50),
          risk: 0.1,
          bands: keyed(['swing', 'quality', 'impact'], {
            score: 72.5,
            penalty: 0.75,
            coverage: 87,
            confidence: 76,
            parts: keyed(keys, 0.6),
          }),
          metrics: {},
          exposure: [symbol + ' 波段依据'],
          macro: {},
          filing: null,
          history: [],
          paths: [],
          events: [],
        }
      if (action === 'review') {
        const metric = { hit: 0.6111, n: 94, loss: 0.008 }
        return {
          symbol,
          horizon,
          days: { short: 5, medium: 21, long: 126 }[horizon],
          scale: 0.04,
          minimum: 4,
          next: '2027-01-08',
          enabled: true,
          base: weights,
          current: weights,
          fit: { windows: 19, weights, stats: keyed(keys, { n: 60, loss: 0.7, edge: 0.5 }) },
          summary: {
            count: 277,
            settled: 146,
            paired: 15,
            issued: metric,
            fixed: metric,
            dynamicLoss: 0.04,
            baseLoss: 0.06,
          },
          records: [
            {
              entry: '2026-09-12',
              end: '2026-09-18',
              issued: at,
              settled: at,
              value: 57,
              base: 51,
              adaptive: true,
              coverage: 73,
              used: true,
              snap: 19,
              weights,
              signals: keyed(keys, 0.16),
              outcome: {
                actual: 0.03,
                spy: 0.04,
                available: at,
                prices: keyed([symbol, 'SPY'], { open: 133.1, close: 144.2 }),
              },
            },
          ],
        }
      }
    }
    return orig(cmd, input)
  }
}
export function installReports() {
  const base = window.__TAURI_INTERNALS__.invoke
  const at = new Date().toISOString(),
    now = Date.now() / 1000
  const url = 'https://example.com',
    title =
      'SEC Example Company, Inc. hereby reports quarterly financial results and changes to executive board.'
  const brief = {
    title: '公司披露季度业绩，管理层提示汇率风险',
    model: 'qwen3.5:9b',
    full: true,
    at: now,
    summary: '公告已披露，细节待确认。',
    textId: 'abc',
    points: ['风险', '证据'],
    chars: 1300,
    impact: { NVDA: { direction: '证据不足', reason: '证据不全' } },
  }
  const note = {
    id: 'id0',
    period: '2026-11-30',
    notes: {
      highlights: { date: '2026-12-12', line: 24, url, form: '10-Q', text: '公司季报', quote: title },
    },
    sources: ['10-Q'],
    at: now,
    model: 'qwen3.5:9b',
  }
  const rows = Array.from({ length: 10 }, (_, i) => ({
    id: 'id' + i,
    form: '10-Q',
    date: 2026 - i + '-11-30',
    period: 2026 - i + '-11-30',
    fiscal: 'FY' + (2026 - i),
    filed: '2026-12-12',
    url,
    values: {
      营业收入: 1.3432e11 - i * 1e9,
      净利润: 3e10 - i * 1e9,
      稀释每股收益: 1.2,
      '毛利率 %': 12.03,
      经营现金流: 3.42e10,
      自由现金流: 4e9,
    },
  }))
  window.__TAURI_INTERNALS__.invoke = async (cmd, args = {}) => {
    const { op, data: d = {} } = args
    if (cmd !== 'research') return base(cmd, args)
    if (op === 'reader') {
      if (!d.mode && d.id === '1') throw Error('403 受限')
      return {
        title,
        published: at,
        source: 'SEC',
        textId: d.mode ? 'other' : 'abc',
        url,
        host: 'example.com',
        text: d.body || title.repeat(8),
      }
    }
    if (op === 'article') return { ...brief, textId: d.textId }
    if (op === 'earnings')
      return {
        symbol: d.symbol,
        fetched: now,
        cached: true,
        name: 'Example Company - American Depositary Shares and Preferred Class A Reporting Securities',
        notes: ['EPS 直接引用原文。'],
        quarters: rows,
        rows,
        docs: rows,
        statements: { income: Object.keys(rows[0].values), balance: [], cash: [] },
        events: [
          {
            period: rows[0].date,
            source: '示例',
            epsEstimate: 1.23,
            epsActual: 1.22,
            revenueEstimate: 2.1e10,
            revenueActual: 3.2e10,
            date: '2026-12-01',
            url,
            day1: 0.42,
            day5: -4.5,
          },
        ],
      }
    if (op === 'company_context')
      return {
        symbol: d.symbol,
        memory: [note, { ...note, id: 'id1', period: '2025-11-30' }],
        news: [{ id: '1', published: at, source: 'SEC', title, url }],
        edges: [],
      }
    if (op === 'insights') return { ...note, id: d.id }
    return base(cmd, args)
  }
}
