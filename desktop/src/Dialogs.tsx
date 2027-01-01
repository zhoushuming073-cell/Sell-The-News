import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { invoke } from '@tauri-apps/api/core'
import { findDestinations, pathName, type Destination } from './navigation'
import { version } from '../package.json'
import {
  CornerDownRight,
  Search,
  X,
  FolderOpen,
  RefreshCw,
  FolderInput,
  Star,
  ChevronRight,
} from 'lucide-react'
import { widthOf, findSymbols, modes, type Catalog, type Settings } from './model'
import type { useMarket } from './useMarket'
type Market = ReturnType<typeof useMarket>
export function Dialog({
  title,
  close,
  children,
}: {
  title: string
  close: () => void
  children: ReactNode
}) {
  const modalRef = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const modal = modalRef.current
    if (!modal) return
    const previous = document.activeElement
    const first = modal.querySelector<HTMLElement>(
      'input, select, textarea, button:not([aria-label="关闭"])',
    )
    ;(first || modal).focus()
    return () => {
      if (previous instanceof HTMLElement && previous.isConnected)
        previous.focus({ preventScroll: true })
    }
  }, [])
  return (
    <div
      className="veil"
      role="presentation"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) close()
      }}
      onKeyDown={(e) => {
        if (e.nativeEvent.isComposing) return
        if (e.key === 'Tab') {
          const controls = Array.from(
            modalRef.current!.querySelectorAll<HTMLElement>(
              'button:not(:disabled),input:not(:disabled),select:not(:disabled),textarea:not(:disabled),summary,a[href]',
            ),
          ).filter((el) => el.getClientRects().length > 0)
          const first = controls[0],
            last = controls.at(-1)
          if (
            first &&
            last &&
            (e.shiftKey ? document.activeElement === first : document.activeElement === last)
          ) {
            e.preventDefault()
            ;(e.shiftKey ? last : first).focus()
          }
        }
        if (e.key === 'Escape') {
          e.preventDefault()
          close()
        }
      }}
    >
      <div
        ref={modalRef}
        role="dialog"
        aria-modal="true"
        aria-label={title}
        className="modal"
        tabIndex={-1}
      >
        <h2>
          {title}
          <button onClick={close} title="关闭" aria-label="关闭">
            <X size={18} />
          </button>
        </h2>
        {children}
      </div>
    </div>
  )
}
type Result = { symbol: string } | { route: Destination }

export function SearchBox({
  catalog,
  prefs,
  choose,
  star,
  add,
  navigate,
}: {
  catalog?: Catalog
  prefs: Settings
  choose: (s: string) => void
  star: (s: string) => void
  add: boolean
  navigate: (d: Destination) => void
}) {
  const [text, edit] = useState('')
  const [index, pick] = useState(0)
  const results = useRef<HTMLDivElement>(null)
  const field = useRef<HTMLInputElement>(null)
  const list = useMemo((): Result[] => {
    const q = text.trim().toUpperCase()
    const routes = add ? [] : findDestinations(q).map((route) => ({ route }))
    if (!catalog) return routes
    const symbols = q || add ? findSymbols(catalog.symbols, q) : prefs.watch.slice(0, 5)
    const exactListed = !!q && catalog.symbols.includes(q)
    if (!add && q && widthOf(prefs.period) && !exactListed && /^[A-Z0-9.-]{1,16}$/.test(q)) {
      symbols.unshift(q)
    }
    const matches = symbols.map((symbol) => ({ symbol }))
    // Exact tickers win over matching words in an alias. Chinese page names stay one keystroke away.
    if (q && routes.length && !exactListed) return [...routes, ...matches]
    if (routes.length && q) return [...matches.slice(0, 1), ...routes, ...matches.slice(1)]
    return [...matches, ...routes]
  }, [catalog, text, prefs.period, prefs.watch, add])
  const cursor = Math.max(0, Math.min(index, list.length - 1))
  useEffect(() => {
    results.current?.querySelector('.focus')?.scrollIntoView({ block: 'nearest' })
  }, [cursor, text])
  const select = (result: Result) => ('route' in result ? navigate(result.route) : choose(result.symbol))
  return (
    <>
      <div className="field">
        <Search size={17} />
        <input
          ref={field}
          aria-label={add ? '输入证券代码' : '搜索代码或功能'}
          value={text}
          placeholder={add ? '输入证券代码' : '输入代码或功能，如 NVDA、任务分配'}
          onChange={(e) => {
            edit(e.target.value)
            pick(0)
          }}
          onKeyDown={(e) => {
            if (e.nativeEvent.isComposing || e.keyCode === 229) return
            if (e.key === 'Enter' && list[cursor]) {
              e.preventDefault()
              select(list[cursor])
            }
            if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
              e.preventDefault()
              pick(Math.max(0, Math.min(list.length - 1, cursor + (e.key === 'ArrowDown' ? 1 : -1))))
            }
          }}
        />
      </div>
      <div className="results" ref={results}>
        {list.map((item, i) => {
          const state = { className: cursor === i ? 'focus' : '', onMouseMove: () => pick(i) }
          if ('route' in item)
            return (
              <div key={'page-' + item.route.title} {...state}>
                <button onClick={() => navigate(item.route)}>
                  <CornerDownRight />
                  {item.route.title}
                  <span>
                    {pathName(item.route)}
                    <ChevronRight />
                  </span>
                </button>
              </div>
            )
          const s = item.symbol
          const watched = prefs.watch.includes(s)
          return (
            <div key={s} {...state}>
              <button onClick={() => choose(s)}>
                {s}
                <span>
                  {widthOf(prefs.period) && !catalog?.symbols.includes(s)
                    ? '精确查询分钟线'
                    : add
                      ? watched
                        ? '已在自选 · 查看'
                        : '加入自选'
                      : '查看行情'}
                  <ChevronRight />
                </span>
              </button>
              {!add && (
                <button
                  title={watched ? '移出自选' : '加入自选'}
                  aria-label={(watched ? '移出自选 ' : '加入自选 ') + s}
                  onClick={() => {
                    field.current?.focus()
                    star(s)
                  }}
                >
                  {watched ? <Star className="gold" fill="currentColor" /> : <Star />}
                </button>
              )}
            </div>
          )
        })}
        {!list.length && (
          <p>
            {catalog
              ? add
                ? '未找到含日 K 的证券'
                : '没有匹配的代码或功能'
              : '未连接行情目录，暂时只能搜索功能。'}
          </p>
        )}
      </div>
      <p className="search-help">
        <kbd>↑ ↓</kbd> 选择 <kbd>↩</kbd> 打开 <kbd>Esc</kbd> 关闭
        {catalog && <span>当前代码名单可能包含后续上市证券</span>}
      </p>
    </>
  )
}
export function SettingsPanel({ m }: { m: Market }) {
  const { catalog: c, prefs: p, change, connect, connecting } = m
  const [report, show] = useState('')
  const [checking, check] = useState(false)
  useEffect(() => {
    if (!c || !checking) return
    let valid = true
    show('检查中…')
    invoke<{ invalid: number; duplicates: number }>('audit', { mode: p.mode })
      .then((a) => {
        if (valid)
          show(
            '异常 ' + a.invalid.toLocaleString() + ' 条　重复 ' + a.duplicates.toLocaleString() + ' 条',
          )
      })
      .catch((e) => {
        if (valid) show(String(e))
      })
    return () => {
      valid = false
    }
  }, [c, p.mode, checking])
  return (
    <>
      <p className="path">{c?.path || '选择包含按年分区日K的行情目录'}</p>
      <div className="actions">
        <button className="primary" disabled={connecting} onClick={() => connect(true)}>
          <FolderInput />
          选择目录
        </button>
        <button disabled={connecting} onClick={() => connect()}>
          <RefreshCw />
          {connecting ? '核验中…' : '刷新'}
        </button>
        <button disabled={!c} onClick={() => invoke('reveal').catch((e) => m.fail(String(e)))}>
          <FolderOpen />
          打开目录
        </button>
      </div>
      {m.sync && (
        <section className="market-sync">
          <div>
            <b>全市场自动同步</b>
            <span className={m.sync.mode}>{m.sync.label}</span>
            <button onClick={() => m.checkSync()}>检查进度</button>
          </div>
          {m.sync.daily && (
            <p>
              日线 {m.sync.daily}　·　5 分钟核验至 {m.sync.minute}{' '}
              {m.sync.pending ? '　·　目标 ' + m.sync.pending : ''}
            </p>
          )}
          {m.sync.mode === 'busy' && (
            <p>
              {m.sync.total
                ? '分钟批次 ' + m.sync.completed + ' / ' + m.sync.total
                : m.sync.batches
                  ? '已下载 ' + m.sync.batches + ' 个日线批次'
                  : '正在与本机服务同步'}
              　·　核验后自动刷新
            </p>
          )}
          {m.sync.mode === 'ready' && m.sync.next && (
            <p>下次检查 {new Date(m.sync.next * 1000).toLocaleString('zh-CN')}（本机时间）</p>
          )}
          {m.sync.live && (
            <p>
              延迟 SIP · {m.sync.live.status || '等待启动'}{' '}
              {m.sync.live.status === '同步中'
                ? String(m.sync.live.done) + ' / ' + (m.sync.live.total || '…')
                : ''}{' '}
              {m.sync.live.finished
                ? ' · 上轮取得 ' +
                  m.sync.live.received +
                  ' / ' +
                  m.sync.live.covered +
                  ' 个活跃上市代码的成交价 · ' +
                  new Date(m.sync.live.finished * 1000).toLocaleString('zh-CN')
                : ''}
            </p>
          )}
          <details>
            <summary>同步与数据口径</summary>
            {m.sync.live && (
              <p>
                行情页标题和可见股票优先使用获授权的 SIP 全市场成交，订阅仅支持 IEX
                时显示单场成交。开市约每 3 秒刷新，超过 1
                分钟未成交标记旧价。休市显示最后成交及美东时间。K 线、回放与回测使用本地历史库。
              </p>
            )}
            {m.sync.live && (
              <p>
                预盘研究和行情断线备用的延迟 SIP 至少落后 15 分钟，每轮完成后间隔 15 分钟刷新（美东工作日
                04 至 21
                时），其余时间按小时检查。成交时间按美东显示，未成交或无权限的代码可能缺失。快照不参与回测。
              </p>
            )}
            {m.sync.mode !== 'external' && (
              <p>
                Alpaca SIP · 启动时补齐已结束的交易日。含盘前盘后，延长交易结束 25
                分钟后执行。历史回放期间保留当前时点。
              </p>
            )}
          </details>
        </section>
      )}
      {m.error && <p className="warn">{m.error}</p>}
      {c && (
        <details onToggle={(e) => check(e.currentTarget.open)}>
          <summary>行情覆盖与质量检查</summary>
          <h3>
            日线最近记录　{c.latest} <span>{c.symbols.length.toLocaleString()} 个代码</span>
          </h3>
          {c.modes.map((s) => (
            <div key={s.mode} className="coverage">
              <span>{modes[s.mode]}</span>
              <span>
                {s.first} – {s.last}
              </span>
              <span>{s.rows.toLocaleString()} 行</span>
            </div>
          ))}
          <h3>
            分钟线 · 纽约时间
            <span>
              {m.sync?.mode === 'busy'
                ? '等待核验'
                : m.checkingMinutes
                  ? '正在核验'
                  : c.minute
                    ? c.minute.parts + ' 个分区'
                    : '未连接'}
            </span>
          </h3>
          {m.sync?.mode === 'busy' ? (
            <p>
              行情库正在更新，核验通过后自动载入分钟分区。{m.cut ? '退出历史回放后显示最新数据。' : ''}
            </p>
          ) : m.checkingMinutes ? (
            <p role="status">正在读取分钟分区，日线已可使用。</p>
          ) : c.minute ? (
            <>
              <div className="coverage">
                <span>5 分钟</span>
                <span>
                  {c.minute.first} – {c.minute.last}
                </span>
                <span>{c.minute.rows.toLocaleString()} 行</span>
              </div>
              <p>
                未复权，含盘前盘后。按各时段起点合成 15、30、60
                分钟线。缺失区间不补价，缩短交易日按实际时段结束。
              </p>
            </>
          ) : (
            <p>{c.minuteError || '未发现已发布的 intraday_5m 分区'}</p>
          )}
          <p>全市场完整度未知，缺少逐日应到名单。数据来自本地 Parquet。</p>
          <h3>
            {modes[p.mode]} · {c.modes.find((s) => s.mode === p.mode)?.feed}
            <span>{report}</span>
          </h3>
          <p>
            跳过异常
            OHLCV，重复日取最新有效入库记录。成交量沿用对应分区，周月按实际交易日求和。全复权含拆股与分红。复权序列可能含后续公司行动，当前代码名单存在幸存者偏差。
          </p>
        </details>
      )}
      <div className="setting">
        涨跌颜色
        <button className={!p.red ? 'selected' : ''} onClick={() => change({ red: false })}>
          绿涨红跌
        </button>
        <button className={p.red ? 'selected' : ''} onClick={() => change({ red: true })}>
          红涨绿跌
        </button>
      </div>
      <details>
        <summary>快捷键与使用帮助</summary>
        <p>⌘1 行情　⌘2 回测　⌘3 研究　⌘4 反转　⌘K 搜索</p>
        <p>方向键切换自选股，回放时逐根移动。右键日线可指定回放日期。</p>
        <p>未找到数据时检查目录和读取权限。自定义目录发布完成后可手动刷新。</p>
        {m.timings.first > 0 && (
          <details>
            <summary>本机性能记录</summary>
            <p>
              首屏 {m.timings.first} ms　近期切股 {m.timings.switches.join(' / ') || '—'} ms
            </p>
          </details>
        )}
      </details>
      <p className="credit">
        Sell the News {version}　·　 TradingView Lightweight Charts™
        <br />
        Copyright (с) 2025 TradingView, Inc. https://www.tradingview.com/
      </p>
    </>
  )
}
