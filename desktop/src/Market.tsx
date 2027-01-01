import { lazy, Suspense, useEffect, useMemo, useState } from 'react'
import {
  ArrowDownUp,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  FolderInput,
  History,
  PanelLeftClose,
  PanelLeftOpen,
  Plus,
  RefreshCw,
  X,
} from 'lucide-react'
import type { useMarket } from './useMarket'
import { minutes, widthOf, periods, modes, price, change, type Period, type Mode } from './model'
import { Chart, ChartHeadline } from './Chart'
import { Loading } from './Loading'
import type { Hot100Data } from './Hot100'
import {
  StockHeadline,
  SpotPrice,
  fresh,
  spotTitle,
  useStockQuotes,
  useVisibleStocks,
} from './StockQuotes'
import { Dialog } from './Dialogs'
import './market.css'
const Hot100 = lazy(() => import('./Hot100'))
type MarketData = ReturnType<typeof useMarket>
type Group = 'watch' | 'hot100'
type MarketProps = {
  m: MarketData
  group: Group
  selectGroup: (group: Group) => void
  active: boolean
  choose: (symbol: string) => void
  add: () => void
  settings: () => void
}
function PeriodControls({ m, replay }: { m: MarketData; replay: () => void }) {
  const { prefs: p, catalog: c, change: update } = m
  const minute = !!widthOf(p.period)
  return (
    <div className="period-controls">
      <div className="period-switch" role="group" aria-label="K 线周期">
        {(['day', 'week', 'month'] as const).map((k) => (
          <button key={k} aria-pressed={p.period === k} onClick={() => update({ period: k })}>
            {periods[k]}线
          </button>
        ))}
        {(c?.minute || m.syncingMinutes || m.checkingMinutes) && (
          <label
            className={minute ? 'period-picker chosen' : 'period-picker'}
            title="选择分钟线 · 纽约时间"
          >
            {minute ? periods[p.period] : '分钟'} <ChevronDown size={12} />
            <select
              aria-label="分钟周期"
              disabled={m.syncingMinutes || m.checkingMinutes}
              value={minute ? p.period : ''}
              onChange={(e) => {
                update({ period: e.target.value as Period })
                e.target.blur()
              }}
            >
              <option disabled value="">
                分钟周期
              </option>
              {Object.entries(minutes).map(([k, v]) => (
                <option key={k} value={k}>
                  {v}钟
                </option>
              ))}
            </select>
          </label>
        )}
      </div>
      {minute ? (
        <label className="period-picker" title="纽约时间 · 原始价格">
          {p.extended ? '含盘前盘后' : '常规时段'} <ChevronDown size={13} />
          <select
            aria-label="交易时段"
            value={p.extended ? 'all' : 'regular'}
            onChange={(e) => {
              update({ extended: e.target.value === 'all' })
              e.target.blur()
            }}
          >
            <option value="regular">常规时段</option>
            <option value="all">含盘前盘后</option>
          </select>
        </label>
      ) : (
        <label className="period-picker">
          {modes[p.mode]} <ChevronDown size={13} />
          <select
            aria-label="价格口径"
            disabled={!c}
            value={p.mode}
            onChange={(e) => {
              update({ mode: e.target.value as Mode })
              e.target.blur()
            }}
          >
            {c?.modes.map((s) => (
              <option key={s.mode} value={s.mode}>
                {modes[s.mode]}
              </option>
            ))}
          </select>
        </label>
      )}
      {!m.cut && (
        <button
          className="market-history"
          title="历史回放 · 也可右键单根日线"
          aria-label="历史回放"
          disabled={!c || !m.frame || m.frameMismatch || m.previousSource || m.chartBusy}
          onClick={replay}
        >
          <History size={15} />
          <span>回放</span>
        </button>
      )}
    </div>
  )
}

function ReplayPicker({ m, close }: { m: MarketData; close: () => void }) {
  const { prefs: p, catalog: c, frame: f, cut, seek } = m
  const minute = !!widthOf(p.period)
  const [date, edit] = useState(
    cut ||
      (minute
        ? f?.bars.at(-20)?.finish || (c?.minute ? c.minute.last + 'T23:59' : '')
        : f?.bars.at(-20)?.time || c?.latest || ''),
  )
  return (
    <Dialog title="历史回放" close={close}>
      <form
        onSubmit={(e) => {
          e.preventDefault()
          seek(minute ? date.slice(0, 16) : date)
          close()
        }}
      >
        <label>
          {minute ? '回放截止时间 · 纽约时间' : '回放截止日'}
          <input
            type={minute ? 'datetime-local' : 'date'}
            required
            value={date}
            onChange={(e) => edit(e.target.value)}
            min={
              minute && c?.minute
                ? c.minute.first + 'T00:00'
                : c?.modes.find((a) => a.mode === p.mode)?.first
            }
            max={minute && c?.minute ? c.minute.last + 'T23:59' : c?.latest}
          />
        </label>
        <p>
          {minute
            ? '仅显示已收完的分钟线，跳过缺失时段。自选显示此前交易日收盘价。切回日线时退至前一天。'
            : '休市日沿用上一交易日。周月线只计入截至当日的数据。右键单根日线可直接回到该日。'}
        </p>
        <p>按 ← → 逐根移动。当前证券名单可能含后来上市的代码，复权数据可能包含后续公司行动。</p>
        <button className="primary" type="submit">
          {cut ? '前往该日' : '开始回放'}
        </button>
      </form>
    </Dialog>
  )
}
function watchTone(q?: { close: number; previous?: number | null }) {
  return q ? change(q.close, q.previous) : { tone: '', pct: '—' }
}
export default function Market({ m, group, selectGroup, active, choose, add, settings }: MarketProps) {
  const { frame: f, catalog: c, prefs: p, change: update, cut, seek, step, error, connecting } = m
  const [range, visible] = useState('—')
  const [picking, pickDate] = useState(false)
  const replay = () => pickDate(true)
  const [snapshot, showSnapshot] = useState(true)
  const [hot, rememberHot] = useState<Hot100Data>()
  const minute = !!widthOf(p.period)
  const busy = m.chartBusy || (!m.ready && !error)
  const duringSync = m.sync?.mode === 'busy' && /分区已更新|数据更新中/.test(error)
  const current = !cut
  const enabled = active && current && (m.sync?.mode === 'ready' || m.sync?.mode === 'busy')
  const [symbols, showSymbols] = useState('')
  const list = useVisibleStocks(
    enabled && !p.hidden && snapshot && group === 'watch',
    p.watch.join(','),
    showSymbols,
  )
  const { book, status: quoteStatus } = useStockQuotes(enabled, p.symbol, p.hidden ? '' : symbols)
  const live = snapshot ? book : undefined
  const cache = current && m.sync?.mode !== 'paused' && m.sync?.live?.finished ? m.sync.live : undefined
  const delayed = snapshot && !live ? cache : undefined
  const aged = !!cache?.finished && Date.now() / 1000 - cache.finished > 2100
  const collapse = () => update({ hidden: !p.hidden })
  const last = f?.bars.at(-1)
  const end = last?.finish?.replace('T', ' ') || last?.time
  const quotes = useMemo(() => new Map(m.quotes?.rows.map((q) => [q.symbol, q])), [m.quotes])
  const dailyQuote = p.period === 'day' && quotes.get(p.symbol)
  const waitingQuotes = (!!c || connecting) && !live && !delayed && m.quotesPending
  const { frameMismatch } = m
  const status =
    error || m.sync?.mode === 'error' || m.sync?.mode === 'paused'
      ? 'bad'
      : busy || m.sync?.mode === 'busy'
        ? 'waiting'
        : c
          ? 'ready'
          : ''
  useEffect(() => {
    if (active && !p.hidden)
      document.querySelector('.watch .current')?.scrollIntoView({ block: 'nearest' })
  }, [active, p.symbol, p.hidden, group])
  if (!m.ready && !error && !c) return <Loading label="读取自选与行情设置" variant="page" />
  return (
    <div className="market">
      {m.settingsError && (
        <div className="market-message warning" role="alert" title={m.settingsError}>
          设置读取失败，当前使用临时设置。原设置文件已保留。
        </div>
      )}
      {(duringSync || (minute && m.syncingMinutes)) && (
        <div className="market-message" role="status">
          行情更新中，核验通过后自动载入。{f && '当前图表保留上次读取结果。'}
        </div>
      )}
      {error && !duringSync && (
        <div className="market-message warning" role="alert">
          <span>{error}</span>
          {f && !frameMismatch && (
            <small>
              上次读取 {f.readAt} · {f.symbol} {periods[f.period]}K
            </small>
          )}
          {!frameMismatch && (
            <button onClick={() => m.connect()} disabled={connecting}>
              <RefreshCw size={14} />
              刷新
            </button>
          )}
          <button onClick={() => m.fail('')} title="关闭提示">
            <X size={15} />
          </button>
        </div>
      )}
      {cut && (
        <div className="market-message replay">
          <History size={16} />
          历史回放
          <button onClick={replay}>
            {cut.replace('T', ' ')}
            {minute && ' ET'} <ChevronDown size={13} />
          </button>
          <button
            title="上一根"
            disabled={busy || frameMismatch || m.previousSource}
            onClick={() => step(false)}
          >
            <ChevronLeft size={15} />
          </button>
          <button
            title="下一根"
            disabled={busy || frameMismatch || m.previousSource}
            onClick={() => step(true)}
          >
            <ChevronRight size={15} />
          </button>
          <span>
            {!minute && p.mode !== 'raw' && '复权含后续行动风险 · '}当前代码名单 · {periods[p.period]}K
            逐根回放
          </span>
          <button onClick={() => seek('')}>
            退出回放 <X size={14} />
          </button>
        </div>
      )}
      <div className="market-body">
        {p.hidden ? (
          <button
            className="unfold-watch"
            title="展开行情分组"
            aria-label="展开行情分组"
            onClick={collapse}
          >
            <PanelLeftOpen size={16} />
          </button>
        ) : (
          <aside className="market-list">
            <div className="market-groups" role="group" aria-label="行情分组">
              <button aria-pressed={group === 'watch'} onClick={() => selectGroup('watch')}>
                自选<small>{p.watch.length}</small>
              </button>
              <button aria-pressed={group === 'hot100'} onClick={() => selectGroup('hot100')}>
                热度100
              </button>
              {group === 'watch' && p.watch.length > 0 && (
                <button
                  className="list-icon"
                  title="添加自选"
                  aria-label="添加自选"
                  disabled={!c}
                  onClick={add}
                >
                  <Plus size={16} />
                </button>
              )}
              <button
                className="list-icon"
                title="折叠行情分组"
                aria-label="折叠行情分组"
                onClick={collapse}
              >
                <PanelLeftClose size={15} />
              </button>
            </div>
            {group === 'watch' ? (
              <>
                {p.watch.length > 0 && (
                  <div className="watch-columns">
                    <span>代码</span>
                    {book || cache ? (
                      <button
                        title={
                          (book
                            ? 'Alpaca ' + book.source + ' · ' + book.label
                            : 'Alpaca 延迟 SIP · 至少延迟 15 分钟 · 同步于 ' +
                              new Date(cache!.finished! * 1000).toLocaleString('zh-CN')) +
                          ' · 点击切换日收盘与最近成交，K 线只展示历史库'
                        }
                        onClick={() => showSnapshot((x) => !x)}
                      >
                        {snapshot ? book?.source || (aged ? '缓存 SIP' : '延迟 SIP') : '日收盘'}
                        <ArrowDownUp size={11} />
                      </button>
                    ) : (
                      <span>{minute && cut ? '此前日收' : '日收盘'}</span>
                    )}
                    <span title="相对上一交易日收盘价">日涨跌幅</span>
                  </div>
                )}
                {!live && !delayed && !m.quotesPending && m.quotes?.error && (
                  <div className="watch-error" role="alert" title={m.quotes.error}>
                    日收盘读取失败
                    <button onClick={m.retryQuotes}>重试</button>
                  </div>
                )}
                <div className="watch" ref={list} aria-busy={waitingQuotes}>
                  {p.watch.map((s) => {
                    const spot = live?.quotes[s],
                      trade = spot || delayed?.quotes[s],
                      q = live || delayed ? trade : quotes.get(s),
                      delta = watchTone(q)
                    return (
                      <div key={s} data-symbol={s} className={p.symbol === s ? 'current' : ''}>
                        <button
                          className="watch-row"
                          data-pending={(waitingQuotes && !q) || undefined}
                          aria-current={p.symbol === s ? 'true' : undefined}
                          onClick={() => choose(s)}
                          title={
                            live
                              ? s + ' · ' + spotTitle(live, spot)
                              : s +
                                (delayed ? ' · 延迟 SIP · ' : ' · ') +
                                (q?.time || (waitingQuotes ? '读取中' : '无行情')) +
                                (trade?.base ? ' · 对比 ' + trade.base + ' 收盘价' : '')
                          }
                        >
                          <strong>
                            {s}
                            {live ? (
                              <small>
                                {spot
                                  ? fresh(live, spot)
                                    ? spot.time.slice(11, 19) + ' ET'
                                    : live.state === 'closed'
                                      ? spot.time.slice(5, 16)
                                      : '旧 ' + spot.time.slice(11, 19)
                                  : '—'}
                              </small>
                            ) : (
                              trade && <small>{trade.time.slice(5, 16).replace('T', ' ')} ET</small>
                            )}
                          </strong>
                          <span className={delta.tone}>
                            {live ? <SpotPrice book={live} symbol={s} /> : price(q?.close)}
                          </span>
                          <span className={delta.tone}>{delta.pct}</span>
                        </button>
                        <button
                          className="remove"
                          title={'移除 ' + s}
                          aria-label={'移除 ' + s}
                          onClick={() => m.star(s)}
                        >
                          <X size={13} />
                        </button>
                      </div>
                    )
                  })}
                  {!p.watch.length && (
                    <button className="add" disabled={!c} onClick={add}>
                      <Plus size={15} />
                      添加自选
                    </button>
                  )}
                </div>
              </>
            ) : cut ? (
              <div className="replay-list-note">
                回放期间已隐藏当前热度榜。
                <button onClick={() => selectGroup('watch')}>查看自选历史行情</button>
              </div>
            ) : (
              <Suspense fallback={<Loading label="读取热度榜" />}>
                <Hot100
                  active={active}
                  cached={hot}
                  remember={rememberHot}
                  selected={p.symbol}
                  choose={choose}
                  book={book}
                  subscribe={enabled}
                  report={showSymbols}
                />
              </Suspense>
            )}
          </aside>
        )}
        <div className="chart-wrap" aria-busy={busy}>
          {f && (
            <Chart
              suspended={frameMismatch}
              stock={
                !frameMismatch && book?.quotes[f.symbol] ? (
                  <StockHeadline book={book} symbol={f.symbol} />
                ) : undefined
              }
              quoteStatus={book ? book.source + ' · 暂无成交' : quoteStatus}
              frame={f}
              prefs={p}
              setReplayAt={busy || frameMismatch || m.previousSource ? undefined : seek}
              controls={<PeriodControls m={m} replay={replay} />}
              star={m.star}
              range={visible}
              more={m.more}
              toggle={(n) =>
                update({ ma: p.ma.includes(n) ? p.ma.filter((x) => x !== n) : [...p.ma, n] })
              }
            />
          )}
          {(!f || frameMismatch) && (
            <section className="price-chart date-cover">
              <ChartHeadline
                symbol={p.symbol}
                prefs={p}
                star={m.star}
                controls={<PeriodControls m={m} replay={replay} />}
              >
                {book?.quotes[p.symbol] ? (
                  <StockHeadline book={book} symbol={p.symbol} />
                ) : dailyQuote ? (
                  <>
                    <small className="close-label">日线收盘</small>
                    <strong className={watchTone(dailyQuote).tone}>{price(dailyQuote.close)}</strong>
                    <small>{dailyQuote.time}</small>
                  </>
                ) : null}
              </ChartHeadline>
              {busy || (minute && m.syncingMinutes) ? (
                <Loading
                  variant="chart"
                  label={
                    minute && (m.checkingMinutes || m.syncingMinutes)
                      ? '核验分钟数据'
                      : '读取 ' + p.symbol + ' ' + periods[p.period] + '线'
                  }
                />
              ) : (
                <div className="chart-read-error">
                  {c && (
                    <span>
                      无法显示 {p.symbol} · {periods[p.period]}线{cut && ' · ' + cut.replace('T', ' ')}
                    </span>
                  )}
                  {f && m.canRestore && (
                    <button className="primary" onClick={m.restoreFrame}>
                      返回 {f.symbol} {periods[f.period]}线
                    </button>
                  )}
                  {c ? (
                    <button onClick={() => m.connect()}>重新读取</button>
                  ) : (
                    <button className="primary" onClick={() => m.connect(true)}>
                      <FolderInput size={16} />
                      选择行情目录
                    </button>
                  )}
                </div>
              )}
            </section>
          )}
        </div>
      </div>
      <footer className="market-footer">
        <button onClick={settings} title={m.sync?.label || '全库最近记录，不代表全市场完整'}>
          <i className={status} />
          {m.sync?.mode === 'busy'
            ? '行情同步中'
            : m.sync?.mode === 'paused'
              ? '同步已暂停'
              : m.sync?.mode === 'error'
                ? '同步异常'
                : minute && c?.minute
                  ? '分钟库 ' + c.minute.last
                  : c
                    ? '日线库 ' + c.latest
                    : '数据源'}
        </button>
        {f && !frameMismatch && (
          <>
            <span>
              {f?.symbol} 截至 {end || '—'}
              {last?.finish && ' ET'}
            </span>
            <span className="visible-range">可见区间　{end ? range : '—'}</span>
            <span>{modes[f?.mode || p.mode]}</span>
          </>
        )}
        <span>
          {error
            ? '读取异常'
            : busy
              ? '读取中…'
              : m.previousSource
                ? '保留上次图表 · 请刷新'
                : f
                  ? '读取于 ' + f.readAt
                  : ''}
        </span>
      </footer>
      {picking && active && <ReplayPicker m={m} close={() => pickDate(false)} />}
    </div>
  )
}
