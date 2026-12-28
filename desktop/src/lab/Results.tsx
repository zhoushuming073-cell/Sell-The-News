import { useEffect, useState } from 'react'
import { api, format, metrics, type Actions, type Result, type Run } from './types'
import { Analytics } from './Plot'
import { Ledger, Trades, type Market } from './Review'
import { Code } from './Editor'

export function Strip({ run, all = false }: { run: Run; all?: boolean }) {
  const keys = all ? Object.keys(metrics) : ['final', 'total', 'cagr', 'drawdown', 'sharpe', 'count']
  return (
    <div className={all ? 'metric-list' : 'strip'}>
      {keys.map((k) => (
        <div key={k}>
          <small>{metrics[k][0]}</small>
          <b
            className={
              ['drawdown', 'cagr', 'total', 'profit'].includes(k)
                ? Number(run.metrics?.[k]) < 0
                  ? 'neg'
                  : 'pos'
                : ''
            }
          >
            {format(k, run.metrics?.[k])}
          </b>
        </div>
      ))}
    </div>
  )
}

export function Results({
  run: r,
  actions: a,
  market,
}: {
  market: Market
  run?: Run
  actions: Actions
}) {
  const [res, show] = useState<Result>()
  const [tab, select] = useState('净值曲线')
  const [source, code] = useState<Record<string, string>>({})
  useEffect(() => {
    show(undefined)
    code({})
    if (!r) return
    let ok = true
    if (r.status === '完成')
      api<Result>('result', { id: r.id })
        .then((x) => {
          if (ok) show(x)
        })
        .catch(a.fail)
    api<Record<string, string>>('snapshot', { id: r.id })
      .then((x) => {
        if (ok) code(x)
      })
      .catch(a.fail)
    return () => {
      ok = false
    }
  }, [r?.id, r?.status])
  if (!r)
    return (
      <div className="blank">
        <h2>暂无运行记录</h2>
        <button className="primary" onClick={() => a.go('回测')}>
          配置首个回测
        </button>
      </div>
    )
  return (
    <section className="results-page">
      <div className="tools">
        <strong>{r.name}</strong>
        <small>
          v{r.version}　{r.engine ?? res?.version}　{r.config.start} – {r.config.end}
        </small>
        <button onClick={() => a.go('任务')}>历史记录</button>
        <button
          onClick={() =>
            a.queue([{ id: r.strategyId, fromRun: r.id, version: r.version, config: r.config }])
          }
        >
          按快照重跑
        </button>
      </div>
      {!res && !r.error && (
        <p className="help">{r.status === '完成' ? '读取结果…' : r.status + ' · 可按快照重跑'}</p>
      )}
      {r.error && <pre>{r.error}</pre>}
      {res && (
        <>
          {!r.config.dividend && (
            <div className="help">
              历史引擎 {r.engine} · 股息除息日可用。历史结果保留原值，按快照重跑使用新版撮合规则。
            </div>
          )}
          <Strip run={r} />
          <div className="tabs">
            {[
              '净值曲线',
              '指标',
              '交易明细',
              '订单',
              '持仓',
              '日志',
              '逐日回放',
              '审计',
              '源码快照',
            ].map((t) => (
              <button className={tab === t ? 'on' : ''} key={t} onClick={() => select(t)}>
                {t}
              </button>
            ))}
          </div>
          {tab === '净值曲线' && <Analytics r={r} res={res} />}
          {tab === '指标' && (
            <div className="scroll">
              <Strip run={r} all />
            </div>
          )}
          {tab === '交易明细' && <Trades res={res} market={market} mode={r.config.mode} />}
          {['订单', '日志', '持仓', '逐日回放'].includes(tab) && (
            <Ledger key={tab} res={res} tab={tab} />
          )}
          {tab === '源码快照' && (
            <Code
              key={r.id + Object.keys(source).length}
              value={Object.entries(source)
                .map(([k, v]) => '# ' + k + '\n' + v)
                .join('\n\n')}
            />
          )}
          {tab === '审计' && (
            <div className="scroll">
              <pre>
                {res.warnings.join('\n') + '\n'}
                {JSON.stringify(
                  {
                    id: r.id,
                    engine: r.engine,
                    data: r.fingerprint,
                    code: r.digest,
                    study: r.study,
                    group: r.group,
                    audit: res.audit,
                    config: r.config,
                  },
                  null,
                  2,
                )}
              </pre>
            </div>
          )}
          <div className="lab-foot">
            {res.warnings[0]}　·　{res.days.length} 日　·　{r.engine}　·　{r.id.slice(0, 8)}
          </div>
        </>
      )}
    </section>
  )
}
