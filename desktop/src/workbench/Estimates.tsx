import { Loading } from '../Loading'
import { useEffect, useState } from 'react'
import type { ResearchProps } from './researchTypes'

type Estimate = {
  period: string
  available: string
  horizon: string
  revenue: number | null
  eps: number | null
  change30: number | null
  epsCount: number | null
  revenueCount: number | null
}

export function Estimates({ at, request }: ResearchProps) {
  const [key, setKey] = useState('')
  const [rows, setRows] = useState<Estimate[]>()
  const [error, fail] = useState('')
  const [busy, wait] = useState(true)
  useEffect(() => {
    let cancelled = false
    queueMicrotask(() => {
      if (!cancelled) void load(false)
    })
    return () => {
      cancelled = true
    }
  }, [])
  async function load(sync: boolean) {
    fail('')
    wait(true)
    if (sync) setKey('')
    try {
      const next = await request<Estimate[]>({
        op: 'estimates',
        ...(sync ? { action: 'sync', key } : {}),
      })
      setRows(next.sort((a, b) => b.period.localeCompare(a.period)))
    } catch (e) {
      fail(String(e))
    } finally {
      wait(false)
    }
  }
  return (
    <section>
      <h3>
        分析师一致预期　<small>Alpha Vantage · EPS 与营收</small>
      </h3>
      <div className="rw-line">
        <button disabled={busy} onClick={() => load(false)}>
          读取存档
        </button>
        {!at && (
          <>
            <input
              aria-label="一致预期 API Key"
              autoComplete="off"
              type="password"
              placeholder="Alpha Vantage Key"
              value={key}
              onChange={(e) => setKey(e.target.value)}
            />
            <button disabled={!key || busy} onClick={() => load(true)}>
              同步一致预期
            </button>
          </>
        )}
      </div>
      {busy &&
        (!rows ? <Loading label="正在读取一致预期存档…" /> : <p role="status">更新一致预期中…</p>)}
      {error && (
        <p role="alert" className="rw-msg err">
          {error}
        </p>
      )}
      {rows && !rows.length && <p>该时点尚无一致预期存档。</p>}
      {!!rows?.length && (
        <>
          <p>
            取得时间{' '}
            {new Date(rows[0].available).toLocaleString('sv-SE', { timeZone: 'America/New_York' })}{' '}
            ET　·　按财期展示供应商快照，历史财期行不能代表当时的预期。EPS 修正为相对 30 日前的美元变化。
          </p>
          <table>
            <thead>
              <tr>
                {['财期', 'EPS · 美元', '30 日修正', 'EPS 人数', '营收 · 亿美元', '营收人数'].map(
                  (k) => (
                    <th key={k}>{k}</th>
                  ),
                )}
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.horizon + r.period}>
                  <td>
                    {r.period} · {r.horizon === 'fiscal year' ? '年' : '季'}
                  </td>
                  <td>{r.eps?.toFixed(3) ?? '—'}</td>
                  <td>{r.change30?.toFixed(3) ?? '—'}</td>
                  <td>{r.epsCount ?? '—'}</td>
                  <td>{r.revenue == null ? '—' : (r.revenue / 1e8).toFixed(2)}</td>
                  <td>{r.revenueCount ?? '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
    </section>
  )
}
