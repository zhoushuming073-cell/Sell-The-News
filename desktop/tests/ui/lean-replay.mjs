// Optional, read-only integration test against the separate LEAN QA workspace.
// No live bridge is attached. Every operation other than an explicit read fails closed.
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { chromium } from 'playwright-core'
import { installFixture } from './desktop-fixture.mjs'
import { progressiveServer } from './progressive-server.mjs'

const research = JSON.parse(
  execFileSync(
    'python3',
    [
      '-I',
      '-B',
      '-c',
      String.raw`
import json,pathlib,sqlite3,zlib,sys
sys.path.insert(0,'lab')
from channel_archive import catalog
db=sqlite3.connect(pathlib.Path('.tools/channel_lean_qa/app/Lab/lab.sqlite').resolve().as_uri()+'?mode=ro',uri=True)
db.execute('PRAGMA query_only=ON')
def docs(kind):
 for (body,) in db.execute('SELECT body FROM docs WHERE kind=? ORDER BY rowid DESC',(kind,)): yield json.loads(body)
wanted=['模板 1.8','模板 1.9','模板 both','模板 either','模板 rotation','动态市场 market_year','QA halted','QA ambiguous']
by_name={}
for r in docs('run'):
 if r['status']=='完成' and r['name'] in wanted and r.get('metrics',{}).get('openUtilization') is not None:
  by_name.setdefault(r['name'],r)
runs=[by_name[k] for k in wanted if k in by_name]
assert all(k in by_name for k in wanted[:2])
strategies=[s for s in docs('strategy') if any(r['strategyId']==s['id'] for r in runs)]
reports={r['id']:json.loads(zlib.decompress(db.execute('SELECT body FROM results WHERE id=?',(r['id'],)).fetchone()[0])) for r in runs}
print(json.dumps(dict(db=dict(strategies=strategies,runs=runs,presets=[]),reports=reports,watch=catalog(db),market=catalog(db,'market'))))
`,
    ],
    { encoding: 'utf-8', maxBuffer: 32 * 1024 ** 2 },
  ),
)
const { runs } = research.db
assert(research.watch.ready)
const server = await progressiveServer()
let browser
try {
  browser = await chromium.launch(
    process.env.CHROME_PATH ? { executablePath: process.env.CHROME_PATH } : { channel: 'chrome' },
  )
  const page = await browser.newPage({ viewport: { width: 1280, height: 800 } })
  const errors = []
  page.setDefaultTimeout(10000)
  page.on('pageerror', (e) => errors.push(e.message))
  await page.addInitScript({ content: 'window.leanData=' + JSON.stringify(research) + ';' })
  // Install the bridge before Vite loads the app. Use a single initializer to fix script order.
  await page.addInitScript({
    content:
      '(' +
      installFixture.toString() +
      ')();' +
      String.raw`
 const bridge=window.__TAURI_INTERNALS__
 const original=bridge.invoke
 window.readOnlyOps=[]
 bridge.invoke = async (cmd,input)=>{
  if(cmd!=='lab'||['init','intraday'].includes(input.op)) return original(cmd,input)
  const {op,data}=input
  const stored=window.leanData
  if(op==='list') return structuredClone(stored.db)
  if(op==='channel_catalog') return structuredClone(stored[data.signalSource||'watch'])
  if(op==='result') return structuredClone(stored.reports[data.id])
  if(op==='snapshot')return {}
  window.readOnlyOps.push(op)
  throw Error('Read-only QA rejected '+op)
 }
`,
  })
  await page.goto(server.resolvedUrls.local[0])
  const button = (name) => page.getByRole('button', { name, exact: true })
  const shot = async (name) => {
    if (process.env.UI_SCREENSHOTS)
      await page.screenshot({ path: process.env.UI_SCREENSHOTS + '/lean-' + name + '.png' })
  }
  const resize = async (width, height) => {
    await page.setViewportSize({ width, height })
    await page.waitForTimeout(80)
  }
  const overflow = async () =>
    assert.deepEqual(
      await page.evaluate(() =>
        [
          ...document.querySelectorAll(
            '.lab,.lab-content,.lab-tasks,.lab .tools,.vb,.vb-wrap,.vb-scroll,.vb-toolbar,.vb-foot,.results-page,.result-tabs,.execution-audit,.execution-audit .strip',
          ),
        ]
          .filter((el) => el.scrollWidth > el.clientWidth + 2)
          .map((el) => [el.className, el.clientWidth, el.scrollWidth]),
      ),
      [],
    )
  await button('回测实验室').click()
  if (research.market.ready) {
    await page.locator('.vb-stamp').waitFor()
    assert.equal(await button('动态美股').getAttribute('aria-pressed'), 'true')
    assert(await page.getByLabel('限制 Beta').isChecked())
    await shot('market')
    await button('原 100 股').click()
  }
  await page.getByText(/14,900 条判断/).waitFor()
  await shot('builder')
  await button('任务记录').click()
  await button('新建回测').click()
  await button('开始回测').click()
  await button('取消').click()
  for (const [i, r] of runs.entries()) {
    await button('任务记录').click()
    const row = page.locator('.lab-tasks tr').filter({ hasText: r.name }).first()
    if (i === 0) {
      await resize(840, 540)
      await overflow()
      await shot('tasks')
      await row.getByLabel('记录管理').selectOption('按此搭建')
      await page.getByText(/14,900 条判断/).waitFor()
      assert.equal(
        await page.getByLabel('最长持有日', { exact: true }).inputValue(),
        String(r.config.maxDays),
      )
      assert(await button('开始回测').isEnabled())
      assert.equal(await page.getByLabel('限制 Beta').isChecked(), r.config.params.use_beta)
      await button('开始回测').click()
      await button('取消').click()
      await button('任务记录').click()
      await resize(1280, 800)
    }
    await row.getByText('查看结果').click()
    const report = research.reports[r.id]
    const audit = report.audit
    await page.locator('.results-page canvas').first().waitFor()
    if (i === 0 || r.config.market) await shot('result-' + i)
    await button('指标').click()
    await page.getByText('同期基准对照').waitFor()
    assert((await page.locator('.lab-benchmarks tbody tr').count()) >= 2)
    if (i === 0) await shot('benchmark')
    await button('成交核验').click()
    await page.locator('.execution-audit').waitFor()
    if (audit.channels) {
      const selected = page.getByLabel('核验类别')
      await selected.selectOption('次开超限')
      assert.equal(await page.locator('.execution-audit tbody tr').count(), audit.channels.skippedOpen)
      await selected.selectOption('触中线')
      assert.equal(await page.locator('.execution-audit tbody tr').count(), audit.channels.midExits)
      if (i === 0) await shot('exits')
      await selected.selectOption('全部')
    }
    if (i < 2) {
      for (const [w, h] of [
        [840, 540],
        [1040, 700],
        [1280, 800],
      ]) {
        await resize(w, h)
        await overflow()
        if (i === 0) await shot('orders-' + w)
      }
    }
    await page.locator('.audit-link').click()
    await page.getByText('交易与账户复核').waitFor()
    if (audit.channels) await page.getByText('与封存清单一致').waitFor()
    if (audit.execution.terminalStale) await page.getByText(/终值包含沿用/).waitFor()
    if (i === 0) await shot('audit')
    await button('逐日回放').click()
    await page
      .getByText(/开盘仓位/)
      .first()
      .waitFor()
    console.log('✓', r.name, report.days.length + ' days', audit.execution.fills + ' fills')
  }
  assert.deepEqual(errors, [])
  assert.deepEqual(await page.evaluate(() => window.readOnlyOps), [])
} finally {
  await browser?.close()
  await server.close()
}
