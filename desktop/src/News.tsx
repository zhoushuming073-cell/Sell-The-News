import { Loading } from './Loading'
import { useState, useEffect, useLayoutEffect, useRef } from 'react'
import { api, useTask, date } from './researchShared'
import { Original } from './Original'
import {
  RefreshCw,
  Pause,
  Play,
  Sparkles,
  Search,
  ChevronDown,
  ArrowUpRight,
  SlidersHorizontal,
  X,
} from 'lucide-react'
import './news.css'

type Direction = '利好' | '利空' | '中性' | '多空交织' | '证据不足'
type Brief = {
  model?: string
  eventIssue?: string
  event?: {
    perEntity?: Record<
      string,
      {
        mechanism?: string
        model?: string
        fullVote?: Direction
        initialReason?: string
        role?: string
        state?: string
        evidence?: string
        direction: number | null
        risk_flags: string[]
        verifiedSpan?: boolean
      }
    >
  }
  originalOnly?: boolean
  textId?: string
  full: boolean
  points: string[]
  reason: string
  host: string
  chars: number
  parts: number
  title: string
  summary: string
  at: number
  checkNumbers: boolean
  impact: Record<string, { direction: Direction; reason: string }>
}
type Story = {
  headline?: { zh: string; tier: string }
  updated: string
  firstSeen?: string
  processed?: string
  dateOnly?: string
  matched?: string[]
  filing?: string
  triage?: {
    priority: 'P0' | 'P1' | 'P2' | 'P3' | 'P4' | 'P5'
    delta?: string
    stage?: string
    suggestedModel?: string
    deep?: boolean
    why: string
    title?: string
    kind?: string
    at?: number
    model?: string
    retry?: number
  }
  openedText?: string
  brief?: Brief
  targets: string[]
  retry: boolean
  id: string
  title: string
  source: string
  via: string
  url: string
  symbols: string[]
  published: string
}
type Feed = {
  auto: {
    headlines?: {
      enabled: boolean
      tier: string
      scope: string
      pending: number
      failed: number
      used: number
      limit: number
    }
    enabled: boolean
    watch: string[]
    status: string
    full: number
    quickStatus: string
    flagged: number
    quick: number
    done: number
    total: number
    pending403: number
    lastPoll: string | null
  }
  lastLive: number
  state: Record<string, [number, string]>
  items: Story[]
}
export default function News({
  active,
  symbol,
  context,
  watch,
  onAssignments,
}: {
  active: boolean
  symbol: string
  context?: { symbol: string }
  watch: string[]
  onAssignments: () => void
}) {
  const [settings, showSettings] = useState(false)
  const [reading, setReading] = useState('')
  const [issue, setIssue] = useState({ id: '', message: '' })
  async function readArticle(n: Story) {
    const id = n.id
    setReading(id)
    setIssue({ id, message: '' })
    try {
      await api('article', { id, textId: n.openedText, regenerate: !!n.brief?.full })
      tick((r) => r + 1)
    } catch (e) {
      setIssue({ id, message: String(e) })
    } finally {
      setReading('')
    }
  }
  const sync = useTask<{ symbol: string; count: number; stale?: boolean }>('company_news')
  const [important, focusNews] = useState(false)
  const [watchOnly, scope] = useState(true)
  const [direction, chooseDirection] = useState('')
  const [paused, pause] = useState(localStorage.getItem('newsPaused') === '1')
  const [toggling, setToggling] = useState(false)
  const [query, setQuery] = useState('')
  const [exact, setExact] = useState(false)
  const [via, source] = useState('')
  const exactSymbol = exact ? query : undefined
  const keyword = (text: string) => {
    setQuery(text)
    setExact(false)
  }
  const [response, set] = useState<{ key: string; watch: string; data: Feed }>(),
    [failure, fail] = useState<{ key: string; message: string }>(),
    [refresh, tick] = useState(0)
  const watched = watch.filter((s) => s !== 'SPY' && s !== 'QQQ')
  const watchKey = watched.join()
  const params = JSON.stringify({
    query: exact ? '' : query,
    exactSymbol,
    via,
    watchOnly,
    direction,
    important: watchOnly && important,
  })
  const requestKey = JSON.stringify([params, watchKey])
  const error = failure?.key === requestKey ? failure.message : ''
  const [captureError, setCaptureError] = useState('')
  const feed = response?.watch === watchKey ? response.data : undefined
  const items = response?.key === requestKey ? response.data.items : undefined
  useLayoutEffect(() => {
    if (context) {
      focusNews(false)
      setQuery(context.symbol)
      setExact(true)
      source('')
      scope(false)
      chooseDirection('')
    }
  }, [context])
  useEffect(() => {
    // Manual resume already starts the collector. Only recheck it on page activation.
    if (!active || localStorage.getItem('newsPaused') === '1') return
    let closed = false
    void api('start').then(
      () => {
        if (!closed) setCaptureError('')
      },
      (e) => {
        if (!closed) setCaptureError(String(e))
      },
    )
    return () => {
      closed = true
    }
  }, [active])
  const previousQuery = useRef('')
  useEffect(() => {
    if (!active) {
      previousQuery.current = ''
      return
    }
    const input = JSON.parse(params)
    const typing = !!input.query && input.query !== previousQuery.current
    previousQuery.current = input.query
    let done = false,
      t: number
    async function read() {
      try {
        const data = await api<Feed>('feed', input)
        if (!done) {
          set({ key: requestKey, watch: watchKey, data })
          fail(undefined)
        }
      } catch (e) {
        if (!done) fail({ key: requestKey, message: String(e) })
      } finally {
        if (!done && !paused) t = window.setTimeout(read, 3500)
      }
    }
    if (typing) t = window.setTimeout(read, 200)
    else void read()
    return () => {
      done = true
      clearTimeout(t)
    }
  }, [active, paused, params, requestKey, watchKey, refresh])
  useEffect(() => {
    if (!active || !items) return
    const observer = new IntersectionObserver((entries) => {
      if (document.hidden) return
      const rows = entries
        .filter((x) => x.isIntersecting)
        .map((x) => {
          observer.unobserve(x.target)
          const { id, rev } = (x.target as HTMLElement).dataset
          return { id, rev }
        })
      if (rows.length) void api('wire', { action: 'display', rows }).catch(() => {})
    })
    document.querySelectorAll('.rs-feed .rs-item[data-id]').forEach((el) => observer.observe(el))
    return () => observer.disconnect()
  }, [active, items])
  async function toggle() {
    if (toggling) return
    setToggling(true)
    try {
      localStorage.setItem('newsPaused', paused ? '0' : '1')
      await api(paused ? 'start' : 'stop')
      setCaptureError('')
      pause(!paused)
    } catch (e) {
      localStorage.setItem('newsPaused', paused ? '1' : '0')
      setCaptureError(String(e))
    } finally {
      setToggling(false)
    }
  }
  const auto = feed?.auto
  const translations = auto?.headlines
  const stream = feed?.state.stream?.[1]
  const live = !paused && stream === '已订阅' && !error && !captureError
  const lastLive = feed?.lastLive ? date(feed.lastLive) : '尚无推送'
  const typedSymbol = /^[A-Z][A-Z0-9.-]{0,14}$/i.test(query.trim()) ? query.trim().toUpperCase() : ''
  const syncSymbol = typedSymbol || symbol
  const syncKey = JSON.stringify([requestKey, syncSymbol])
  const pick = (s: string) => {
    setQuery(s)
    setExact(true)
    if (s && !watched.includes(s)) scope(false)
  }
  // A manual sync can outlive a search, filter change or page visit.
  const selection = useRef(0)
  useLayoutEffect(() => {
    selection.current++
  }, [requestKey, active, syncSymbol])
  async function syncStock() {
    const version = selection.current
    const news = await sync.run({ symbol: syncSymbol }, syncKey)
    if (!news || selection.current !== version) return
    pick(news.symbol)
    chooseDirection('')
    source('')
    focusNews(false)
    tick((r) => r + 1)
  }
  return (
    <section className="nw" aria-label="实时新闻">
      <div className="nw-line nw-head">
        <small className="nw-live" data-live={live} title={'Alpaca 最近推送 · ' + lastLive}>
          {paused
            ? '采集已暂停'
            : captureError
              ? '采集异常'
              : error
                ? '读取失败'
                : !feed
                  ? '连接中'
                  : live
                    ? '实时已订阅'
                    : stream || '等待推送'}
        </small>
        <small>本机时间 · 按发布排序</small>
        {feed && <small>{feed.lastLive ? '最近推送 ' + lastLive : '尚无推送'}</small>}
        <div className="nw-line rs-end">
          <button aria-label="刷新本地新闻" title="重读本地新闻" onClick={() => tick((r) => r + 1)}>
            <RefreshCw size={15} />
          </button>
          <button
            aria-label={paused ? '启动采集' : '暂停采集'}
            title={paused ? '启动采集' : '暂停采集'}
            aria-pressed={paused}
            disabled={toggling}
            onClick={toggle}
          >
            {paused ? <Play size={15} /> : <Pause size={15} />}
          </button>
          <button aria-expanded={settings} onClick={() => showSettings(!settings)}>
            <SlidersHorizontal size={15} /> 采集状态 <ChevronDown size={14} />
          </button>
        </div>
      </div>
      {settings && (
        <div className="nw-settings">
          <div className="nw-line">
            <b>采集来源</b>
            {paused && <small>采集已暂停，显示本地记录</small>}
            <button
              className="rs-end"
              disabled={sync.busy}
              title={'请求 Finnhub 最近七天的个股新闻 · ' + syncSymbol}
              onClick={syncStock}
            >
              同步个股 <span>{syncSymbol}</span>
            </button>
          </div>
          <div className="nw-line nw-providers">
            {Object.entries(feed?.state || {}).map(([k, [ts, msg]]) => (
              <small key={k}>
                {k === 'stream' ? 'Alpaca 实时' : k + ' 轮询'} ·{' '}
                <span className={['正常', '已订阅'].includes(msg) ? '' : 'nw-warn'}>{msg}</span>
                {ts ? ' · ' + date(ts) : ''}
              </small>
            ))}
          </div>
          {!auto && (
            <div className="nw-line">
              <small>{error ? '暂时无法读取自动解读状态' : '正在读取自动解读状态…'}</small>
              <button className="rs-end" onClick={onAssignments}>
                任务分配 <ArrowUpRight size={14} />
              </button>
            </div>
          )}
          {auto && (
            <>
              <div className="nw-line">
                <b>自选股自动解读 · {auto.enabled ? '开' : '关'}</b>
                <small>
                  近 24 小时已处理 {auto.done + auto.quick} / {auto.total} · 全文 {auto.full} · 仅标题{' '}
                  {auto.done + auto.quick - auto.full}
                  {auto.pending403 > 0 && (
                    <span title="升级前受限的自选股新闻将尝试补读一次">
                      {' '}
                      · 403 待补读 {auto.pending403}
                    </span>
                  )}
                </small>
                <button className="rs-end" onClick={onAssignments} title="设置自动解读开关和各任务模型">
                  任务分配 <ArrowUpRight size={14} />
                </button>
              </div>
              <small>
                {paused
                  ? '采集已暂停'
                  : auto.enabled
                    ? [auto.quickStatus, auto.status, auto.lastPoll && 'Finnhub 个股 · ' + auto.lastPoll]
                        .filter(Boolean)
                        .join(' · ')
                    : '自动补抓与解读已关闭'}{' '}
                · 不含 SPY、QQQ
              </small>
              {translations && (
                <div className="nw-line">
                  <b>标题快译</b>
                  <small>
                    {translations.enabled
                      ? translations.tier +
                        (translations.scope === 'watch' ? ' 自选' : ' 全市场') +
                        (paused
                          ? ' · 暂停'
                          : translations.used >= translations.limit
                            ? ' · 等待额度'
                            : '') +
                        ' · 待译 ' +
                        translations.pending +
                        ' · 保留原文 ' +
                        translations.failed +
                        ' · 近一小时 ' +
                        translations.used +
                        ' / ' +
                        translations.limit +
                        ' 批'
                      : '未开启'}
                  </small>
                  <small>在「对话 Agent」的「偏好与快译」中设置，仅处理启用后新增或更新的标题。</small>
                </div>
              )}
            </>
          )}
        </div>
      )}
      <div className="nw-line nw-tools">
        <div className="nw-line nw-tabs" role="group" aria-label="新闻范围">
          <button aria-pressed={watchOnly} title={watched.join(' · ')} onClick={() => scope(true)}>
            自选个股 {watched.length}
          </button>
          <button aria-pressed={!watchOnly} onClick={() => scope(false)}>
            全市场
          </button>
        </div>
        {watchOnly && (
          <button
            aria-pressed={important}
            onClick={() => focusNews(!important)}
            title="筛选最近 24 小时自选股中优先精读的 P0 和 P1 新闻"
          >
            重点 {auto?.flagged ?? '—'}
          </button>
        )}
        <div className="nw-line nw-search rs-end">
          {exact ? (
            <small className="nw-exact" title="仅匹配关联代码，编辑后切换到关键词搜索">
              代码
            </small>
          ) : (
            <Search size={15} />
          )}
          <input
            aria-label="搜索新闻"
            title={
              exact ? '精确匹配 ' + exactSymbol + ' · 编辑后切回关键词' : '按关键词搜索标题、代码或来源'
            }
            placeholder="标题、代码或来源"
            value={query}
            onChange={(e) => keyword(e.target.value)}
          />
          {!exact && typedSymbol && (
            <button title={'只匹配关联代码 ' + typedSymbol} onClick={() => pick(typedSymbol)}>
              按代码
            </button>
          )}
          {query ? (
            <button aria-label="清除搜索" onClick={() => keyword('')}>
              <X size={14} />
            </button>
          ) : (
            <button title={'只匹配关联代码 ' + symbol} onClick={() => pick(symbol)}>
              {symbol}
            </button>
          )}
        </div>
        <select aria-label="新闻渠道" value={via} onChange={(e) => source(e.target.value)}>
          {[
            '',
            'Alpaca',
            'Finnhub',
            'Benzinga',
            'SEC',
            'SEC-Atom',
            'Fed',
            'BIS',
            'GlobeNewswire',
            'PRNewswire',
          ].map((v) => (
            <option value={v} key={v}>
              {v || '全部渠道'}
            </option>
          ))}
        </select>
        <select
          aria-label="事件影响"
          title="影响为模型判断，非股价预测"
          value={direction}
          onChange={(e) => chooseDirection(e.target.value)}
        >
          {['', '利好', '利空', '中性', '多空交织', '证据不足'].map((d) => (
            <option key={d} value={d}>
              {d || '全部影响'}
            </option>
          ))}
        </select>
      </div>
      {captureError && (
        <div role="alert" className="rs-error">
          采集操作失败 · {captureError}
        </div>
      )}
      {error && (
        <div role="alert" className="rs-error">
          {error}
        </div>
      )}
      {sync.requestKey === syncKey && sync.notice}
      {sync.data && sync.data.symbol === exactSymbol && (
        <small>
          Finnhub · {query} 近七日返回 {sync.data.count} 条{sync.data.stale ? '（上次缓存）' : ''}
        </small>
      )}
      <div className="rs-feed">
        {items?.map((n) => (
          <NewsRow
            key={n.id}
            item={n}
            exactSymbol={exactSymbol}
            pick={pick}
            reading={reading}
            read={() => readArticle(n)}
            error={issue.id === n.id ? issue.message : ''}
            refresh={() => {
              tick((r) => r + 1)
              setIssue({ id: '', message: '' })
            }}
          />
        ))}
        {!items && !error && <Loading label="读取本地新闻…" />}
        {items?.length === 0 && !error && (
          <div className="nw-empty">
            <p>
              {query || via || direction || (watchOnly && important)
                ? '未找到匹配新闻'
                : watchOnly
                  ? '暂无自选股新闻，可同步个股或切至全市场。'
                  : '暂无记录，请检查采集来源。'}
            </p>
            {items &&
              (query || via || direction || (watchOnly && important) ? (
                <button
                  onClick={() => {
                    keyword('')
                    source('')
                    chooseDirection('')
                    focusNews(false)
                  }}
                >
                  重置筛选
                </button>
              ) : (
                !settings && (
                  <button disabled={sync.busy} onClick={syncStock}>
                    同步个股 {syncSymbol}
                  </button>
                )
              ))}
          </div>
        )}
      </div>
    </section>
  )
}

const clock = new Intl.DateTimeFormat('zh-CN', {
  hour: '2-digit',
  minute: '2-digit',
  second: '2-digit',
  hourCycle: 'h23',
})
const day = new Intl.DateTimeFormat('zh-CN', { month: '2-digit', day: '2-digit' })
const priority = { P0: '紧急', P1: '重点', P2: '一般', P3: '观察', P4: '归档', P5: '去重' }
function NewsRow({
  item: n,
  exactSymbol,
  pick,
  read,
  reading,
  refresh,
  error,
}: {
  item: Story
  exactSymbol?: string
  pick: (s: string) => void
  read: () => void
  reading: string
  refresh: () => void
  error: string
}) {
  const [open, expand] = useState(false)
  const { brief, triage, headline } = n
  const title = headline?.zh || brief?.title || triage?.title || n.title
  const symbols = Array.from(new Set([...(n.targets || []), ...n.symbols]))
  if (exactSymbol && symbols.includes(exactSymbol)) {
    symbols.splice(symbols.indexOf(exactSymbol), 1)
    symbols.unshift(exactSymbol)
  }
  const publication = new Date(n.published)
  const hasTime = Number.isFinite(publication.valueOf())
  const risks = [...new Set(Object.values(brief?.event?.perEntity ?? {}).flatMap((ev) => ev.risk_flags))]
  const impact = Object.entries(brief?.impact ?? {})
  if (exactSymbol) impact.sort(([a], [b]) => Number(b === exactSymbol) - Number(a === exactSymbol))
  return (
    <article className="rs-item" data-id={n.id} data-rev={n.updated}>
      <time
        dateTime={n.dateOnly || n.published}
        title={[
          n.dateOnly || (n.filing ? '受理 ' : '发布 ') + date(n.published) + '（本机时间）',
          n.firstSeen
            ? '首次捕捉 ' + date(n.firstSeen) + ' · ' + (n.processed ? '已处理' : '待处理')
            : '历史记录没有首次捕捉时间',
        ].join(' · ')}
      >
        {n.dateOnly ? (
          <>
            <span className="nw-date">{n.dateOnly}</span>
            <small>仅日期</small>
          </>
        ) : !hasTime ? (
          '时间未知'
        ) : (
          <>
            {clock.format(publication)}
            <small>
              {n.filing ? '受理 ' : ''}
              {day.format(publication)}
            </small>
          </>
        )}
      </time>
      <div className="nw-story">
        <button className="nw-title" aria-expanded={open} onClick={() => expand(!open)}>
          <strong>{title}</strong>
          <ChevronDown size={15} />
        </button>
        <div className="nw-line nw-meta">
          {symbols.slice(0, 3).map((s) =>
            s === exactSymbol ? (
              <strong className="nw-exact" key={s}>
                {s}
              </strong>
            ) : (
              <button key={s} title={'只匹配关联代码 ' + s} onClick={() => pick(s)}>
                {s}
              </button>
            ),
          )}
          {symbols.length > 3 && !open && <span>+{symbols.length - 3} 个代码</span>}
          <span>
            {n.source}
            {n.source !== n.via && ' · ' + n.via}
          </span>
          {triage && (
            <span
              className={['P0', 'P1'].includes(triage.priority) ? 'nw-warn' : ''}
              title={'标题初筛 · ' + triage.why + '。优先级仅用于分配阅读顺序。'}
            >
              {triage.priority} {priority[triage.priority]}
            </span>
          )}
          {brief?.full ? (
            n.openedText && n.openedText !== brief.textId ? (
              <span className="nw-warn">正文已更新 · 解读为旧版</span>
            ) : (
              <span>已读全文</span>
            )
          ) : headline ? (
            <span>{headline.tier} 标题快译</span>
          ) : (
            !!(brief?.title || triage?.title) && <span>仅译标题</span>
          )}
          {impact.slice(0, 2).map(([s, out]) => (
            <span
              key={s}
              title={'模型判断，非股价预测 · ' + out.reason}
              className={out.direction === '利好' ? 'up' : out.direction === '利空' ? 'down' : ''}
            >
              {symbols.length === 1 && symbols[0] === s ? '' : s + ' '}
              {out.direction}
            </span>
          ))}
          {impact.length > 2 && !open && <span>另 {impact.length - 2} 项影响</span>}
          {!!risks.length && (
            <span className="nw-warn" title={risks.join(' · ')}>
              {risks[0]}
              {risks.length > 1 && ' +' + (risks.length - 1)}
            </span>
          )}
          {brief?.checkNumbers && <span className="nw-warn">请核对数字或单位</span>}
          {brief?.eventIssue && <span className="nw-warn">原句待复核</span>}
          {!brief && n.retry && <span className="nw-warn">全文解读待重试</span>}
          {!headline && (brief?.originalOnly || (!brief && !!triage?.at && !triage.title)) && (
            <span className="nw-warn">标题校验未通过</span>
          )}
        </div>
        {error && (
          <div role="alert" className="rs-error">
            {error}
          </div>
        )}
      </div>
      <div className="nw-line nw-actions">
        <Original story={n} refresh={refresh} />
        {(!brief?.full || open) && (
          <button
            type="button"
            disabled={!!reading}
            onClick={() => {
              expand(true)
              read()
            }}
          >
            <Sparkles size={14} />
            {reading === n.id ? '正在阅读…' : brief?.full ? '重新解读' : 'AI 精读'}
          </button>
        )}
      </div>
      {open && <NewsDetail item={n} title={title} symbols={symbols} pick={pick} />}
    </article>
  )
}

function NewsDetail({
  item: n,
  title,
  symbols,
  pick,
}: {
  item: Story
  title: string
  symbols: string[]
  pick: (s: string) => void
}) {
  const { brief, triage } = n
  const model = brief?.model || '本机模型'
  return (
    <div className="nw-detail">
      {title !== n.title && <p lang="en">{n.title}</p>}
      {brief?.full && (
        <>
          {n.headline && <small>{n.headline.tier} 标题快译</small>}
          <p>
            <b>{model} 全文概括</b>　{brief.summary}
          </p>
          {!!brief.points.length && (
            <>
              <b>重要信息</b>
              <ul>
                {brief.points.map((fact, i) => (
                  <li key={i}>{fact}</li>
                ))}
              </ul>
            </>
          )}
        </>
      )}
      {brief && !brief.full && (
        <small>
          {n.openedText && n.openedText !== brief.textId
            ? '已读取原文 · 可直接使用本机正文解读'
            : (brief.originalOnly && !n.headline ? '标题校验未通过 · 保留原文' : '仅译标题') +
              ' · ' +
              brief.reason +
              '，未生成全文概括和影响判断'}
        </small>
      )}
      {brief &&
        Object.entries(brief.impact).map(([s, out]) => (
          <p key={s}>
            <b>
              {s} · {out.direction}
            </b>{' '}
            {out.reason}
          </p>
        ))}
      {brief?.eventIssue && <small>原句复核未完成 · 暂不纳入新事件评分</small>}
      {Object.entries(brief?.event?.perEntity ?? {}).map(([s, ev]) => (
        <details key={s}>
          <summary>
            {s} · {ev.model && ev.model + ' '}证据复核 ·{' '}
            {ev.direction === 1 ? '正向' : ev.direction === -1 ? '负向' : '暂不计分'}
          </summary>
          <p>{[ev.role, ev.state, ev.mechanism, ...ev.risk_flags].filter(Boolean).join(' · ')}</p>
          {ev.verifiedSpan && <p>{ev.evidence}</p>}
          {ev.initialReason && (
            <small>
              复核前判断 · {ev.fullVote}　{ev.initialReason}
            </small>
          )}
        </details>
      ))}
      {brief && (
        <small>
          {brief.full && (
            <>
              {brief.host && brief.host + ' · '}正文 {brief.chars.toLocaleString()} 字符
              {brief.parts > 1 && ' · 分 ' + brief.parts + ' 段阅读'} ·{' '}
            </>
          )}
          本机生成于 {date(brief.at)} · 影响为模型判断，非股价预测
        </small>
      )}
      {!n.headline && !brief && triage?.title && (
        <small>
          {triage.model || '本机'} 标题初筛 · {triage.deep ? '优先精读' : '按需精读'} · 未判断影响
        </small>
      )}
      {!n.headline && !brief && !!triage?.at && !triage.title && (
        <small>{triage.retry ? '标题校验未通过 · 等待分流复核' : '标题校验未通过 · 保留原文'}</small>
      )}
      {triage && (
        <small>
          {[
            triage.kind,
            triage.stage,
            triage.delta,
            triage.suggestedModel &&
              (triage.suggestedModel === 'rules' ? '规则归档' : triage.suggestedModel + ' 分流'),
            triage.why,
          ]
            .filter(Boolean)
            .join(' · ')}
        </small>
      )}
      <small>
        {n.dateOnly
          ? n.dateOnly + ' · 仅日期'
          : (n.filing ? '受理 ' : '发布 ') + date(n.published) + '（本机时间）'}
        {n.firstSeen && ' · 首次捕捉 ' + date(n.firstSeen)}
        {n.processed && ' · 处理 ' + date(n.processed)}
      </small>
      {!!n.matched?.length && <small>名称匹配 {n.matched.join(' ')}</small>}
      {symbols.length > 3 && (
        <div className="nw-line nw-meta">
          {symbols.slice(3).map((s) => (
            <button key={s} onClick={() => pick(s)}>
              {s}
            </button>
          ))}
        </div>
      )}
    </div>
  )
}
