import { useEffect, useState, type ReactNode } from 'react'
import { ChevronRight } from 'lucide-react'
import { api, Link } from './researchShared'
import type { Catalog } from './MacroLab'
import { macroTime, probability, type MacroFact } from './macroShared'
import {
  type N,
  type Report,
  type Surprise,
  type SurpriseEvent,
  type Props,
  num,
  delta,
  tone,
  fred,
  month,
} from './macroReport'
export function Verdict({ head: h, d }: { head: Report['head']; d?: Report }) {
  return (
    <section className="mc-verdict mx-phase" aria-label="宏观判断摘要">
      <div className="mc-summary">
        <div>
          <small>实体经济　{month(h.period)}</small>
          <strong className={h.confirmed && !h.stale ? 'mc-accent' : ''}>{h.label}</strong>
          <p>{h.narrative}</p>
        </div>
        <div>
          <small>同期收缩概率</small>
          <strong>{probability(h.probability)}</strong>
          <p>
            {d && <>同版前月 {probability(d.activity?.previous)}　·　</>}可用 {h.inputs.length}/5 项
          </p>
        </div>
        <div>
          <small>近 3 个月动量</small>
          <strong>{h.speed || '待确认'}</strong>
          <p>
            {d ? (
              <>
                {d.breadth.faster} 项加速　·　{d.breadth.slower} 项减速
              </>
            ) : (
              '等待分项数据'
            )}
          </p>
        </div>
        <div>
          <small>利差推算　{month(h.future?.target)}</small>
          <strong>{probability(h.future?.probability)}</strong>
          <p>
            {!h.future
              ? '暂无同月利差'
              : h.future.beatsBase === false
                ? '未胜过基准，仅作观察'
                : '利差观测月后第 12 个月'}
          </p>
        </div>
      </div>
      {h.warnings.length > 0 && (
        <div className="mc-warnings">
          <span>交叉核验</span>
          <div>
            {h.warnings.map((s) => (
              <p key={s}>{s}</p>
            ))}
          </div>
        </div>
      )}
    </section>
  )
}

function DataTable({ titles, children }: { titles: string[]; children: ReactNode }) {
  return (
    <div className="mx-grid mc-grid">
      <table>
        <thead>
          <tr>
            {titles.map((t) => (
              <th key={t}>{t}</th>
            ))}
          </tr>
        </thead>
        <tbody>{children}</tbody>
      </table>
    </div>
  )
}

function Code({ f, choose }: { f: MacroFact; choose?: Props['choose'] }) {
  return (
    <div className="mc-fact-name">
      {choose ? (
        <button onClick={() => choose(f.code)} title={'打开全景监测中的 ' + f.code}>
          {f.name}
          <ChevronRight size={13} />
        </button>
      ) : (
        <span>{f.name}</span>
      )}
      <small>
        {f.code}
        {f.other && ' / ' + f.other}
        {f.base && '　基期 ' + f.base}
      </small>
    </div>
  )
}

function Breadth({ d, choose }: { d: Report; choose?: Props['choose'] }) {
  const { activity, head: h, breadth } = d
  const omit = activity?.leaveOneOut || {}
  const nums = Object.values(omit)
  return (
    <>
      <div className="rs-row">
        <b>实体指标广度</b>
        <small>{month(h.period)} 同月比较</small>
        <small className="rs-end">
          上升 {h.up}　下降 {h.down}　缺期 {6 - h.covered}
        </small>
      </div>
      <DataTable titles={['同步指标', '近 1 月', '近 3 月', '前 3 月', '剔除后概率']}>
        {breadth.observations.map((f) => (
          <tr key={f.code}>
            <td>
              <Code f={{ ...f, base: null }} choose={choose} />
            </td>
            <td className={tone(f.one)}>{delta(f.one)}</td>
            <td className={tone(f.value)}>
              {f.value == null && f.latest ? '截至 ' + month(f.latest) : delta(f.value)}
            </td>
            <td>{delta(f.earlier)}</td>
            <td>{f.code === 'PCEC96' ? '仅看广度' : probability(omit[f.code])}</td>
          </tr>
        ))}
      </DataTable>
      <p>
        以同一版数据比较相邻两个三个月的增速。逐项移除当月观测，检查收缩概率是否依赖单一来源。
        {nums.length > 0 && (
          <>
            本期范围 {probability(Math.min(...nums))} 至 {probability(Math.max(...nums))}。
          </>
        )}
      </p>
      <small>
        实际消费的长历史在不同版本中不稳定，只用于广度。收缩概率是模型状态估计，不代表 NBER 已认定衰退。
      </small>
    </>
  )
}

export function Evidence({
  d,
  topic,
  select,
  choose,
}: {
  d: Report
  topic: string
  select: (key: string) => void
  choose: Props['choose']
}) {
  const selected = d.axes.find((x) => x.key === topic)
  const open = d.head.live ? choose : undefined
  const options = [{ key: 'cycle', name: '实体广度', label: d.head.label }, ...d.axes]
  return (
    <div className="mc-workbench">
      <div className="mc-list">
        <div className="mc-list-title">
          <b>分项信号</b>
          <small>{d.axes.length} 个领域</small>
        </div>
        <div className="mc-topics" role="group" aria-label="宏观分项">
          {options.map((x) => (
            <button key={x.key} aria-pressed={topic === x.key} onClick={() => select(x.key)}>
              <span>{x.name}</span>
              <span>{x.label}</span>
            </button>
          ))}
        </div>
        <select aria-label="查看宏观分项" value={topic} onChange={(event) => select(event.target.value)}>
          {options.map((x) => (
            <option value={x.key} key={x.key}>
              {x.name} · {x.label}
            </option>
          ))}
        </select>
      </div>
      <div className="mc-evidence" key={topic}>
        {selected ? (
          <>
            <div className="rs-row">
              <b>{selected.name}</b>
              <span>{selected.label}</span>
              <small className="rs-end">
                可用 {selected.covered}/{selected.facts.length}
              </small>
            </div>
            <DataTable titles={['指标与口径', '读数', '观察期', '版本日']}>
              {selected.facts.map((f) => (
                <tr key={f.code + f.name}>
                  <td>
                    <Code f={f} choose={open} />
                  </td>
                  <td>
                    {f.value == null ? (
                      f.status
                    ) : (
                      <>
                        {num(f.value, f.unit === '人' ? 0 : 2)} <small>{f.unit}</small>
                      </>
                    )}
                  </td>
                  <td>{f.date || '—'}</td>
                  <td>{f.vintage || '—'}</td>
                </tr>
              ))}
            </DataTable>
            <p>{selected.note}</p>
            <small>
              版本日为计算所需观测中最晚的 ALFRED 版本起始日，按天记录。观察期用该序列的原始日期。
            </small>
          </>
        ) : (
          <Breadth d={d} choose={open} />
        )}
      </div>
    </div>
  )
}

export function SurprisePanel({ s }: { s: Surprise }) {
  function readings(rows: SurpriseEvent[]) {
    return (
      <DataTable
        titles={['发布日期 / 指标', '事前调查', '初值', '预期差', '标准化', '主来源 / 取得时间']}
      >
        {rows.map((r) => (
          <tr key={r.code + r.at}>
            <td>
              {r.label}
              <small>
                {r.day} · {r.basis}
              </small>
            </td>
            <td>
              {num(r.expected)}
              {r.unit}
              {r.range[0] !== r.range[1] && (
                <small>
                  区间 {num(r.range[0])} ～ {num(r.range[1])}
                </small>
              )}
            </td>
            <td>
              {num(r.actual)}
              {r.unit}
            </td>
            <td>{delta(r.error, r.errorUnit)}</td>
            <td>
              {num(r.z)}
              <small>{r.n} 期历史</small>
            </td>
            <td>
              {r.source}
              <small>{r.pollAt ? macroTime(r.pollAt) + ' 美东' : '无事前存证'}</small>
            </td>
          </tr>
        ))}
      </DataTable>
    )
  }
  return (
    <details className="mc-expand mc-surprises">
      <summary>
        公布值与预期差　
        <small>
          一年内 {s.count} 组可核验 · {s.referenceCount} 组仅供回看
        </small>
      </summary>
      {s.pending && (
        <p>
          下一项已留存调查　{macroTime(s.pending.at)} 美东　{s.pending.label}　{num(s.pending.expected)}
          {s.pending.unit} · {s.pending.source}
        </p>
      )}
      {s.rows.length > 0 && readings(s.rows)}
      <p>
        {s.note} 未配齐事前调查和初值共 {s.missing} 项，含仅供回看的记录。
      </p>
      {s.references.length > 0 && (
        <details>
          <summary>事后参考 · 最多展示最近 3 条</summary>
          {s.references.map((r) => (
            <p key={r.code + r.at}>
              {r.day}　{r.label}　参考 {num(r.expected)}
              {r.unit}　初值 {num(r.actual)}
              {r.unit}　{r.source}
            </p>
          ))}
        </details>
      )}
    </details>
  )
}

export function Scenarios({ d }: { d: Report }) {
  const hypotheses = d.scenarios.filter((s) => s.state === '符合').map((s) => s.name)
  return (
    <details className="mc-expand">
      <summary>
        情景核对　
        <small>{hypotheses.length ? hypotheses.join('、') + ' 条件成立' : '暂无全部满足的情景'}</small>
      </summary>
      <p>
        各情景独立核对，允许重叠。全部条件齐备且满足时标为符合，有反例时标为不符合。企业盈利只涉及当前可比样本，最少
        10 家。
      </p>
      <div className="mc-checks">
        {d.scenarios.map((s) => (
          <div key={s.name}>
            <div className="rs-row">
              <b>{s.name}</b>
              <small className={'rs-end ' + (s.state === '符合' ? 'mc-accent' : '')}>{s.state}</small>
            </div>
            {s.conditions.map((c) => (
              <div key={c.name}>
                <span className={c.met ? 'mc-accent' : ''}>
                  {c.met == null ? '待补' : c.met ? '符合' : '不符'}
                </span>
                {c.name}
              </div>
            ))}
            <p>{s.focus}</p>
          </div>
        ))}
      </div>
    </details>
  )
}

export function Sources({ d, catalog }: { d: Report; catalog: Catalog }) {
  const [filter, search] = useState('')
  const [gaps, only] = useState(false)
  const sources = d.sources.filter(
    (s) =>
      (!gaps || s.status !== '有效') &&
      (s.code + ' ' + (catalog[s.code]?.[1] || '')).toUpperCase().includes(filter.trim().toUpperCase()),
  )
  return (
    <details className="mc-expand">
      <summary>
        数据来源与版本　
        <small>
          {d.head.coverage}/{d.head.total} 条有效 · ALFRED
        </small>
      </summary>
      <p>
        回放按美东日终截取版本区间。月度模型使用长历史，部分日频序列保留近两年的历史版本。历史日期超出档案或缺期时留空。抓取时刻只说明本机何时取得档案。
      </p>
      <div className="rs-row">
        <input
          type="search"
          placeholder="序列代码或名称"
          aria-label="筛选版本来源"
          value={filter}
          onChange={(e) => search(e.target.value)}
        />
        <button aria-pressed={gaps} onClick={() => only(!gaps)}>
          只看缺口
        </button>
        <small>{sources.length} 条</small>
      </div>
      <DataTable titles={['序列', '状态', '最新观测', '版本日', '覆盖至', '本机取得 · 美东']}>
        {sources.map((s) => (
          <tr key={s.code}>
            <td>
              <div>{catalog[s.code]?.[1] || 'NBER 周期标签'}</div>
              <small>{s.code}</small> <Link url={fred(s.code)} />
            </td>
            <td>{s.status}</td>
            <td>{s.date || '—'}</td>
            <td>{s.vintage || '—'}</td>
            <td>{s.through || '—'}</td>
            <td>{s.at ? macroTime(s.at) : '—'}</td>
          </tr>
        ))}
      </DataTable>
      {!sources.length && <p>没有符合条件的序列。</p>}
    </details>
  )
}

type Pulse = { session?: string; stale?: boolean; ratio?: { month: N } }
export function Priorities({ d, go }: { d: Report; go: (key: string) => void }) {
  const [pulse, set] = useState<Pulse>()
  const [gaps, only] = useState(false)
  const [err, error] = useState(false)
  const asof = d.head.live ? '' : d.head.asof
  useEffect(() => {
    let live = true
    api<Pulse>('macro_lab', { section: 'macroMarkets', only: 'pulse', asof })
      .then((r) => {
        if (live) set(r)
      })
      .catch(() => {
        if (live) error(true)
      })
    return () => {
      live = false
    }
  }, [asof])
  const rows = d.priorities.map((r) =>
    r.key !== 'markets'
      ? r
      : {
          ...r,
          text: pulse?.ratio?.month != null && !pulse.stale ? delta(pulse.ratio.month) : '',
          date: pulse?.session,
          why: err
            ? '行情读取失败'
            : pulse?.stale
              ? '本机行情已过期'
              : '本机全复权日线重建，仅作事后描述。',
        },
  )
  const count = rows.filter((r) => r.text && !r.partial).length
  return (
    <div className="mc-monitor">
      <div className="rs-row">
        <b>核心监测</b>
        <small>
          {count}/{rows.length} 组有读数，含标明的代理指标
        </small>
        <button className="rs-end" onClick={() => only(!gaps)} aria-pressed={gaps}>
          只看缺口
        </button>
      </div>
      <DataTable titles={['监测项目', '最新可用值', '观察日 / 期', '来源与口径']}>
        {rows
          .filter((r) => !gaps || r.partial || !r.text)
          .map((r) => (
            <tr key={r.label}>
              <td>
                <button onClick={() => go(r.key)}>
                  {r.label} <ChevronRight size={14} />
                </button>
              </td>
              <td>
                {r.text || (r.key === 'markets' && !pulse && !err ? '读取中' : '待补')}
                {r.partial && ' · 部分'}
              </td>
              <td>{r.date || '—'}</td>
              <td>
                {r.proxy && <em>代理　</em>}
                {r.source} {r.url && <Link url={r.url} />}
                {r.why && <small>{r.why}</small>}
              </td>
            </tr>
          ))}
      </DataTable>
      <div className="rs-row">
        <b>市场隐含利率路径</b>
        <small>年化均值 · 季度合约到期日</small>
        {d.ratePath && (
          <small className="rs-end">
            {d.ratePath.date}　亚特兰大联储 <Link url={d.ratePath.url} />
          </small>
        )}
      </div>
      {d.ratePath ? (
        <div className="mc-tenors">
          {d.ratePath.rows.map(([date, v]) => (
            <div key={date}>
              <small>{date}</small>
              <strong>{num(v)}%</strong>
            </div>
          ))}
        </div>
      ) : (
        <p>该时点没有已经留存的利率路径。</p>
      )}
      <p>SOFR 期权隐含的三个月平均利率包含风险溢价，无法直接换算为某场 FOMC 会议的降息概率。</p>
    </div>
  )
}

export function Method({ d }: { d: Report }) {
  const { activity: a, curve: c } = d
  return (
    <details className="mc-expand">
      <summary>
        模型口径与研究依据　<small>两状态过滤 · 期限利差 Probit</small>
      </summary>
      <p>
        同期判断用就业、工业产出、实际收入与销售的月度对数变化。以可知且已隔离 24 个月的 NBER
        月度标签估计转移概率、均值和协方差。只沿时间正向更新，缺少数据时仅计算已发布维度的联合似然。
      </p>
      {a && (
        <p>
          同期训练 {month(a.trainStart)} 至 {month(a.trainEnd)}，{a.trainN} 个月中有 {a.recessionN}{' '}
          个收缩月。本期观测前收缩概率 {probability(a.prior)}
          。在同一数据版本中，相邻两个月方向一致、有至少四项可比且多数同向、剔除任意一项后仍在 50%
          同侧，才标明方向占优。前月估计可随修订变化。
        </p>
      )}
      <p>
        核心 PCE 相邻三个月年化增速之差在 ±0.2 个百分点内列为平稳。同月核心 CPI
        的三个月与六个月年化增速明显反向时列为分化。分项阈值和情景条件是本机的研究约定。
      </p>
      {c && (
        <p>
          远期模型用 {month(c.period)} 的 10 年减 3 个月美债月均利差 {num(c.spread)} 个百分点，推算{' '}
          {month(c.target)} 单月。训练目标从 {month(c.trainStart)} 到 {month(c.trainEnd)}，{c.trainN}{' '}
          个月中有 {c.recessionN} 个收缩月。截距 {num(c.beta[0], 3)}，利差系数 {num(c.beta[1], 3)}
          。未使用未来一年累计风险。
        </p>
      )}
      <p>
        模型由本机独立估计，参考 NBER 周期判定{' '}
        <Link url="https://www.nber.org/research/business-cycle-dating" />
        、Chauvet 与 Piger 实时研究{' '}
        <Link url="https://jeremypiger.com/assets/files/Chauvet_Piger_2008_JBES.pdf" />
        、纽约联储期限利差研究{' '}
        <Link url="https://www.newyorkfed.org/research/capital_markets/ycfaq.html" />。
      </p>
    </details>
  )
}
