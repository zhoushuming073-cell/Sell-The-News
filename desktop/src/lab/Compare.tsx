import { useEffect, useRef, useState } from 'react'
import { api, format, metrics, pct, type DB, type Actions, type Result, type Run } from './types'
import { Loading } from '../Loading'
import { Plot, heat } from './Plot'
type Compact = Pick<Result, 'periods'> & { curve: Record<string, number> }
export function Compare({ db, actions: a }: { db: DB; actions: Actions }) {
  const [ids, change] = useState<string[]>([]),
    [data, set] = useState<Record<string, Compact>>({}),
    [mode, pick] = useState('累计收益')
  const ready = db.runs.filter((r) => r.status === '完成')
  const pairs = new Map<string, Map<string, string>>()
  for (const r of ready) {
    if (!r.group || !r.config.signals || r.archived) continue
    const model = String(r.config.params.source)
    if (!['1.8', '1.9'].includes(model)) continue
    const group = pairs.get(r.group) ?? new Map<string, string>()
    if (!group.has(model)) group.set(model, r.id)
    pairs.set(r.group, group)
  }
  const latest = [...pairs.values()].find((x) => x.size === 2)
  const runs = ready.filter((r) => ids.includes(r.id))
  const [errors, fail] = useState<Record<string, string>>({})
  const pending = useRef(new Set<string>())
  const detailed = !['指标', '参数'].includes(mode)
  useEffect(() => {
    if (!detailed || ids.length < 2) return
    // Each compact read decompresses a full report locally. Bound concurrent reads.
    for (const id of ids) {
      if (pending.current.size >= 2) break
      if (data[id] || errors[id] || pending.current.has(id)) continue
      pending.current.add(id)
      api<Compact>('compact', { id }).then(
        (result) => {
          pending.current.delete(id)
          set((parts) => ({ ...parts, [id]: result }))
        },
        (e) => {
          pending.current.delete(id)
          fail((issues) => ({ ...issues, [id]: String(e) }))
        },
      )
    }
  }, [detailed, ids, data, errors])
  const loaded = runs.filter((r) => data[r.id])
  const waiting = runs.filter((r) => !data[r.id] && !errors[r.id])
  const conditions = (r: Run) =>
    JSON.stringify([
      r.engine,
      r.fingerprint,
      r.manifest?.channels?.fingerprint,
      { ...r.config, params: undefined },
    ])
  const same =
    runs.every((r) => !r.config.signals || !!r.manifest?.channels?.fingerprint) &&
    new Set(runs.map(conditions)).size === 1
  const hasSignals = runs.some((r) => r.config.signals)
  const dates =
    mode === '累计收益'
      ? [...new Set(loaded.flatMap((r) => Object.keys(data[r.id].curve ?? {})))].sort()
      : []
  const key = mode === '月收益' ? 'months' : 'years'
  const times =
    mode === '月收益' || mode === '年收益'
      ? [...new Set(loaded.flatMap((r) => Object.keys(data[r.id].periods[key] ?? {})))].sort()
      : []
  return (
    <div className="split">
      <div className="lib">
        <h3>选择运行 · {ids.length}/8</h3>
        {latest && <button onClick={() => change([...latest.values()])}>最近一组 V1.8 / V1.9</button>}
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
        {runs.length >= 2 && (
          <div className="tabs">
            {['累计收益', '指标', '年收益', '月收益', '参数'].map((s) => (
              <button className={s === mode ? 'on' : ''} onClick={() => pick(s)} key={s}>
                {s}
              </button>
            ))}
          </div>
        )}
        {runs.length < 2 ? (
          <div className="blank">
            {ready.length < 2
              ? '已完成 ' + ready.length + ' 次回测，至少完成两次后可对比。'
              : '请从左侧选择至少两次回测。'}
          </div>
        ) : (
          <>
            <div className="help">
              {same
                ? hasSignals
                  ? '同一份信号快照、引擎、行情与账户配置。模型回放含事后标注。'
                  : '引擎、数据、区间和账户假设一致'
                : '研究条件不同，仅并列展示，禁止排名。请检查参数与时间区间。'}
            </div>
            {detailed &&
              runs
                .filter((r) => errors[r.id])
                .map((r) => (
                  <div key={r.id} className="banner" role="alert">
                    {r.name} · {errors[r.id]}
                    <button onClick={() => fail((issues) => ({ ...issues, [r.id]: '' }))}>重试</button>
                  </div>
                ))}
            {detailed &&
              waiting.length > 0 &&
              (loaded.length ? (
                <div className="help" role="status">
                  正在读取 {waiting.map((r) => r.name).join('、')}…
                </div>
              ) : (
                <Loading label="正在读取对比数据…" variant={mode === '累计收益' ? 'chart' : 'rows'} />
              ))}
            {detailed && !loaded.length ? null : mode === '累计收益' ? (
              <Plot
                dates={dates}
                percent
                lines={loaded.map((r) => ({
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
                      ? Object.entries(metrics)
                          .filter(
                            ([k]) =>
                              k !== 'openUtilization' ||
                              runs.some((r) => r.metrics?.openUtilization != null),
                          )
                          .map(([k, [label]]) => (
                            <tr key={k}>
                              <td>{k === 'utilization' && hasSignals ? '平均收盘仓位' : label}</td>
                              {runs.map((r) => (
                                <td key={r.id}>{format(k, r.metrics?.[k])}</td>
                              ))}
                            </tr>
                          ))
                      : mode === '参数'
                        ? [
                            'engine',
                            'fingerprint',
                            ...(hasSignals ? ['信号内容指纹'] : []),
                            'digest',
                            ...new Set(runs.flatMap((r) => Object.keys(r.config))),
                          ].map((k) => (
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
                                    k === '信号内容指纹'
                                      ? r.manifest?.channels?.fingerprint
                                      : k in r
                                        ? r[k as keyof Run]
                                        : r.config[k as keyof Run['config']],
                                  )}
                                </td>
                              ))}
                            </tr>
                          ))
                        : times.map((k) => (
                            <tr key={k}>
                              <td>{k}</td>
                              {runs.map((r) => {
                                const v = data[r.id]?.periods[key]?.[k]
                                return (
                                  <td key={r.id} style={heat(v)}>
                                    {data[r.id] ? pct(v) : errors[r.id] ? '读取失败' : '读取中…'}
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
