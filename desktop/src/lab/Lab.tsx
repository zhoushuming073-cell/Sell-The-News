import { lazy, Suspense, useEffect, useState, useRef } from 'react'
import {
  PanelLeftOpen,
  FlaskConical,
  CodeXml,
  ListChecks,
  ChartNoAxesCombined,
  PanelLeftClose,
  GitCompareArrows,
  Play,
  SlidersHorizontal,
  BriefcaseBusiness,
} from 'lucide-react'
import { Dialog } from '../Dialogs'
import { Loading } from '../Loading'
import { Configure, ConfigPreview } from './Configure'
import type { Drafts } from './Builder'
import { canRestore, fromPreset, freezeNotice, replayCaveat } from './planBuilder'
import { labNames, type LabLink } from '../navigation'
import {
  api,
  busy,
  strategyConfig,
  type DB,
  type Actions,
  type Config,
  type Page,
  type Strategy,
  type Submit,
  type Run,
} from './types'
import type { useMarket } from '../useMarket'
import type { SignalReview } from './signalLink'
import './lab.css'

const Studies = lazy(() => import('./Studies').then((m) => ({ default: m.Studies })))
const Builder = lazy(() => import('./Builder').then((m) => ({ default: m.Builder })))
const Compare = lazy(() => import('./Compare').then((m) => ({ default: m.Compare })))
const Editor = lazy(() => import('./Editor').then((m) => ({ default: m.Editor })))
const Results = lazy(() => import('./Results').then((m) => ({ default: m.Results })))
const Tasks = lazy(() => import('./Tasks').then((m) => ({ default: m.Tasks })))
const Portfolio = lazy(() => import('./Portfolio').then((m) => ({ default: m.Portfolio })))

type Ask = { title: string; text: string; done: (s: string) => void; value?: string }

function Preparing({ config }: { config: Config }) {
  const [seconds, elapsed] = useState(0)
  useEffect(() => {
    const began = Date.now()
    const timer = window.setInterval(() => elapsed(Math.floor((Date.now() - began) / 1000)), 1000)
    return () => window.clearInterval(timer)
  }, [])
  return (
    <div className="lab-preparing">
      <progress aria-label="封存信号中" />
      <div role="status">
        正在封存信号并核对行情 · {config.start} 至 {config.end}
        <small>首次处理大区间可能较慢，完成后自动进入任务记录。</small>
      </div>
      <span>已用 {seconds} 秒</span>
    </div>
  )
}
export default function Lab({
  active = true,
  destination,
  ready,
  market,
  onSignal,
}: {
  market: ReturnType<typeof useMarket>
  onSignal?: SignalReview
  active?: boolean
  destination?: LabLink
  ready: boolean
}) {
  const [db, setDB] = useState<DB>()
  // A fresh command takes effect in this render. Local navigation then belongs to that command.
  const [local, open] = useState<{ destination?: LabLink; location: LabLink }>({
    location: { page: '搭建' },
  })
  const location = destination && destination !== local.destination ? destination : local.location
  const go = (page: Page) => open({ destination, location: { page } })
  const { page } = location
  const [error, alert] = useState('')
  const [ask, prompt] = useState<Ask>(),
    [collapsed, collapse] = useState(() => window.matchMedia('(max-width: 1000px)').matches)
  const [editorLoaded, loadEditor] = useState(false)
  const [studiesLoaded, loadStudies] = useState(false)
  useEffect(() => {
    const narrow = window.matchMedia('(max-width: 1000px)')
    const resize = () => collapse(narrow.matches)
    narrow.addEventListener('change', resize)
    return () => narrow.removeEventListener('change', resize)
  }, [])
  useEffect(() => {
    if (page === '策略') loadEditor(true)
    if (page === '实验') loadStudies(true)
  }, [page])
  const [defaults, init] = useState<Config>()
  const [startupError, setStartupError] = useState('')
  const [attempt, retry] = useState(0)
  const [draft, setDraft] = useState<{ id: string; version: number; config: Config }>()
  const [rid, choose] = useState('')
  const [loading, lock] = useState(false)
  const [preparing, showPreparing] = useState<Config>()
  const builderMemory = useRef<Drafts>({})
  const submitting = useRef(false)
  const query = useRef(0)
  const selected = db?.strategies.find((s) => s.id === draft?.id && s.version === draft.version)
  const run = db?.runs.find((r) => r.id === rid) || db?.runs.find((r) => r.status === '完成')
  const fail = (e: unknown) => alert(String(e))
  function configuration(base: Config, data: DB, s: Strategy, c?: Config) {
    c ??= data.presets.find((p) => p.strategyId === s.id)?.config
    return { id: s.id, version: s.version, config: strategyConfig(base, s, c) }
  }
  async function refresh() {
    if (!defaults) return
    const key = ++query.current
    try {
      const data = await api<DB>('list')
      if (key !== query.current) return
      setStartupError('')
      setDB(data)
      // Polling must preserve edits, but a changed or deleted strategy needs its own parameters.
      setDraft((prev) => {
        const s =
          data.strategies.find((s) => s.id === prev?.id) ||
          data.strategies.find((s) => s.name === '双均线交叉') ||
          data.strategies[0]
        if (!s) return undefined
        return prev?.id === s.id && prev.version === s.version ? prev : configuration(defaults, data, s)
      })
    } catch (e) {
      if (key === query.current) throw e
    }
  }
  // init seeds the local store. Publish its defaults immediately, then read the library.
  useEffect(() => {
    if (defaults) return
    let current = true
    api<Config>('init')
      .then((d) => {
        if (current) init(d)
      })
      .catch((e) => {
        if (current) setStartupError(String(e))
      })
    return () => {
      current = false
    }
  }, [attempt, defaults])
  useEffect(() => {
    if (!defaults) return
    const reload = () => refresh().catch((e) => setStartupError(String(e)))
    reload()
    window.addEventListener('research-strategy', reload)
    return () => {
      query.current++
      window.removeEventListener('research-strategy', reload)
    }
  }, [defaults, attempt])
  useEffect(() => {
    if (!active || !ask) return
    function key(e: KeyboardEvent) {
      if (e.key === 'Escape') prompt(undefined)
    }
    window.addEventListener('keydown', key)
    return () => window.removeEventListener('keydown', key)
  }, [active, ask])
  const pending = db?.runs.filter(busy).length ?? 0
  useEffect(() => {
    if (!pending) return
    let stopped = false
    let timer: number
    async function poll() {
      try {
        await refresh()
      } catch (e) {
        if (!stopped) fail(e)
      }
      if (!stopped) timer = window.setTimeout(poll, active ? 1100 : 10000)
    }
    timer = window.setTimeout(poll, active ? 500 : 10000)
    return () => {
      stopped = true
      window.clearTimeout(timer)
    }
  }, [pending, active])
  const activate = (s: Strategy, c?: Config) => {
    if (!defaults || !db) return
    setDraft(configuration(defaults, db, s, c))
  }
  async function start(prepare: () => Promise<Submit[]>) {
    if (submitting.current) return
    submitting.current = true
    lock(true)
    try {
      const items = await prepare()
      showPreparing(
        items.find(
          (item) => item.config.signals && !item.fromRun && item.config.signalSource === 'market',
        )?.config,
      )
      const ids = await api<string[]>('submit', { items, confirmed: true })
      choose(ids[0])
      go('任务')
    } catch (error) {
      fail(error)
    } finally {
      showPreparing(undefined)
      await refresh().catch(fail)
      submitting.current = false
      lock(false)
    }
  }
  const actions: Actions = {
    refresh,
    fail,
    go,
    openRun: (r: Run) => {
      choose(r.id)
      go('结果')
    },
    rebuild: (r: Run) => {
      const s = db?.strategies.find((s) => s.id === r.strategyId && s.version === r.version)
      if (!canRestore(r.config, s)) return fail('当前策略已变更，请在记录中按快照重跑。')
      const preset = fromPreset(r.config)
      builderMemory.current[preset.family] = preset
      builderMemory.current.last = preset.family
      go('搭建')
    },
    configure: (s, c) => {
      if (c || s.id !== selected?.id || s.version !== selected.version) activate(s, c)
      go('回测')
    },
    ask: (title, text, done, value) => prompt({ title, text, done, value }),
    queue: (items, priceAdjustment) => {
      if (!db || loading || !items.length) return
      if (!ready) {
        fail('请先在设置中连接有效行情源')
        return
      }
      const first = items[0]
      const s = db.strategies.find((x) => x.id === first.id)
      const prior = first.fromRun ? db.runs.find((x) => x.id === first.fromRun) : undefined
      const name = first.fromRun ? prior?.strategy : s?.name
      const caveat =
        prior || priceAdjustment || first.config.signalSource !== 'market'
          ? replayCaveat(first.config, prior?.manifest?.channels?.priceAdjustment ?? priceAdjustment)
          : '动态名单存在历史缺口，价格按当前信号版本处理。模型用过 2026 年事后标注。'
      prompt({
        title: '确认使用本地 LEAN 运行 Python 策略',
        text:
          (name || '策略') +
          ' · v' +
          first.version +
          '　共 ' +
          items.length +
          ' 个独立任务。' +
          (items.length === 1
            ? '\n' +
              first.config.start +
              ' 至 ' +
              first.config.end +
              '　基准 ' +
              first.config.benchmark +
              '　' +
              (first.config.market ? '全市场' : first.config.symbols.length + ' 个标的')
            : '') +
          (first.config.signals ? '\n' + caveat : '') +
          (first.config.signals && !first.fromRun && first.config.signalSource === 'market'
            ? '\n' + freezeNotice
            : '') +
          '\n仅运行已审查并信任的源码。策略可读取选定行情，只允许写入任务临时目录，禁止联网。历史快照按当前 LEAN 版本重跑。' +
          (first.fromRun
            ? '\n快照来源　' + first.fromRun.slice(0, 8)
            : s?.check.imports.length
              ? '\n导入模块　' + s.check.imports.join(', ')
              : ''),
        done: () => void start(async () => items),
      })
    },
  }
  const nav = [
    ['搭建', SlidersHorizontal],
    ['回测', Play],
    ['任务', ListChecks],
    ['结果', ChartNoAxesCombined],
    ['策略', CodeXml],
    ['实验', FlaskConical],
    ['对比', GitCompareArrows],
    ['组合', BriefcaseBusiness],
  ] as const
  const state = loading ? '提交中' : pending ? pending + ' 个任务待完成' : ''
  const reading = startupError
    ? ''
    : defaults
      ? '正在读取策略、预设和回测记录…'
      : '正在初始化本地回测引擎…'
  const needsLibrary = page !== '任务' && (!defaults || (page !== '策略' && page !== '组合'))
  const connection = ready ? '本地日线' : '行情未连接'
  return (
    <div className={'lab' + (collapsed ? ' folded' : '')}>
      <div className="lab-body">
        <section className="lab-nav" aria-label="回测实验室">
          <div className="lab-rail-title">
            <span>回测实验室</span>
            <button
              title={collapsed ? '展开导航' : '折叠导航'}
              aria-expanded={!collapsed}
              onClick={() => collapse(!collapsed)}
            >
              {collapsed ? <PanelLeftOpen /> : <PanelLeftClose />}
            </button>
          </div>
          {nav.map(([id, Icon]) => (
            <button
              key={id}
              title={id === '任务' && state ? labNames[id] + ' · ' + state : labNames[id]}
              aria-label={labNames[id]}
              aria-current={page === id ? 'page' : undefined}
              className={id === '策略' ? 'lab-nav-divider' : ''}
              onClick={() => go(id)}
            >
              <Icon />
              <span>{labNames[id]}</span>
              {id === '任务' && state && <b aria-label={state}>{loading ? '…' : pending}</b>}
            </button>
          ))}
          <div className="spacer" />
          <small className={ready ? '' : 'neg'}>{connection} · LEAN</small>
        </section>
        <div className="lab-content">
          {preparing && <Preparing config={preparing} />}
          {error && (
            <div className="banner">
              {error}
              <button onClick={() => alert('')}>关闭</button>
            </div>
          )}
          {startupError && (!defaults || page !== '组合') && (
            <div className="banner" role="alert">
              {defaults ? '读取策略和回测记录失败' : '本地引擎初始化失败'} · {startupError}
              <button
                onClick={() => {
                  setStartupError('')
                  retry((n) => n + 1)
                }}
              >
                重试
              </button>
            </div>
          )}
          {!db && needsLibrary && (
            <>
              <div className="tools">
                <strong>{labNames[page]}</strong>
              </div>
              {page === '回测' && defaults && <ConfigPreview defaults={defaults} />}
              {reading && <Loading label={reading} variant={page === '回测' ? 'cards' : 'rows'} />}
            </>
          )}
          {defaults && (editorLoaded || page === '策略') && (
            <div className="grow" hidden={page !== '策略'}>
              <Suspense fallback={<Loading label="正在打开策略库…" />}>
                <Editor
                  active={active && page === '策略' && !ask}
                  current={selected}
                  list={db?.strategies}
                  pending={reading}
                  actions={actions}
                  onActive={(s) => {
                    // A successful save returns the exact new version before the next library refresh.
                    if (db && !db.strategies.includes(s)) {
                      setDB(
                        (data) =>
                          data && {
                            ...data,
                            strategies: [s, ...data.strategies.filter((x) => x.id !== s.id)],
                          },
                      )
                    }
                    activate(s)
                  }}
                />
              </Suspense>
            </div>
          )}
          {defaults &&
            db &&
            page === '回测' &&
            (selected && draft ? (
              <Configure
                key={selected.id + ':' + selected.version}
                db={db}
                config={draft.config}
                defaults={defaults}
                loading={loading}
                selected={selected}
                set={(config) => setDraft({ ...draft, config })}
                actions={actions}
              />
            ) : db.strategies.length ? (
              <Loading label="正在同步策略版本…" />
            ) : (
              <div className="blank">
                <h2>暂无可用策略</h2>
                <button className="primary" onClick={() => go('策略')}>
                  新建或导入策略
                </button>
              </div>
            ))}
          {db && (studiesLoaded || page === '实验') && (
            <div className="grow" hidden={page !== '实验'}>
              <Suspense fallback={<Loading label="正在打开参数实验…" />}>
                <Studies
                  actions={actions}
                  db={db}
                  strategy={selected}
                  config={selected ? draft?.config : undefined}
                  key={selected?.id + ':' + selected?.version}
                />
              </Suspense>
            </div>
          )}
          <Suspense key={page} fallback={<Loading label={'正在打开' + labNames[page] + '…'} />}>
            {defaults && db && page === '搭建' && (
              <Builder
                {...{ db, defaults, actions, location, ready, loading, start }}
                memory={builderMemory}
              />
            )}
            {db && page === '对比' && <Compare db={db} actions={actions} />}
            {page === '任务' && <Tasks db={db} actions={actions} pending={reading} />}
            {defaults && page === '组合' && <Portfolio actions={actions} initial={db?.portfolios} />}
            {db && page === '结果' && (
              <Results
                location={location}
                market={market}
                onSignal={onSignal}
                key={run?.id + ':' + run?.status}
                run={run}
                actions={actions}
              />
            )}
          </Suspense>
        </div>
      </div>
      {active && ask && (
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
