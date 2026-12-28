import { useEffect, useState, useRef } from 'react'
import {
  ChartCandlestick,
  FlaskConical,
  CodeXml,
  ListChecks,
  ChartNoAxesCombined,
  PanelLeft,
  GitCompareArrows,
  Settings2,
  Play,
} from 'lucide-react'
import { Dialog } from '../Dialogs'
import {
  api,
  busy,
  type DB,
  type Actions,
  type Config,
  type Page,
  type Strategy,
  type Run,
} from './types'
import type { useMarket } from '../useMarket'
import { Studies } from './Studies'
import { Compare } from './Compare'
import { Editor } from './Editor'
import { Configure } from './Configure'
import { Results } from './Results'
import { Tasks } from './Tasks'
import './lab.css'

type Ask = { title: string; text: string; done: (s: string) => void; value?: string }
export default function Lab({
  back,
  settings,
  ready,
  market,
}: {
  market: ReturnType<typeof useMarket>
  back: () => void
  settings: () => void
  ready: boolean
}) {
  const [db, setDB] = useState<DB>({ runs: [], strategies: [], presets: [] })
  const [page, go] = useState<Page>('策略'),
    [error, alert] = useState('')
  const [ask, prompt] = useState<Ask>(),
    [collapsed, collapse] = useState(false)
  const [defaults, init] = useState<Config>(),
    [cfg, set] = useState<Config>()
  const [sid, select] = useState(''),
    [rid, choose] = useState('')
  const [loading, lock] = useState(false)
  const query = useRef(0)
  const selected =
    db.strategies.find((s) => s.id === sid) ||
    db.strategies.find((s) => s.name === '双均线交叉') ||
    db.strategies[0]
  const run = db.runs.find((r) => r.id === rid) || db.runs.find((r) => r.status === '完成')
  const fail = (e: unknown) => alert(String(e))
  async function refresh() {
    const key = ++query.current
    const data = await api<DB>('list')
    if (key !== query.current) return
    setDB(data)
  }
  useEffect(() => {
    api<Config>('init')
      .then(async (d) => {
        await refresh()
        init(d)
      })
      .catch(fail)
  }, [])
  useEffect(() => {
    if (defaults && selected && !cfg) set({ ...defaults, params: selected.check.params })
  }, [defaults, selected, cfg])
  useEffect(() => {
    function key(e: KeyboardEvent) {
      if (e.key === 'Escape') prompt(undefined)
    }
    window.addEventListener('keydown', key)
    return () => window.removeEventListener('keydown', key)
  }, [])
  const active = db.runs.filter(busy).length
  useEffect(() => {
    if (!active) return
    const t = setInterval(() => refresh().catch(fail), 850)
    return () => clearInterval(t)
  }, [db])
  const activate = (s: Strategy, c?: Config) => {
    select(s.id)
    c ??= db.presets.find((p) => p.strategyId === s.id)?.config
    if (defaults)
      set({
        ...defaults,
        ...c,
        dividend: c ? (c.dividend ?? 'ex') : defaults.dividend,
        params: Object.fromEntries(
          Object.entries(s.check.params).map(([k, v]) => [k, c?.params[k] ?? v]),
        ),
      })
  }
  const actions: Actions = {
    refresh,
    fail,
    go,
    openRun: (r: Run) => {
      choose(r.id)
      go('结果')
    },
    configure: (s, c) => {
      activate(s, c)
      go('回测')
    },
    ask: (title, text, done, value) => prompt({ title, text, done, value }),
    queue: (items) => {
      if (!ready) {
        fail('请先在行情页连接有效数据源')
        return
      }
      const first = items[0]
      const s = db.strategies.find((x) => x.id === first.id)
      const name = first.fromRun ? db.runs.find((x) => x.id === first.fromRun)?.strategy : s?.name
      prompt({
        title: '确认使用本地 LEAN 运行 Python 策略',
        text:
          (name || '策略') +
          ' · v' +
          first.version +
          '　共 ' +
          items.length +
          ' 个独立任务。仅运行已审查并信任的源码。策略可读取选定行情，只允许写入任务临时目录，禁止联网。历史快照按当前 LEAN 版本重跑。' +
          (s?.check.imports.length ? '\n导入模块　' + s.check.imports.join(', ') : ''),
        done: () => {
          lock(true)
          api<string[]>('submit', { items, confirmed: true })
            .then(async (ids) => {
              choose(ids[0])
              go('任务')
              await refresh()
            })
            .catch(fail)
            .finally(() => lock(false))
        },
      })
    },
  }
  const nav = [
    ['策略', '策略管理', CodeXml],
    ['回测', '回测配置', Play],
    ['任务', '任务记录', ListChecks],
    ['结果', '绩效分析', ChartNoAxesCombined],
    ['对比', '多组对比', GitCompareArrows],
    ['实验', '参数实验', FlaskConical],
  ] as const
  return (
    <div className={'lab' + (collapsed ? ' folded' : '')}>
      <header data-tauri-drag-region="">
        <div className="lab-title" data-tauri-drag-region="">
          <FlaskConical />
          Backtest Lab · LEAN
        </div>
        <button title="折叠导航" onClick={() => collapse(!collapsed)}>
          <PanelLeft />
        </button>
        <button onClick={back}>
          <ChartCandlestick />
          行情看板
        </button>
        <span className="spacer" data-tauri-drag-region="" />
        <button onClick={() => go('任务')}>
          {loading ? '提交中' : active ? '运行队列 · ' + active : '本地任务 · 空闲'}
        </button>
        <button onClick={settings}>
          <Settings2 />
          数据设置
        </button>
      </header>
      <div className="lab-body">
        <section className="lab-nav">
          {nav.map(([id, label, Icon]) => (
            <button
              key={id}
              title={label}
              className={page === id ? 'active' : ''}
              onClick={() => go(id)}
            >
              <Icon />
              <span>{label}</span>
            </button>
          ))}
          <div className="spacer" />
          <small>{ready ? '本地日K' : '行情未连接'}</small>
        </section>
        <div className="lab-content">
          {error && (
            <div className="banner">
              {error}
              <button onClick={() => alert('')}>关闭</button>
            </div>
          )}
          {defaults && (
            <div className="grow" style={{ display: page === '策略' ? 'flex' : 'none' }}>
              <Editor list={db.strategies} actions={actions} onActive={(s) => activate(s)} />
            </div>
          )}
          {page === '回测' && cfg && defaults && (
            <Configure
              key={sid + selected?.version}
              db={db}
              config={cfg}
              defaults={defaults}
              selected={selected}
              set={set}
              actions={actions}
            />
          )}
          {page === '实验' && (
            <Studies
              actions={actions}
              db={db}
              strategy={selected}
              config={cfg}
              key={sid + selected?.version}
            />
          )}
          {page === '对比' && <Compare db={db} actions={actions} />}
          {page === '任务' && <Tasks db={db} actions={actions} />}
          {page === '结果' && <Results market={market} key={run?.id} run={run} actions={actions} />}
        </div>
      </div>
      {ask && (
        <Dialog title={ask.title} close={() => prompt(undefined)}>
          <form
            onSubmit={(e) => {
              e.preventDefault()
              const s = String(new FormData(e.currentTarget).get('value') || '')
              prompt(undefined)
              ask.done(s)
            }}
          >
            <p>{ask.text}</p>
            {ask.value !== undefined && (
              <input name="value" autoFocus defaultValue={ask.value} required={ask.title !== '备注'} />
            )}
            <div className="confirm">
              <button type="button" onClick={() => prompt(undefined)}>
                取消
              </button>
              <button className="primary" type="submit">
                {ask.title.includes('运行') ? '确认运行' : '确定'}
              </button>
            </div>
          </form>
        </Dialog>
      )}
    </div>
  )
}
