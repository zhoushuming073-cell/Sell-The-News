import { useState, useRef, useEffect } from 'react'
import {
  api,
  format,
  pct,
  type Actions,
  type DB,
  type Config,
  type Strategy,
  type Run,
  type Submit,
} from './types'
import { heat } from './Plot'
import { modes } from '../model'
const series = (s: string) =>
  s.trim()
    ? s
        .trim()
        .split(/[，,\s]+/)
        .map(Number)
    : []
function Matrix({ rows }: { rows: Run[] }) {
  const [x, y] = rows[0].study!.axes
  if (!y || rows[0].study!.fold) return null
  const keys = (k: string) =>
    [...new Set(rows.map((r) => String(r.study!.values[k])))].sort((a, b) => Number(a) - Number(b))
  const xs = keys(x),
    ys = keys(y)
  return (
    <table>
      <thead>
        <tr>
          <th>
            {y} ↓　{x} →
          </th>
          {xs.map((n) => (
            <th key={n}>{n}</th>
          ))}
        </tr>
      </thead>
      <tbody>
        {ys.map((v) => (
          <tr key={v}>
            <td>{v}</td>
            {xs.map((u) => {
              const r = rows.find(
                (r) => String(r.study!.values[x]) === u && String(r.study!.values[y]) === v,
              )
              const value = r?.metrics?.total
              return (
                <td key={u} style={heat(value ?? undefined)}>
                  {r ? (value == null ? r.status : pct(value)) : '—'}
                </td>
              )
            })}
          </tr>
        ))}
      </tbody>
    </table>
  )
}
export function Studies({
  db,
  actions: a,
  strategy: s,
  config: c,
}: {
  db: DB
  actions: Actions
  strategy?: Strategy
  config?: Config
}) {
  const [kind, mode] = useState('网格搜索')
  const numeric = Object.keys(c?.params || {}).filter((k) => typeof c?.params[k] === 'number')
  const flags = Object.keys(c?.params || {}).filter((k) => typeof c?.params[k] === 'boolean')
  const [x, first] = useState(numeric[0] || ''),
    [y, second] = useState('')
  const [group, select] = useState(''),
    [preview, plan] = useState<Submit[]>([])
  // A preserved draft may outlive the base configuration. Never submit a preview for an older one.
  const revision = useRef(0)
  function invalidate() {
    revision.current++
    plan([])
  }
  useEffect(invalidate, [c])
  const groups = [
    ...new Set(
      db.runs
        .filter((r) => r.study)
        .map((r) => r.group)
        .filter(Boolean),
    ),
  ]
  const runs = db.runs
    .filter((r) => r.group === (group || groups[0]) && r.study)
    .sort((a, b) => a.study!.trial - b.study!.trial)
  const walk = kind === 'Walk-forward'
  const axes = walk || kind.endsWith('搜索')
  const unavailable =
    s?.check.native && ['成本压力', '路径敏感性'].includes(kind)
      ? '原生策略请在源码中将成本或保护单模型作为可研究参数。'
      : axes && !numeric.length
        ? '此策略没有可用于参数搜索的数值参数。'
        : kind === '因子消融' && !flags.length
          ? '此策略没有可切换的布尔参数。'
          : kind === '路径敏感性' && (!c?.stopLoss || !c?.takeProfit)
            ? '请先在回测配置中设置非零的止盈和止损。'
            : ''
  const selector = (value: string, set: (k: string) => void, key: string) => (
    <label>
      {key === 'x' ? '参数一' : '参数二'}
      <select value={value} required={key === 'x'} onChange={(e) => set(e.target.value)}>
        {key === 'y' && <option value="">单参数</option>}
        {numeric
          .filter((k) => key === 'x' || k !== x)
          .map((k) => (
            <option key={k}>{k}</option>
          ))}
      </select>
    </label>
  )
  const field = (label: string, key: string, value: string | number, number = false) => (
    <label key={key + value}>
      {label}
      <input
        name={key}
        defaultValue={value}
        required
        type={number ? 'number' : 'text'}
        min={number ? 1 : undefined}
      />
    </label>
  )
  function submit(form: HTMLFormElement) {
    if (!s || !c || unavailable) return
    const v = (k: string) => String(new FormData(form).get(k) || '')
    const spec = {
      kind,
      axes: { [x]: series(v('x')), ...(y ? { [y]: series(v('y')) } : {}) },
      fees: series(v('fees')),
      slips: series(v('slips')),
      factor: v('factor'),
      seed: +v('seed'),
      count: +v('count'),
      train: +v('train'),
      validation: +v('validation'),
      test: +v('test'),
    }
    const request = ++revision.current
    api<Submit[]>('plan', { base: { id: s.id, name: s.name, version: s.version, config: c }, spec })
      .then((result) => {
        if (request === revision.current) plan(result)
      })
      .catch((e) => {
        if (request === revision.current) a.fail(e)
      })
  }
  return (
    <div className="split">
      {!s || !c ? (
        <aside className="study-form">
          <h3>暂无可用策略</h3>
          <button className="primary" onClick={() => a.go('策略')}>
            新建或导入策略
          </button>
        </aside>
      ) : (
        <form
          className="study-form"
          onChange={invalidate}
          onSubmit={(e) => {
            e.preventDefault()
            submit(e.currentTarget)
          }}
        >
          <h3>新建实验</h3>
          <button type="button" className="active" onClick={() => a.go('回测')}>
            {s.name} · 修改配置
          </button>
          <p>
            {c.start} – {c.end}
            <br />
            {c.market ? '全市场' : c.symbols.join(' ')} · {modes[c.mode]} · {c.capital} USD
          </p>
          <label>
            实验类型
            <select value={kind} onChange={(e) => mode(e.target.value)}>
              {['网格搜索', '随机搜索', 'Walk-forward', '因子消融', '成本压力', '路径敏感性'].map(
                (k) => (
                  <option key={k}>{k}</option>
                ),
              )}
            </select>
          </label>
          {unavailable ? (
            <p role="status">{unavailable}</p>
          ) : (
            <>
              {axes && (
                <>
                  {selector(
                    x,
                    (k) => {
                      first(k)
                      second('')
                    },
                    'x',
                  )}
                  {field('候选值', 'x', String(c.params[x] ?? ''))}
                  {numeric.length > 1 && selector(y, second, 'y')}
                  {y && field('候选值', 'y', String(c.params[y]))}
                  <p>数值以逗号分隔。一次最多 128 个任务，保留全部结果。</p>
                </>
              )}
              {kind === '随机搜索' && (
                <>
                  {field('随机种子', 'seed', 42, true)}
                  {field('不放回抽样', 'count', 1, true)}
                </>
              )}
              {kind === '因子消融' && (
                <>
                  <label>
                    因子开关
                    <select name="factor" required>
                      {flags.map((k) => (
                        <option key={k}>{k}</option>
                      ))}
                    </select>
                  </label>
                  <p>使用布尔参数分别开启和关闭因子，例如动态仓位策略的 trend。</p>
                </>
              )}
              {kind === '成本压力' && (
                <>
                  {field('佣金 bp', 'fees', '0, 2, 5')}
                  {field('滑点 bp', 'slips', '0, 5, 10')}
                  <p>固定佣金和每股费用沿用回测配置。</p>
                </>
              )}
              {kind === '路径敏感性' && (
                <p>保持其他配置一致，对同日双触发分别执行保守与乐观处理。需先设置止盈和止损。</p>
              )}
              {walk && (
                <>
                  {field('训练月数', 'train', 24, true)}
                  {field('验证月数', 'validation', 6, true)}
                  {field('样本外月数', 'test', 6, true)}
                  <p>
                    每折按样本外月数滚动。训练区间总收益前两组进入验证，验证优胜组只运行一次样本外。各段重新建仓，不拼接净值。尾部不足一折的日期不使用。
                  </p>
                </>
              )}
            </>
          )}
          <button className="primary" disabled={!!s.check.issues.length || !!unavailable}>
            预览组合
          </button>
        </form>
      )}
      <div className="jobs">
        {preview.length ? (
          <>
            <div className="tools">
              <strong>待确认 · {preview.length} 次</strong>
              <button onClick={() => plan([])}>返回</button>
              <button className="primary" onClick={() => a.queue(preview)}>
                提交批量任务
              </button>
            </div>
            <div className="scroll">
              <table>
                <tbody>
                  {preview.map((p, i) => (
                    <tr key={i}>
                      <td>{p.name}</td>
                      <td>
                        {p.config.start} – {p.config.end}
                      </td>
                      <td>
                        {p.study!.stage !== '训练' && walk
                          ? '按前段选择'
                          : JSON.stringify(p.study!.values)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </>
        ) : (
          <>
            <div className="tools">
              <strong>实验记录</strong>
              {groups.length > 0 && (
                <select value={group || groups[0]} onChange={(e) => select(e.target.value)}>
                  {groups.map((g) => {
                    const r = db.runs.find((r) => r.group === g)!
                    return (
                      <option value={g} key={g}>
                        {r.strategy} · {r.study?.kind} · {g.slice(0, 6)}
                      </option>
                    )
                  })}
                </select>
              )}
            </div>
            {(s || runs.length > 0) && (
              <div className="help">
                重复筛选会放大样本内收益。先确定试验范围，保留样本外结果用于最终评估。
                {runs.length > 0 &&
                  runs[0].study?.axes[1] &&
                  !runs[0].study.fold &&
                  '热力图显示总收益，空白表示未抽取。'}
              </div>
            )}
            {!runs.length ? (
              <div className="blank">{s ? '预览参数组合后提交第一组实验' : '暂无实验记录'}</div>
            ) : (
              <div className="scroll">
                <Matrix rows={runs} />
                <table>
                  <thead>
                    <tr>
                      {['编号', '阶段', '参数', '日期区间', '收益', '回撤', 'Sharpe', '状态'].map(
                        (k) => (
                          <th key={k}>{k}</th>
                        ),
                      )}
                    </tr>
                  </thead>
                  <tbody>
                    {runs.map((r) => (
                      <tr key={r.id}>
                        <td>#{r.study!.trial}</td>
                        <td title={r.study!.parent}>
                          {r.study!.fold || ''} {r.study!.stage}
                        </td>
                        <td>{JSON.stringify(r.study!.values)}</td>
                        <td>
                          {r.config.start} – {r.config.end}
                        </td>
                        <td>{pct(r.metrics?.total)}</td>
                        <td>{pct(r.metrics?.drawdown)}</td>
                        <td>{format('sharpe', r.metrics?.sharpe)}</td>
                        <td>
                          <button onClick={() => a.openRun(r)}>{r.status}</button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </>
        )}
      </div>
    </div>
  )
}
