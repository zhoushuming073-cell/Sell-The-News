import { useEffect, useState } from 'react'
import { api, format, metrics, pct, type DB, type Actions, type Result, type Run } from './types'
import { Plot, heat } from './Plot'
type Compact = Pick<Result, 'periods'> & { curve: Record<string, number> }
export function Compare({ db, actions: a }: { db: DB; actions: Actions }) {
  const [ids, change] = useState<string[]>([]),
    [data, set] = useState<Record<string, Compact>>({}),
    [mode, pick] = useState('累计收益')
  const ready = db.runs.filter((r) => r.status === '完成')
  const runs = ready.filter((r) => ids.includes(r.id))
  useEffect(() => {
    let ok = true
    async function fetch() {
      const results: Record<string, Compact> = {}
      for (const id of ids) {
        if (!ok) return
        results[id] = data[id] || (await api<Compact>('compact', { id }))
      }
      if (ok) set(results)
    }
    fetch().catch(a.fail)
    return () => {
      ok = false
    }
  }, [ids])
  const conditions = (r: Run) =>
    JSON.stringify([r.engine, r.fingerprint, { ...r.config, params: undefined }])
  const same = new Set(runs.map(conditions)).size === 1
  const dates = [...new Set(runs.flatMap((r) => Object.keys(data[r.id]?.curve || {})))].sort()
  const key = mode === '月收益' ? 'months' : 'years'
  const times = [...new Set(runs.flatMap((r) => Object.keys(data[r.id]?.periods[key] || {})))].sort()
  return (
    <div className="split">
      <div className="lib">
        <h3>选择运行 · {ids.length}/8</h3>
        {ready.map((r) => (
          <label key={r.id}>
            <input
              type="checkbox"
              checked={ids.includes(r.id)}
              disabled={ids.length === 8 && !ids.includes(r.id)}
              onChange={(e) =>
                change(e.target.checked ? [...ids, r.id] : ids.filter((id) => id !== r.id))
              }
            />
            {r.name}
            <small>
              {r.id.slice(0, 6)} · v{r.version}
            </small>
          </label>
        ))}
      </div>
      <section className="jobs">
        <div className="tabs">
          {['累计收益', '指标', '年收益', '月收益', '参数'].map((s) => (
            <button className={s === mode ? 'on' : ''} onClick={() => pick(s)} key={s}>
              {s}
            </button>
          ))}
        </div>
        {runs.length < 2 ? (
          <div className="blank">选择至少两次已完成的回测</div>
        ) : (
          <>
            <div className="help">
              {same
                ? '引擎、数据、区间和账户假设一致'
                : '研究条件不同，仅并列展示，禁止排名。请检查参数与时间区间。'}
            </div>
            {mode === '累计收益' ? (
              <Plot
                dates={dates}
                percent
                lines={runs.map((r) => ({
                  name: r.name + ' · ' + r.id.slice(0, 5),
                  data: dates.map((d) => data[r.id]?.curve[d] ?? null),
                }))}
              />
            ) : (
              <div className="scroll">
                <table>
                  <thead>
                    <tr>
                      <th>{mode}</th>
                      {runs.map((r) => (
                        <th key={r.id}>
                          <button onClick={() => a.openRun(r)}>
                            {r.name} · {r.id.slice(0, 5)}
                          </button>
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {mode === '指标'
                      ? Object.entries(metrics).map(([k, [label]]) => (
                          <tr key={k}>
                            <td>{label}</td>
                            {runs.map((r) => (
                              <td key={r.id}>{format(k, r.metrics?.[k])}</td>
                            ))}
                          </tr>
                        ))
                      : mode === '参数'
                        ? ['engine', 'fingerprint', 'digest', ...Object.keys(runs[0].config)].map(
                            (k) => (
                              <tr key={k}>
                                <td>{k}</td>
                                {runs.map((r) => (
                                  <td
                                    key={r.id}
                                    style={{
                                      whiteSpace: 'normal',
                                      overflowWrap: 'anywhere',
                                      maxWidth: 300,
                                    }}
                                  >
                                    {JSON.stringify(
                                      k in r ? r[k as keyof Run] : r.config[k as keyof Run['config']],
                                    )}
                                  </td>
                                ))}
                              </tr>
                            ),
                          )
                        : times.map((k) => (
                            <tr key={k}>
                              <td>{k}</td>
                              {runs.map((r) => {
                                const v = data[r.id]?.periods[key][k]
                                return (
                                  <td key={r.id} style={heat(v)}>
                                    {pct(v)}
                                  </td>
                                )
                              })}
                            </tr>
                          ))}
                  </tbody>
                </table>
              </div>
            )}
          </>
        )}
      </section>
    </div>
  )
}
