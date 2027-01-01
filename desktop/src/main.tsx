import { createRoot } from 'react-dom/client'
import { Component, lazy, Suspense, useEffect, useState, type ErrorInfo, type ReactNode } from 'react'
import { ChartCandlestick, FlaskConical, PanelsTopLeft, ScanLine, Search, Settings } from 'lucide-react'
import { useMarket } from './useMarket'
import { useBackground } from './useBackground'
import {
  workspaces,
  workspaceNames,
  type Workspace,
  type Destination,
  type ResearchLink,
} from './navigation'
import { Dialog, SettingsPanel, SearchBox } from './Dialogs'
import brandMark from './brand.svg'
import './style.css'
import Market from './Market'
import { Loading } from './Loading'

// Fetch only the shell the user is pointing at. Do not mount a workspace, run
// a query or import its chart/editor code until the user actually opens it.
const shells = {
  research: () => import('./Research'),
  reversal: () => import('./reversal/Reversal'),
  lab: () => import('./lab/Lab'),
}
function prepare(id: Workspace) {
  if (id !== 'market') void shells[id]().catch(() => {})
}
const Research = lazy(shells.research)
const Reversal = lazy(shells.reversal)
const Lab = lazy(shells.lab)
const icons = {
  market: ChartCandlestick,
  lab: FlaskConical,
  research: PanelsTopLeft,
  reversal: ScanLine,
}
const labels = { market: '行情', lab: '回测', research: '研究', reversal: '反转' }
const searchTitle = '搜索证券或功能'
const settingsTitle = '设置与数据检查'

class SurfaceBoundary extends Component<
  { active: boolean; name: string; onBack: () => void; children: ReactNode },
  { failed: boolean; message: string }
> {
  state = { failed: false, message: '' }
  static getDerivedStateFromError(error: Error) {
    return { failed: true, message: error?.message || '未知运行时错误' }
  }
  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error(`${this.props.name} failed to render`, error, info)
  }
  componentDidUpdate(previous: Readonly<{ active: boolean }>) {
    if (this.state.failed && this.props.active && !previous.active) {
      this.setState({ failed: false, message: '' })
    }
  }
  render() {
    if (this.state.failed) {
      return (
        <div className="surface-error" role="alert" aria-live="assertive">
          <b>{this.props.name}暂时无法打开</b>
          <p>页面运行时出现异常，行情数据和已保存研究不会受到影响。</p>
          <button className="primary" onClick={this.props.onBack}>
            返回行情
          </button>
        </div>
      )
    }
    return this.props.children
  }
}

function Surface({
  id,
  active,
  goHome,
  children,
}: {
  id: Workspace
  active: boolean
  goHome: () => void
  children: ReactNode
}) {
  // Mount only on first visit. Keep forms and running work alive across workspace changes.
  const [visited, visit] = useState(active)
  useEffect(() => {
    if (active) visit(true)
  }, [active])
  const name = workspaceNames[id]
  if (!visited && !active) return null
  return (
    <div className="workspace-surface" data-workspace={id} hidden={!active}>
      <SurfaceBoundary name={name} active={active} onBack={goHome}>
        <Suspense fallback={<Loading variant="page" label={'打开' + name} />}>{children}</Suspense>
      </SurfaceBoundary>
    </div>
  )
}

function App() {
  const m = useMarket()
  const { prefs: p, catalog, frame, cut } = m
  useBackground()
  const [workspace, view] = useState<Workspace>('market')
  const [modal, open] = useState<'' | typeof searchTitle | typeof settingsTitle | '添加自选'>('')
  const [group, selectGroup] = useState<'watch' | 'hot100'>('watch')
  const [researchLink, toResearch] = useState<ResearchLink>()
  const [labLink, toLab] = useState<Extract<Destination, { workspace: 'lab' }>>()
  const [reversalLink, toReversal] = useState<Extract<Destination, { workspace: 'reversal' }>>()
  const choose = (symbol: string) => {
    if (modal === '添加自选' && !p.watch.includes(symbol)) m.star(symbol)
    m.change({ symbol })
    view('market')
    open('')
  }
  function navigate(route: Destination) {
    if (route.workspace === 'settings') {
      open(settingsTitle)
      return
    }
    if (route.workspace === 'market') {
      selectGroup(route.group)
      m.change({ hidden: false })
    }
    if (route.workspace === 'research') toResearch({ ...route.link })
    if (route.workspace === 'lab') toLab({ ...route })
    if (route.workspace === 'reversal') toReversal({ ...route })
    view(route.workspace)
    open('')
  }
  useEffect(() => {
    const key = (event: KeyboardEvent) => {
      if (event.isComposing || event.defaultPrevented || modal || event.altKey || event.shiftKey) return
      if (
        document.querySelector('dialog[open]') ||
        Array.from(document.querySelectorAll('[aria-modal="true"]')).some(
          (el) => el.getClientRects().length,
        )
      )
        return
      if (event.metaKey || event.ctrlKey) {
        if (event.key.toLowerCase() === 'k') {
          event.preventDefault()
          open(searchTitle)
        } else if (/^[1-4]$/.test(event.key)) {
          event.preventDefault()
          view(workspaces[Number(event.key) - 1])
        }
        return
      }
      if (workspace !== 'market' || !event.key.startsWith('Arrow') || (m.frameMismatch && !m.pending))
        return
      if (
        event.target instanceof Element &&
        event.target.closest('input,select,textarea,[contenteditable],summary,[role="menu"]')
      )
        return
      const forward = event.key === 'ArrowRight' || event.key === 'ArrowDown'
      if (cut) {
        event.preventDefault()
        void m.step(forward)
      } else if (group === 'watch' && p.watch.length) {
        event.preventDefault()
        const n = p.watch.length,
          idx = p.watch.indexOf(p.symbol)
        choose(p.watch[idx < 0 ? (forward ? 0 : n - 1) : (idx + (forward ? 1 : -1) + n) % n])
      }
    }
    window.addEventListener('keydown', key)
    return () => window.removeEventListener('keydown', key)
  })
  const home = () => view('market')
  return (
    <div className={'app' + (p.red ? ' reverse' : '')}>
      <header className="app-bar" data-tauri-drag-region="">
        <div className="wordmark" data-tauri-drag-region="">
          <img src={brandMark} alt="" width={20} height={20} draggable={false} />
          <span>Sell the News</span>
        </div>
        <nav aria-label="主导航">
          {workspaces.map((w, i) => {
            const Icon = icons[w]
            return (
              <button
                key={w}
                aria-current={workspace === w ? 'page' : undefined}
                aria-label={workspaceNames[w]}
                title={workspaceNames[w] + ' · ⌘' + (i + 1)}
                aria-keyshortcuts={'Meta+' + (i + 1)}
                onPointerEnter={() => prepare(w)}
                onFocus={() => prepare(w)}
                onClick={() => view(w)}
              >
                <Icon size={16} />
                <span>{labels[w]}</span>
              </button>
            )
          })}
        </nav>
        <div className="bar-drag" data-tauri-drag-region="" />
        <button
          className="app-search"
          aria-label={searchTitle}
          aria-keyshortcuts="Meta+k"
          onClick={() => open(searchTitle)}
        >
          <Search size={15} />
          <span>搜索代码或功能</span>
          <kbd>⌘ K</kbd>
        </button>
        <button
          className="app-settings"
          title={settingsTitle}
          aria-label={settingsTitle}
          onClick={() => open(settingsTitle)}
        >
          <Settings size={17} />
        </button>
      </header>
      <Surface id="market" active={workspace === 'market'} goHome={home}>
        <Market
          m={m}
          group={group}
          selectGroup={selectGroup}
          active={workspace === 'market'}
          choose={choose}
          add={() => open('添加自选')}
          settings={() => open(settingsTitle)}
        />
      </Surface>
      <Surface id="lab" active={workspace === 'lab'} goHome={home}>
        <Lab
          market={m}
          ready={!!catalog}
          active={workspace === 'lab'}
          destination={labLink}
          onSignal={(symbol: string, day: string, pool: 'market' | 'fixed', revision?: string) =>
            navigate({
              workspace: 'reversal',
              page: 0,
              title: '交易复核',
              trade: { symbol, day, pool, revision },
            })
          }
        />
      </Surface>
      <Surface id="research" active={workspace === 'research'} goHome={home}>
        <Research
          active={workspace === 'research'}
          destination={researchLink}
          publication={m.publication}
          symbol={p.symbol}
          watch={p.watch}
          show={choose}
        />
      </Surface>
      <Surface id="reversal" active={workspace === 'reversal'} goHome={home}>
        <Reversal
          toLab={(model, channelRange) =>
            navigate({ workspace: 'lab', page: '搭建', title: '策略搭建', model, channelRange })
          }
          active={workspace === 'reversal'}
          watch={p.watch}
          ticker={p.symbol}
          ma={p.ma}
          red={p.red}
          cutoff={cut || frame?.cut || ''}
          destination={reversalLink}
        />
      </Surface>
      {modal && (
        <Dialog key={modal} title={modal} close={() => open('')}>
          {modal === settingsTitle ? (
            <SettingsPanel m={m} />
          ) : (
            <SearchBox
              catalog={catalog}
              prefs={p}
              star={m.star}
              choose={choose}
              add={modal === '添加自选'}
              navigate={navigate}
            />
          )}
        </Dialog>
      )}
    </div>
  )
}
createRoot(document.getElementById('root')!).render(<App />)
