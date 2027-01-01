// Runs only in a separately identified WebKit preview with a private data directory.
;(async () => {
  const call = (op, data = {}) =>
    window.__TAURI_INTERNALS__.invoke('reversal', { op, data: { version: 7, op, ...data } })
  const el = (q) => document.querySelector(q)
  const wait = async (fn, name) => {
    for (let i = 0; i < 450; i++) {
      const x = fn()
      if (x) return x
      await new Promise((r) => setTimeout(r, 100))
    }
    throw Error(name + ' ' + document.body.innerText.slice(0, 350))
  }
  const button = (label) =>
    Array.from(document.querySelectorAll('button')).find(
      (b) => b.textContent.trim() === label && !!b.offsetHeight && !b.disabled,
    )
  const click = async (label) => (await wait(() => button(label), label)).click()
  const notes = []
  let phase = 1
  window.addEventListener('error', (e) => notes.push(e.message))
  window.addEventListener('unhandledrejection', (e) => notes.push(String(e.reason)))
  try {
    ;(await wait(() => el('.app-bar nav button:nth-child(4)'), 'nav')).click()
    const info = await call('info')
    if (!info.catalog.market || !info.catalog.fixed) throw Error('两份字典未准备')
    await wait(() => el('.v7-card canvas') && el('.v7-caption strong') && el('.v7-scores'), 'market')
    phase = 2
    await click('通道太窄')
    await wait(() => el('.v7-effect') && el('.v7-feedback .ok'), 'save')
    const learned = await call('center')
    if (!learned.state.examples['宽度']) throw Error('没有实际学习')
    phase = 3
    el('button[aria-label="撤销上次反馈"]').click()
    await wait(
      () =>
        el('button[aria-label="通道太窄"]')?.getAttribute('aria-pressed') === 'false' ||
        button('通道太窄')?.getAttribute('aria-pressed') === 'false',
      'undo control',
    )
    await wait(() => el('.v7-feedback .ok'), 'undo response')
    const state = await call('center')
    if (state.state.total !== 0) throw Error('撤销没有生效')
    phase = 4
    await click('每日学习')
    await wait(
      () =>
        document.querySelectorAll('.v7-steps button').length === 10 &&
        el('.v7-blind') &&
        el('.v7-card canvas'),
      'daily',
    )
    if (el('.v7-card .cc-track')) throw Error('盲评泄漏')
    await click('完美回踩')
    await wait(() => el('.v7-progress-text')?.innerText.includes('1 / 10'), 'rating')
    phase = 5
    await click('模型中心')
    await wait(() => el('.v7-models'), 'center')
    await click('训练候选版')
    await wait(() => el('.v7-release'), 'validation')
    phase = 6
    await click('标注记录')
    await wait(() => el('.v7-records')?.innerText.includes('完美回踩'), 'log')
    phase = 7
    await click('策略回测')
    await wait(() => el('.vb-toolbar') && button('开始回测'), 'builder')
    const text = document.body.innerText
    if (!text.includes('通道选股') || !text.includes('动态美股')) throw Error('未带入搭建页')
    if (notes.length) throw Error(notes.join(','))
    await call('native_test', {
      phase: 0,
      detail: ['chart', 'tag', 'undo', 'blind', 'train', 'history', 'lab'].join(' '),
    })
  } catch (e) {
    await call('native_test', {
      phase,
      detail: String(e).slice(0, 600) + ' ' + notes.slice(0, 3).join(','),
    })
  }
})()
