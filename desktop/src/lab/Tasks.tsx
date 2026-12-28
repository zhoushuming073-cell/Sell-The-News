import { api, busy, type Actions, type DB, type Run, format } from './types'
import { useState } from 'react'
export function Tasks({ db, actions: a }: { db: DB; actions: Actions }) {
  const [archive, filter] = useState(false)
  const live = db.live
  const call = (op: string, r: Run, x: object = {}) =>
    api(op, { id: r.id, ...x })
      .then(a.refresh)
      .catch(a.fail)
  return (
    <div className="jobs">
      <div className="tools">
        <strong>运行记录</strong>
        <small>{db.runs.filter(busy).length} 个未完成</small>
        <button onClick={() => filter(!archive)}>{archive ? '返回任务' : '查看归档'}</button>
        <button className="primary" onClick={() => a.go('回测')}>
          新建回测
        </button>
      </div>
      {live && (
        <div className="monitor">
          <b>{db.runs.find((r) => r.id === live.id)?.name}</b>
          <progress value={live.progress} max={1} />
          {live.date}　{live.detail}　已用 {Math.round(live.elapsed)}s　预计剩余{' '}
          {live.progress ? Math.round(live.elapsed * (1 / live.progress - 1)) + 's' : '—'}　CPU{' '}
          {live.cpu || 0}%　{live.mb || 0} MB
          {live.logs?.map((l, i) => (
            <small key={i}>
              {l.date} {l.message}
            </small>
          ))}
        </div>
      )}
      <div className="scroll">
        <table>
          <thead>
            <tr>
              {['名称 / 版本', '状态', '回测区间', '总收益', '最大回撤', '操作'].map((x) => (
                <th key={x}>{x}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {db.runs
              .filter((r) => archive === r.archived)
              .map((r) => (
                <tr key={r.id}>
                  <td title={r.id}>
                    <b>
                      {r.name} · v{r.version}
                    </b>
                    <small>
                      {r.updated.replace('T', ' ')} · {r.id.slice(0, 8)}
                    </small>
                    {r.note && <small>{r.note}</small>}
                  </td>
                  <td className={r.status === '完成' ? 'pos' : r.error ? 'neg' : ''}>
                    {r.status} {r.duration?.toFixed(1)}
                    {r.duration != null ? 's' : ''}
                  </td>
                  <td>
                    {r.config.start} – {r.config.end}
                  </td>
                  <td>{format('total', r.metrics?.total)}</td>
                  <td>{format('drawdown', r.metrics?.drawdown)}</td>
                  <td>
                    {busy(r) ? (
                      <button onClick={() => call('cancel', r)}>取消</button>
                    ) : (
                      <>
                        <button className="active" onClick={() => a.openRun(r)}>
                          {r.error ? '原因 / 重试' : '查看'}
                        </button>
                        <button
                          onClick={() => {
                            const s = db.strategies.find((x) => x.id === r.strategyId)
                            if (s) a.configure(s, r.config)
                            else a.fail('原策略已删除，可使用快照重跑')
                          }}
                        >
                          复制配置
                        </button>
                        <select
                          aria-label="记录管理"
                          value=""
                          onChange={(e) => {
                            const v = e.target.value
                            if (v === '删除')
                              a.ask('删除记录', '删除该次回测的结果和快照？', () =>
                                call('delete', r, { kind: 'run' }),
                              )
                            if (v === '归档') call('edit', r, { archived: !archive })
                            if (v === '重命名' || v === '备注') {
                              const k = v === '重命名' ? 'name' : 'note'
                              a.ask(v, r.name, (text) => call('edit', r, { [k]: text }), r[k])
                            }
                          }}
                        >
                          <option value="">管理</option>
                          <option>重命名</option>
                          <option>备注</option>
                          <option value="归档">{archive ? '取消归档' : '归档'}</option>
                          <option>删除</option>
                        </select>
                      </>
                    )}
                  </td>
                </tr>
              ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}
