import { Loading } from './Loading'
import {
  Component,
  lazy,
  Suspense,
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from 'react'
import {
  Activity,
  Cpu,
  Landmark,
  LibraryBig,
  ListChecks,
  Newspaper,
  Power,
  Sparkles,
  ChartSpline,
  RefreshCw,
} from 'lucide-react'
import { api } from './researchShared'
import {
  macroPages,
  researchItem,
  researchPages,
  sectionGroups,
  type Section,
  type ResearchLink,
  type ResearchPage,
  type ResearchPageFor,
} from './navigation'
import type { AgentTarget } from './workbench/Agent'
import type { MaterialRequest } from './workbench/Material'
import './research.css'
import './workbench/agent.css'

const Desk = lazy(() => import('./workbench/Desk'))
const News = lazy(() => import('./News'))
const Intelligence = lazy(() => import('./workbench/Intelligence'))
const Agent = lazy(() => import('./workbench/Agent'))
const Earnings = lazy(() => import('./Earnings'))
const Macro = lazy(() => import('./Macro'))
const Ranking = lazy(() => import('./Ranking'))
const Relations = lazy(() => import('./Relations'))
const Material = lazy(() => import('./workbench/Material'))
const Integrated = lazy(() => import('./workbench/Integrated'))
const HealthPanel = lazy(() =>
  import('./workbench/Observation').then((m) => ({ default: m.HealthPanel })),
)

const icons = {
  智能研究: Sparkles,
  自选跟踪: ListChecks,
  新闻情报: Newspaper,
  公司研究: LibraryBig,
  宏观经济: Landmark,
  量化研究: ChartSpline,
  模型管理: Cpu,
}
type Props = {
  publication: number
  active: boolean
  destination?: ResearchLink
  symbol: string
  watch: string[]
  show: (s: string) => void
}
type OllamaState = 'starting' | 'online' | 'offline'
function LocalModel({
  active,
  selected,
  open,
}: {
  active: boolean
  selected: boolean
  open: () => void
}) {
  const [state, setState] = useState<OllamaState>('starting')
  const [launching, setLaunching] = useState(false)
  const [failed, setFailed] = useState(false)
  useEffect(() => {
    if (!active || launching) return
    let closed = false
    let timer: number
    async function check() {
      const next = await api<OllamaState>('ollama_status').catch(() => 'offline' as const)
      if (closed) return
      setState(next)
      if (next === 'online') setFailed(false)
      timer = window.setTimeout(check, next === 'starting' ? 1000 : 15000)
    }
    check()
    return () => {
      closed = true
      clearTimeout(timer)
    }
  }, [active, launching])
  async function start() {
    setLaunching(true)
    setState('starting')
    const ok = await api<boolean>('ollama_start').catch(() => false)
    setState(ok ? 'online' : 'offline')
    setFailed(!ok)
    setLaunching(false)
  }
  const status =
    state === 'online' ? '本地模型在线' : state === 'offline' ? '本地模型离线' : '连接本地模型…'
  return (
    <div className="rs-model">
      {state === 'offline' && (
        <button
          title={failed ? '请检查 Ollama 和 11434 端口' : '启动 Ollama'}
          aria-label="启动本地模型服务"
          onClick={start}
        >
          <Power size={16} />
          <span>{failed ? '重试启动' : '启动 Ollama'}</span>
        </button>
      )}
      <button
        aria-current={selected ? 'page' : undefined}
        aria-label="模型管理"
        title={'模型管理 · ' + status}
        onClick={open}
      >
        <Cpu size={17} />
        <span>模型管理</span>
        <i aria-label={status} role="status" data-health={state} />
      </button>
      {failed && <small>请检查 Ollama 和 11434 端口</small>}
    </div>
  )
}

// Failure in a report should leave the other research pages and unsent work accessible.
type ReportProps = { children: ReactNode; current: boolean; page?: ResearchPage }
class ReportBoundary extends Component<ReportProps, { failed: boolean }> {
  state = { failed: false }
  static getDerivedStateFromError() {
    return { failed: true }
  }
  componentDidUpdate(before: Readonly<ReportProps>, previous: Readonly<{ failed: boolean }>) {
    // A page change should recover a failed pane, without remounting healthy drafts.
    if (previous.failed && this.props.current && (!before.current || before.page !== this.props.page)) {
      this.setState({ failed: false })
    }
  }
  render() {
    if (this.state.failed)
      return (
        <div role="alert" className="rs-report-failed">
          <b>本页数据暂时无法显示</b>
          <p>可重新加载本页，或切换到其他研究内容。</p>
          <button onClick={() => this.setState({ failed: false })}>
            <RefreshCw size={15} />
            重新加载
          </button>
        </div>
      )
    return this.props.children
  }
}

function Pane({ current, name, children, page }: ReportProps & { name: string }) {
  const [visited, visit] = useState(current)
  useEffect(() => {
    if (current) visit(true)
  }, [current])
  if (!current && !visited) return null
  return (
    <div hidden={!current} data-section={name}>
      <ReportBoundary current={current} page={page}>
        <Suspense
          fallback={
            <Loading
              label={'正在打开' + (page ? (researchItem(page)?.label ?? name) : name) + '…'}
              variant="page"
            />
          }
        >
          {children}
        </Suspense>
      </ReportBoundary>
    </div>
  )
}

const tools = Object.values(researchPages)
  .flat()
  .filter((item) => item[1] === 'tools')
const supportedStock = (s: string, watch: string[]) => watch.includes(s) && !['SPY', 'QQQ'].includes(s)
export default function Research({ active, destination, symbol, watch, show, publication }: Props) {
  const [page, select] = useState<ResearchPage>(destination?.page || '对话 Agent')
  const { section, module: panel } = researchItem(page)!
  const [ticker, choose] = useState('')
  const stock =
    ticker ||
    (['SPY', 'QQQ'].includes(symbol) ? watch.find((s) => supportedStock(s, watch)) || symbol : symbol)
  const [job, setJob] = useState('')
  const [analyzing, setAnalyzing] = useState(false)
  const [intelFocus, focusIntel] = useState<{ symbol: string; search: boolean }>()
  const [newsContext, passNews] = useState<{ symbol: string }>()
  const [material, loadMaterial] = useState<MaterialRequest>()
  const [macroStatus, updateMacro] = useState('')
  const [verify, openVerification] = useState(0)
  const [relationContext, passRelation] = useState<{ symbol: string }>()
  const last = useRef<Partial<Record<Section, ResearchPage>>>({})
  const scroll = useRef<HTMLDivElement>(null)
  const strip = useRef<HTMLElement>(null)
  const deskFocus = useMemo(
    () => (ticker && supportedStock(ticker, watch) ? { symbol: ticker } : undefined),
    [ticker, watch],
  )
  const needsTrackedCompany =
    (page === '个股评分' ||
      page === '预测复盘' ||
      page === '波段研究' ||
      page === '公司档案' ||
      page === '事件链' ||
      page === '量化复盘') &&
    !supportedStock(stock, watch)
  const go = useCallback((target: string) => {
    const item = researchItem(target)
    if (item) select(item.page)
  }, [])
  useLayoutEffect(() => {
    if (destination) select(destination.page)
  }, [destination])
  useLayoutEffect(() => {
    last.current[section] = page
    if (!active) return
    scroll.current?.scrollTo(0, 0)
    strip.current
      ?.querySelector('[aria-pressed="true"]')
      ?.scrollIntoView({ inline: 'nearest', block: 'nearest' })
  }, [active, page, section])
  function openArea(area: Section) {
    select(last.current[area] || researchPages[area][0][0])
  }
  function openAgent(target: AgentTarget) {
    if (target.panel === 'health') select('数据源健康')
    else {
      chooseFromElsewhere(target.symbol)
      select('个股评分')
    }
  }
  function openNews(s: string) {
    passNews({ symbol: s })
    select('实时新闻')
  }
  function openMaterial(text: string, question: string, source: string, run: boolean) {
    loadMaterial({ text, question, source, run })
    select('材料分析')
  }
  const askAboutReport = (text: string, question: string) =>
    openMaterial(text, question, '企业财报', true)
  const askAboutScore = (text: string, s: string) =>
    openMaterial(
      text,
      '根据研究快照解释评分变化，检查反向证据，列出下一步需核实的事项。',
      s + ' 评分快照',
      false,
    )
  function chooseFromElsewhere(s: string) {
    choose(s)
    passRelation({ symbol: s })
  }
  const pageJob = job || (analyzing ? '材料分析中' : '')
  const trackPage = panel === 'tracking' ? (page as ResearchPageFor<'tracking'>) : undefined
  return (
    <div className="rs">
      <div className="rs-layout">
        <nav className="rs-rail" aria-label="研究中心">
          {sectionGroups.map((group) => (
            <div className="rs-group" key={group[0]}>
              {group.map((area) => {
                const Icon = icons[area]
                const task = area === '智能研究' ? pageJob : ''
                return (
                  <button
                    key={area}
                    aria-current={section === area ? 'page' : undefined}
                    title={task ? area + ' · ' + task : area}
                    aria-label={area}
                    onClick={() => openArea(area)}
                  >
                    <Icon size={17} />
                    <span>{area}</span>
                    {task && <i className="rs-job-dot" aria-label={task} />}
                  </button>
                )
              })}
            </div>
          ))}
          <LocalModel
            active={active}
            selected={section === '模型管理'}
            open={() => openArea('模型管理')}
          />
        </nav>
        <div className="rs-main">
          <nav
            className="rs-pages"
            ref={strip}
            aria-label={section + '视图'}
            onKeyDown={(e) => {
              if (
                !['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(e.key) ||
                e.metaKey ||
                e.ctrlKey ||
                e.altKey
              )
                return
              const items = Array.from(e.currentTarget.querySelectorAll('button'))
              const idx = items.indexOf(e.target as HTMLButtonElement)
              if (idx === -1) return
              const next =
                e.key === 'Home'
                  ? 0
                  : e.key === 'End'
                    ? items.length - 1
                    : (idx + (e.key === 'ArrowLeft' ? -1 : 1) + items.length) % items.length
              e.preventDefault()
              items[next].focus()
              items[next].click()
            }}
          >
            {researchPages[section].map(([id, , label]) => (
              <button key={id} aria-pressed={page === id} onClick={() => select(id)}>
                {label}
                {id === '对话 Agent' && job && page !== id && <small>{job}</small>}
                {id === '材料分析' && analyzing && <i className="rs-job-dot" aria-label="分析中" />}
              </button>
            ))}
            {panel === 'macro' && macroStatus && (
              <small className="rs-macro-state" role="status">
                <Activity size={14} />
                {macroStatus}
              </small>
            )}
          </nav>
          <div className="rs-scroll" ref={scroll}>
            <div className="rs-content">
              {needsTrackedCompany && (
                <div className="rs-choose-stock">
                  <b>{stock} 暂无自选研究档案</b>
                  <p>此视图使用自选个股的归档资料。SPY 与 QQQ 仅用作基准。</p>
                  <select
                    aria-label="选择已跟踪公司"
                    value=""
                    onChange={(e) => chooseFromElsewhere(e.target.value)}
                  >
                    <option disabled value="">
                      选择自选个股
                    </option>
                    {watch
                      .filter((s) => supportedStock(s, watch))
                      .map((s) => (
                        <option key={s}>{s}</option>
                      ))}
                  </select>
                  <button onClick={() => show(stock)}>查看行情</button>
                </div>
              )}
              <Pane name="智能研究" page={page} current={panel === 'desk' && !needsTrackedCompany}>
                <Desk
                  active={active && panel === 'desk' && !needsTrackedCompany}
                  page={page}
                  onPage={go}
                  symbol={stock}
                  watch={watch}
                  focus={deskFocus}
                  onSymbol={chooseFromElsewhere}
                  onActivity={setJob}
                  showQuote={(s) => show(s || symbol)}
                  openFile={(s) => openAgent({ panel: 'file', symbol: s })}
                />
              </Pane>
              <Pane name="材料分析" current={panel === 'material'}>
                <Material
                  active={active && panel === 'material'}
                  request={material}
                  onBusy={setAnalyzing}
                />
              </Pane>
              <Pane name="自选跟踪" page={page} current={panel === 'tracking' && !needsTrackedCompany}>
                <Agent
                  symbol={stock}
                  watch={watch}
                  active={active && panel === 'tracking' && !needsTrackedCompany}
                  page={trackPage}
                  go={select}
                  onSymbol={chooseFromElsewhere}
                  onIntel={(s) => {
                    focusIntel({ symbol: s, search: true })
                    select('个股记忆')
                  }}
                  draft={askAboutScore}
                />
              </Pane>
              <Pane name="实时新闻" current={panel === 'news'}>
                <News
                  context={newsContext}
                  watch={watch}
                  active={active && panel === 'news'}
                  symbol={stock}
                  onAssignments={() => select('任务分配')}
                />
              </Pane>
              <Pane name="新闻情报" page={page} current={panel === 'intel'}>
                <Intelligence
                  active={active && panel === 'intel'}
                  watch={watch}
                  symbol={stock}
                  memory={page === '个股记忆'}
                  focus={intelFocus}
                  onAgent={openAgent}
                  onDesk={(s) => {
                    chooseFromElsewhere(s)
                    select('公司档案')
                  }}
                  onNews={openNews}
                />
              </Pane>
              <Pane name="来源健康" current={panel === 'health'}>
                <div className="ag rv">
                  <HealthPanel active={active && panel === 'health'} />
                </div>
              </Pane>
              <Pane name="企业财报" current={panel === 'earnings'}>
                <Earnings
                  symbol={stock}
                  watch={watch}
                  active={active && panel === 'earnings'}
                  analyze={askAboutReport}
                  show={show}
                  news={openNews}
                  onSymbol={chooseFromElsewhere}
                  relations={(s) => {
                    chooseFromElsewhere(s)
                    select('企业关系')
                  }}
                />
              </Pane>
              <Pane name="宏观经济" page={page} current={panel === 'macro'}>
                <Macro
                  publication={publication}
                  active={active && panel === 'macro'}
                  tab={macroPages.findIndex((p) => p === page)}
                  change={(index) => select(macroPages[index])}
                  onStatus={updateMacro}
                />
              </Pane>
              <Pane name="机器学习" current={panel === 'rank'}>
                <Ranking watch={watch} show={show} />
              </Pane>
              <Pane name="企业关系" current={panel === 'relations'}>
                <Relations
                  active={active && panel === 'relations'}
                  symbol={stock}
                  context={relationContext}
                  onSymbol={choose}
                  onVerify={(s) => {
                    choose(s)
                    openVerification((v) => v + 1)
                    select('同行与产业链')
                  }}
                />
              </Pane>
              {tools.map(([tool]) => (
                <Pane key={tool} name={tool} current={tool === page}>
                  <Integrated
                    page={tool}
                    reveal={tool === '同行与产业链' ? verify : undefined}
                    active={active && tool === page}
                    symbol={stock}
                    watch={watch}
                    onSymbol={chooseFromElsewhere}
                    show={show}
                  />
                </Pane>
              ))}
            </div>
          </div>
        </div>
      </div>
    </div>
  )
}
