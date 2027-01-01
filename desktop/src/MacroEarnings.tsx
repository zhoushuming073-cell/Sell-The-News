import { Fragment, useEffect, useMemo, useRef, useState } from 'react'
import { Loading } from './Loading'
import { ChevronDown, RefreshCw } from 'lucide-react'
import { messageOf } from './platform/command'
import { api, Link } from './researchShared'
import { macroTime } from './macroShared'
import './macro-earnings.css'

type N = number | null
type Metric = { value: N; n: number; positive: number }
type Breadth = { up: number; down: number; flat: number; n: number; breadth: N }
type Revision = {
  direction: number
  available: string
  period: string
  change: number
  eps: number
  analysts: N
}
type MetricName =
  | 'revenueGrowth'
  | 'incomeGrowth'
  | 'opMargin'
  | 'epsGrowth'
  | 'netMargin'
  | 'marginChange'
  | 'epsSurprise'
  | 'revenueSurprise'
type Company = Partial<Record<MetricName, N>> & {
  symbol: string
  period?: string
  fiscal?: string
  filed?: string
  url?: string
  status: string
  available?: string
  origin?: string
  base?: string
  eps?: N
  baseEPS?: N
  epsNote?: string
  vendorEPS?: N
  vendorEstimate?: N
  fcf?: N
  revision: Revision | null
}
type Observation = {
  date: string
  source: string
  ntmEPS: N
  forwardPE: N
  revision: Breadth | null
}
type IndexRow = Observation & {
  at: number
  stale?: boolean
  superseded?: boolean
  earningsYield?: N
  realYield?: { value: number; vintage: string; date: string }
  decomposition?: { base: string; epsChange: number; peChange: number; impliedChange: number }
  premium?: N
}
type ImpliedPremium = {
  date: string
  value: number
  at: number
  firstAt: number
  url: string
  source: string
  stale: boolean
  failed: boolean
  previous?: number
  changeBP?: number
  rank?: number
  months?: number
  historyUrl?: string
}
type Report = {
  asof: string
  live: boolean
  local: {
    count: number
    covered: number
    captured: N
    archived: boolean
    oldest?: string
    newest?: string
    revision: Breadth & { first?: string; last?: string }
    metrics: Record<MetricName, Metric>
    rows: Company[]
  }
  index: {
    valuation: IndexRow | null
    revision: IndexRow | null
    history: IndexRow[]
    implied?: ImpliedPremium | null
  }
}
type Preview = {
  rows: (Observation & { status: 'new' | 'changed' | 'same'; before?: Observation })[]
  counts: { new: number; changed: number; same: number }
  token: string
}
const template = 'date,source,ntm_eps,forward_pe,up,down,flat'
const format = (n?: N, digits = 2) =>
  n == null ? '—' : n.toLocaleString('zh-CN', { maximumFractionDigits: digits })
const pct = (n?: N, signed = false) => (n == null ? '—' : (signed && n > 0 ? '+' : '') + format(n) + '%')
const countText = (b?: Breadth | null) =>
  b?.n ? b.up + ' 上修 · ' + b.down + ' 下修 · ' + b.flat + ' 持平' : '暂无可比样本'
const metrics: [MetricName, string][] = [
  ['revenueGrowth', '营收同比'],
  ['incomeGrowth', '净利润同比'],
  ['opMargin', '营业利润率'],
  ['epsSurprise', 'EPS 惊喜'],
]
function request<T>(data: object = {}) {
  return api<T>('macro_lab', { section: 'macroEarnings', ...data })
}

function CompanyDetail({ row }: { row: Company }) {
  const r = row.revision
  return (
    <div className="me-detail">
      <div>
        {row.origin || '暂无可用季报'} {row.fiscal}
        {row.filed && ' · 披露 ' + row.filed}
        {row.base && ' · 同比基期 ' + row.base}
        {row.available && ' · 本机可用 ' + row.available}
        {row.url && <Link url={row.url} />}
      </div>
      {row.status === '有效' && (
        <>
          <div>
            稀释 EPS {format(row.eps, 4)} 美元 · 上年 {format(row.baseEPS, 4)}
            {row.epsNote && ' · ' + row.epsNote}
            {' · 净利率 ' +
              pct(row.netMargin) +
              ' · 营业利润率同比 ' +
              format(row.marginChange) +
              ' 个百分点'}
            {row.fcf != null && ' · 自由现金流 ' + format(row.fcf / 1e8) + ' 亿美元'}
          </div>
          <div>
            Finnhub 同口径 EPS　实际 {format(row.vendorEPS, 4)} · 预期 {format(row.vendorEstimate, 4)}
            {' · 营收惊喜 ' + pct(row.revenueSurprise, true)}
          </div>
        </>
      )}
      {r && (
        <div>
          Alpha Vantage · {r.available} 可用 · 财年结束 {r.period} · 预期 EPS {format(r.eps, 4)} · 近 30
          天修正 {format(r.change, 4)} 美元 · 分析师 {format(r.analysts)} 人
        </div>
      )}
    </div>
  )
}

function CompanyTable({ local }: { local: Report['local'] }) {
  const [symbol, open] = useState('')
  const [order, sort] = useState<MetricName | ''>('')
  const [filter, setFilter] = useState('all')
  const rows = useMemo(() => {
    const rows = local.rows.filter(
      (row) =>
        filter === 'all' ||
        (filter === 'valid' && row.status === '有效') ||
        (filter === 'missing' && row.status !== '有效') ||
        (filter === 'revised' && row.revision),
    )
    if (!order) return rows
    const value = (row: Company) => (row.status === '有效' ? (row[order] ?? -Infinity) : -Infinity)
    return rows.sort((a, b) => value(b) - value(a))
  }, [local.rows, filter, order])
  if (!local.count)
    return (
      <p>
        {local.archived
          ? '截至所选日期没有近 7 天的本机样本快照。'
          : '没有可读取的自选研究样本。标普 500 指数数据可单独导入。'}
      </p>
    )
  return (
    <>
      <div className="rs-row me-head">
        <b>公司明细</b>
        <small>{rows.length} 家 · 展开代码核对来源</small>
        <select
          className="rs-end"
          aria-label="筛选盈利样本"
          value={filter}
          onChange={(e) => setFilter(e.target.value)}
        >
          <option value="all">全部样本</option>
          <option value="valid">有单季财报</option>
          <option value="revised">有修正数据</option>
          <option value="missing">缺失或过期</option>
        </select>
        <select
          aria-label="盈利排序"
          value={order}
          onChange={(e) => sort(e.target.value as MetricName | '')}
        >
          <option value="">自选顺序</option>
          {metrics.map(([key, label]) => (
            <option key={key} value={key}>
              {label} ↓
            </option>
          ))}
          <option value="epsGrowth">EPS 同比 ↓</option>
        </select>
      </div>
      {rows.length ? (
        <div className="mx-grid me-table">
          <table aria-label="公司盈利与估值样本">
            <thead>
              <tr>
                <th>股票</th>
                <th>财季结束</th>
                <th>营收同比</th>
                <th>净利同比</th>
                <th>营业利润率</th>
                <th>EPS 同比</th>
                <th>EPS 惊喜</th>
                <th>30 日修正</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => {
                const active = symbol === row.symbol
                return (
                  <Fragment key={row.symbol}>
                    <tr>
                      <td>
                        <button aria-expanded={active} onClick={() => open(active ? '' : row.symbol)}>
                          <ChevronDown size={13} />
                          {row.symbol}
                        </button>
                      </td>
                      <td>{row.period || '—'}</td>
                      {row.status === '有效' ? (
                        <>
                          <td>{pct(row.revenueGrowth, true)}</td>
                          <td>{pct(row.incomeGrowth, true)}</td>
                          <td>{pct(row.opMargin)}</td>
                          <td title={row.epsNote || undefined}>
                            {row.epsNote === '缺少同季 EPS'
                              ? '—'
                              : row.epsNote || pct(row.epsGrowth, true)}
                          </td>
                          <td
                            className={
                              row.epsSurprise == null || !row.epsSurprise
                                ? ''
                                : row.epsSurprise > 0
                                  ? 'mx-up'
                                  : 'mx-down'
                            }
                          >
                            {pct(row.epsSurprise, true)}
                          </td>
                        </>
                      ) : (
                        <td colSpan={5} className="me-muted">
                          {row.status}
                        </td>
                      )}
                      <td>
                        {row.revision
                          ? row.revision.direction > 0
                            ? '上修'
                            : row.revision.direction < 0
                              ? '下修'
                              : '持平'
                          : '—'}
                      </td>
                    </tr>
                    {active && (
                      <tr>
                        <td colSpan={8}>
                          <CompanyDetail row={row} />
                        </td>
                      </tr>
                    )}
                  </Fragment>
                )
              })}
            </tbody>
          </table>
        </div>
      ) : (
        <p>没有符合筛选条件的公司。</p>
      )}
    </>
  )
}

function ObservationLine({ row }: { row: Observation }) {
  return (
    <span>
      {row.source}　NTM EPS {format(row.ntmEPS)}　远期 PE {format(row.forwardPE)}　
      {countText(row.revision)}
    </span>
  )
}

function IndexImport({ reload }: { reload: () => void }) {
  const [raw, edit] = useState(template + '\n')
  const [preview, setPreview] = useState<Preview>()
  const [busy, setBusy] = useState(false)
  const [authorized, authorize] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  function reset(text: string) {
    edit(text)
    authorize(false)
    setPreview(undefined)
    setError('')
    setNotice('')
  }
  async function submit(save = false) {
    setBusy(true)
    setError('')
    setNotice('')
    try {
      if (!save) {
        authorize(false)
        setPreview(await request<Preview>({ action: 'preview', csv: raw }))
      } else {
        const { saved } = await request<{ saved: number }>({
          action: 'save',
          csv: raw,
          authorized,
          token: preview?.token,
        })
        reset(template + '\n')
        setNotice('已保存 ' + saved + ' 条本机版本')
        reload()
      }
    } catch (err) {
      setError(messageOf(err))
      if (save) {
        authorize(false)
        setPreview(undefined)
      }
    } finally {
      setBusy(false)
    }
  }
  return (
    <details className="me-import">
      <summary>导入标普 500 授权数据</summary>
      <p>
        直接粘贴带表头的 CSV。每个美东日期限一行，填入来源简称、未来 12 个月 EPS
        和远期市盈率。修正列依次为过去 30 天同一财年 EPS 上修、下修、持平的公司数。
      </p>
      <p>
        估值项可留空，修正三列同时填写或同时留空。同日更正整行替换并保留旧版本。历史回放从实际导入时刻起可见。
      </p>
      <textarea
        spellCheck={false}
        aria-label="标普 500 授权 CSV"
        placeholder={template}
        value={raw}
        onChange={(e) => reset(e.target.value)}
        disabled={busy}
      />
      <div className="rs-row">
        <button disabled={busy || !raw.trim() || raw.trim() === template} onClick={() => void submit()}>
          校验并预览
        </button>
        <button disabled={busy} onClick={() => reset(template + '\n')}>
          还原表头
        </button>
        {notice && <small role="status">{notice}</small>}
        {error && (
          <small className="rs-error" role="alert">
            {error}
          </small>
        )}
      </div>
      {preview && (
        <>
          <p>
            新增 {preview.counts.new} 条 · 更正 {preview.counts.changed} 条 · 不变 {preview.counts.same}{' '}
            条
          </p>
          <div className="me-scroll">
            {preview.rows.map((row) => (
              <div key={row.date}>
                <div>
                  {row.date} · {{ new: '新增', changed: '更正', same: '不变' }[row.status]}　
                  <ObservationLine row={row} />
                </div>
                {row.before && (
                  <small>
                    旧版本　
                    <ObservationLine row={row.before} />
                  </small>
                )}
              </div>
            ))}
          </div>
          {preview.counts.new + preview.counts.changed > 0 && (
            <div className="rs-row">
              <label>
                <input
                  type="checkbox"
                  checked={authorized}
                  disabled={busy}
                  onChange={(e) => authorize(e.target.checked)}
                />
                已核实数据授权、口径及更正内容
              </label>
              <button
                className="primary"
                disabled={busy || !authorized}
                onClick={() => void submit(true)}
              >
                确认保存到本机
              </button>
            </div>
          )}
        </>
      )}
    </details>
  )
}

function IndexSummary({ data, reload }: { data: Report; reload: () => void }) {
  const { valuation: v, revision: r, history, implied } = data.index
  const local = data.local.revision
  return (
    <>
      <div className="me-evidence">
        <article>
          <small>自选 · 最近财年 EPS 修正广度</small>
          <strong>{pct(local.breadth, true)}</strong>
          <span>{countText(local)}</span>
          <small>
            {local.n
              ? 'Alpha Vantage · ' +
                local.first +
                (local.first === local.last ? '' : ' 至 ' + local.last)
              : '在「一致预期」同步后，可核对 30 天内的上修与下修。'}
          </small>
        </article>
        <article>
          <small>标普 500 · EPS 修正广度{r?.stale && ' · 已过期'}</small>
          <strong>{pct(r?.revision?.breadth, true)}</strong>
          <span>{countText(r?.revision)}</span>
          <small>{r ? r.date + ' · ' + r.source : '缺少固定财年的修正广度。'}</small>
        </article>
        <article>
          <small>标普 500 · 未来 12 个月{v?.stale && ' · 已过期'}</small>
          <strong>{v?.forwardPE != null ? format(v.forwardPE) + ' 倍' : '—'}</strong>
          <span>远期 PE · EPS {format(v?.ntmEPS)}</span>
          <small>{v ? v.date + ' · ' + v.source : '缺少指数 EPS 或远期市盈率。'}</small>
        </article>
      </div>
      {implied && (
        <div className="me-implied">
          <div className="rs-row">
            <span>标普 500 隐含股权风险溢价</span>
            <strong>{pct(implied.value)}</strong>
            {implied.changeBP != null && (
              <span>
                月变化 {implied.changeBP > 0 ? '+' : ''}
                {format(implied.changeBP)} bp
              </span>
            )}
            {implied.rank != null && (
              <span>
                前 {implied.months} 个月 · 第 {format(implied.rank, 1)} 分位
              </span>
            )}
            <small className="rs-end">
              {implied.date}
              {implied.stale ? ' · 已过期' : ''}
              {implied.failed ? ' · 最近更新失败' : ''}
            </small>
          </div>
          <div className="rs-row">
            <small>{implied.source} · 过去 12 个月现金流，调整派付率</small>
            <Link url={implied.url} />
            <small className="rs-end">首次入库 {macroTime(implied.firstAt)} 美东</small>
          </div>
        </div>
      )}
      {v?.forwardPE != null && (
        <p>
          远期盈利收益率 {pct(v.earningsYield)} ·
          {v.realYield && v.premium != null
            ? ' 同日 10 年实际利率 ' +
              pct(v.realYield.value) +
              ' · 差值 ' +
              format(v.premium) +
              ' 个百分点，仅作估值参照。'
            : ' 暂无同日 DFII10，暂不计算差值。'}
          {v.realYield && (
            <>
              {' '}
              <small>DFII10 版本日 {v.realYield.vintage}</small>{' '}
              <Link url="https://alfred.stlouisfed.org/series?seid=DFII10" />
            </>
          )}
        </p>
      )}
      {v?.decomposition && (
        <p>
          同源估值拆解　{v.decomposition.base} 至 {v.date}　滚动 EPS{' '}
          {pct(v.decomposition.epsChange, true)}
          {' · 远期 PE ' +
            pct(v.decomposition.peChange, true) +
            ' · 两者乘积 ' +
            pct(v.decomposition.impliedChange, true)}
          。滚动 EPS 包含预测窗口变化，乘积仅用于解释定价变化。
        </p>
      )}
      {!!history.length && (
        <details>
          <summary>查看指数记录与修订 · 最近 {history.length} 条</summary>
          <div className="me-scroll">
            {history.map((row, i) => (
              <div key={i}>
                <div>
                  {row.date}　<ObservationLine row={row} />
                </div>
                <small>
                  美东 {macroTime(row.at)} 入库{row.superseded && ' · 已被同日新版替代'}
                </small>
              </div>
            ))}
          </div>
        </details>
      )}
      {data.live && <IndexImport reload={reload} />}
    </>
  )
}

function Panel({ asof, onChange }: { asof: string; onChange?: () => void }) {
  const [data, setData] = useState<Report>()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const serial = useRef(0)
  async function load() {
    const id = ++serial.current
    setBusy(true)
    setError('')
    try {
      const next = await request<Report>({ asof })
      if (id === serial.current) setData(next)
    } catch (error) {
      if (id === serial.current) setError(messageOf(error))
    } finally {
      if (id === serial.current) setBusy(false)
    }
  }
  useEffect(() => {
    void load()
    return () => {
      ++serial.current
    }
  }, [asof])
  const local = data?.local
  return (
    <section className="mx-panel me-panel" aria-label="盈利与估值">
      <div className="rs-row me-head">
        <b>自选盈利</b>
        {local && (
          <small>
            近季 {local.covered} / {local.count} 家
            {local.oldest &&
              ' · 财季结束 ' +
                local.oldest +
                (local.oldest === local.newest ? '' : ' 至 ' + local.newest)}
          </small>
        )}
        {local?.captured && (
          <small className="rs-end">
            {asof ? '回放快照' : '读取于'}{' '}
            {asof ? macroTime(local.captured) : macroTime(local.captured).slice(-5)} 美东
          </small>
        )}
        {!asof && (
          <button title="重新读取本机盈利样本和估值记录" disabled={busy} onClick={() => void load()}>
            <RefreshCw size={13} />
            刷新
          </button>
        )}
      </div>
      {error && (
        <div className="rs-error" role="alert">
          {error}
          {data && ' · 保留上次结果'}
        </div>
      )}
      {!data && !error && <Loading label="核对自选名单、财季和可用版本" variant="cards" />}
      {data && local && (
        <>
          <div className="me-metrics">
            {metrics.map(([key, name]) => {
              const metric = local.metrics[key]
              return (
                <article key={key}>
                  <small>{name} · 中位数</small>
                  <strong>{pct(metric.value, key !== 'opMargin')}</strong>
                  <small>
                    {metric.n
                      ? metric.positive +
                        ' / ' +
                        metric.n +
                        ' 家' +
                        (key === 'epsSurprise' ? '超预期' : key === 'opMargin' ? '盈利' : '增长')
                      : '无可比样本'}
                  </small>
                </article>
              )
            })}
          </div>
          <IndexSummary
            data={data}
            reload={() => {
              void load()
              onChange?.()
            }}
          />
          <details>
            <summary>样本范围与计算方法</summary>
            {data.index.implied && (
              <p>
                NYU 隐含股权风险溢价采用月度现金流折现模型，独立于远期盈利收益率与实际利率的差值。过去 60
                个月都存在且同口径当月数据与官网一致时，才显示月变化和历史分位。历史区间来自当次下载版本，只作估值参照。
              </p>
            )}
            <p>
              自选按每家公司最新可用的单季披露计算，财季结束距当日最多 155
              天。各列分别剔除缺失与不可比样本，分母可能不同。自选不代表标普 500。
            </p>
            <p>
              同比需上年可比季度基数为正。稀释 EPS 与供应商 EPS
              绝对值相差超过三倍时单列待核，避免误读拆股或调整项目。营业利润率为营业利润除以收入。
            </p>
            <p>
              EPS 惊喜以 Finnhub
              同口径实际值减预期后除以预期绝对值，预期为零时留空。结果仅描述本机收到的财报记录，无法证明该预期在公告前已可用。
            </p>
            <p>
              广度为上修减下修后除以全部可比公司，含持平。自选每家公司只使用最近 7
              日内收到的、未来最近财年 EPS 的 30 日修正。标普 500 来自本机授权导入，超过 31
              天的数据仅供查阅。
            </p>
            <p>
              历史模式只读取截止日及之前 7
              天内保存的名单快照。指数数据仅从导入时起可见。远期盈利收益率为远期 PE 的倒数。
            </p>
          </details>
          <CompanyTable local={local} />
        </>
      )}
    </section>
  )
}

export default function MacroEarnings({
  asof = '',
  onChange,
}: {
  asof?: string
  onChange?: () => void
}) {
  return <Panel key={asof} asof={asof} onChange={onChange} />
}
