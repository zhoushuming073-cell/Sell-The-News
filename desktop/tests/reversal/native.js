// Only injected by the separately identified preview under the explicit smoke flag.
;(async () => {
  const call = (op, args = {}) =>
    window.__TAURI_INTERNALS__.invoke('reversal', { data: { version: 1, op, ...args } })
  const wait = async (fn) => {
    for (let n = 0; n < 600; n++) {
      const v = fn()
      if (v) return v
      await new Promise((done) => setTimeout(done, 150))
    }
    throw Error('timeout')
  }
  let phase = 1
  const click = async (label) =>
    (
      await wait(() =>
        Array.from(document.querySelectorAll('.rv button')).find(
          (b) => b.textContent.trim() === label && b.offsetHeight,
        ),
      )
    ).click()
  try {
    ;(await wait(() => document.querySelector('.rl-entry'))).click()
    if (!window.dailyTest) {
      await click('模型与研究')
      phase = 2
      await click('初始化')
      await wait(() => document.body.innerText.includes('初始化完成'))
      phase = 3
      await click('环境诊断')
      await wait(() => document.body.innerText.includes('PyTorch'))
      phase = 4
      await click('反转雷达')
      const busy = (await call('status')).jobs.some((j) => ['queued', 'running'].includes(j.state))
      const job = busy ? null : await call('scan', { symbols: ['NVDA', 'MRNA'], queue: true })
      await wait(
        () => document.querySelector('.rv tbody tr') && document.body.innerText.includes('NVDA'),
      )
      await click('NVDA')
      phase = 5
      await wait(() => document.querySelector('.rvchart canvas'))
      await click('←')
      await click('查找相似路径')
      await wait(() => document.body.innerText.includes('历史频率'))
      phase = 6
      await click('模型与研究')
      await click('查看报告')
      await wait(() => document.body.innerText.includes('Log Loss'))
      let scan
      for (let i = 0; job && i < 180; i++) {
        scan = await call('result', { key: job.key })
        if (scan.rows?.length) break
        await new Promise((f) => setTimeout(f, 500))
      }
      if (job && !scan.rows?.length) throw Error('no rows')
    }
    phase = 7
    await click('日线形态')
    await click('最新收盘')
    phase = 8
    await wait(
      () =>
        document.querySelector('.daily .rvchart canvas') &&
        document.querySelector('.daily .bottomPanel .shapeTrack button') &&
        document.querySelector('.daily .strengthColumns') &&
        document.querySelectorAll('.daily .horizons tbody tr').length === 4,
    )
    phase = 9
    const slider = document.querySelector('.daily input[type=range]')
    const before = Number(slider.value)
    document.querySelector('[aria-label="上一交易日"]').click()
    await wait(() => Number(slider.value) === before - 1)
    await call('native_test', { phase: 0 })
  } catch {
    await call('native_test', { phase })
  }
})()
