// Deterministic hypothetical inputs, no credentials or user snapshots.
export function mockEnvironment(d = {}) {
  const asof = d.asof || '2026-12-31',
    live = !d.asof
  const date = '2026-11-01'
  const period = live ? date : '2020-03-01'
  const codes = ['PAYEMS', 'INDPRO', 'CE16OV', 'W875RX1', 'CMRMTSPL', 'PCEC96']
  const observations = [
    '非农就业',
    '工业产出',
    '家庭调查就业',
    '实际收入（剔除转移）',
    '实际制造与贸易销售',
    '实际消费',
  ].map((name, i) => ({
    name,
    code: codes[i],
    date: period,
    one: i === 4 ? null : 0.1,
    earlier: 0.2,
    value: i === 4 ? null : 0.3,
    latest: period,
    unit: '%',
    vintage: asof,
    status: i === 4 ? '缺期' : '有效',
  }))
  const axes = [
    ['activity', '经济活动', '活动低于趋势'],
    ['prices', '通胀', '核心 PCE 放缓'],
    ['jobs', '就业', '萨姆规则未触发'],
    ['finance', '金融条件', '条件偏松'],
    ['credit', '信用', '利差高、银行净收紧'],
    ['leading', '住房与订单', '住宅建设下行'],
    ['rates', '利率', '短端上移'],
    ['liquidity', '流动性', '准备金增加'],
    ['external', '美元与能源', '美元与油价分化'],
    ['fiscal', '财政', '财政赤字'],
    ['global', '海外与供应链', '工业品活动高于趋势'],
    ['volatility', '波动期限', '近端倒挂'],
  ].map(([key, name, label]) => ({
    key,
    name,
    label,
    covered: 2,
    facts: [{ ...observations[0], code: 'PCEPILFE', name: '核心 PCE · 3 月年化' }, observations[1]],
    note: '同月核对。',
  }))
  const head = {
    label: live ? '扩张占优' : '收缩待确认',
    at: 1798761600,
    asof,
    live,
    confirmed: live,
    narrative: '连续两个月偏向扩张，近三个月有 5/5 项实体指标同向。',
    warnings: ['实体活动偏向扩张，但芝加哥联储活动与扩散指标低于趋势。'],
    speed: '减速',
    period,
    probability: live ? 0.05 : 0.9999,
    inputs: codes.slice(0, 4),
    coverage: 101,
    total: 115,
    up: 5,
    down: 0,
    covered: 5,
    axes,
    future: { target: '2027-11-01', probability: 0.17, beatsBase: false },
  }
  const fit = {
    trainStart: '1967-02-01',
    trainEnd: '2024-11-01',
    trainN: 690,
    recessionN: 85,
    base: 0.12,
  }
  const activity = {
    ...fit,
    previous: 0.03,
    leaveOneOut: { PAYEMS: 0.11, INDPRO: 0.02, W875RX1: 0.12, CE16OV: 0.045 },
    prior: 0.02,
  }
  const history = Array.from({ length: 120 }, (_, i) => {
    const cut = new Date(Date.UTC(2017, i + 1, 0)).toISOString().slice(0, 10)
    const est = {
      period: cut,
      target: cut,
      n: 4,
      base: 0.11,
      p: 0.06 + 0.85 * Math.exp(-Math.pow(i - 39, 2) / 3),
    }
    return { cut, truth: i === 39 ? 1 : 0, cycle: est, curve: est }
  }).filter((x) => x.cut <= asof)
  const result = {
    n: 100,
    first: '2017-01',
    last: '2024-11',
    recessionN: 2,
    episodes: 1,
    brier: 0.03575,
    baseline: 0.08119,
    auc: 0.917,
    missed: 1,
    falseAlarms: 3,
  }
  const prices = [
    ['XAU', '黄金现货', 3000, '美元/盎司'],
    ['DGS10', '10 年期美债', 4.36, '%'],
    ['DXY', '美元指数', 106.48, '点'],
    ['DFII10', '10 年实际利率', 2.01, '%'],
    ['BAMLH0A0HYM2', '高收益债利差', 4.17, '%'],
    ['VIXCLS', 'VIX 波动率', 18.7, '点'],
    ['DGS2', '2 年期美债', 3.5, '%'],
    ['T10YIE', '10 年通胀补偿', 2.5, '%'],
    ['DTWEXBGS', '广义美元指数', 122.4, '点'],
    ['DCOILWTICO', 'WTI 原油', 75, '美元/桶'],
    ['VXVCLS', '三个月隐波', 20, '点'],
    ['T10Y2Y', '10 年 − 2 年', 0.86, '%'],
  ].map(([key, title, value, unit]) => ({
    key,
    title,
    value: !live && key === 'XAU' ? null : value,
    cot:
      live && ['XAU', 'DGS10', 'DXY'].includes(key)
        ? {
            date: '2026-12-21',
            at: 1798740000,
            name: '测试合约',
            group: '非商业交易者',
            net: -1500,
            openInterest: 5000,
            share: -30,
            weekly: 120,
            url: 'https://example.com/cot',
          }
        : null,
    auction:
      live && key === 'DGS10'
        ? {
            date: '2026-12-10',
            at: 1798740000,
            maturity: '2036-11-01',
            amount: 40000000000,
            bidCover: 2.35,
            highYield: 4.165,
            indirect: 60.5,
            previousBidCover: 2.15,
            reopening: true,
            url: 'https://example.com/auction',
          }
        : null,
    samples:
      live && key === 'XAU'
        ? [
            [1798740000, 2995],
            [1798740300, 2998],
            [1798740600, 3000],
          ]
        : [],
    unit,
    stale: false,
    change: 0.6,
    month: -2.1,
    deltaUnit: unit === '%' ? 'bp' : '%',
    rows: [
      [period, value - 1],
      [asof, value],
    ],
    date: asof,
    url: 'https://example.com/',
    source: '模拟报价',
  }))
  const priorities = Array.from({ length: 20 }, (_, i) => ({
    key: i === 9 ? 'markets' : i === 10 ? 'earnings' : 'prices',
    label: i === 9 ? '等权相对市值加权 · 20 日' : '指标 ' + (i + 1),
    text: i === 10 ? null : '3.44%',
    date,
    source: i === 10 ? '等待授权数据' : '本机参考序列',
  }))
  const sources = codes.map((code, i) => ({
    code,
    date: period,
    through: asof,
    vintage: asof,
    status: i === 4 ? '尚无版本' : '有效',
  }))
  return {
    pending: false,
    head,
    activity,
    axes,
    breadth: { observations, covered: 5, faster: 1, slower: 4, comparable: 5 },
    prices,
    priorities,
    sources,
    scenarios: [
      {
        name: '软着陆',
        state: '待补',
        conditions: [{ name: '盈利样本', met: null }],
        focus: '检查企业报表。',
      },
    ],
    audit: {
      history,
      embargo: 24,
      activity: result,
      forecast: { ...result, brier: 0.14 },
      confirmation: {
        n: 100,
        confirmed: 70,
        abstained: 30,
        recessionN: 8,
        hit: 4,
        missed: 1,
        skipped: 3,
        falseAlarms: 2,
      },
    },
  }
}
