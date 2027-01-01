// Pure IPC simulator. Safe to serialize into the isolated desktop fixture.
export function mockMarkets(d) {
  const date = d.asof || '2026-12-30'
  const symbol = d.symbol || 'QQQ'
  const window = d.window || 126
  const path = [0, 0.1, 0.4, null, -0.5, 0.3, 0.6]
  const rows = (names) =>
    names.map((name, i) => ({
      symbol: name,
      name: name === 'RSP/SPY' ? '等权 / 市值' : '样本',
      one: 0.4 - 0.1 * i,
      month: 1.2 - i,
      quarter: -0.7,
      relative: name === 'SPY' ? null : name === 'RSP' ? 1.2 : 1.2 - i,
      realized: 16.7,
      level: 0.27,
      path,
    }))
  if (d.only === 'proxies') {
    const dates = []
    const stamp = new Date(date + 'T00:00:00Z')
    while (dates.length < 90) {
      if (stamp.getUTCDay() > 0 && stamp.getUTCDay() < 6) dates.unshift(stamp.toISOString().slice(0, 10))
      stamp.setUTCDate(stamp.getUTCDate() - 1)
    }
    const items = [
      ['GLD', '黄金信托', 281],
      ['IEF', '7–10 年美债', 93],
      ['UUP', '美元指数期货', 29],
      ['TLT', '20 年以上美债', 79],
      ['SGOV', '0–3 个月美债', 100],
    ].map(([symbol, name, base], j) => {
      const rows = dates.map((day, i) => [
        day,
        base * (1 + (i - 89) * (j === 1 ? -0.0004 : 0.0003) + 0.006 * Math.sin(i * 0.24 + j)),
      ])
      const level = rows.at(-1)[1]
      const gain = (delta) => 100 * (level / rows.at(-1 - delta)[1] - 1)
      return { symbol, name, level, one: gain(1), month: gain(20), quarter: gain(63), rows }
    })
    return {
      session: dates.at(-1),
      stale: false,
      ingested: date + ' 17:15',
      method: '本机 ETF 全复权日线 · 事后描述，可能包含后续修订',
      items,
    }
  }
  if (d.only === 'pulse') return { session: date, ratio: rows(['RSP/SPY'])[0], stale: false }
  const factors = [
    ['SPY', '标普 500', '+1%'],
    ['DFII10', '10 年实际利率', '+10 bp'],
    ['BAMLH0A0HYM2', '高收益债利差', '+10 bp'],
    ['DTWEXBGS', '广义美元', '+1%'],
    ['DCOILWTICO', 'WTI 原油', '+1%'],
  ]
  const fit = {
    symbol,
    window,
    samples: window - 5,
    start: '2026-03-04',
    end: date,
    rows: factors
      .filter(([code]) => code !== symbol)
      .map(([code, name, shock], i) => ({
        code,
        name,
        shock,
        beta: 1 - 0.3 * i,
        low: 0.6 - 0.3 * i,
        high: 1.4 - 0.3 * i,
        path,
      })),
    dates: path.map(() => date),
    message: null,
  }
  return {
    asof: date,
    session: date,
    symbol,
    window,
    ingested: date + ' 17:30',
    stale: false,
    fit,
    breadth: {
      total: 6300,
      line: {
        net: -1650,
        path: [0, 500, 200, -1300, -640, -1650],
        minCoverage: 6200,
        maxCoverage: 6500,
      },
      advance: 3900,
      decline: 1900,
      flat: 500,
      upVolume: 60,
      averages: [20, 50, 200].map((days) => ({ days, covered: 6000 - days, above: 2940 + days })),
      yearly: 5300,
      highs: 150,
      lows: 23,
    },
    sectors: rows(['XLK', 'XLC', 'XLY', 'XLP', 'XLF', 'XLI', 'XLE', 'XLB', 'XLV', 'XLU', 'XLRE']),
    ratios: rows(['RSP/SPY', 'QQQ/SPY', 'IWM/SPY', 'XLY/XLP']),
    indices: rows(['SPY', 'RSP', 'QQQ', 'IWM']),
    volatility: { date, implied: 21, realized: 19, difference: 2 },
    sources: factors.slice(1).map(([code]) => ({ code, latest: date, vintage: date, through: date })),
  }
}
