// Use real IPC worker requests against local read-only snapshots, NEVER the production review database.
import assert from 'node:assert/strict'
import { execFile } from 'node:child_process'
import { mkdtemp, mkdir, rm, symlink, access } from 'node:fs/promises'
import { join, resolve } from 'node:path'
import { tmpdir, homedir } from 'node:os'
import { chromium } from 'playwright-core'
import { progressiveServer } from '../ui/progressive-server.mjs'

const host = resolve(process.env.V7_INPUT || '.tools/channels7/active')
const worker = resolve('channels/worker.py')
const python =
  process.env.PY ||
  join(homedir(), 'Library/Application Support/com.sellthenews.desktop/Research/venv/bin/python')
const out = resolve(process.env.V7_SHOTS || '.tools/channels7/studio')
const temp = await mkdtemp(join(tmpdir(), 'stn-review-test-'))
const files = join(temp, 'Reversal/v7')
const server = await progressiveServer()
let browser, page
const errors = [],
  calls = []
try {
  await mkdir(files, { recursive: true })
  await mkdir(out, { recursive: true })
  for (const f of ['market.sqlite', 'signals.sqlite']) {
    await access(join(host, f))
    await symlink(join(host, f), join(files, f))
  }
  browser = await chromium.launch(
    process.env.CHROME_PATH ? { executablePath: process.env.CHROME_PATH } : { channel: 'chrome' },
  )
  page = await browser.newPage({ viewport: { width: 1360, height: 830 }, locale: 'zh-CN' })
  page.on('pageerror', (e) => {
    errors.push(e.message)
    console.error(e.message)
  })
  page.on('console', (e) => {
    if (e.type() === 'error') console.error(e.text())
  })
  page.setDefaultTimeout(8000)
  await page.exposeFunction(
    'channelInvoke',
    (data) =>
      new Promise((ok, fail) => {
        if (
          ![
            'info',
            'board',
            'rounds',
            'card',
            'save',
            'undo',
            'tag',
            'center',
            'switch',
            'reveal',
            'auto',
            'train',
            'audit',
            'history',
            'records',
            'progress',
          ].includes(data.op)
        )
          return fail(new Error('no external writes'))
        const start = Date.now()
        const child = execFile(
          python,
          ['-IBu', worker],
          {
            env: { ...process.env, STN_CHANNEL_BASE: temp, STN_CHANNEL_TRACE: '1' },
            maxBuffer: 5000000,
          },
          (err, std, str) => {
            if (err) {
              console.error(str)
              return fail(err)
            }
            const r = JSON.parse(std)
            if (r.error) {
              console.error(str)
              errors.push(r.error)
              return fail(new Error(r.error))
            }
            calls.push({ op: data.op, ms: Date.now() - start, data, r })
            return ok(r)
          },
        )
        child.stdin.end(JSON.stringify(data))
      }),
  )
  await page.addInitScript(() => {
    window.__TAURI_INTERNALS__ = { invoke: (op, p) => window.channelInvoke(p.data) }
  })
  const sel = (s) => page.locator(s),
    btn = (name) => page.getByRole('button', { name, exact: true })
  const calm = () =>
    page.evaluate(
      () =>
        new Promise((done) =>
          requestAnimationFrame(() => requestAnimationFrame(() => requestAnimationFrame(done))),
        ),
    )
  const shot = async (title, width = 1360, height = 830) => {
    await page.setViewportSize({ width, height })
    await calm()
    await page.screenshot({ path: join(out, title + '.png') })
    const overflow = await page.evaluate(() =>
      [
        ...document.querySelectorAll(
          '.v7,.v7-nav,.v7-toolbar,.v7-status,.v7-card,.v7-feedback,.v7-feedback-scroll,.v7-center,.v7-scores,.v7-context,.v7-steps',
        ),
      ]
        .filter((x) => x.clientWidth && x.scrollWidth > x.clientWidth + 3)
        .map((x) => [x.className, x.scrollWidth, x.clientWidth]),
    )
    if (overflow.length) console.log(title, 'overflow', overflow)
  }
  const idle = () =>
    sel('.v7-feedback header [role=status]').filter({ hasNotText: '正在保存' }).waitFor()
  const card = async () => {
    await sel('.v7-caption strong').waitFor()
    await idle()
    await calm()
    return sel('.v7-caption strong').innerText()
  }
  await page.goto(server.resolvedUrls.local[0] + 'tests/channels/studio.html')
  const s = await card()
  console.log('First', s, await sel('.v7-counts').innerText())
  await shot('monitor')
  await shot('monitor-small', 840, 540)
  await shot('monitor-medium', 1100, 670)
  await shot('monitor-laptop', 1280, 745)
  await btn('通道太窄').click()
  await idle()
  const saved = calls.find((c) => c.op === 'save')?.r
  assert.ok(saved && saved.personal.shape < saved.before.shape)
  console.log(
    'Learn',
    saved.before.shape,
    saved.personal.shape,
    'entry',
    saved.before.entry,
    saved.personal.entry,
    saved.related.slice(0, 1),
  )
  await shot('learned')
  await btn('撤销上次反馈').click()
  await idle()
  assert.equal(calls.find((c) => c.op === 'undo').r.personal.shape, saved.before.shape)
  await btn('每日学习').click()
  await sel('.v7-blind').waitFor()
  await card()
  assert.equal(await sel('.v7-steps button').count(), 10)
  assert.equal(await sel('.cc-track').count(), 0)
  await shot('daily')
  await shot('daily-small', 840, 540)
  const d = await card()
  await btn('完美箱体').click()
  await idle()
  assert.equal(await sel('.v7-progress-text').innerText(), '每日 1 / 10')
  await btn('看模型').click()
  await sel('.v7-scores').waitFor()
  await btn('隐藏模型').click()
  await sel('.v7-blind').waitFor()
  await page.keyboard.press('Enter')
  await page.waitForFunction(
    (s) =>
      document.querySelector('.v7-caption strong')?.innerText &&
      document.querySelector('.v7-caption strong').innerText !== s,
    d,
  )
  await btn('第 1 张').click()
  await page.waitForFunction((s) => document.querySelector('.v7-caption strong')?.innerText === s, d)
  assert.equal(await btn('完美箱体').getAttribute('aria-pressed'), 'true')
  await shot('daily-saved', 1280, 720)
  await page.getByLabel('卡片备注').fill('回踩后支撑')
  await btn('保存并下一张').click()
  await page.waitForFunction((s) => {
    const next = document.querySelector('.v7-caption strong')?.innerText
    return next && next !== s
  }, d)
  await btn('第 1 张').click()
  await page.waitForFunction(
    () => document.querySelector('[aria-label="卡片备注"]')?.value === '回踩后支撑',
  )
  await btn('买点复盘').click()
  await sel('.v7-item small').first().waitFor()
  await card()
  await shot('history')
  await shot('history-small', 840, 540)
  await page.setViewportSize({ width: 1360, height: 830 })
  await page.getByLabel('截止交易日').fill('2026-11-20')
  await page.waitForFunction(() =>
    document.querySelector('.v7-caption small')?.innerText.includes('2026-11-20'),
  )
  await btn('跳过').click()
  await idle()
  await btn('后 10 日').click()
  await sel('.v7-outcomes').waitFor()
  assert.equal(await sel('.v7-trail button').count(), 11)
  await btn('回放 2026-11-23').click()
  assert.equal(await sel('.v7-verdict-line time').innerText(), '11-23')
  await sel('.v7-trail button').last().click()
  await shot('after')
  await shot('after-small', 840, 540)
  await btn('持续失效').click()
  await idle()
  await btn('模型中心').click()
  await sel('.v7-models').waitFor()
  await btn('训练候选版').click()
  await sel('.v7-release').waitFor()
  await page.waitForFunction(() => !document.querySelector('.v7-running'))
  await sel('.v7-release summary').first().click()
  await shot('center')
  await shot('center-small', 840, 540)
  await btn('标注记录').click()
  await page.waitForFunction(() => document.querySelector('.v7')?.innerText.includes('持续失效'))
  await shot('history-log')
  await page.getByLabel('查询标注').fill('回踩后支撑')
  await page.waitForFunction(() => document.querySelectorAll('.v7-records button').length === 1)
  assert.ok((await sel('.v7-records').innerText()).includes(d))
  assert.equal(await btn('备份到下载').count(), 1)
  await btn('策略回测').first().click()
  assert.equal(await page.locator('body').getAttribute('data-lab'), 'either')
  console.log('ms', calls.map((c) => c.op + '/' + c.ms).join(' '))
  assert.deepEqual(errors, [])
} catch (e) {
  if (page) {
    await page.screenshot({ path: join(out, 'failure.png') })
    console.error((await page.locator('body').innerText()).slice(0, 580))
  }
  throw e
} finally {
  await browser?.close()
  await server.close()
  await rm(temp, { force: true, recursive: true })
}
