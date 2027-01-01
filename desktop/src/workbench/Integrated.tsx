import { Loading } from '../Loading'
import { lazy, Suspense, useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { ArrowUpRight, Clock3, RefreshCw } from 'lucide-react'
import type { ResearchPageFor } from '../navigation'
import { api, Link } from '../researchShared'

import type { ResearchProps } from './researchTypes'
import './research.css'

const panels = {
  每日评分: lazy(() => import('./Daily').then((m) => ({ default: m.Daily }))),
  公司估值: lazy(() => import('./Valuation').then((m) => ({ default: m.Valuation }))),
  一致预期: lazy(() => import('./Estimates').then((m) => ({ default: m.Estimates }))),
  盘前与宏观: lazy(() => import('./Regime').then((m) => ({ default: m.Regime }))),
  同行与产业链: lazy(() => import('./Industry').then((m) => ({ default: m.Industry }))),
}
type Edge = {
  supplier: string
  customer: string
  evidence: string
  source: string
  status?: string
  start?: string
  end?: string
  published?: string
}
type Supply = {
  rows: { data: Edge; source: string; available: string; published: string }[]
  candidates: Edge[]
}
const fields = [
  ['supplier', '供应商代码', 'text'],
  ['customer', '客户代码', 'text'],
  ['start', '生效日', 'date'],
  ['end', '截止日（选填）', 'date'],
  ['published', '披露日期', 'date'],
  ['source', '来源 HTTPS', 'url'],
  ['evidence', '原文依据', 'text'],
] as const
function Evidence({
  request,
  symbol,
  at,
  saved,
  reveal,
}: ResearchProps & { saved: () => void; reveal?: number }) {
  const outer = useRef<HTMLDetailsElement>(null)
  const form = useRef<HTMLDetailsElement>(null)
  const fill = (edge: Edge) => {
    edit(edge)
    if (form.current) form.current.open = true
  }
  useEffect(() => {
    if (reveal && outer.current) outer.current.open = true
  }, [reveal])
  const [data, set] = useState<Supply>()
  const [attempt, retry] = useState(0)
  const [error, fail] = useState('')
  const [busy, wait] = useState(false)
  const [input, edit] = useState<Edge>({ supplier: '', customer: symbol, source: '', evidence: '' })
  useEffect(() => {
    let alive = true
    fail('')
    request<Supply>({ op: 'supply' })
      .then((res) => {
        if (alive) set(res)
      })
      .catch((e) => {
        if (alive) fail(String(e))
      })
    return () => {
      alive = false
    }
  }, [request, attempt])
  const reviewed = new Set(data?.rows.map((row) => [row.data.supplier, row.data.customer].join('/')))
  const candidates = data?.candidates.filter((r) => !reviewed.has(r.supplier + '/' + r.customer))
  return (
    <details className="rw-evidence" ref={outer}>
      <summary>
        供货核验{' '}
        <span>
          {symbol} · 已归档 {data?.rows.length ?? '—'} 条
          {!at && ' · 候选 ' + (candidates?.length ?? '—') + ' 条'}
          {error && ' · 读取或保存失败'}
        </span>
      </summary>
      <small>
        仅使用研究时点已核实且仍有效的供货关系。企业关系图中的记录需要补充日期和原文证据才能核验。
      </small>
      {!data && !error && <Loading label="正在读取供货记录…" />}
      {data?.rows.map((r) => (
        <p key={[r.data.supplier, r.data.customer, r.data.start, r.available].join('-')}>
          <b>
            {r.data.supplier} → {r.data.customer}
          </b>
          　{r.data.status === 'verified' ? '已核实' : r.data.status === 'inferred' ? '推断' : '待核实'}
          　{r.data.start} 至 {r.data.end || '未指定'}　{r.data.evidence} <Link url={r.source} />
          {!at && (
            <button
              disabled={busy}
              onClick={() =>
                fill({
                  ...r.data,
                  source: r.source,
                  published: new Date(r.published).toLocaleDateString('sv-SE', {
                    timeZone: 'America/New_York',
                  }),
                })
              }
            >
              修订
            </button>
          )}
        </p>
      ))}
      {!at && (
        <details ref={form}>
          <summary>录入或修订供货关系</summary>
          {candidates?.map((r) => (
            <p key={r.supplier + r.customer}>
              {r.supplier} → {r.customer}　{r.evidence} <Link url={r.source} />
              <button disabled={busy} onClick={() => fill({ ...r, status: 'pending' })}>
                使用这条线索
              </button>
            </p>
          ))}
          <form
            onSubmit={async (e) => {
              e.preventDefault()
              wait(true)
              fail('')
              try {
                await request({
                  ...input,
                  op: 'supply',
                  action: 'save',
                  status: input.status || 'pending',
                })
                edit({ supplier: '', customer: symbol, source: '', evidence: '' })
                if (form.current) form.current.open = false
                saved()
              } catch (e) {
                fail(String(e))
              } finally {
                wait(false)
              }
            }}
          >
            <div className="rw-line">
              {fields.map(([name, title, type]) => (
                <label key={name}>
                  {title}
                  <input
                    type={type}
                    disabled={busy}
                    value={input[name] || ''}
                    required={name !== 'end'}
                    maxLength={1000}
                    onChange={(e) =>
                      edit({
                        ...input,
                        [name]: e.target.value,
                        status: input.status === 'verified' ? 'pending' : input.status,
                      })
                    }
                  />
                </label>
              ))}
              <label>
                核验状态
                <select
                  disabled={busy}
                  value={input.status || 'pending'}
                  onChange={(e) => edit({ ...input, status: e.target.value })}
                >
                  <option value="pending">待核实</option>
                  <option value="inferred">推断</option>
                  <option value="verified">已核实原文</option>
                </select>
              </label>
              <button disabled={busy} className="primary">
                保存关系版本
              </button>
            </div>
          </form>
        </details>
      )}
      {error && (
        <p className="rw-msg err" role="alert">
          {error}
          <button disabled={busy} onClick={() => retry((n) => n + 1)}>
            重新读取
          </button>
        </p>
      )}
    </details>
  )
}

type Props = {
  page: ResearchPageFor<'tools'>
  symbol: string
  active: boolean
  watch: string[]
  onSymbol: (symbol: string) => void
  show: (s: string) => void
  reveal?: number
}
export default function Integrated({ page, symbol, active, watch, show, onSymbol, reveal }: Props) {
  const [applied, setApplied] = useState(symbol)
  const [code, type] = useState(symbol)
  const [at, cutoff] = useState('')
  const [date, setDate] = useState('')
  const [history, display] = useState(false)
  const [serial, refresh] = useState(0)
  const [notice, tell] = useState('')
  const [busy, wait] = useState(false)
  const request = useCallback(
    <T,>(params: Record<string, unknown>) => api<T>('integrated', { ...params, symbol: applied, at }),
    [applied, at, serial],
  )
  const [seen, mark] = useState(reveal)
  const current = useRef(0)
  const viewKey = useRef(0)
  const nowET = () =>
    new Date().toLocaleString('sv-SE', { timeZone: 'America/New_York' }).slice(0, 16).replace(' ', 'T')
  const View = panels[page]
  function apply(s: string, time: string, touched: boolean) {
    if (!/^[A-Z][A-Z0-9.-]{0,14}$/.test(s)) {
      tell('请检查股票代码')
      return
    }
    if (time && time > nowET()) {
      tell('历史时点不能晚于美东当前时间')
      return
    }
    current.current++
    if (s !== applied || time !== at) viewKey.current++
    wait(false)
    tell('')
    setApplied(s)
    type(s)
    cutoff(time)
    setDate(time)
    display(!!time)
    if (touched) onSymbol(s)
  }
  useLayoutEffect(() => {
    if (!active) return
    const explicit = reveal !== seen
    if (explicit) mark(reveal)
    if (symbol !== applied || explicit) apply(symbol, explicit ? '' : at, false)
  }, [active, symbol, reveal])
  const sync = async () => {
    const n = ++current.current
    wait(true)
    tell('')
    try {
      const r = await api<{ stale?: boolean }>('earnings', { symbol: applied, refresh: true })
      if (n !== current.current) return
      tell(r.stale ? 'SEC 刷新失败，沿用缓存' : '已同步 ' + applied + ' 的 SEC 报表')
      if (!r.stale) refresh((i) => i + 1)
    } catch (e) {
      if (n === current.current) tell(String(e))
    } finally {
      if (n === current.current) wait(false)
    }
  }
  // A previously visited tool may still hold the last company's form. Never expose
  // that subtree while navigation is applying a new symbol or leaving a replay.
  if (active && (applied !== symbol || (reveal !== seen && !!at))) {
    return <p role="status">{notice || '正在切换至 ' + symbol + '…'}</p>
  }
  const generation = viewKey.current
  const props = { request, symbol: applied, at }
  const modified = code.trim().toUpperCase() !== applied || date !== at
  const sec = page === '公司估值' || page === '同行与产业链'
  const listId = 'stocks-' + page
  return (
    <div className="rw">
      <form
        className="rw-line rw-filter"
        onSubmit={(e) => {
          e.preventDefault()
          apply(code.trim().toUpperCase(), date, true)
        }}
      >
        <input
          aria-label="研究代码"
          list={listId}
          value={code}
          onChange={(e) => type(e.target.value.toUpperCase())}
          maxLength={15}
        />
        <datalist id={listId}>
          {watch.map((w) => (
            <option key={w} value={w} />
          ))}
        </datalist>
        {(history || at) && (
          <input
            type="datetime-local"
            aria-label="研究时点（美东）"
            max={nowET()}
            value={date}
            onChange={(e) => setDate(e.target.value)}
          />
        )}
        {modified && (
          <button className="primary" disabled={busy}>
            应用
          </button>
        )}
        {history || at ? (
          <button type="button" onClick={() => apply(applied, '', false)}>
            {at ? '返回最新' : '取消'}
          </button>
        ) : (
          <button type="button" onClick={() => display(true)}>
            <Clock3 size={14} />
            历史时点
          </button>
        )}
        <small className={at ? 'gold' : ''}>
          {modified ? '显示 ' + applied + ' · ' : ''}
          {at ? at.replace('T', ' ') + ' ET · 只读' : '最新可用 · 美东时间'}
        </small>
        <div className="rw-flex" />
        {!at && sec && (
          <button
            type="button"
            title="刷新当前公司的 SEC 财报"
            disabled={busy || modified}
            onClick={sync}
          >
            <RefreshCw size={13} />
            {busy ? '同步中…' : '同步 SEC'}
          </button>
        )}
        <button type="button" disabled={modified} onClick={() => show(applied)}>
          行情
          <ArrowUpRight size={14} />
        </button>
      </form>
      {notice && <p role="status">{notice}</p>}
      {modified && (
        <div className="rw-pending" role="status">
          代码或时点尚未应用，以下内容暂不可操作。
          <button onClick={() => apply(applied, at, false)}>撤销更改</button>
        </div>
      )}
      <div className="rw-body" inert={modified || busy} key={applied + '|' + at}>
        {page === '同行与产业链' && (
          <Evidence
            {...props}
            reveal={reveal}
            saved={() => {
              if (viewKey.current === generation) {
                tell('已保存供货关系版本')
                refresh((x) => x + 1)
              }
            }}
          />
        )}
        <Suspense fallback={<Loading label={'正在打开' + page + '…'} variant="page" />}>
          <View {...props} />
        </Suspense>
      </div>
    </div>
  )
}
