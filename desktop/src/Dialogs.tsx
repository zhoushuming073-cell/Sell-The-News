import { useEffect, useState, useMemo, type ReactNode } from 'react'
import { invoke } from '@tauri-apps/api/core'
import { Search, X, FolderOpen, RefreshCw, FolderInput, Star, ChevronRight } from 'lucide-react'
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
  return (
    <div
      className="veil"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) close()
      }}
    >
      <div role="dialog" aria-label={title} className="modal">
        <h2>
          {title}
          <button onClick={close} title="关闭">
            <X size={18} />
          </button>
        </h2>
        {children}
      </div>
    </div>
  )
}
export function SearchBox({
  catalog,
  prefs,
  choose,
  star,
  add,
}: {
  catalog: Catalog
  prefs: Settings
  choose: (s: string) => void
  star: (s: string) => void
  add: boolean
}) {
  const [text, edit] = useState(''),
    [index, pick] = useState(0)
  const list = useMemo(() => {
    const list = findSymbols(catalog.symbols, text)
    const q = text.trim().toUpperCase()
    if (widthOf(prefs.period) && !catalog.symbols.includes(q) && /^[A-Z0-9.-]{1,16}$/.test(q))
      return [...list, q]
    return list
  }, [catalog, text, prefs.period])
  useEffect(() => {
    document.querySelector('.results .focus')?.scrollIntoView({ block: 'nearest' })
  }, [index])
  return (
    <>
      <div className="field">
        <Search size={17} />
        <input
          autoFocus
          value={text}
          placeholder="输入证券代码"
          onChange={(e) => {
            edit(e.target.value)
            pick(0)
          }}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && list[index]) choose(list[index])
            if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
              e.preventDefault()
              pick(Math.max(0, Math.min(list.length - 1, index + (e.key === 'ArrowDown' ? 1 : -1))))
            }
          }}
        />
      </div>
      <div className="results">
        {list.map((s, i) => (
          <div key={s} className={index === i ? 'focus' : ''} onMouseMove={() => pick(i)}>
            <button onClick={() => choose(s)}>
              {s}
              <span>
                {!catalog.symbols.includes(s)
                  ? '精确查询分钟线'
                  : add
                    ? prefs.watch.includes(s)
                      ? '已在自选'
                      : '加入自选'
                    : '查看行情'}
                <ChevronRight size={14} />
              </span>
            </button>
            <button title={prefs.watch.includes(s) ? '移出自选' : '加入自选'} onClick={() => star(s)}>
              {prefs.watch.includes(s) ? <Star className="gold" fill="currentColor" /> : <Star />}
            </button>
          </div>
        ))}
        {!list.length && <p>未找到含日K的证券</p>}
      </div>
      <p>当前行情快照 · 代码可能复用，名单含后续上市证券</p>
    </>
  )
}
export function SettingsPanel({ m }: { m: Market }) {
  const { catalog: c, prefs: p, change, connect, connecting } = m
  const [report, show] = useState('')
  useEffect(() => {
    if (!c) return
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
  }, [c, p.mode])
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
      {m.error && <p className="warn">{m.error}</p>}
      {c && (
        <>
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
            分钟线 · 纽约时间<span>{c.minute ? c.minute.parts + ' 个分区' : '未连接'}</span>
          </h3>
          {c.minute ? (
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
        </>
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
      <p>未找到数据时检查目录和读取权限。更新期间请等待分区发布后刷新。</p>
      {m.timings.first > 0 && (
        <p>
          首屏 {m.timings.first} ms　近期切股 {m.timings.switches.join(' / ') || '—'} ms
        </p>
      )}
      <p className="credit">
        TradingView Lightweight Charts™
        <br />
        Copyright (с) 2025 TradingView, Inc. https://www.tradingview.com/
      </p>
    </>
  )
}
