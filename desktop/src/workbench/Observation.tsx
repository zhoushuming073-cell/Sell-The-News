import { Loading } from '../Loading'
import { useEffect, useState, useRef } from 'react'
import { messageOf } from '../platform/command'
import { api, Link, fmt, date } from '../researchShared'
type Job = {
  name: string
  state: string
  success: string | null
  budget: number | null
  due: string
  fail: number
  errorRate: number | null
  stale: boolean
  gap: string | null
}
export type Health = {
  options: Record<string, any>
  active: boolean
  heartbeat: string | null
  stream: string
  pending: number
  major: number
  overlap: number
  modelRetries: number
  events: number
  total: number
  rejected: number
  counts: Record<string, number>
  jobs: Job[]
  timing: Record<
    string,
    { n: number; mean: number | null; p50: number | null; p95: number | null; p99: number | null }
  >
}
const show = (s: string | null) => (s ? date(s) : '—')
const num = (x: number | null) => (x == null ? '—' : x.toFixed(2))
const rate = (x: number | null) => (x == null ? '—' : (x * 100).toFixed(1) + '%')
const switches = {
  collect: '增量采集',
  official: '官方渠道',
  rss: '许可 RSS',
  events: '事件识别',
  aliases: '企业名称匹配',
  shadow: '影子评分',
  multiples: 'SEC 股本与估值',
}
export function HealthPanel({ active }: { active: boolean }) {
  const [h, set] = useState<Health>()
  const [err, fail] = useState('')
  const [busy, wait] = useState(false)
  const id = useRef(0)
  const applying = useRef(false)
  async function read(action = 'read', name = '', value?: unknown) {
    if (applying.current) return
    const seq = ++id.current
    if (action !== 'read') {
      applying.current = true
      wait(true)
    }
    try {
      const d = await api<Health>('wire', { action, name, value })
      if (seq === id.current) {
        set(d)
        fail('')
      }
    } catch (e) {
      if (seq === id.current) fail(messageOf(e))
    } finally {
      if (action !== 'read') {
        applying.current = false
        wait(false)
      }
    }
  }
  useEffect(() => {
    if (!active) return
    let closed = false
    let timer: number
    async function poll() {
      await read()
      if (!closed) timer = window.setTimeout(poll, 15000)
    }
    void poll()
    return () => {
      closed = true
      clearTimeout(timer)
      if (!applying.current) id.current += 1
    }
  }, [active])
  if (!h)
    return err ? (
      <div role="alert" className="rs-error">
        {err}
        <button onClick={() => read()}>重试</button>
      </div>
    ) : (
      <Loading label="正在检查本机采集记录…" variant="page" />
    )
  return (
    <>
      <div className="rs-row">
        <b data-tone={h.active && !err ? 'up' : 'down'}>
          {err ? '读取失败' : h.active ? '增量采集运行中' : '增量采集未运行或心跳过期'}
        </b>
        <small>
          最近心跳 {show(h.heartbeat)} · Alpaca 推送 {h.stream || '未连接'}
        </small>
        <button className="rs-end" disabled={busy} onClick={() => read()}>
          刷新
        </button>
      </div>
      {err && <p className="rs-error">{err}</p>}
      <div className="ag-kpis rv-kpis ob-kpis">
        {[
          ['24h 捕捉', h.total],
          ['事件簇', h.events],
          ['高重要性候选', h.major],
          ['跨源重合簇', h.overlap],
        ].map(([k, v]) => (
          <div key={k}>
            <small>{k}</small>
            <b>{v}</b>
          </div>
        ))}
      </div>
      <div className="ag-line">
        <b>
          事件待处理 {h.pending} · 模型重试 {h.modelRetries} · 隔离记录 {h.rejected}
        </b>
        　
        {Object.entries(h.counts)
          .map(([k, n]) => k + ' ' + n)
          .join(' · ')}
      </div>
      <details className="ag-panel ob-config">
        <summary>
          采集设置与订阅 <small>{Object.keys(switches).filter((k) => h.options[k]).length} 项启用</small>
        </summary>
        <div className="rs-row">
          <b>采集控制</b>
          <button
            disabled={busy}
            className="rs-end"
            onClick={() => read('configure', 'burstUntil', h.options.burstUntil < Date.now() / 1000)}
          >
            {h.options.burstUntil > Date.now() / 1000 ? '结束加速' : '加速检查 30 分钟'}
          </button>
        </div>
        <div className="rs-row ob-tools">
          {Object.entries(switches).map(([k, v]) => (
            <button
              key={k}
              disabled={busy}
              aria-pressed={h.options[k]}
              className={h.options[k] ? 'selected' : ''}
              onClick={() => read('configure', k, !h.options[k])}
            >
              {v} · {h.options[k] ? '开' : '关'}
            </button>
          ))}
        </div>
        <details>
          <summary>关注级别与自定义订阅</summary>
          <p>
            只在本地指定优先级，代码以逗号隔开。仅订阅已获授权的公开 RSS，开启许可 RSS 同时启用
            GlobeNewswire 和 PR Newswire。
          </p>
          {['holdings', 'priority', 'feeds'].map((k) => (
            <form
              className="rs-row"
              key={k + JSON.stringify(h.options[k])}
              onSubmit={(event) => {
                event.preventDefault()
                const v = String(new FormData(event.currentTarget).get('value') || '')
                try {
                  void read(
                    'configure',
                    k,
                    k === 'feeds' ? JSON.parse(v || '{}') : v.split(/[,，\s]+/).filter(Boolean),
                  )
                } catch {
                  fail('请检查订阅 JSON 格式')
                }
              }}
            >
              <label>{k === 'priority' ? '重点' : k === 'feeds' ? '订阅 JSON' : '持仓'}</label>
              <input
                className="rs-wide"
                name="value"
                aria-label={k}
                placeholder={k === 'feeds' ? '{"IR-代码":"公开 HTTPS 地址"}' : '输入自选代码'}
                defaultValue={
                  k === 'feeds' ? JSON.stringify(h.options[k]) : (h.options[k] || []).join(',')
                }
              />
              <button disabled={busy}>保存</button>
            </form>
          ))}
        </details>
        <small>关闭增量采集后仍定时刷新。可在实时新闻页暂停采集。关闭影子评分会保留历史记录。</small>
      </details>
      <section className="ag-panel">
        <h3>处理延迟 · 秒</h3>
        <div className="ag-table">
          <table>
            <thead>
              <tr>
                {['环节', '样本', '平均', 'P50', 'P95', 'P99'].map((k) => (
                  <th key={k}>{k}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {Object.entries(h.timing).map(([k, v]) => (
                <tr key={k}>
                  <td>{k}</td>
                  <td>{v.n}</td>
                  <td>{fmt(v.mean)}</td>
                  <td>{fmt(v.p50)}</td>
                  <td>{fmt(v.p95)}</td>
                  <td>{fmt(v.p99)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <small>
          按最近 24 小时首次捕捉的版本统计。补抓也计入，未知时间留空。呈现以新闻行进入可见区域为准。
        </small>
      </section>
      <section className="ag-panel">
        <h3>接口与补抓</h3>
        <p>预算为最近一次响应的剩余请求数。空响应、窗口截断和请求失败单独标记。时间按本机显示。</p>
        <div className="ag-table rv-log">
          <table>
            <thead>
              <tr>
                {['来源', '状态', '最近成功', '预算', '失败率', '待补起点', '恢复'].map((k) => (
                  <th key={k}>{k}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {h.jobs.map((j) => (
                <tr key={j.name}>
                  <td>{j.name}</td>
                  <td data-tone={j.fail || j.stale ? 'down' : 'flat'}>
                    {j.stale ? '停更 · ' : ''}
                    {j.state}
                  </td>
                  <td>{show(j.success)}</td>
                  <td>{j.budget ?? '—'}</td>
                  <td>{rate(j.errorRate)}</td>
                  <td>{j.gap || '—'}</td>
                  <td>
                    {j.fail > 0 && !/403|401|429|robots/.test(j.state) ? (
                      <button disabled={busy} onClick={() => read('retry', j.name)}>
                        重试
                      </button>
                    ) : (
                      '—'
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </>
  )
}
const names: Record<string, string> = {
  news: '新闻',
  fund: '基本面',
  valuation: '估值',
  industry: '行业',
  market: '量价',
  macro: '宏观',
}
type Study = {
  at: string
  symbol: string
  delta: number | null
  alerts: string[]
  scores: Record<string, number | null>
  risk: number | null
  bands: Record<
    string,
    {
      score: number | null
      penalty: number
      coverage: number
      confidence: number
      parts: Record<string, number>
    }
  >
  pairs?: { arm: string; days: number; pending: number; settled: number; attribution: number | null }[]
  multiples?: {
    used?: boolean
    metrics: Record<string, number>
    status: string
    source?: string
    seen?: string
    day?: string
    price?: number
    shares?: number
    shareDate?: string
    filed?: string
    period?: string
    confidence: number
    rate?: number
    rateDate?: string
    spread?: number
    refs?: { date: string; url: string; subtract: boolean; available: string }[]
  }
  sector?: string
  peers?: Record<string, { names: string[]; percentile: number }>
  percentiles?: Record<string, number>
  metrics: Record<string, number>
  exposure: string[]
  macro: Record<string, { date: string; value: number }>
  filing: { source: string; period: string } | null
  history: { at: string; score: number | null }[]
  paths: { event: string; path: string[]; url: string }[]
  events: {
    wid: number
    source: string
    headline: string
    evidence: string
    event_type: string
    direction: number | null
    marginal: number | null
    reports: number
    stage: string
    role?: string
    state?: string
    mechanism?: string
    fullVote?: string
    verifiedSpan: boolean
    seen: string
    processed: string
    url: string
    time: string
    original: string | null
    provider: string | null
    risk_flags: string[]
    materiality: number
    confidence: number
  }[]
}
export function StudyPanel({
  active,
  symbol,
  symbols,
  choose,
  revision,
}: {
  active: boolean
  symbol: string
  symbols: string[]
  choose: (s: string) => void
  revision: string
}) {
  const [result, set] = useState<{ symbol: string; data: Study | null }>()
  const [issue, fail] = useState<{ symbol: string; text: string }>()
  const s = result?.symbol === symbol ? result.data : undefined
  const err = issue?.symbol === symbol ? issue.text : ''
  const [view, focus] = useState('swing')
  const [attempt, retry] = useState(0)
  useEffect(() => {
    if (!active) return
    let off = false
    fail(undefined)
    if (symbol)
      api<Study | null>('integrated', { op: 'agent', action: 'shadow', symbol })
        .then((x) => {
          if (!off) set({ symbol, data: x })
        })
        .catch((e) => {
          if (!off) fail({ symbol, text: messageOf(e) })
        })
    return () => {
      off = true
    }
  }, [active, symbol, revision, attempt])
  const b = s?.bands[view]
  return (
    <>
      <div className="rs-row">
        <select aria-label="波段研究公司" value={symbol} onChange={(e) => choose(e.target.value)}>
          {symbols.map((k) => (
            <option key={k}>{k}</option>
          ))}
        </select>
        {Object.entries({
          impact: '事件 · 1–3 日',
          swing: '波段 · 5–10 日',
          quality: '质量 · 1–3 季度',
        }).map(([k, label]) => (
          <button key={k} className={view === k ? 'selected' : ''} onClick={() => focus(k)}>
            {label}
          </button>
        ))}
      </div>
      <p className="ag-caption">影子评分 · 未经样本外验证，正式评分见「个股评分」。</p>
      {err && (
        <div role="alert" className="rs-error rs-row">
          <span>
            {symbol} · {s && '显示上次波段快照 · '}
            {err}
          </span>
          <button className="rs-end" onClick={() => retry((n) => n + 1)}>
            重试
          </button>
        </div>
      )}
      {!symbol ? (
        <p>请先在行情中添加自选个股。</p>
      ) : s === undefined ? (
        !err && <Loading label={symbol + ' · 正在读取波段快照…'} variant="cards" />
      ) : !s || s.symbol !== symbol || !b ? (
        <p>暂无当前快照，请检查「来源健康」和「跟踪设置」。</p>
      ) : (
        <>
          <div className="ag-kpis rv-kpis">
            {[
              ['研究评分', num(b.score)],
              ['波段今日变化', num(s.delta)],
              ['覆盖', num(b.coverage) + '%'],
              ['证据置信度', num(b.confidence) + '%'],
            ].map(([k, v]) => (
              <div key={k}>
                <small>{k}</small>
                <b>{v}</b>
              </div>
            ))}
          </div>
          <div className="ag-line">
            <b>{s.alerts.join(' · ') || '尚无明确风险标记'}</b>　风险扣分{' '}
            {s.risk == null ? '依据不足' : num(b.penalty)} · {show(s.at)}
          </div>
          <section className="ag-panel">
            <h3>分项证据与贡献</h3>
            <div className="rv-grid">
              {Object.entries(names).map(([k, v]) => (
                <span key={k}>
                  <small>
                    {v} · {num(s.scores[k])}
                  </small>
                  <br />
                  <b data-tone={b.parts[k] > 0 ? 'up' : b.parts[k] < 0 ? 'down' : 'flat'}>
                    {num(b.parts[k])} 分
                  </b>
                </span>
              ))}
            </div>
            <p>{s.exposure.join(' · ') || '缺少差异化暴露证据'}</p>
            <small>
              覆盖低于 25% 或不足两项时暂停评分。财报修订、事件更正、价格过期或关键证据消失时需重新核查。
            </small>
            {s.multiples && (
              <section className="stn-val">
                <div className="rs-row">
                  <b>估值核对 · 滚动十二个月</b>
                  <span className="rs-end">{s.multiples.used ? '影子计分' : '仅观察'}</span>
                </div>
                <p>
                  {s.multiples.status}
                  {s.multiples.source && (
                    <>
                      　<Link url={s.multiples.source} />
                    </>
                  )}
                </p>
                <div className="rv-grid">
                  {Object.entries(s.multiples.metrics).map(([key, v]) => (
                    <span key={key}>
                      <small>{key}</small>
                      <br />
                      <b>
                        {key === '披露股本市值估算' ? (v / 1e8).toFixed(2) + ' 亿美元' : v.toFixed(2)}
                      </b>
                    </span>
                  ))}
                </div>
                {s.multiples.rate != null && (
                  <p>
                    10Y 美债 {s.multiples.rate.toFixed(2)}%（{s.multiples.rateDate}） · 双收益率均值差{' '}
                    {s.multiples.spread?.toFixed(2)} 个百分点 · 权重置信度 {rate(s.multiples.confidence)}
                  </p>
                )}
                <small>
                  比较盈利和自由现金流收益率与美债的差距。未计入未来增长、行业溢价或预期，不能据此判断合理目标价。
                </small>
                <details>
                  <summary>股本与财报依据</summary>
                  {s.multiples.shares && (
                    <p>
                      SEC 在外股数 {s.multiples.shares.toLocaleString()} · {s.multiples.shareDate} · 申报{' '}
                      {s.multiples.filed}
                    </p>
                  )}
                  {s.multiples.price && (
                    <p>
                      收盘 {s.multiples.price.toFixed(2)} 美元 · {s.multiples.day}　股本抓取{' '}
                      {show(s.multiples.seen ?? null)}
                    </p>
                  )}
                  {s.multiples.refs?.map((r, i) => (
                    <p key={i}>
                      {i === 0 ? '年报' : r.subtract ? '减上年同季' : '加本年季度'} {r.date}　可用{' '}
                      {show(r.available)} <Link url={r.url} />
                    </p>
                  ))}
                </details>
              </section>
            )}
            {s.pairs && (
              <details>
                <summary>影子验证 · 同一时点移除单项</summary>
                <p>
                  每股每个开盘日锁定首次有效贡献。归因 = 有无该因子的分差 ÷ 50 × 相对 SPY
                  收益，单位为基点。结果为均值，持有窗口可能重叠。
                </p>
                <table className="stn-pairs">
                  <thead>
                    <tr>
                      <th>因子</th>
                      <th>交易日</th>
                      <th>待结算</th>
                      <th>已结算</th>
                      <th>平均归因</th>
                    </tr>
                  </thead>
                  <tbody>
                    {s.pairs.map((r) => (
                      <tr key={r.arm + r.days}>
                        <td>{names[r.arm]}</td>
                        <td>{r.days}</td>
                        <td>{r.pending}</td>
                        <td>{r.settled}</td>
                        <td>{num(r.attribution)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </details>
            )}
            <details>
              <summary>财报、估值与宏观观测</summary>
              <p>{s.sector || '行业待核实'} · 同业分位至少需 2 家可比公司，历史分位至少需 20 天。</p>
              {Object.entries(s.peers ?? {}).map(([k, v]) => (
                <p key={k}>
                  {k} · 同业分位 {v.percentile}% · {v.names.join(' / ')}
                </p>
              ))}
              {Object.entries(s.percentiles ?? {}).map(([k, v]) => (
                <p key={k}>
                  {k} · 历史分位 {v}%
                </p>
              ))}
              {s.filing && (
                <p>
                  年报 {s.filing.period} <Link url={s.filing.source} />
                </p>
              )}
              <small>
                金额为美元，比例为小数。此处的年报近似值采用加权股数，仅作历史对照。上方滚动估值另用披露在外股数。
              </small>
              <div className="rv-grid">
                {Object.entries(s.metrics).map(([k, v]) => (
                  <span key={k}>
                    {k}
                    <br />
                    {fmt(v)}
                  </span>
                ))}
                {Object.entries(s.macro).map(([k, v]) => (
                  <span key={k}>
                    {k} · {v.date}
                    <br />
                    {fmt(v.value)}
                  </span>
                ))}
              </div>
            </details>
            <details>
              <summary>最近波段评分快照</summary>
              {s.history.map((v, i) => (
                <div key={i}>
                  {show(v.at)}　{num(v.score)}
                </div>
              ))}
            </details>
          </section>
          <section className="ag-panel">
            <h3>事件增量 · 波段贡献</h3>
            <p>
              原文证据优先。未完成逐字核验、多实体方向不清或意向阶段会暂缓计分。预期差缺少独立证据时未知。
            </p>
            {s.events.length === 0 && <small>等待自选股相关事件</small>}
            {s.events.map((v) => (
              <details key={v.wid}>
                <summary>
                  {v.event_type} · {v.stage} ·{' '}
                  {v.direction === 1
                    ? '正向'
                    : v.direction === -1
                      ? '负向'
                      : v.direction === 0
                        ? '中性'
                        : '待核'}{' '}
                  · {num(v.marginal)} 分　{v.headline}
                </summary>
                {(v.mechanism || v.fullVote) && (
                  <p>
                    模型全文 {v.fullVote || '待核'} · {v.role || '角色待核'} · {v.state || '阶段待核'} ·{' '}
                    {v.mechanism || '机制待核'}
                  </p>
                )}
                <p>
                  {v.verifiedSpan ? '正文原句' : '标题线索'}　{v.evidence}{' '}
                  {v.url && <Link url={v.url} />}
                </p>
                <small>
                  {v.source} · {v.reports} 个版本 · 重要性 {num(v.materiality)} · 置信度{' '}
                  {num(v.confidence)} · {v.risk_flags.join(' / ')}
                  <br />
                  发布 {show(v.original || v.provider)} · 首次捕捉 {show(v.seen)} · 处理{' '}
                  {num((Date.parse(v.processed) - Date.parse(v.seen)) / 1000)} 秒
                </small>
              </details>
            ))}
            {s.paths.map((p, i) => (
              <p key={i}>
                传导待核实 · {p.path.join(' → ')}　{p.event} <Link url={p.url} />
              </p>
            ))}
          </section>
        </>
      )}
    </>
  )
}
