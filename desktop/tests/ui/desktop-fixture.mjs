// Entire fixture runs in the isolated test WebView. No app directory, network feed, model or broker.
export function installFixture() {
  const tickers = [
    'AAPL',
    'MSFT',
    'NVDA',
    'AMZN',
    'TSLA',
    'META',
    'SPY',
    'QQQ',
    'GOOGL',
    'AVGO',
    'AMD',
    'ASML',
    'BRK.B',
    'TSM',
    'IBM',
    'CAT',
    'ARM',
    'NFLX',
    'INTC',
    'ORCL',
    'V',
    'XOM',
    'PLTR',
    'COST',
    'COIN',
    'BABA',
    'DELL',
    'JPM',
    'SLV',
    'BAC',
    'MU',
    'X',
  ]
  const symbols = [...tickers].sort()
  const first = '2020-01-01',
    last = '2026-12-31'
  const catalog = {
    symbols,
    latest: last,
    path: '/example/parquet',
    modes: ['raw', 'split', 'all'].map((mode) => ({ mode, first, last, rows: 22133534, feed: 'SIP' })),
  }
  const minute = { stamp: 'v1', first, last, parts: 100, rows: 32567899 }
  const bars = Array.from({ length: 190 }, (_, i) => {
    const time = new Date(Date.UTC(2026, 11, 31 - 189 + i)).toISOString().slice(0, 10)
    const open = 198 + i * 0.15 + Math.sin(i * 0.15) * 6 + Math.cos(i * 0.62) + Math.sin(i * 4.3) * 1.3
    const close = open + Math.sin(i * 93) * 2.9
    return {
      time,
      open,
      close,
      high: Math.max(open, close) + 1,
      low: Math.min(open, close) - 0.8,
      days: 1,
      volume: Math.round(51e6 + Math.cos(i * 0.33) * 2e7 + Math.sin(i * 5) * 12e6),
    }
  })
  const quotes = tickers.map((symbol, i) => ({
    symbol,
    close: 53.9 * ((i % 12) + 1),
    previous: 53.9 * ((i % 12) + 1) + Math.cos(i * 7.3) * 2.1,
    time: last,
  }))
  const t = Date.now(),
    at = new Date(t).toISOString()
  const headlines = {
    enabled: true,
    tier: '9B',
    scope: 'watch',
    used: 4,
    limit: 360,
    pending: 2,
    failed: 0,
    done: 4,
    recent: [],
    revision: 1,
    updated: at,
  }
  const auto = {
    enabled: false,
    headlines,
    quick: 20,
    done: 20,
    full: 14,
    total: 60,
    status: '已暂停',
    quickStatus: '已暂停',
    flagged: 8,
    watch: tickers,
  }
  const articles = [
    '公司披露季度业绩，管理层提示汇率风险',
    '半导体公司举行年度开发者大会',
    'Example Corp announces quarterly dividend and share repurchase program',
    '科技公司与研究机构联合发布新模型，支持长文档分析',
    '行业快报，消费者信心指数高于市场预期',
  ]
  const items = Array.from({ length: 16 }, (_, i) => ({
    id: String(i),
    headline: i % 5 === 2 ? undefined : { zh: articles[i % 5], tier: '9B' },
    title: i % 5 === 2 ? articles[2] : 'Story ' + i,
    url: 'https://example.com',
    source: ['Wire', 'SEC', 'IR'][i % 3],
    via: 'Alpaca',
    symbols: i % 4 ? ['AAPL'] : ['AAPL', 'NVDA'],
    updated: at,
    published: new Date(t - 300000 * i).toISOString(),
    firstSeen: new Date(t - 300000 * i).toISOString(),
  }))
  const config = {
    capital: 100000,
    symbols: ['SPY'],
    benchmark: 'SPY',
    mode: 'raw',
    feeFixed: 0,
    feeShare: 0,
    feeMin: 0,
    feeCap: 0,
    feeBps: 0,
    slipBps: 0,
    maxNames: 10,
    maxWeight: 1,
    maxGross: 1,
    fractional: false,
    dividend: 'payable',
    stopLoss: 0,
    takeProfit: 0,
    maxDays: 0,
    frequency: 'day',
    execution: 'open',
    path: 'conservative',
    intraday: false,
    params: {},
    start: '2022-01-01',
    end: '2026-12-30',
    market: false,
  }
  const strategy = {
    id: 'ma',
    name: '双均线交叉',
    version: 1,
    project: { 'main.py': '# Example' },
    updated: at,
    check: { params: { fast: 10, slow: 40 }, issues: [], imports: [] },
  }
  const metrics = {
    capital: config.capital,
    final: 120000,
    total: 0.2,
    cagr: 0.06,
    drawdown: -0.12,
    sharpe: 1.02,
    count: 42,
    vol: 0.166,
    risk: 0.19,
  }
  const run = {
    id: 'sim1',
    name: '测试策略',
    version: 1,
    strategy: strategy.name,
    strategyId: strategy.id,
    config: { ...config, params: strategy.check.params },
    status: '完成',
    updated: at,
    archived: false,
    note: '',
    duration: 2,
    metrics,
    engine: 'Test',
  }
  const days = bars.map((b, i) => ({
    date: b.time,
    equity: 100000 + 100 * i + Math.sin(i / 5) * 1000,
    drawdown: -0.04 + Math.sin(i / 7) * 0.02,
    bench: { SPY: 100000 + i * 60, QQQ: 100000 + i * 89 },
    levels: { SPY: { stop: 201, take: 246 } },
  }))
  window.calls = []
  window.__TAURI_INTERNALS__ = {
    invoke: async (cmd, input = {}) => {
      const { op, data: d } = input
      window.calls.push([cmd, op, d?.action])
      if (cmd === 'preferences') return { watch: tickers }
      if (cmd === 'connect') return catalog
      if (cmd === 'bars' && (window.failSymbol === input.symbol || window.failPeriod === input.period))
        throw Error('模拟行情读取失败')
      if (cmd === 'bars') return bars.filter((b) => b.time <= input.until)
      if (cmd === 'quotes') return quotes.map((q) => ({ ...q, time: input.until }))
      if (cmd === 'step')
        return new Date(Date.parse(input.at) + (input.forward ? 1 : -1) * 86400000)
          .toISOString()
          .slice(0, 10)
      if (cmd === 'audit') return { invalid: 0, duplicates: 1 }
      if (cmd === 'reversal') {
        // Smoke tests only need a valid V7 catalog and an empty monitor.
        // The delayed-response suite supplies its own cards and errors.
        if (d?.version !== 7) throw Error('Unexpected reversal protocol')
        if (d.op === 'info')
          return {
            catalog: {
              market: {
                days: ['2026-12-30', last],
                created: at,
                revision: 'test',
                source: 'fixture',
                rows: 2 * symbols.length,
                symbols,
                quarantined: 0,
              },
            },
            tags: {},
            state: {
              mode: 'base',
              total: 0,
              examples: {},
              generation: 0,
              pending: 0,
              trained: null,
              auto: false,
            },
            progress: { running: false },
          }
        if (d.op === 'board' || d.op === 'rounds')
          return { rows: [], count: 0, totals: {}, size: 0, completed: 0, mode: 'base' }
        if (['tick', 'train'].includes(d.op) && d.manual === false) return { running: false }
        throw Error('Unexpected reversal command ' + d.op)
      }
      if (cmd === 'lab') {
        if (op === 'intraday')
          return d.catalog
            ? minute
            : Array.from({ length: 18 }, (_, i) => ({
                ...bars[i],
                time: last + 'T' + String(6 + i).padStart(2, '0') + ':00',
                finish: last + 'T' + String(6 + i).padStart(2, '0') + ':05',
                session: 'regular',
                vwap: 123.4,
                trades: 23456,
              }))
        if (op === 'init') return config
        if (op === 'list') return { strategies: [strategy], presets: [], runs: [run] }
        if (op === 'result')
          return {
            days,
            trades: [
              {
                symbol: 'SPY',
                entryDate: '2026-12-30',
                exitDate: '2026-12-30',
                days: 0,
                entry: 225,
                exit: 226,
                qty: 10,
                net: 10,
                ret: 1 / 225,
              },
              {
                symbol: 'SPY',
                entryDate: '2026-12-21',
                exitDate: last,
                days: 10,
                entry: 220,
                exit: 225,
                qty: 10,
                net: 50,
                ret: 5 / 220,
              },
            ],
            orders: [],
            logs: [],
            periods: { months: {}, years: {} },
            metrics,
            distribution: {},
            warnings: [],
          }
        if (op === 'manifest') return { pointInTime: { calendar: true } }
        if (op === 'paper') return []
        throw Error('Unexpected lab command ' + op)
      }
      if (cmd === 'research') {
        if (op === 'calendar_start' || op === 'start' || op === 'stop') return true
        if (op === 'market_sync')
          return {
            mode: 'ready',
            label: '核验通过',
            daily: last,
            minute: last,
            live: {
              finished: t / 1000,
              received: tickers.length,
              covered: tickers.length,
              quotes: Object.fromEntries(
                quotes.map((q) => [q.symbol, { ...q, time: last + 'T15:42', base: '2026-12-30' }]),
              ),
            },
          }
        if (op === 'hot100')
          return {
            items: Array.from({ length: 100 }, (_, i) => ({
              symbol: tickers[i] || 'TEST' + (i + 1),
              rank: i + 1,
              company: 'Example Industry Corporation',
              day: i === 0 ? null : i % 2 ? -2.31 : 1.24,
              dollarVolume: 1.31e10,
            })),
            source: 'PerpScreen',
            asOf: last,
            fetched: t / 1000,
          }
        if (op === 'ollama_status') return 'online'
        if (op === 'feed')
          return {
            state: { stream: [t / 1000, '已订阅'], Alpaca: [t / 1000, '正常'] },
            lastLive: t / 1000,
            items,
            auto,
          }
        if (op === 'integrated' && d.action === 'timeline')
          return {
            items: items.map((i, n) => ({
              ...i,
              via: [i.via],
              risks:
                n === 0
                  ? ['披露阶段不明', '缺逐字正文证据']
                  : n === 1
                    ? ['披露阶段不明', '修订或多事项，核对全文', '非最终结果']
                    : [],
              kind: '8-K',
              importance: n % 3 ? 0.3 : 0.8,
              versions: 1,
              summary: '示例事件',
            })),
            more: true,
            at,
          }
        if (op === 'integrated' && d.action === 'recall' && d.search)
          return {
            symbol: d.symbol,
            items: [
              {
                id: 42,
                kind: 'news_event',
                source: 'news',
                text: d.symbol + ' 有待核实的公司公告',
                at,
                url: 'https://example.com',
                confidence: 0.63,
              },
            ],
            at,
          }
        if (op === 'integrated' && d.action === 'recall')
          return {
            symbol: d.symbol,
            score: 75.5,
            change: '较上次 +1.3',
            snapshotAt: at,
            flags: [],
            pending: [],
            latest: { at, text: '新闻记忆摘要' },
            fundamentals: '财报摘要',
            indicators: {},
            macro: '宏观风险',
          }
        const other = d.symbol === 'TSM' ? 'MSFT' : 'TSM'
        if (op === 'graph' && d.symbol === 'FAIL') throw Error('模拟关系读取失败')
        if (op === 'graph')
          return {
            symbol: d.symbol,
            component: [d.symbol, other],
            edges: [{ src: other, dst: d.symbol, kind: '供货', evidence: 'Example' }],
            upstream: [other],
            downstream: [],
            target: d.target || '',
            path: [],
            related: [],
          }
      }
      throw Error('No fixture for ' + [cmd, op, d?.action].join('/'))
    },
  }
}
