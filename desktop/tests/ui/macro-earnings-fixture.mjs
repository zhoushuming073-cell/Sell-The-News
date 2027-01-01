// Serializable, closure-free study response for Playwright's isolated renderer.
export function mockEarnings(d = {}) {
  const asof = d.asof || '2026-12-30'
  const at = Math.floor(Date.parse(asof + 'T17:03:22Z') / 1000)
  const breadth = { up: 310, down: 90, flat: 100, n: 500, breadth: 44 }
  const row = {
    at,
    source: '示例机构',
    date: asof,
    ntmEPS: 268.7,
    forwardPE: 21.5,
    revision: breadth,
    earningsYield: 4.651,
    realYield: { value: 2.1, date: asof, vintage: asof },
    premium: 2.551,
  }
  if (d.action === 'preview')
    return {
      rows: [{ ...row, status: 'new' }],
      counts: { new: 1, changed: 0, same: 0 },
      token: 'simulated-only',
    }
  if (d.action === 'save') return { saved: 1 }
  const rows = [
    'AAPL',
    'MSFT',
    'DELL',
    'NVDA',
    'TSLA',
    'AMZN',
    'GOOGL',
    'AVGO',
    'MU',
    'AMD',
    'INTC',
    'COHR',
    'TSM',
  ].map((symbol, i) => ({
    symbol,
    period: '2026-09-30',
    status: i === 12 ? '无季度数据' : '有效',
    fiscal: 'FY2026 Q3',
    origin: 'SEC · 模拟财报',
    filed: '2026-10-20',
    available: asof,
    at,
    base: '2025-09-30',
    eps: 2.44,
    baseEPS: 2.15,
    epsGrowth: i === 10 ? null : 13.49,
    epsNote: i === 10 ? '每股口径待核' : null,
    revenueGrowth: 8.8 - i * 0.6,
    incomeGrowth: 27.7 - i * 3.5,
    opMargin: 29.55,
    netMargin: 18.97,
    marginChange: 0.33,
    epsSurprise: 3.67 - i * 0.5,
    vendorEPS: 2.51,
    vendorEstimate: 2.42,
    revision:
      i < 8
        ? {
            at,
            available: asof,
            period: '2027-06-30',
            change: i > 4 ? -0.02 : 0.04,
            eps: 9.86,
            analysts: 20,
            direction: i > 4 ? -1 : 1,
          }
        : null,
  }))
  return {
    asof,
    live: !d.asof,
    local: {
      count: rows.length,
      covered: 12,
      captured: at,
      archived: !!d.asof,
      oldest: '2026-09-30',
      newest: '2026-09-30',
      metrics: {
        revenueGrowth: { value: 5.5, n: 12, positive: 12 },
        incomeGrowth: { value: 8.45, n: 12, positive: 8 },
        opMargin: { value: 29.55, n: 12, positive: 12 },
        epsSurprise: { value: 0.92, n: 12, positive: 8 },
      },
      revision: { n: 8, breadth: 25, up: 5, down: 3, flat: 0, first: asof, last: asof },
      rows,
    },
    index: {
      valuation: row,
      revision: row,
      history: [row],
      implied: {
        date: asof.slice(0, 7) + '-01',
        value: 4.5,
        at,
        firstAt: at,
        rank: 68.3,
        months: 60,
        changeBP: 13,
        source: '模拟月度模型',
        url: 'https://example.com/erp',
        failed: false,
        stale: false,
      },
    },
  }
}
