import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import test from 'node:test'
import {
  channelDraft,
  canRestore,
  timingFor,
  selectTiming,
  configFor,
  newDraft,
  fromPreset,
  issueFor,
  symbolsFor,
  sourceFor,
  planPresets,
  replayCaveat,
  summaryName,
} from '../src/lab/planBuilder.ts'
import {
  channelTemplate,
  filteredChannelTemplate,
  rotationTemplate,
} from '../src/lab/ChannelTemplate.ts'
import { compareBenchmarks } from '../src/lab/benchmarks.ts'
import { signalForTrade } from '../src/lab/signalLink.ts'

test('trade review requires the matched channel purchase and its immediately preceding session', () => {
  const signal = '2026-05-26',
    entryDate = '2026-05-27'
  const trade = { symbol: 'OLD', exitSymbol: 'NEW', entryOrder: 29, signal, entryDate }
  const buy = {
    id: 29,
    symbol: 'OLD',
    date: entryDate,
    signal,
    kind: 'channel',
    qty: 20,
    phase: 'open',
    status: '成交',
  }
  const result = {
    audit: { channels: { scope: 'market', fingerprint: 'content' } },
    orders: [buy],
    days: [{ date: signal }, { date: entryDate }],
  }
  const config = { signals: true, signalSource: 'market' }
  const snapshot = {
    scope: 'market',
    fingerprint: 'content',
    revision: 'original',
    start: signal,
    end: entryDate,
  }
  const link = { symbol: 'OLD', pool: 'market', day: signal, revision: 'original' }
  assert.deepEqual(signalForTrade(trade, result, config, snapshot), link)
  const oldTrade = { ...trade, entryOrder: undefined, entry: 47.5, entryQty: 20 }
  const oldBuy = { ...buy, fill: 47.5 }
  assert.deepEqual(signalForTrade(oldTrade, { ...result, orders: [oldBuy] }, config, snapshot), link)
  assert.equal(
    signalForTrade(
      oldTrade,
      { ...result, orders: [oldBuy, { ...oldBuy, kind: 'target' }] },
      config,
      snapshot,
    ),
    undefined,
  )
  assert.equal(
    signalForTrade(oldTrade, { ...result, orders: [{ ...oldBuy, fill: 47.6 }] }, config, snapshot),
    undefined,
  )
  assert.equal(
    signalForTrade(oldTrade, { ...result, orders: [{ ...oldBuy, qty: 19 }] }, config, snapshot),
    undefined,
  )
  const fixed = { ...result, audit: { channels: { scope: 'watch', fingerprint: 'content' } } }
  assert.deepEqual(
    signalForTrade(
      trade,
      fixed,
      { signals: true, signalSource: 'watch' },
      { ...snapshot, scope: 'watch', revision: undefined },
    ),
    { ...link, pool: 'fixed', revision: undefined },
  )
  assert.equal(signalForTrade(trade, result, config, { ...snapshot, scope: 'watch' }), undefined)
  assert.equal(signalForTrade(trade, result, config, { ...snapshot, fingerprint: 'other' }), undefined)
  assert.equal(signalForTrade(trade, result, config, { ...snapshot, start: entryDate }), undefined)
  assert.equal(signalForTrade(trade, result, { signals: false }, snapshot), undefined)
  assert.equal(
    signalForTrade(trade, { ...result, days: [{ date: entryDate }] }, config, snapshot),
    undefined,
  )
  assert.equal(signalForTrade({ ...trade, signal: entryDate }, result, config, snapshot), undefined)
  assert.equal(signalForTrade({ ...trade, symbol: 'NEW' }, result, config, snapshot), undefined)
  for (const diff of [
    { id: 27 },
    { kind: 'target' },
    { qty: -20 },
    { phase: 'close' },
    { status: '取消' },
    { signal: entryDate },
    { symbol: 'NEW' },
    { date: signal },
  ])
    assert.equal(
      signalForTrade(trade, { ...result, orders: [{ ...buy, ...diff }] }, config, snapshot),
      undefined,
    )
})

test('benchmark comparison uses stored complete paths, engine annualization, and no forward-fill', () => {
  const samples = Array.from({ length: 252 }, (_, i) => ({
    bench: { SPY: i === 1 ? 150 : i === 2 ? 90 : 110, QQQ: i === 1 ? undefined : 200 },
  }))
  const [spy, ...rest] = compareBenchmarks(samples, 100, 'SPY')
  assert.equal(spy.name, 'SPY')
  assert(Math.abs(spy.total - 0.1) < 1e-10)
  assert(Math.abs(spy.drawdown + 0.4) < 1e-10)
  assert.equal(spy.cagr, spy.total)
  assert.deepEqual(rest, [])
  assert.deepEqual(compareBenchmarks([], 100, 'SPY'), [])
})

test('warm-up, adjustment and fitting limits are surfaced for the selected interval', () => {
  const early = { signals: true, signalSource: 'market', start: '2016-01-04', end: '2016-06-30' }
  for (const item of [
    '历史缺口',
    '复权',
    '2026',
    '事后标注',
    '2016-01-04',
    '03-30',
    '07-05',
    '126 日 Beta',
  ])
    assert.ok(replayCaveat(early).includes(item), item)
  const recent = replayCaveat({
    ...early,
    signalSource: 'watch',
    start: '2026-06-01',
    end: '2026-12-31',
  })
  assert.match(recent, /固定名单/)
  assert.match(recent, /全复权/)
  const raw = replayCaveat(early, 'asof_raw')
  assert.match(raw, /当日原价及当时已知、已生效/)
  assert.doesNotMatch(raw, /全复权/)
  assert.doesNotMatch(recent, /2016/)
  assert.equal(replayCaveat({ ...early, signals: false }), '')
})

const catalog = {
  ready: true,
  days: 149,
  start: '2026-06-01',
  end: '2026-12-31',
  symbols: ['AAA', 'BB.B', 'CCC'],
  fingerprint: 'abc',
  v18: 12,
  v19: 14,
  both: 4,
}
const defaults = {
  mode: 'split',
  symbols: ['SPY'],
  market: true,
  feeCap: 0.5,
  intraday: true,
  params: { x: 1 },
}
test('default market, reversal launch range, deselected Beta and existing custom settings survive handoffs', () => {
  const first = channelDraft({})
  assert.equal(first.signalSource, 'market')
  assert.equal(first.useBeta, true)
  assert.equal(first.beta, 2)
  const prior = { ...first, useBeta: false, beta: 2.8, pool: 'custom', symbols: 'AAA', days: 5 }
  const watch = channelDraft(
    { model: '1.9', channelRange: { scope: 'watch', start: '2026-06-04', end: '2026-08-11' } },
    prior,
  )
  assert.equal(watch.signalSource, 'watch')
  assert.equal(watch.model, '1.9')
  assert.equal(watch.pool, 'covered')
  assert.equal(watch.symbols, '')
  assert.equal(watch.days, 5)
  assert.equal(watch.useBeta, false)
  assert.deepEqual(fromPreset(configFor(watch, defaults, catalog), catalog), watch)
  const jump = channelDraft(
    { model: 'both', channelRange: { scope: 'market', start: '2018-01-02', end: '2018-09-11' } },
    watch,
  )
  assert.equal(jump.signalSource, 'market')
  assert.equal(jump.model, 'both')
  assert.equal(jump.start, '2018-01-02')
  assert.equal(jump.end, '2018-09-11')
  assert.equal(jump.useBeta, false)
  assert.equal(jump.beta, 2.8)
})
test('visual plan converts to a self-contained, reproducible snapshot for each model', () => {
  for (const model of ['1.8', '1.9', 'both', 'either']) {
    const d = {
      ...newDraft(catalog, model, 'channel', 'watch'),
      stop: 3.5,
      take: 7.85,
      days: 8,
      useBeta: true,
      beta: 1.45,
      strict19: true,
      weights: 'score',
      frequency: 'week',
      fee: 2,
      slip: 3,
    }
    const c = configFor(d, defaults, catalog)
    assert.equal(issueFor(d, catalog), '')
    assert.deepEqual(c.symbols, catalog.symbols)
    assert.equal(c.market, false)
    assert.equal(c.mode, 'raw')
    assert.equal(c.dividend, 'payable')
    assert.equal(c.frequency, 'day')
    assert.equal(c.execution, 'open')
    assert.equal(c.dayProtection, true)
    assert.equal(c.signals, true)
    assert.equal(c.params.source, model)
    assert.equal(c.params.scan, 'week')
    assert.equal(c.params.min_beta, 1.45)
    assert.equal(c.maxDays, 8)
    assert.equal(c.feeBps, 2)
    assert.equal(c.slipBps, 3)
    assert.equal(c.feeCap, 0)
    assert.equal(c.intraday, false)
    assert.deepEqual(fromPreset(c, catalog), d)
    assert.deepEqual(sourceFor(d), { 'main.py': channelTemplate })
    assert.match(summaryName(d), /前 3 只/)
  }
  const d = newDraft(catalog, '1.8', 'rotation')
  const c = configFor(d, defaults, catalog)
  assert.equal(c.signals, false)
  assert.equal(c.frequency, 'month')
  assert.equal(c.market, false)
  assert.deepEqual(fromPreset(c, catalog), d)
  assert.deepEqual(sourceFor(d), { 'main.py': rotationTemplate })
})
test('V7 review, monitor, strict, single-model and continuation filters map to executable parameters', () => {
  const range = { scope: 'watch', start: catalog.start, end: catalog.end, direction: 'down' }
  const previous = { ...newDraft(catalog), firstOnly: false, useBeta: false, days: 8, direction: 'up' }
  for (const [panel, filter, model, timing, source] of [
    ['history', 'v18', '1.8', 'first', '1.8'],
    ['history', 'consensus', 'both', 'first', 'both'],
    ['history', 'split', 'either', 'splitFirst', 'split'],
    ['monitor', 'consensus', 'both', 'all', 'both'],
    ['monitor', 'split', 'either', 'split', 'split'],
    ['monitor', 'active', 'either', 'all', 'either'],
    ['monitor', 'follow', 'either', 'follow', 'follow'],
    ['monitor', 'first', 'either', 'first', 'either'],
    ['monitor', 'strict', '1.9', 'all', '1.9'],
  ]) {
    const d = channelDraft({ model, channelRange: { ...range, panel, filter, search: 'b.b' } }, previous)
    assert.equal(timingFor(d), timing)
    assert.equal(timingFor({ ...d, ...selectTiming(timing) }), timing)
    const c = configFor(d, defaults, catalog)
    assert.deepEqual(c.symbols, ['BB.B'])
    assert.equal(c.params.direction, 'down')
    assert.equal(c.params.source, source)
    assert.equal(c.params.first_only, timing === 'first' || timing === 'splitFirst')
    assert.equal(c.params.use_beta, false)
    assert.equal(c.maxDays, 8)
    const restored = fromPreset(c, catalog)
    assert.equal(timingFor(restored), timing)
    assert.deepEqual(configFor(restored, defaults, catalog), c)
    assert(canRestore(c, { project: sourceFor(d) }))
    if (filter === 'strict') {
      assert.equal(c.params.shape_min, 80)
      assert.equal(c.params.entry_min, 80)
      assert.equal(c.params.strict19, true)
      assert.equal(sourceFor(d)['main.py'], filteredChannelTemplate)
    }
  }
  const monitor = (extras) =>
    channelDraft({ model: 'either', channelRange: { ...range, panel: 'monitor', ...extras } }, previous)
  const watch = monitor({ filter: 'watch', watch: ['aaa', 'OTHER'] })
  assert.deepEqual(configFor(watch, defaults, catalog).symbols, ['AAA'])
  assert.match(issueFor(monitor({ search: 'ZZZ' }), catalog), /无匹配/)
  assert.match(issueFor(monitor({ filter: 'watch', watch: [] }), catalog), /无匹配/)
  assert.match(issueFor(monitor({ direction: 'absent' }), catalog), /无通道/)
  for (const filter of ['formed', 'changed', 'lost', 'personal'])
    assert.match(monitor({ filter }).origin, /不参与回测/)
})
test('visual presets only restore compatible, matching strategy snapshots', () => {
  const d = newDraft(catalog, '1.9')
  const cfg = configFor(d, defaults, catalog)
  const db = {
    strategies: [
      { id: 'match', project: sourceFor(d) },
      { id: 'edited', project: { 'main.py': channelTemplate + '# changed' } },
    ],
    presets: [
      { id: 'one', strategyId: 'match', config: cfg },
      { id: 'two', strategyId: 'edited', config: cfg },
      { id: 'three', strategyId: 'match', config: { ...cfg, dayProtection: false } },
    ],
  }
  db.presets.push({ id: 'custom', strategyId: 'match', config: { ...cfg, feeShare: 0.01 } })
  assert.deepEqual(
    planPresets(db).map((p) => p.id),
    ['one'],
  )
})
test('uncovered dates, symbols, invalid thresholds and missing catalogs fail closed', () => {
  const d = newDraft(catalog)
  assert.match(issueFor(d), /尚未就绪/)
  assert.match(issueFor(d, { ...catalog, days: 1 }), /两个交易日/)
  assert.match(issueFor({ ...d, start: '2026-05-31' }, catalog), /信号覆盖/)
  assert.match(issueFor({ ...d, pool: 'custom', symbols: 'AAA,DDD' }, catalog), /DDD/)
  assert.match(issueFor({ ...d, direction: 'range' }, catalog), /V1.8/)
  assert.match(issueFor({ ...d, model: '1.9', shape: 100, strict19: true }, catalog), /高于 100/)
  for (const diff of [
    { stop: 100 },
    { take: -1 },
    { slip: 10000 },
    { fee: -1 },
    { count: 0 },
    { days: 1.1 },
    { gross: 101 },
    { useBeta: true, beta: NaN },
    { cap: 0 },
    { capital: Infinity },
  ])
    assert.notEqual(issueFor({ ...d, ...diff }, catalog), '')
  const messy = { ...d, pool: 'custom', symbols: 'aaa, BB.B aaa，ccc' }
  assert.deepEqual(symbolsFor(messy, catalog), catalog.symbols)
  const code = { ...messy, symbols: 'AAA"); import os' }
  assert.notEqual(issueFor(code, catalog), '')
  assert.deepEqual(sourceFor(code), sourceFor(d))
})
test('dynamic point-in-time market uses empty symbols, selected subsets stay explicit', () => {
  const dynamic = {
    ...catalog,
    symbols: [...catalog.symbols, ...Array.from({ length: 700 }, (_, i) => 'S' + i)],
  }
  const d = { ...newDraft(dynamic, '1.9'), signalSource: 'market' }
  assert.equal(issueFor(d, dynamic), '')
  const all = configFor(d, defaults, dynamic)
  assert.equal(all.market, true)
  assert.deepEqual(all.symbols, [])
  assert.deepEqual(fromPreset(all, dynamic), d)
  const one = configFor({ ...d, pool: 'custom', symbols: 'BB.B' }, defaults, dynamic)
  assert.equal(one.market, false)
  assert.equal(one.signalSource, 'market')
  assert.deepEqual(one.symbols, ['BB.B'])
  assert.equal(fromPreset(one, dynamic).pool, 'custom')
  assert.match(issueFor({ ...d, pool: 'custom', symbols: dynamic.symbols.join(',') }, dynamic), /512/)
})

function execute(script, template = channelTemplate) {
  // Only run the checked-in constant source against a fake daily context.
  const result = spawnSync('python3', ['-I', '-B', '-c', script], { input: template, encoding: 'utf8' })
  assert.equal(result.status, 0, result.stderr || String(result.error || 'Python smoke test failed'))
}
const prelude = String.raw`
import sys
from types import SimpleNamespace
exec(compile(sys.stdin.read(), "template.py", "exec"))
class Fake:
    def __init__(self, **changes):
        self.config=dict(signals=True,dayProtection=True,frequency="day",execution="open",maxNames=3,maxGross=.9,maxWeight=1)
        self.params={**PARAMS,**changes}
        self.date='2026-06-01'
        self.bars={}
        self.positions={}
        self.signals={}
        self.state={}
        self.equity=100
        self.cash=100
        self.receivable=0
        self.entries=[]
        self.accepted=[]
    def candidate(self,s,**kw): self.accepted.append((s,kw))
    def channel_entry(self,s,w,**kw): self.entries.append((s,w,kw))
    def add(self,s='AAA',**kw):
        self.bars[s]=SimpleNamespace(volume=100,close=20)
        self.signals[s]={**dict(v0='up',v18_signal=True,v18_pass=True,v18_first=True,v18_quality=.72,
           v19_signal=True,v19_first=True,v19_shape=84,v19_entry=82,v0_close_pos=.12,beta=2.1),**kw}
`
test('Python templates apply gates, true strict comparison, common signals and single allocation', () => {
  execute(
    prelude +
      String.raw`
for mode,version,score in [('1.8','1.8',72),('1.9','1.9',82),('both','1.9',72),('either','1.9',82)]:
    x=Fake(source=mode)
    x.add()
    on_close(x)
    assert len(x.entries)==1
    s,w,p=x.entries[0]
    assert s=='AAA' and abs(w-.3)<1e-9 and p['version']==version and p['score']==score
    assert p['skip_mid'] and p['take_mid']
x=Fake(source='1.9',use_beta=True,min_beta=2,shape_min=80,entry_min=80,strict19=True)
x.add('EXACT',v19_shape=80)
x.add('OVER',v19_shape=80.1)
x.add('AT_MID',v0_close_pos=.5)
x.add('BETA_EQUAL',beta=2.0)
x.add('BETA_MISSING',beta=None)
x.add('HELD')
x.positions['HELD']={}
on_close(x)
assert [e[0] for e in x.entries]==['OVER']
x=Fake(source='both')
x.add('A',v18_first=False)
x.add('B',v19_signal=False)
on_close(x)
assert x.entries==[]
x=Fake(source='either')
x.add('B',v19_signal=False,v19_entry=None,v19_shape=None)
on_close(x)
assert x.entries[0][2]['version']=='1.8'
`,
  )
})
test('daily state excludes repeat signals, respects slot limits and does not recycle unsettled proceeds', () => {
  execute(
    prelude +
      String.raw`
x=Fake(source='1.9',shape_min=75)
for d in range(1,8):
    x.date='2026-06-%02d'%d
    x.signals={}
    if d in (1,2,3,7):
        x.add()
    on_close(x)
    assert len(x.entries)==(1 if d<7 else 2)
x=Fake(source='1.8',v18_min=65)
for d,issuer in [('2026-06-01','issuer-a'),('2026-06-02','issuer-a'),('2026-06-03','issuer-b')]:
    x.date=d
    x.add(asset_id=issuer)
    on_close(x)
assert len(x.entries)==2
x=Fake(source='1.8',daily_pct=30,weights='score')
x.positions['HOLD']={}
x.cash=25
x.receivable=5
x.add('A',v18_quality=.7)
x.add('B',v18_quality=.83)
x.add('C',v18_quality=.9)
on_close(x)
assert [r[0] for r in x.entries]==['C','B']
assert abs(sum(r[1] for r in x.entries)-.2)<1e-9
assert x.entries[0][1] > x.entries[1][1]
x=Fake(source='1.8',scan='week')
x.add()
for d in ('2026-06-01','2026-06-02','2026-06-08'):
    x.date=d
    on_close(x)
assert len(x.entries)==2
`,
  )
})
test('V7 split and follow exclude double hits and obey original strict signals', () => {
  execute(
    prelude +
      String.raw`
def signals(**kwargs):
    x=Fake(**kwargs)
    x.add('BOTH')
    x.add('V18',v19_signal=False,v19_first=False)
    x.add('V19',v18_signal=False,v18_first=False)
    x.add('TRACK',v18_first=False,v19_first=False)
    x.add('MIX',v18_first=False)
    x.add('NONE',v18_signal=False,v18_first=False,v19_signal=False,v19_first=False)
    on_close(x)
    return {s:p['version'] for s,w,p in x.entries}
assert signals(source='split',first_only=True)=={'V18':'1.8','V19':'1.9','MIX':'1.9'}
assert signals(source='split',first_only=False)=={'V18':'1.8','V19':'1.9'}
assert signals(source='follow',first_only=False)=={'TRACK':'1.9'}
x=Fake(source='1.9',strict19=True,shape_min=80,entry_min=80,first_only=False)
x.add('EXACT',v19_entry=80)
x.add('FROZEN_OFF',v19_signal=False,v19_first=False)
x.add('REPEAT',v19_first=False)
on_close(x)
assert [s for s,w,p in x.entries]==['REPEAT']
x=Fake(source='follow',first_only=False,shape_min=80,v18_min=60)
for d in ('2026-06-01','2026-06-02'):
    x.date=d
    x.add()
    on_close(x)
assert len(x.entries)==1
`,
    filteredChannelTemplate,
  )
})
test('rotation template filters missing history and exits symbols outside the rank', () => {
  execute(
    prelude +
      String.raw`
x=Fake(lookback=3)
x.config['maxNames']=1
for s in ['A','B','C']: x.add(s)
x.history=lambda s,n: {'A':[10,10,12,14],'B':[10,10,10,11],'C':[1,2,30]}[s]
x.positions={'B':1}
x.close=lambda s,reason:x.entries.append(('sell',s))
x.target=lambda s,w,*args,**kw:x.entries.append(('buy',s,w))
on_close(x)
assert x.entries==[('sell','B'),('buy','A',.9)]
`,
    rotationTemplate,
  )
})
