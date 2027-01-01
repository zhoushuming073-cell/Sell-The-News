import { lazy, Suspense, useEffect, useState } from 'react'
import {
  api,
  format,
  metrics,
  num,
  pct,
  type Actions,
  type Result,
  type Run,
  type RunManifest,
} from './types'
import { Loading } from '../Loading'
import { Analytics, chartViews, loadPlot } from './Plot'
import { modes } from '../model'
import type { LabLink } from '../navigation'
import { Ledger, Trades, type Market } from './Review'
import { ExecutionAudit, ExecutionSummary } from './ExecutionAudit'
import { compareBenchmarks } from './benchmarks'
import type { SignalReview } from './signalLink'

const Code = lazy(() => import('./Code'))

// Lab keys this page by run and status. Each resource can finish or fail independently.
function useRunPart<T>(
  id: string | undefined,
  op: 'result' | 'manifest' | 'snapshot',
  enabled: boolean,
) {
  const [data, set] = useState<T>()
  const [error, fail] = useState('')
  useEffect(() => {
    if (!id || !enabled || data || error) return
    let current = true
    api<T>(op, { id })
      .then((x) => {
        if (current) set(x)
      })
      .catch((e) => {
        if (current) fail(String(e))
      })
    return () => {
      current = false
    }
  }, [id, op, enabled, data, error])
  const label = { result: '回测明细', manifest: '审计清单', snapshot: '源码快照' }[op]
  return {
    data,
    failure: error && (
      <div className="banner" role="alert">
        {label}读取失败 · {error}
        <button onClick={() => fail('')}>重试</button>
      </div>
    ),
  }
}

function Strip({ run, all = false, risk = false }: { run: Run; all?: boolean; risk?: boolean }) {
  const short = run.metrics?.observations != null && run.metrics.observations < 252
  const keys = all
    ? Object.keys(metrics).filter((k) => k !== 'openUtilization' || run.metrics?.openUtilization != null)
    : risk
      ? ['vol', 'cvar95', 'trackingError', 'information', 'maxExposure', 'maxDrawdownDays']
      : run.config.dayProtection
        ? [
            'total',
            'cagr',
            'drawdown',
            run.metrics?.openUtilization != null ? 'openUtilization' : 'sharpe',
            'utilization',
            'count',
          ]
        : ['total', 'cagr', 'drawdown', 'sharpe', 'final', 'count']
  return (
    <div className={all ? 'metric-list' : 'strip'}>
      {keys.map((k) => (
        <div key={k}>
          <small>
            {k === 'cagr' && short
              ? '年化推算 · 短样本'
              : k === 'utilization' && run.config.dayProtection
                ? '平均收盘仓位'
                : metrics[k][0]}
          </small>
          <b
            className={
              run.metrics?.[k] != null && ['drawdown', 'cagr', 'total', 'profit'].includes(k)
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

function Benchmarks({ run, res }: { run: Run; res: Result }) {
  const { capital, benchmark } = run.config
  const rows = compareBenchmarks(res.days, capital, benchmark)
  if (!rows.length) return null
  return (
    <section className="lab-benchmarks">
      <div className="section-title">
        <strong>同期基准对照</strong>
        <small>按报告内完整净值序列计算 · 年化按 252 个交易日推算</small>
      </div>
      <table>
        <thead>
          <tr>
            <th>组合 / 基准</th>
            <th>区间收益</th>
            <th>年化推算</th>
            <th>最大回撤</th>
            <th>策略超额（百分点）</th>
          </tr>
        </thead>
        <tbody>
          <tr>
            <td>当前策略</td>
            <td>{pct(res.metrics.total)}</td>
            <td>{pct(res.metrics.cagr)}</td>
            <td>{pct(res.metrics.drawdown)}</td>
            <td>—</td>
          </tr>
          {rows.map((row) => {
            const diff = res.metrics.total != null ? (res.metrics.total - row.total) * 100 : undefined
            return (
              <tr key={row.name}>
                <td>
                  {row.name}
                  {row.name === benchmark ? ' · 基准' : ''}
                </td>
                <td>{pct(row.total)}</td>
                <td>{pct(row.cagr)}</td>
                <td>{pct(row.drawdown)}</td>
                <td className={diff == null || diff === 0 ? '' : diff > 0 ? 'pos' : 'neg'}>
                  {diff != null && diff > 0 ? '+' : ''}
                  {num(diff)}
                </td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </section>
  )
}

function RiskReport({ res }: { res: Result }) {
  const stress = res.stress ?? []
  const attribution = res.attribution ?? []
  return (
    <>
      <section>
        <div className="section-title">
          <strong>压力测试</strong>
          <small>基于本次回测已实现收益路径，结果用于风险审查</small>
        </div>
        {stress.length ? (
          <table>
            <thead>
              <tr>
                <th>情景</th>
                <th>组合冲击</th>
                <th>资产影响</th>
              </tr>
            </thead>
            <tbody>
              {stress.map((row) => (
                <tr key={row.name}>
                  <td>{row.name}</td>
                  <td className={row.return < 0 ? 'neg' : 'pos'}>{pct(row.return)}</td>
                  <td className={row.impact < 0 ? 'neg' : 'pos'}>{num(row.impact)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <p className="help">样本不足，暂时无法生成压力情景。</p>
        )}
      </section>
      <section>
        <div className="section-title">
          <strong>收益归因</strong>
          <small>按已平仓交易汇总，手续费和滑点单独列示</small>
        </div>
        {attribution.length ? (
          <table>
            <thead>
              <tr>
                <th>标的</th>
                <th>笔数</th>
                <th>毛收益</th>
                <th>净收益</th>
                <th>贡献</th>
                <th>费用</th>
                <th>滑点</th>
                <th>胜率</th>
              </tr>
            </thead>
            <tbody>
              {attribution.map((row) => (
                <tr key={row.symbol}>
                  <td>{row.symbol}</td>
                  <td>{num(row.trades, 0)}</td>
                  <td className={row.gross < 0 ? 'neg' : 'pos'}>{num(row.gross)}</td>
                  <td className={row.net < 0 ? 'neg' : 'pos'}>{num(row.net)}</td>
                  <td className={row.contribution !== null && row.contribution < 0 ? 'neg' : 'pos'}>
                    {pct(row.contribution)}
                  </td>
                  <td>{num(row.fees)}</td>
                  <td>{num(row.slip)}</td>
                  <td>{pct(row.winRate)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <p className="help">没有已平仓交易可供归因。</p>
        )}
      </section>
    </>
  )
}

export function Results({
  location,
  run: r,
  actions: a,
  market,
  onSignal,
}: {
  market: Market
  onSignal?: SignalReview
  location: LabLink
  run?: Run
  actions: Actions
}) {
  const [choice, pick] = useState<{ location: LabLink; tab: string }>()
  const tab = choice?.location === location ? choice.tab : (location.resultView ?? chartViews[0])
  const select = (tab: string) => pick({ location, tab })
  const complete = r?.status === '完成'
  const isChart = chartViews.includes(tab)
  const { data: res, failure: reportError } = useRunPart<Result>(r?.id, 'result', complete)
  const audit = useRunPart<RunManifest>(r?.id, 'manifest', complete && !r?.manifest)
  const snapshot = useRunPart<Record<string, string>>(r?.id, 'snapshot', complete && tab === '源码快照')
  const manifest = r?.manifest ?? audit.data
  useEffect(() => {
    if (complete && isChart) void loadPlot().catch(() => {})
  }, [complete, isChart])
  if (!r)
    return (
      <div className="blank">
        <h2>暂无已完成的回测</h2>
        <button className="primary" onClick={() => a.go('搭建')}>
          新建回测
        </button>
      </div>
    )
  const records = ['订单', '日志', '源码快照']
  const pit = manifest?.pointInTime
  const warnings = [
    ...new Set([
      ...(res?.warnings ?? []),
      ...(pit?.warning ? [pit.warning] : []),
      ...(complete && r.error ? ['早先的任务消息（现已完成）　' + r.error] : []),
    ]),
  ]
  const config = r.config
  const execution = !!config.dayProtection || !!config.signals
  const stale = res?.audit?.execution?.terminalStale
  const note = stale
    ? '期末持仓缺价 ' + num(stale) + ' USD，终值沿用历史报价。'
    : config.signals
      ? (config.signalSource === 'market' ? '动态池' : '指定池') +
        ' · 含事后标注的模型回放，不能视为独立样本外结果。'
      : ''
  const source =
    tab === '源码快照' && snapshot.data
      ? Object.entries(snapshot.data)
          .map(([k, v]) => '# ' + k + '\n' + v)
          .join('\n\n')
      : undefined
  return (
    <section className="results-page">
      <div className="tools result-tools">
        <strong title={r.name}>{r.name}</strong>
        <small>
          v{r.version}　{config.start} – {config.end}　基准 {config.benchmark}
          {res && '　' + res.days.length + ' 个交易日'}
        </small>
        <button
          onClick={() => a.queue([{ id: r.strategyId, fromRun: r.id, version: r.version, config }])}
        >
          按快照重跑
        </button>
      </div>
      {!complete && !r.error && <p className="help">{r.status} · 可按快照重跑</p>}
      {r.error && !complete && <pre className="neg">{r.error}</pre>}
      {complete && (
        <>
          {!config.dividend && (
            <div className="help">
              历史引擎 {r.engine} · 股息除息日可用。历史结果保留原值，按快照重跑使用新版撮合规则。
            </div>
          )}
          <div className="tabs result-tabs">
            <select
              aria-label="分析图表"
              className={isChart ? 'on' : ''}
              value={isChart ? tab : ''}
              onChange={(e) => select(e.target.value)}
            >
              <option value="" disabled>
                图表分析
              </option>
              {chartViews.map((v) => (
                <option key={v}>{v}</option>
              ))}
            </select>
            {['指标', '风险报告', '交易明细', '逐日回放', ...(execution ? ['成交核验'] : [])].map(
              (t) => (
                <button
                  className={tab === t ? 'on' : ''}
                  key={t}
                  aria-pressed={tab === t}
                  title={t === '逐日回放' ? '查看每日持仓、策略决策与订单' : undefined}
                  onClick={() => select(t)}
                >
                  {t}
                </button>
              ),
            )}
            <select
              aria-label="更多记录"
              className={records.includes(tab) ? 'on' : ''}
              value={records.includes(tab) ? tab : ''}
              onChange={(e) => select(e.target.value)}
            >
              <option value="" disabled>
                更多记录
              </option>
              {records.map((v) => (
                <option key={v}>{v}</option>
              ))}
            </select>
            <button
              className={'audit-link ' + (tab === '审计' ? 'on' : '')}
              aria-pressed={tab === '审计'}
              title={warnings[0] || '查看运行清单与数据口径'}
              onClick={() => select('审计')}
            >
              审计{warnings.length > 0 && <b>{warnings.length} 条提示</b>}
            </button>
          </div>
          {isChart && <Strip run={r} />}
          {isChart && note && (
            <div className="execution-note">
              <span title={note}>{note}</span>
              <button onClick={() => select('成交核验')}>
                {res?.audit?.channels ? '次开超限跳过 ' + res.audit.channels.skippedOpen + ' 笔 · ' : ''}
                成交核验 →
              </button>
            </div>
          )}
          {tab !== '指标' && tab !== '源码快照' && reportError}
          {!res && !reportError && !['指标', '源码快照', '风险报告', '审计'].includes(tab) && (
            <Loading label="正在读取回测明细…" variant={isChart ? 'chart' : 'rows'} />
          )}
          {isChart && res && <Analytics r={r} res={res} view={tab} />}
          {tab === '指标' && (
            <div className="scroll">
              {execution && res && <Benchmarks run={r} res={res} />}
              <Strip run={r} all />
            </div>
          )}
          {tab === '交易明细' && res && (
            <Trades
              res={res}
              market={market}
              mode={config.mode}
              config={config}
              snapshot={manifest?.channels}
              onSignal={manifest || audit.failure ? onSignal : undefined}
            />
          )}
          {tab === '成交核验' && res && <ExecutionAudit res={res} run={r} manifest={manifest} />}
          {['订单', '日志', '逐日回放'].includes(tab) && res && <Ledger key={tab} res={res} tab={tab} />}
          {tab === '风险报告' && (
            <div className="risk-report scroll">
              <Strip run={r} risk />
              {res ? (
                <RiskReport res={res} />
              ) : (
                !reportError && <Loading label="正在读取压力测试和收益归因…" />
              )}
            </div>
          )}
          {tab === '源码快照' &&
            (snapshot.failure ||
              (source === undefined ? (
                <Loading label="正在读取源码快照…" />
              ) : (
                <Suspense fallback={<pre>{source}</pre>}>
                  <Code value={source} />
                </Suspense>
              )))}
          {tab === '审计' && (
            <div className="scroll run-audit">
              <h3>回测依据</h3>
              <p>
                {r.strategy} · v{r.version}　{r.engine ?? res?.version}　{r.id}
              </p>
              <p>
                本地日线 · {modes[config.mode]}输入{'　'}
                {config.market ? '全市场截面' : '指定池 ' + config.symbols.length + ' 只'}　基准{' '}
                {config.benchmark}　初始资金 {num(config.capital)} USD
              </p>
              {res && res.days.length > 0 && (
                <p>
                  实际样本　{res.days[0].date} – {res.days.at(-1)?.date}　共 {res.days.length} 个交易日
                </p>
              )}
              {pit && (
                <p>
                  清单附件　公司行动 {pit.companyActions ? '有' : '无'}　历史证券主表{' '}
                  {pit.historicalAssetMaster ? '有' : '无'}　交易日历 {pit.calendar ? '有' : '无'}
                </p>
              )}
              {execution && res && <ExecutionSummary res={res} run={r} manifest={manifest} />}
              {!!warnings.length && (
                <>
                  <h3>审计提示</h3>
                  <ul>
                    {warnings.map((w) => (
                      <li key={w}>{w}</li>
                    ))}
                  </ul>
                </>
              )}
              {audit.failure}
              {!manifest && !audit.failure && <p role="status">正在读取审计清单…</p>}
              {!res && !reportError && <p role="status">正在读取实际样本与回测审计明细…</p>}
              <details>
                <summary>运行清单、参数和数据指纹</summary>
                <pre>
                  {JSON.stringify(
                    {
                      id: r.id,
                      engine: r.engine,
                      data: r.fingerprint,
                      code: r.digest,
                      manifest,
                      study: r.study,
                      group: r.group,
                      audit: res?.audit,
                      config,
                    },
                    null,
                    2,
                  )}
                </pre>
              </details>
            </div>
          )}
          {isChart && warnings.length > 0 && (
            <div className="lab-foot" role="status" title={warnings[0]}>
              <span>{warnings[0]}</span>
            </div>
          )}
        </>
      )}
    </section>
  )
}
