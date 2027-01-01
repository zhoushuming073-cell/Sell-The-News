import { api, busy, type Actions, type DB, type Run, format } from './types'
import { useState } from 'react'
import { Loading } from '../Loading'
import { Plus } from 'lucide-react'
import { canRestore } from './planBuilder'

export function Tasks({ db, actions: a, pending }: { db?: DB; actions: Actions; pending: string }) {
  const [status, filter] = useState('全部任务')
  const [query, search] = useState('')
  const live = db?.live
  const runs = db?.runs ?? []
  const archive = status === '归档'
  const compatible = (r: Run) =>
    canRestore(
      r.config,
      db?.strategies.find((s) => s.id === r.strategyId && s.version === r.version),
    )
  const rows = runs.filter((r) => {
    if (archive !== r.archived) return false
    if (status === '进行中' && !busy(r)) return false
    if (status === '已完成' && r.status !== '完成') return false
    if (status === '异常' && (!r.error || r.status === '完成')) return false
    return [r.name, r.strategy, r.note, r.config.benchmark, r.id]
      .join(' ')
      .toLowerCase()
      .includes(query.trim().toLowerCase())
  })
  const call = (op: string, r: Run, x: object = {}) =>
    api(op, { id: r.id, ...x })
      .then(a.refresh)
      .catch(a.fail)
  function manage(r: Run, action: string) {
    if (action === '按此搭建') a.rebuild(r)
    if (action === '复制配置') {
      const s = db?.strategies.find((x) => x.id === r.strategyId)
      if (s) a.configure(s, r.config)
      else a.fail('原策略已删除，可使用快照重跑')
    }
    if (action === '删除')
      a.ask('删除记录', '删除「' + r.name + '」的结果和快照？', () => call('delete', r, { kind: 'run' }))
    if (action === '归档') call('edit', r, { archived: !archive })
    if (action === '重命名' || action === '备注') {
      const k = action === '重命名' ? 'name' : 'note'
      a.ask(action, r.name, (text) => call('edit', r, { [k]: text }), r[k])
    }
  }
  return (
    <div className="jobs lab-tasks">
      <div className="tools">
        <strong>任务记录</strong>
        {(!db || runs.length > 0) && (
          <>
            <select aria-label="任务筛选" value={status} onChange={(e) => filter(e.target.value)}>
              {['全部任务', '进行中', '已完成', '异常', '归档'].map((label) => (
                <option key={label}>{label}</option>
              ))}
            </select>
            <input
              type="search"
              aria-label="搜索任务"
              placeholder="名称、基准或备注"
              value={query}
              onChange={(e) => search(e.target.value)}
            />
            {db && <small>{rows.length} 条</small>}
          </>
        )}
        <div className="spacer" />
        <button className="primary" onClick={() => a.go('搭建')}>
          <Plus />
          新建回测
        </button>
      </div>
      {live && (
        <details className="monitor" key={live.id}>
          <summary>
            <b>{runs.find((r) => r.id === live.id)?.name || '运行中'}</b>
            <progress value={live.progress} max={1} />
            {Math.round(live.progress * 100)}%　{live.date}
            <small>
              已用 {Math.round(live.elapsed)}s　预计剩余{' '}
              {live.progress ? Math.round(live.elapsed * (1 / live.progress - 1)) + 's' : '—'}
            </small>
          </summary>
          <p>
            {live.detail}　CPU {live.cpu || 0}%　{live.mb || 0} MB
          </p>
          {live.logs?.map((l, i) => (
            <small key={i}>
              {l.date} {l.message}
            </small>
          ))}
        </details>
      )}
      {!db ? (
        pending && <Loading label={pending} />
      ) : rows.length ? (
        <div className="scroll">
          <table>
            <thead>
              <tr>
                {['名称 / 版本', '状态', '回测区间', '总收益率', '最大回撤', '操作'].map((x) => (
                  <th key={x}>{x}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.id}>
                  <td>
                    <b title={r.name}>
                      {r.name} · v{r.version}
                    </b>
                    <small title={r.id}>
                      {r.updated.replace('T', ' ')} · {r.id.slice(0, 8)}
                    </small>
                    {r.note && <small title={r.note}>{r.note}</small>}
                  </td>
                  <td>
                    <span className={busy(r) ? 'running' : r.error && r.status !== '完成' ? 'neg' : ''}>
                      {r.status}
                    </span>
                    {r.duration != null && <small>{r.duration.toFixed(1)}s</small>}
                  </td>
                  <td>
                    {r.config.start} – {r.config.end}
                    <small>
                      {r.config.signals
                        ? (r.config.signalSource === 'market' ? '动态库' : '固定池') + ' · '
                        : ''}
                      基准 {r.config.benchmark}
                    </small>
                  </td>
                  <td className={r.metrics?.total == null ? '' : r.metrics.total < 0 ? 'neg' : 'pos'}>
                    {format('total', r.metrics?.total)}
                  </td>
                  <td>{format('drawdown', r.metrics?.drawdown)}</td>
                  <td>
                    {busy(r) ? (
                      <button onClick={() => call('cancel', r)}>取消</button>
                    ) : (
                      <>
                        <button onClick={() => a.openRun(r)}>
                          {r.error && r.status !== '完成' ? '查看原因' : '查看结果'}
                        </button>
                        <select
                          aria-label="记录管理"
                          value=""
                          onChange={(e) => manage(r, e.target.value)}
                        >
                          <option value="" disabled>
                            更多
                          </option>
                          {compatible(r) && <option value="按此搭建">按此搭建 · 最新信号</option>}
                          <option>复制配置</option>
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
      ) : (
        <div className="blank">
          {runs.length ? (
            '没有符合条件的任务'
          ) : (
            <>
              <h2>尚无回测任务</h2>
              <button className="primary" onClick={() => a.go('搭建')}>
                搭建通道或轮动策略
              </button>
              <button onClick={() => a.go('回测')}>配置回测</button>
            </>
          )}
        </div>
      )}
    </div>
  )
}
