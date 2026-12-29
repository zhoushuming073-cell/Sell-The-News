import { createRoot } from 'react-dom/client'
import { lazy, Suspense, useEffect, useState } from 'react'
import {
  FlaskConical,
  PanelsTopLeft,
  ChartNoAxesCombined,
  PanelLeft,
  Plus,
  Search,
  Settings,
  History,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  X,
  FolderInput,
  RefreshCw,
} from 'lucide-react'
import { useMarket } from './useMarket'
import { minutes, widthOf, periods, modes, price, change, type Period, type Mode } from './model'
import { Chart } from './Chart'
import { Dialog, SettingsPanel, SearchBox } from './Dialogs'
import './style.css'

const Research = lazy(() => import('./workbench/Research'))
const Lab = lazy(() => import('./lab/Lab'))
function App() {
  const [workspace, view] = useState<'market' | 'lab' | 'return' | 'research'>('market')
  const research = workspace === 'research'
  const lab = workspace === 'lab'

  const m = useMarket()
  const {
    frame: f,
    catalog: c,
    prefs: p,
    change: update,
    cut,
    seek,
    step,
    error,
    connecting,
    pending,
  } = m
  const [modal, open] = useState(''),
    [date, edit] = useState(''),
    [range, visible] = useState('—')
  const dismiss = () => open('')
  const choose = (symbol: string) => {
    if (modal === '添加自选' && !p.watch.includes(symbol)) m.star(symbol)
    update({ symbol })
    dismiss()
  }
  const minute = !!widthOf(p.period)
  const replay = () => {
    edit(
      cut ||
        (minute
          ? f?.bars.at(-20)?.finish || c?.minute?.last + 'T23:59'
          : f?.bars.at(-20)?.time || c?.latest || ''),
    )
    open('历史回放')
  }
  const collapse = () => update({ hidden: !p.hidden })
  useEffect(() => {
    function key(e: KeyboardEvent) {
      if (e.metaKey && e.key === '3') {
        e.preventDefault()
        dismiss()
        view('research')
        return
      }
      if (e.metaKey && e.key === '2') {
        e.preventDefault()
        view('lab')
        return
      }
      if (e.metaKey && e.key === '1') {
        e.preventDefault()
        view('return')
        return
      }
      if ((lab || research) && !modal) return
      if (e.key === 'Escape') {
        dismiss()
        return
      }
      if ((e.target as Element)?.closest('input,select,textarea,[contenteditable]')) return
      if (e.metaKey && e.key.toLowerCase() === 'k' && c) {
        e.preventDefault()
        open('搜索证券')
        return
      }
      if (modal || !e.key.startsWith('Arrow')) return
      e.preventDefault()
      const forward = e.key === 'ArrowRight' || e.key === 'ArrowDown'
      if (cut) {
        step(forward)
        return
      }
      const n = p.watch.length,
        idx = p.watch.indexOf(p.symbol)
      if (n) choose(p.watch[idx < 0 ? (forward ? 0 : n - 1) : (idx + (forward ? 1 : -1) + n) % n])
    }
    window.addEventListener('keydown', key)
    return () => window.removeEventListener('keydown', key)
  })
  useEffect(() => {
    document.querySelector('.watch .current')?.scrollIntoView({ block: 'nearest' })
  }, [f?.symbol])
  const last = f?.bars.at(-1)
  const end = last?.finish?.replace('T', ' ') || last?.time
  const quotes = new Map(f?.quotes.map((q) => [q.symbol, q]))
  const busy = pending || connecting
  return (
    <div className={'app' + (p.red ? ' reverse' : '')}>
      {research && (
        <Suspense fallback={<div className="empty">正在读取研究模块…</div>}>
          <Research
            symbol={p.symbol}
            cut={cut || ''}
            back={() => view('return')}
            lab={() => view('lab')}
          />
        </Suspense>
      )}
      {workspace !== 'market' && (
        <div style={{ display: lab ? 'contents' : 'none' }}>
          <Suspense fallback={<div className="empty">正在载入研究工作区…</div>}>
            <Lab
              market={m}
              ready={!!c}
              back={() => view('return')}
              settings={() => open('设置与数据检查')}
            />
          </Suspense>
        </div>
      )}
      <div style={{ display: lab || research ? 'none' : 'contents' }}>
        <header data-tauri-drag-region="">
          <div className="brand" data-tauri-drag-region="">
            <ChartNoAxesCombined size={20} />
            Sell the News
          </div>
          <button
            className="lab-entry research-entry"
            title="研究工作台 · ⌘3"
            onClick={() => view('research')}
          >
            <PanelsTopLeft />
            <span>研究</span>
          </button>
          <button title="Backtest Lab · ⌘2" className="lab-entry" onClick={() => view('lab')}>
            <FlaskConical />
            <span>回测实验室</span>
          </button>
          <button className="compact" onClick={collapse} title="折叠自选">
            <PanelLeft />
          </button>
          <button className="search" disabled={!c} onClick={() => open('搜索证券')}>
            <Search />
            搜索证券<kbd>⌘K</kbd>
          </button>
          <nav>
            {c?.minute && (
              <div className={'minute-period' + (minute ? ' chosen' : '')}>
                <button
                  className={minute ? 'selected' : ''}
                  title="切至 5 分钟线 · 纽约时间"
                  onClick={() => update({ period: 'm5' })}
                >
                  {minute ? periods[p.period] : '5分'}
                </button>
                <label>
                  <ChevronDown size={13} />
                  <select
                    aria-label="分钟周期"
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
              </div>
            )}
            {(['day', 'week', 'month'] as Period[]).map((k) => (
              <button
                key={k}
                className={p.period === k ? 'selected' : ''}
                onClick={() => update({ period: k })}
              >
                {periods[k]}
              </button>
            ))}
          </nav>
          {minute ? (
            <div className="select session" title="纽约时间 · 原始价格">
              {p.extended ? '含盘前盘后' : '常规时段'}
              <ChevronDown size={14} />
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
            </div>
          ) : (
            <div className="select">
              {modes[p.mode]}
              <ChevronDown size={14} />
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
            </div>
          )}
          <button disabled={!c || busy} className={'history' + (f?.cut ? ' live' : '')} onClick={replay}>
            <History />
            历史回放
          </button>
          <button
            className="status"
            title="全库最近记录，不代表全市场完整"
            onClick={() => open('设置与数据检查')}
          >
            <i className={error ? 'bad' : busy ? 'waiting' : ''} />
            {f?.cut
              ? '回放 ' + f.cut.slice(0, 10)
              : minute && c?.minute
                ? '分钟 ' + c.minute.last
                : c
                  ? '全库 ' + c.latest
                  : '数据源'}
          </button>
          <button title="设置与数据检查" onClick={() => open('设置与数据检查')}>
            <Settings size={18} />
          </button>
        </header>
        {error && (
          <div className="banner">
            {error}
            {f && (
              <span>
                上次读取 {f.readAt} · {f.symbol} {periods[f.period]}K
              </span>
            )}
            <button onClick={() => m.connect()} disabled={connecting}>
              <RefreshCw />
              刷新
            </button>
            <button onClick={() => m.fail('')} title="关闭提示">
              <X />
            </button>
          </div>
        )}
        {f?.cut && (
          <div className="replay">
            <History />
            历史回放
            <button onClick={replay}>
              {f.cut.replace('T', ' ')}
              {f.cut.includes('T') ? ' ET' : ''}
              <ChevronDown size={13} />
            </button>
            <button title="上一根" disabled={busy} onClick={() => step(false)}>
              <ChevronLeft />
            </button>
            <button title="下一根" disabled={busy} onClick={() => step(true)}>
              <ChevronRight />
            </button>
            <span>
              {f.mode !== 'raw' ? '复权含后续行动风险 · ' : ''}当前代码名单 · {periods[f.period]}K
              逐根回放
            </span>
            <button onClick={() => seek('')}>
              退出回放
              <X />
            </button>
          </div>
        )}
        <div className="body">
          <div className="rail">
            <button title={p.hidden ? '展开自选' : '折叠自选'} onClick={collapse}>
              <PanelLeft size={18} />
            </button>
          </div>
          {!p.hidden && (
            <aside>
              <h2>
                自选
                <button title="添加自选" disabled={!c} onClick={() => open('添加自选')}>
                  <Plus size={18} />
                </button>
              </h2>
              <div className="columns">
                <span>代码</span>
                <span>{last?.finish ? (f?.cut ? '此前日收' : '日收盘') : '最新价'}</span>
                <span title="相对上一交易日收盘价">日涨跌幅</span>
              </div>
              <div className="watch">
                {p.watch.map((s) => {
                  const q = quotes.get(s),
                    delta = change(q?.close ?? 0, q?.previous)
                  return (
                    <div key={s} className={f?.symbol === s ? 'current' : ''}>
                      <button
                        className="row"
                        title={s + ' · ' + (q?.time || '无行情')}
                        onClick={() => choose(s)}
                      >
                        <strong>{s}</strong>
                        <span className={delta.tone}>{price(q?.close)}</span>
                        <span className={delta.tone}>{delta.pct}</span>
                      </button>
                      <button className="remove" title={'移除 ' + s} onClick={() => m.star(s)}>
                        <X size={13} />
                      </button>
                    </div>
                  )
                })}
              </div>
              {!p.watch.length && (
                <button className="add" disabled={!c} onClick={() => open('添加自选')}>
                  添加自选
                </button>
              )}
            </aside>
          )}
          {f ? (
            <Chart
              frame={f}
              prefs={p}
              star={m.star}
              range={visible}
              more={m.more}
              toggle={(n) =>
                update({ ma: p.ma.includes(n) ? p.ma.filter((x) => x !== n) : [...p.ma, n] })
              }
            />
          ) : (
            <main className="empty">
              {busy ? (
                '正在核验本地日K…'
              ) : (
                <button className="primary" onClick={() => m.connect(true)}>
                  <FolderInput />
                  选择行情目录
                </button>
              )}
            </main>
          )}
        </div>
        <footer>
          <span>
            {last?.finish ? '纽约时间' : '个股截至'} {end || '—'}
          </span>
          <span>可见区间　{end ? range : '—'}</span>
          <span>{modes[f?.mode || p.mode]}</span>
          <span>Parquet</span>
          <button onClick={() => open('设置与数据检查')}>TradingView</button>
          <div>{error ? '保留上次画面' : busy ? '读取中…' : f ? '读取于 ' + f.readAt : ''}</div>
        </footer>
      </div>
      {modal && (
        <Dialog title={modal} close={dismiss}>
          {modal === '设置与数据检查' ? (
            <SettingsPanel m={m} />
          ) : modal === '历史回放' ? (
            <form
              onSubmit={(e) => {
                e.preventDefault()
                seek(minute ? date.slice(0, 16) : date)
                dismiss()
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
                    minute ? c?.minute?.first + 'T00:00' : c?.modes.find((a) => a.mode === p.mode)?.first
                  }
                  max={minute ? c?.minute?.last + 'T23:59' : c?.latest}
                />
              </label>
              <p>
                {minute
                  ? '仅显示已收完的分钟线。使用 ← → 逐根移动，跳过缺失时段。自选只显示此前交易日收盘价。切回日线时退至前一天。'
                  : '展示所选日期及之前的记录。休市日沿用上一交易日。使用 ← → 逐根移动，周月线只计入截至当日的数据。'}
              </p>
              <p>当前证券名单可能含后来上市的代码，复权数据可能包含后续公司行动。</p>
              <button className="primary" type="submit">
                开始回放
              </button>
            </form>
          ) : (
            c && (
              <SearchBox
                catalog={c}
                prefs={p}
                star={m.star}
                choose={choose}
                add={modal === '添加自选'}
              />
            )
          )}
        </Dialog>
      )}
    </div>
  )
}
createRoot(document.getElementById('root')!).render(<App />)
