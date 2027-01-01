// Isolated time series, filings, valuation, and industry data for the research views.
export function installIntegrated() {
  const invoke = window.__TAURI_INTERNALS__.invoke,
    now = Math.floor(Date.now() / 1000),
    today = new Date(now * 1000).toISOString().slice(0, 10),
    url = 'https://example.com/filings/test-version'
  window.quantCalls = []
  const months = Array.from({ length: 60 }, (_, i) =>
    new Date(Date.UTC(+today.slice(0, 4), Number(today.slice(5, 7)) - 61 + i, 1))
      .toISOString()
      .slice(0, 10),
  )
  const rows = months.map((m, i) => [m, 4 + 0.7 * Math.sin(i * 0.2)])
  const catalog = {
    CPIAUCSL: [0, '居民消费价格指数', '指数', 'yoy'],
    PAYEMS: [1, '非农就业总量', '千人', 'level'],
    A191RL1Q225SBEA: [2, '实际国内生产总值年化环比变化', '%', 'level'],
    DFEDTARU: [3, '联邦基金目标利率上沿', '%', 'level'],
    NFCI: [4, '芝加哥联储金融条件指数', '点', 'level'],
    DGS10: [3, '美国十年期国债收益率', '%', 'level'],
    DGS2: [3, '美国两年期国债收益率', '%', 'level'],
    WALCL: [4, '总资产', '亿美元', 'level'],
    RRPONTSYD: [4, '逆回购', '亿美元', 'level'],
    M2SL: [4, '货币供给', '亿美元', 'level'],
    SOFR: [4, '隔夜融资', '%', 'level'],
    BAMLH0A0HYM2: [4, '高收益利差', '%', 'level'],
  }
  const snapshot = { rows, updated: today, fetched: now },
    snapshots = Object.fromEntries(Object.keys(catalog).map((k) => [k, snapshot]))
  const assets = {
      SPY: '标普 500 指数',
      QQQ: '纳斯达克 100 指数',
      TLT: '二十年以上国债',
      GLD: '黄金',
    },
    sources = Object.fromEntries(Object.keys(catalog).map((k) => [k, { fetched: now }])),
    base = {
      market: { ingested: today, start: months[0], end: today },
      assets,
      sources,
    }
  const events = Array.from({ length: 16 }, (_, i) => {
    const at = now + (i - 7) * 86400 + 300,
      day = new Date(at * 1000).toISOString().slice(0, 10)
    return {
      group: 10,
      label: '居民消费价格指数 · CPI',
      url,
      source: 'BLS',
      at,
      day,
      ob: day,
      basis: '月度同比变化',
      unit: '%',
      codes: ['CPIAUCSL'],
      hits: ['CPIAUCSL'],
      actual: at > now ? null : 3,
      previous: 2.4,
      revised: 2.3,
      estimate: 2.7,
      latest: 3,
      version: today,
      error: 0.3,
      z: 0.7,
      n: 10,
      poll: { source: '模拟调查', url, value: 2.7, at: at - 3600 },
      trail: [],
      returns: { SPY: [0.1, 0.2, 0.3, 0.4] },
    }
  })
  window.__TAURI_INTERNALS__.invoke = async (cmd, args = {}) => {
    const { op, data: d = {} } = args
    if (cmd !== 'research') return invoke(cmd, args)
    window.quantCalls.push({ op, ...d })
    if (op === 'macro_board')
      return {
        catalog,
        climate: window.mockEnvironment().head,
        snapshots,
        events,
        live: true,
        pollAt: now,
        calendarAt: now,
        beat: now,
        status: '本机数据更新正常',
      }
    if (op === 'macro')
      return {
        ...snapshot,
        code: d.series,
        title: 'Treasury Constant Maturity Rate, Percent, Daily, Not Seasonally Adjusted',
        frequency: 'Monthly',
        units: 'Percent',
      }
    if (op === 'macro_lab') {
      if (d.section === 'environment') return window.mockEnvironment(d)
      if (d.section === 'macroMarkets') return window.mockMarkets(d)
      if (d.section === 'macroEarnings') return window.mockEarnings(d)
      if (d.section === 'events')
        return {
          ...base,
          rows: events,
          pollTime: now,
          calendarAt: now,
          feeds: {
            Algovex: { status: '正常', attempt: now, next: now + 3600 },
          },
        }
      if (d.section === 'rates')
        return {
          codes: ['DGS3MO', 'DGS2', 'DGS5', 'DGS10', 'DGS30', 'DFII10', 'T10YIE'],
          sources,
          rows: rows.map(([m, v]) => [
            m,
            v,
            v + 0.1,
            v + 0.2,
            v + 0.3,
            v + 0.4,
            v + 0.5,
            v + 0.6,
            v + 0.7,
          ]),
        }
      if (d.section === 'vintage')
        return {
          code: d.series,
          asof: d.asof,
          fetched: now,
          versionFetched: now,
          url,
          stale: false,
          points: rows
            .filter(([m]) => m <= d.asof)
            .map(([m, v]) => [
              m,
              v,
              [
                [m, v - 0.2],
                [m.slice(0, 8) + '03', v],
              ],
            ]),
          units: 'Percent',
          frequency: 'Monthly',
          updated: today,
          official: {},
        }
      if (d.section === 'cycle' || d.section === 'markets') {
        const hist = months.map((date, i) => ({
          date,
          cut: date,
          obs: date,
          state: ['Goldilocks', 'Reflation', 'Deflation', 'Stagflation'][i % 4],
          dates: { PAYEMS: date, UNRATE: date, NFCI: date },
          values: { PAYEMS: 200, UNRATE: 5, NFCI: 0.04 },
          gy: [1.4, 1.1],
          iy: [2.4, 2.7],
          g: 0.3,
          i: -0.3,
          avg: 100,
          fc: 0.5,
          unemployment: 0.2,
          ret: { SPY: Math.sin(i), QQQ: Math.cos(i), TLT: 1.2, GLD: 2.3 },
          changes: { INDPRO: 0.6, CPIAUCSL: 0.7 },
          corr: { INDPROSPY: Math.cos(i), INDPROQQQ: 0.4 },
          forward: { SPY: 0.2, QQQ: 0.3 },
        }))
        return {
          ...base,
          rows: hist,
          live: hist.at(-1),
          window: 12,
          factors: { INDPRO: '工业产出', CPIAUCSL: '消费者价格指数' },
        }
      }
    }
    if (op === 'earnings' && d.refresh) return { stale: false }
    if (op !== 'integrated' || !d.op) return invoke(cmd, args)
    const { symbol: s, at, action } = d
    const iso = at ? new Date(at + '-05:00').toISOString() : new Date().toISOString()
    const price = s === 'AAPL' ? 212.12 : 402.42,
      factor = {
        available: iso,
        score: 0.65,
        confidence: 0.87,
        detail: s + ' · 模拟因子信号，盈利增长超出预期，历史窗口内有三次上调。',
      }
    if (d.op === 'valuation')
      return {
        annual: {
          period: '2026-09-30',
          accession: '0000320193-26-000123',
          available: iso,
          values: {
            revenue: 321142,
            income: 76548,
            operating: 98373,
            capex: 48332,
            cash: 71231,
            interest: 4722,
            shares: 15487,
          },
        },
        factor,
        inputs: d.inputs || {
          method: 'FCFF',
          flow: 31121,
          netDebt: 12022,
          shares: 2424,
          years: 5,
          discount: 10,
          terminal: 2,
          bear: 1,
          growth: 6,
          bull: 10,
        },
        quote: { price, source: '本地 ' + s, available: iso },
        target: {
          data: { manual: true, mean: 315, low: 270, high: 399, count: 18 },
          source: '示例分析师快照',
          published: iso,
          available: iso,
        },
        savedAt: iso,
        model: {
          price,
          implied: 4,
          multiple: 320,
          cases: [1, 6, 10].map((growth, i) => ({
            growth,
            value: 300 + 20 * i,
            lower: 310,
            higher: 284,
            total: 12012,
            equity: 12231,
            terminalPV: 5000,
            cash: [2600, 2700, 2800],
            pv: [2200, 2350, 2400],
          })),
        },
      }
    if (d.op === 'estimates')
      return months.slice(-14).map((period) => ({
        period,
        available: iso,
        horizon: 'quarter',
        revenue: 152300000000,
        eps: price / 100,
        change30: 0.2,
        epsCount: 18,
        revenueCount: 20,
      }))
    if (d.op === 'daily')
      return {
        at: iso,
        target: today,
        archived: action === 'archive',
        history: 33,
        locked: null,
        session: '盘前',
        day: today,
        price,
        result: {
          buy: 66.3,
          sell: 12.6,
          support: price - 12,
          resistance: price + 23,
          weights: { news: 0.3, valuation: 0.2, macro: 0.3, industry: 0.2 },
          warnings: [],
          coverage: 0.88,
          pivot: price,
          atr14: 2.15,
          settled: 16,
        },
        factors: {
          news: factor,
          valuation: factor,
          macro: factor,
          industry: factor,
        },
        events: [
          {
            headline: s + ' 本季度利润同比增长 10%',
            source: url,
            score: 1,
            published: iso,
            available: iso,
          },
        ],
        warnings: ['模拟历史不足，波动率仅供参考。'],
      }
    if (d.op === 'regime')
      return {
        at: iso,
        session: '盘前',
        factor,
        issues: [],
        environment: { 通胀: '回落', 利率: '偏紧' },
        quotes: [...new Set(['SPY', 'QQQ', 'IWM', s])].map((symbol, i) => ({
          symbol,
          price: price + i,
          previousClose: price,
          previousDate: today,
          observed: iso,
          available: iso,
          source: '本地 5 分钟行情',
          change: i * 0.21,
          status: '有效',
        })),
        macro: ['VIXCLS', 'CPIAUCSL', 'DGS10'].map((code) => ({
          code,
          name: code,
          status: '有效',
          date: today,
          available: iso,
          value: 4,
          source: 'FRED',
          delta: 0.1,
        })),
      }
    const edge = {
      supplier: 'TSM',
      customer: s,
      evidence: '供应商披露长期供货安排，模拟证据',
      source: url,
      status: 'verified',
      start: '2025-01-01',
      published: '2025-01-05',
    }
    if (d.op === 'supply')
      return {
        rows: [{ data: edge, source: url, available: iso, published: iso }],
        candidates: [{ ...edge, supplier: 'AMD', status: 'pending' }],
      }
    if (d.op === 'industry') {
      const metrics = {
          revenue: 12000000000,
          growth: 0.12,
          margin: 0.25,
          net: 0.2,
          debt: 0.34,
        },
        peers = (d.peers ? d.peers.split(/[, ]+/) : ['GOOGL', 'NVDA', 'META']).filter(
          (symbol) => symbol !== s,
        )
      return {
        peers,
        form: d.form || '10-Q',
        saved: iso,
        preview: action === 'preview',
        rows: [s, ...peers].map((symbol) => ({
          symbol,
          issue: '',
          metrics,
          period: '2026-09-30',
          source: url,
          ref: 'SEC',
          available: iso,
          prior: null,
        })),
        summary: Object.fromEntries(
          Object.entries(metrics).map(([k, median]) => [k, { median, n: 3, rank: 1 }]),
        ),
        factor,
        chain: factor,
        peer: factor,
        paths: [],
      }
    }
    return invoke(cmd, args)
  }
}
