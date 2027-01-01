const { chromium } = require('playwright')
const { execFile } = require('node:child_process')
const { promisify } = require('node:util')
const exec = promisify(execFile)
const assert = require('node:assert/strict')
const { resolve } = require('node:path')
;(async () => {
  const { preview } = await import('vite')
  const server = await preview({ preview: { host: '127.0.0.1', port: 0 } })
  const b = await chromium.launch({ channel: 'chrome', headless: true })
  try {
    const p = await b.newPage({ viewport: { width: 1280, height: 760 } })
    const errors = []
    p.on('pageerror', (e) => {
      console.log(e.message)
      errors.push(e.message)
    })
    const call = async (op, args = {}) => {
      if (
        ![
          'day_tick',
          'day_view',
          'day_status',
          'train',
          'cancel',
          'resume',
          'doctor',
          'status',
          'audit',
          'source',
          'replay',
          'outcome',
          'setup',
          'result',
          'activate',
          'neighbors',
          'backtest',
          'evaluate',
          'scan',
        ].includes(op)
      )
        throw Error('unexpected op')
      const { stdout } = await exec('/bin/bash', ['scripts/reversal.sh', op, JSON.stringify(args)], {
        maxBuffer: 16000000,
      })
      return JSON.parse(stdout)
    }
    await p.exposeFunction('invokeLocal', async (name, options) => {
      if (name === 'preferences') return { symbol: 'NVDA', watch: ['NVDA', 'MRNA'] }
      if (name !== 'reversal') return null
      let { op, ...args } = options.data
      return call(op, args)
    })
    await p.addInitScript(() => {
      window.__TAURI_INTERNALS__ = { invoke: (cmd, args) => window.invokeLocal(cmd, args) }
    })
    await p.goto('http://127.0.0.1:' + server.httpServer.address().port)
    const click = async (name) => {
      console.log('click', name)
      return p.getByRole('button', { name, exact: true }).first().click()
    }
    p.setDefaultTimeout(45000)
    try {
      await click('反转研究室')
      await click('模型与研究')
      await click('初始化')
      await p.getByText('初始化完成').waitFor()
      await click('环境诊断')
      await p.getByText(/PyTorch/).waitFor()
      if (!process.env.RL_SHORT) {
        await click('快速验证 · 5 股')
        await p
          .getByText(/任务已加入/)
          .first()
          .waitFor()
        console.log('training submitted')
      }
      p.setDefaultTimeout(60000)
      await click('反转雷达')
      await p.getByLabel('股票池').selectOption('custom')
      await p.getByLabel('指定股票').fill('NVDA,MRNA')
      await click('扫描股票池')
      await p.getByText('成功 2', { exact: false }).first().waitFor({ timeout: 180000 })
      await p.getByPlaceholder('代码 / 状态 / 撤销').fill('NVDA')
      await p.screenshot({ path: resolve('.tools/rv-radar.png') })
      await click('NVDA')
      await p.locator('.rvchart canvas').first().waitFor()
      await p.screenshot({ path: resolve('.tools/rv-detail.png') })
      await click('查看事后结果')
      await p.getByText(/事后 ·/).waitFor()
      const before = await p.locator('.rvslider').inputValue()
      await p.keyboard.press('ArrowLeft')
      assert.equal(+(await p.locator('.rvslider').inputValue()), +before - 1)
      assert.equal(await p.getByText(/事后 ·/).count(), 0)
      await p.keyboard.press('ArrowRight')
      await click('查找相似路径')
      await p.getByText(/历史频率/).waitFor()
      await p.screenshot({ path: resolve('.tools/rv-near.png') })
      await click('回放')
      await p.locator('.rvchart canvas').first().waitFor()
      await click('浅色')
      await p.setViewportSize({ width: 880, height: 604 })
      await p.screenshot({ path: resolve('.tools/rv-chart.png') })
      console.log('scan, filter, chart and neighbor OK')
      await p.reload()
      await click('反转研究室')
      await click('模型与研究')
      await click('查看报告')
      await p.getByText('Log Loss', { exact: true }).waitFor()
      await p.getByLabel('研究模型').selectOption('TCN')
      await p.screenshot({ path: resolve('.tools/rv-models.png') })
      await click('模拟交易')
      await p.getByText(/固定费用情景/).waitFor()
      await p.screenshot({ path: resolve('.tools/rv-report.png') })
      assert.deepEqual(errors, [])
      console.log('report after reload, route selection and backtest OK')
    } catch (e) {
      console.log((await p.locator('body').innerText()).slice(0, 500), errors)
      throw e
    }
  } finally {
    await b.close()
    server.httpServer.close()
  }
})().catch((e) => {
  console.error(e)
  process.exitCode = 1
})
