import { useCallback, useEffect, useRef, useState } from 'react'
import { invoke } from '@tauri-apps/api/core'
import {
  ArrowLeft,
  Calculator,
  Activity,
  Layers,
  Gauge,
  FlaskConical,
  RefreshCw,
  Database,
  Building2,
  Globe2,
  Network,
  CircuitBoard,
  BrainCircuit,
} from 'lucide-react'
import { Plot } from '../lab/Plot'
import { Graph } from './Graph'
import { Valuation } from './Valuation'
import { Estimates } from './Estimates'
import { Industry } from './Industry'
import { Regime } from './Regime'
import { Daily } from './Daily'
import './research.css'

type Row<T> = {
  id: number
  available: string
  source: string
  published: string | null
  period: string
  ref: string
  symbol: string
  data: T
}
type Filing = Row<{
  metrics: Record<string, number>
  accession: string
  form: string
  company: string
  filingDate: string
  discussion: string
  risks: string
  items: string
}>
type Analysis = Row<{
  model: string
  truncated: boolean
  inference: Record<string, string | string[] | number>
}>
type Run = Row<{
  horizon: number
  day: string
  mae: number
  baseline: number
  path: string
  rounds: number
  n: number
  ranking: [string, number][]
  importance: Record<string, number>
  folds: object[]
}>
type Panel = {
  sec: Filing[]
  ai: Analysis[]
  runs: Run[]
  graph: Parameters<typeof Graph>[0]['graph']
  preview: Panel['macro']
  macro: Record<string, { value: number | null; date: string; vintage: string }[]>
  root: string
  at: string
}
type Status = { online: boolean; models: string[]; installed: boolean }
const tabs = [
  '企业研究',
  '宏观经济',
  '文本分析',
  '机器学习',
  '产业链',
  '数据与模型',
  '估值与预期',
  '盘前与情绪',
  '同行与传导',
  '每日强度',
]
const icons = [
  Building2,
  Globe2,
  BrainCircuit,
  CircuitBoard,
  Network,
  Database,
  Calculator,
  Activity,
  Layers,
  Gauge,
]
const series: Record<string, string> = {
  CPIAUCSL: '消费者价格指数',
  PCEPI: 'PCE 价格指数',
  FEDFUNDS: '联邦基金利率 %',
  DGS10: '十年期国债 %',
  UNRATE: '失业率 %',
  GDP: 'GDP · 十亿美元',
  VIXCLS: 'VIX',
}
const number = (x: number | undefined | null) =>
  x == null ? '—' : x.toLocaleString('en-US', { maximumFractionDigits: 3 })
const pct = (n?: number) => (n == null ? '—' : (100 * n).toFixed(2) + '%')
const money = (x?: number) => (x == null ? '—' : number(x / 1e8))
const api = <T,>(input: object) => invoke<T>('research', { input })
const title = (f: Filing) => f.data.form + ' · ' + f.data.filingDate
const ny = (t?: string | null) =>
  t ? new Date(t).toLocaleString('sv-SE', { timeZone: 'America/New_York' }) : '未知'
function Field({
  label,
  value,
  set,
  type = 'text',
  hint = '',
}: {
  label: string
  value: string
  set: (v: string) => void
  type?: string
  hint?: string
}) {
  return (
    <label>
      {label}
      <input
        autoComplete="off"
        type={type}
        placeholder={hint}
        value={value}
        onChange={(e) => set(e.target.value)}
      />
    </label>
  )
}
function Company({
  data,
  read,
  select,
  setup,
}: {
  data: Panel
  read: (id: number) => void
  select: (id: number) => void
  setup: () => void
}) {
  const [form, set] = useState('10-Q')
  const rows = data.sec
    .filter((r) => r.data.form === form)
    .sort((a, b) => a.period.localeCompare(b.period))
  const m = rows.at(-1)?.data.metrics
  const prev = rows.at(-2)?.data.metrics
  const diff = m?.revenue != null && prev?.revenue ? m.revenue / prev.revenue - 1 : undefined
  return (
    <>
      <div className="rw-line">
        <h2>{data.sec[0]?.data.company || '企业申报'}</h2>
        <div className="rw-flex" />
        {['10-Q', '10-K'].map((k) => (
          <button key={k} className={form === k ? 'on' : ''} onClick={() => set(k)}>
            {k === '10-Q' ? '季度' : '年度'}
          </button>
        ))}
        <button className="primary" onClick={setup}>
          同步 SEC
        </button>
      </div>
      {rows.length > 0 ? (
        <>
          <div className="rw-cards">
            {[
              ['营收 · 亿美元', money(m?.revenue)],
              ['净利润 · 亿美元', money(m?.income)],
              ['毛利率', pct(m?.margin)],
              ['营收较上条同类申报', pct(diff)],
            ].map(([k, v]) => (
              <article key={k}>
                {k}
                <strong>{v}</strong>
              </article>
            ))}
          </div>
          <section>
            <h3>
              损益趋势 <small>亿美元</small>
            </h3>
            <Plot
              dates={rows.map((r) => r.period)}
              lines={['revenue', 'income'].map((k, i) => ({
                name: i ? '净利润' : '营业收入',
                type: 'bar',
                data: rows.map((r) => (r.data.metrics[k] == null ? null : r.data.metrics[k] / 1e8)),
              }))}
            />
          </section>
          <section>
            <h3>
              三表摘要 <small>亿美元 · {form === '10-Q' ? '现金流为财年累计' : '全年'}</small>
            </h3>
            <table>
              <thead>
                <tr>
                  {[
                    '报告期',
                    '毛利',
                    '总资产',
                    '总负债',
                    '现金',
                    '经营现金流',
                    '投资现金流',
                    '融资现金流',
                  ].map((k) => (
                    <th key={k}>{k}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {rows
                  .slice()
                  .reverse()
                  .map((r) => (
                    <tr key={r.id}>
                      <td>{r.period}</td>
                      {['gross', 'assets', 'liabilities', 'operating', 'investing', 'financing'].map(
                        (k, i) => (
                          <td key={k}>
                            {money(r.data.metrics[k + (i >= 3 && form === '10-Q' ? 'Ytd' : '')])}
                          </td>
                        ),
                      )}
                    </tr>
                  ))}
              </tbody>
            </table>
          </section>
        </>
      ) : (
        <section>当前时点没有 {form}。请在「数据与模型」填写 SEC 身份并同步，或切换报告类型。</section>
      )}
      <section>
        <h3>
          申报记录 <small>按可用时间倒序 · 纽约时间</small>
        </h3>
        {data.sec.map((r) => (
          <details key={r.id}>
            <summary>
              {title(r)}　<span>{r.ref}</span>　可用 {ny(r.available)}
            </summary>
            <p>
              SEC 接受时间 {ny(r.published)}　{r.data.items}
            </p>
            <p>{r.source}</p>
            <div className="rw-line">
              <button onClick={() => read(r.id)}>查看申报正文</button>
              <button onClick={() => select(r.id)}>送入本地分析</button>
            </div>
            {r.data.discussion && <p>管理层讨论节选　{r.data.discussion}</p>}
            {r.data.risks && <p>风险节选　{r.data.risks}</p>}
          </details>
        ))}
      </section>
    </>
  )
}
function Macro({ data, setup }: { data: Panel; setup: () => void }) {
  const [active, choose] = useState('DGS10')
  const live = Object.keys(data.preview).length > 0
  const [prefer, setPrefer] = useState(false)
  const usePreview = live && (prefer || !Object.values(data.macro).some((a) => a.length))
  const values = usePreview ? data.preview : data.macro
  const rows = values[active] || []
  return (
    <>
      <div className="rw-line">
        <h2>宏观观测</h2>
        <small>{usePreview ? '当前修订快照 · 禁止用于历史回测' : '截至所选时点的 ALFRED 版本'}</small>
        {live && Object.values(data.macro).some((a) => a.length) && (
          <button onClick={() => setPrefer(!prefer)}>{prefer ? '历史版本' : '当前预览'}</button>
        )}
        <div className="rw-flex" />
        <button className="primary" onClick={setup}>
          配置与更新
        </button>
      </div>
      <div className="rw-cards">
        {Object.entries(series).map(([k, name]) => {
          const obs = values[k]?.filter((v) => v.value != null).at(-1)
          return (
            <button className={active === k ? 'on' : ''} key={k} onClick={() => choose(k)}>
              {name}
              <strong>{number(obs?.value)}</strong>
              <small>{obs?.date || k}</small>
            </button>
          )
        })}
      </div>
      <section>
        <h3>
          {active} <small>{series[active]}</small>
        </h3>
        {rows.length ? (
          <>
            <Plot
              dates={rows.map((x) => x.date)}
              lines={[{ name: active, data: rows.map((x) => x.value) }]}
            />
            <table>
              <thead>
                <tr>
                  <th>统计日期</th>
                  <th>{usePreview ? '抓取日 · UTC' : '历史版本日'}</th>
                  <th>数值</th>
                </tr>
              </thead>
              <tbody>
                {rows
                  .slice(-15)
                  .reverse()
                  .map((r) => (
                    <tr key={r.date}>
                      <td>{r.date}</td>
                      <td>{r.vintage}</td>
                      <td>{number(r.value)}</td>
                    </tr>
                  ))}
              </tbody>
            </table>
          </>
        ) : (
          <p>暂无可用版本。最新时点可使用免密钥预览，历史时点需要 ALFRED 数据。</p>
        )}
      </section>
    </>
  )
}

export default function Research({
  symbol,
  cut,
  back,
  lab,
}: {
  symbol: string
  cut: string
  back: () => void
  lab: () => void
}) {
  const [tab, view] = useState(0),
    [sym, edit] = useState(symbol || 'AAPL'),
    [at, time] = useState(cut.length === 10 ? cut + 'T16:00' : cut.slice(0, 16))
  const [data, show] = useState<Panel>(),
    [busy, wait] = useState(''),
    [note, log] = useState(''),
    [error, fail] = useState(''),
    [text, original] = useState('')
  const [identity, id] = useState(''),
    [key, secret] = useState(''),
    [remember, save] = useState(false),
    [depth, count] = useState('2')
  const [status, check] = useState<Status>(),
    [model, choose] = useState(''),
    [filing, file] = useState(0),
    [article, write] = useState(''),
    [published, date] = useState(''),
    [source, url] = useState('')
  const [symbols, pool] = useState([...new Set([symbol || 'AAPL', 'MSFT', 'AAPL', 'GOOGL'])].join(',')),
    [horizon, h] = useState('5'),
    [rounds, round] = useState('40')
  const lock = useRef(false)
  const request = useCallback(
    async <T,>(params: Record<string, unknown>) => {
      if (lock.current) throw new Error('已有研究任务正在运行')
      lock.current = true
      wait('处理研究数据')
      fail('')
      log('')
      try {
        return await api<T>({ ...params, symbol: sym.trim().toUpperCase(), at })
      } finally {
        lock.current = false
        wait('')
      }
    },
    [sym, at],
  )
  const Module = [Valuation, Regime, Industry, Daily][tab - 6]
  async function task(op: string, params: object = {}) {
    if (lock.current) return
    lock.current = true
    fail('')
    log('')
    wait(
      (
        {
          view: '加载历史快照',
          train: '训练滚动模型',
          preview: '获取 FRED 公开快照',
          macro: '读取 ALFRED 历史版本',
          sec: '读取 SEC 申报',
          models: '检测本机服务',
          ai: '核验模型输出',
          edge: '写入关系版本',
        } as Record<string, string>
      )[op] || '读取正文',
    )
    const base = { symbol: sym.trim().toUpperCase(), at }
    try {
      if (op === 'models') {
        const s = await api<Status>({ op })
        check(s)
        choose(s.models.includes('qwen3.5:9b') ? 'qwen3.5:9b' : s.models[0] || '')
        return
      }
      if (op === 'original') {
        original((await api<{ text: string }>({ op, at, ...params })).text)
        return
      }
      if (op !== 'view') {
        const out = await api<{ saved: number; issues?: string[] }>({ op, ...base, ...params })
        log(
          '新增或处理 ' +
            out.saved +
            ' 条记录。' +
            (out.issues?.join(' · ') || '') +
            (at ? ' 历史快照只显示当时已可用的记录。' : ''),
        )
      }
      const next = await api<Panel>({ op: 'view', ...base })
      show(next)
      if (!next.sec.some((r) => r.id === filing)) file(0)
      if (op === 'sec') view(0)
      if (op === 'macro' || op === 'preview') view(1)
    } catch (e) {
      fail(String(e))
    } finally {
      wait('')
      lock.current = false
    }
  }
  useEffect(() => {
    void task('view')
  }, [])
  const setup = () => view(5)
  const models = (
    <div className="rw-line">
      <button disabled={!!busy} onClick={() => task('models')}>
        检测 Ollama
      </button>
      {status && (
        <small>
          {status.online
            ? status.models.length
              ? '已连接 · 本机'
              : '已连接，未发现本地模型'
            : status.installed
              ? '已安装，请先启动服务'
              : '未检测到本机服务或安装路径'}
        </small>
      )}
      {status?.models.length ? (
        <select value={model} onChange={(e) => choose(e.target.value)}>
          {status.models.map((m) => (
            <option key={m}>{m}</option>
          ))}
        </select>
      ) : null}
    </div>
  )
  return (
    <div className="rw">
      <header data-tauri-drag-region="">
        <button onClick={back}>
          <ArrowLeft />
          行情
        </button>
        <b>研究工作台</b>
        <div className="rw-flex" data-tauri-drag-region="" />
        <button onClick={lab}>
          <FlaskConical />
          回测实验室
        </button>
      </header>
      <div className="rw-shell">
        <div className="rw-menu">
          {[9, 0, 6, 1, 7, 2, 8, 4, 3, 5].map((i) => {
            const t = tabs[i]
            const Icon = icons[i]
            return (
              <button
                key={t}
                disabled={!!busy}
                className={tab === i ? 'on' : ''}
                onClick={() => view(i)}
              >
                <Icon />
                {t}
              </button>
            )
          })}
          <div className="rw-flex" />
          <small>
            本地研究库
            <br />
            纽约时间 · ET
          </small>
        </div>
        <div className="rw-pane">
          <form
            className="rw-filter rw-line"
            onSubmit={(e) => {
              e.preventDefault()
              task('view')
            }}
          >
            <input
              aria-label="证券代码"
              value={sym}
              disabled={!!busy}
              onChange={(e) => {
                edit(e.target.value.toUpperCase())
                show(undefined)
                file(0)
              }}
            />
            <small>研究时点</small>
            <input
              aria-label="截止时间"
              type="datetime-local"
              value={at}
              disabled={!!busy}
              onChange={(e) => {
                time(e.target.value)
                show(undefined)
                file(0)
              }}
            />
            <button
              type="button"
              disabled={!!busy}
              onClick={() => {
                time('')
                show(undefined)
                file(0)
              }}
            >
              清空
            </button>
            <button disabled={!!busy} className="primary">
              <RefreshCw />
              {data ? '刷新' : '读取快照'}
            </button>
            <div className="rw-flex" />
            <small>{at ? '历史回放' : '最新可用'}</small>
          </form>
          <main key={tab}>
            {busy && (
              <div className="rw-line rw-msg">
                <progress />
                {busy}…
                <button onClick={() => api({ op: 'cancel' }).catch((e) => fail(String(e)))}>取消</button>
              </div>
            )}
            {error && <div className="rw-msg err">{error}</div>}
            {note && <div className="rw-msg">{note}</div>}
            {!data && !busy && !error && <p>选择代码和时点后，点击「读取快照」。</p>}
            {data && Module && (
              <Module key={data.at} symbol={sym.trim().toUpperCase()} at={at} request={request} />
            )}
            {data && tab === 6 && (
              <Estimates key={'est' + data.at} symbol={sym} at={at} request={request} />
            )}
            {data && tab === 0 && (
              <Company
                data={data}
                setup={setup}
                read={(id) => task('original', { id })}
                select={(id) => {
                  file(id)
                  view(2)
                }}
              />
            )}
            {data && tab === 1 && <Macro data={data} setup={setup} />}
            {data && tab === 2 && (
              <>
                <h2>本地文本分析</h2>
                <section>
                  {models}
                  <label>
                    来源
                    <select value={filing} onChange={(e) => file(+e.target.value)}>
                      <option value={0}>粘贴新闻或公告</option>
                      {data.sec.map((r) => (
                        <option value={r.id} key={r.id}>
                          {title(r)} · {r.ref}
                        </option>
                      ))}
                    </select>
                  </label>
                  {!filing ? (
                    <>
                      <div className="rw-line">
                        <Field
                          label="发布时间 · ET"
                          value={published}
                          set={date}
                          type="datetime-local"
                        />
                        <Field label="来源" value={source} set={url} />
                      </div>
                      <textarea
                        placeholder="输入原始文本，不会自动抓取网址"
                        value={article}
                        onChange={(e) => write(e.target.value)}
                      />
                    </>
                  ) : (
                    <button onClick={() => task('original', { id: filing })}>查看原文</button>
                  )}
                  <p>
                    仅读取管理层讨论或正文前 6,000
                    字符。引文来自逐字匹配的节选，不能证明解读正确。定价判断属于模型推断。
                  </p>
                  <button
                    className="primary"
                    disabled={!!busy || !model || (!filing && (!article || !published))}
                    onClick={() => task('ai', { model, filing, text: article, published, source })}
                  >
                    分析并核验
                  </button>
                </section>
                {data.ai.map((r) => (
                  <section key={r.id}>
                    <h3>
                      {r.data.model} · 模型推断 <small>{ny(r.available)}</small>
                    </h3>
                    <p>
                      来源　{r.source}　{ny(r.published)}
                    </p>
                    <button onClick={() => task('original', { id: r.id })}>对照输入原文</button>
                    {Object.entries(r.data.inference).map(([k, v]) => (
                      <p key={k}>
                        <b>{k}　</b>
                        {Array.isArray(v) ? v.join(' · ') : v}
                      </p>
                    ))}
                  </section>
                ))}
              </>
            )}
            {data && tab === 3 && (
              <>
                <h2>滚动选股实验</h2>
                <section>
                  <h3>
                    Qlib × LightGBM <small>日线 · 每 42 个交易日重新训练</small>
                  </h3>
                  <Field label="股票池 · 逗号分隔" value={symbols} set={pool} />
                  <div className="rw-line">
                    <label>
                      预测周期
                      <select value={horizon} onChange={(e) => h(e.target.value)}>
                        <option value="5">5 日</option>
                        <option value="20">20 日</option>
                      </select>
                    </label>
                    <Field label="迭代次数 · 10–150" value={rounds} set={round} type="number" />
                    <button
                      className="primary"
                      disabled={!!busy}
                      onClick={() => task('train', { symbols, horizon, rounds })}
                    >
                      滚动训练并导出
                    </button>
                  </div>
                  <p>
                    自选池存在幸存者偏差。仅供探索，最近一期未到期预测不计入误差。训练成果按实际生成时间存档，回到最新时点可查看。
                  </p>
                </section>
                {data.runs.map((r) => (
                  <section key={r.id}>
                    <h3>
                      {r.data.day} · {r.data.horizon} 日预测{' '}
                      <small>
                        {r.data.rounds} 轮 · {r.data.folds.length} 窗 · {r.data.n} 个评分样本
                      </small>
                    </h3>
                    <p>
                      样本外 MAE {pct(r.data.mae)}　零收益基准 {pct(r.data.baseline)}　{ny(r.available)}
                    </p>
                    <table>
                      <thead>
                        <tr>
                          <th>排名</th>
                          <th>证券</th>
                          <th>预测收益率</th>
                        </tr>
                      </thead>
                      <tbody>
                        {r.data.ranking.map(([s, x], i) => (
                          <tr key={s}>
                            <td>{i + 1}</td>
                            <td>{s}</td>
                            <td>{pct(x)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                    <p>
                      末窗增益　
                      {Object.entries(r.data.importance)
                        .map(([k, v]) => k + ' ' + number(v))
                        .join('　')}
                    </p>
                    <p>导出至 {r.data.path}。在回测实验室导入 main.py，使用同一股票池及日频。</p>
                  </section>
                ))}
              </>
            )}
            {data && tab === 4 && (
              <Graph graph={data.graph} sym={sym} busy={!!busy} add={(p) => task('edge', p)} />
            )}
            {tab === 5 && (
              <>
                <h2>数据与模型</h2>
                <section>
                  <h3>
                    SEC EDGAR <small>10-K / 10-Q / 8-K</small>
                  </h3>
                  <div className="rw-line">
                    <Field label="SEC 请求身份" value={identity} set={id} hint="姓名 联系邮箱" />
                    <Field label="每类最近 1–8 份" type="number" value={depth} set={count} />
                    <button
                      className="primary"
                      disabled={!!busy || !identity}
                      onClick={() => task('sec', { identity, depth })}
                    >
                      同步 {sym}
                    </button>
                  </div>
                </section>
                <section>
                  <h3>
                    FRED / ALFRED <small>7 项历史序列</small>
                  </h3>
                  <div className="rw-line">
                    <Field
                      label="API Key"
                      type="password"
                      value={key}
                      set={secret}
                      hint="留空读取钥匙串"
                    />
                    <label>
                      <input
                        type="checkbox"
                        checked={remember}
                        onChange={(e) => save(e.target.checked)}
                      />
                      存入 Mac 钥匙串
                    </label>
                    <button
                      className="primary"
                      disabled={!!busy}
                      onClick={() => {
                        task('macro', { key, remember })
                        secret('')
                      }}
                    >
                      更新历史版本
                    </button>
                  </div>
                  <button disabled={!!busy || !!at} onClick={() => task('preview')}>
                    免密钥预览
                  </button>{' '}
                  <small>仅最新时点可用 · 不参与历史回测</small>
                </section>
                <section>
                  <h3>
                    本机模型 <small>127.0.0.1 · 11434</small>
                  </h3>
                  {models}
                  <p>仅读取已安装的模型，不自动下载。</p>
                </section>
                <section>
                  <h3>研究环境</h3>
                  <p>{data?.root || '在 desktop 目录运行 bash scripts/install-research.sh'}</p>
                  <small>独立 Python 3.12 · 按需启动 · 数据保存在本机</small>
                </section>
              </>
            )}
          </main>
        </div>
      </div>
      {text && (
        <div className="rw-overlay">
          <section>
            <div className="rw-line">
              <h3>原始文本</h3>
              <div className="rw-flex" />
              <button onClick={() => original('')}>关闭</button>
            </div>
            <pre>{text}</pre>
          </section>
        </div>
      )}
    </div>
  )
}
