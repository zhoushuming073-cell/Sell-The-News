import { Loading } from './Loading'
import { useState } from 'react'
import { useTask, fmt, Card } from './researchShared'
import { api as labApi, type Strategy } from './lab/types'
const pct = (n: number) => (n * 100).toFixed(2) + '%'
type Rank = {
  signals: Record<string, Record<string, number>>
  universe: string[]
  date: string
  horizon: number
  train: number
  test: number
  ic: number | null
  dates: Record<string, string[]>
  scores: { symbol: string; score: number }[]
  skipped: string[]
  factors: { name: string; weight: number; ic: number | null }[]
}
export default function Ranking({ watch, show }: { watch: string[]; show: (s: string) => void }) {
  const [customPool, edit] = useState<string>()
  const watched = [...new Set(watch)]
  const pool = customPool ?? watched.join(' ')
  const symbols = [...new Set(pool.split(/[,，\s]+/).filter(Boolean))]
  const valid = symbols.length >= 5 && symbols.length <= 100
  const [complete, markComplete] = useState('')
  const [horizon, period] = useState(5),
    [until, cut] = useState('')
  const [saving, save] = useState(false),
    [notice, note] = useState('')
  async function exportTest(r: Rank) {
    save(true)
    try {
      await labApi('init')
      const { signals, universe, horizon, date } = r
      const item = await labApi<Strategy>('model', { signals, universe, horizon, date })
      window.dispatchEvent(new Event('research-strategy'))
      note('已保存 ' + item.name + '。按 ⌘2 进入「回测配置」，选择该策略，核对预设、成本与执行时间。')
    } catch (e) {
      note(String(e))
    } finally {
      save(false)
    }
  }
  const t = useTask<Rank>('rank'),
    d = t.data
  const parameters = JSON.stringify([symbols, horizon, until])
  const current = complete === parameters
  return (
    <>
      <Card>
        <div className="rs-row">
          <b>Qlib + LightGBM</b>
          <small>拆股复权日线 · 最长 1500 个自然日</small>
          <small className={valid ? 'rs-end' : 'rs-end gold'}>
            {customPool === undefined ? '自选' : '股票池'} {symbols.length} 只 · 需 5–100 只
          </small>
          {customPool !== undefined && (
            <button onClick={() => edit(undefined)} disabled={saving || t.busy}>
              恢复自选
            </button>
          )}
        </div>
        <textarea
          aria-label="股票池"
          placeholder="用空格或逗号分隔股票代码"
          disabled={saving || t.busy}
          rows={2}
          value={pool}
          onChange={(e) => edit(e.target.value.toUpperCase())}
        />
        <div className="rs-row">
          预测
          <select
            aria-label="预测周期"
            disabled={saving || t.busy}
            value={horizon}
            onChange={(e) => period(+e.target.value)}
          >
            {[1, 5, 20].map((h) => (
              <option key={h} value={h}>
                {h} 个交易日
              </option>
            ))}
          </select>
          截止日
          <input
            aria-label="截止日"
            disabled={saving || t.busy}
            type="date"
            value={until}
            onChange={(e) => cut(e.target.value)}
          />
          <small>留空取最新</small>
          <button
            className="primary rs-end"
            disabled={t.busy || saving || !valid}
            onClick={async () => {
              note('')
              if (!current) markComplete('')
              if (await t.run({ pool: symbols.join(' '), horizon, until }, parameters))
                markComplete(parameters)
            }}
          >
            训练并排名
          </button>
        </div>
      </Card>
      {t.requestKey === parameters &&
        (t.busy && !current ? <Loading label="正在训练并计算排名…" variant="page" /> : t.notice)}
      {current && t.notice && <small role="status">下方为上次训练结果，暂不可导出。</small>}
      {d && !current && !t.busy && <p role="status">当前条件尚无有效排名，请重新训练。</p>}
      {d && current && (
        <>
          <div className="rs-row">
            <h3>
              {d.date} · {d.horizon} 日预测
            </h3>
            <small>
              训练 {d.train} 条 · 测试 {d.test} 条
            </small>
            <b className="rs-end">测试 Rank IC　{fmt(d.ic)}</b>
          </div>
          <div className="rs-row">
            <button disabled={saving || !!t.notice} onClick={() => exportTest(d)}>
              存为 LEAN 策略与预设
            </button>
            <small>测试期每日前五等权 · 90% 仓位 · 默认次日开盘 · 预设最晚至纽约昨日 · 未启动回测</small>
          </div>
          {notice && <p>{notice}</p>}
          <div className="rs-grid">
            <Card>
              <b>横截面排名</b>
              <table>
                <thead>
                  <tr>
                    <th>代码 · 查看行情</th>
                    <th>预测收益</th>
                  </tr>
                </thead>
                <tbody>
                  {d.scores.map((r, i) => (
                    <tr key={r.symbol}>
                      <td>
                        {i + 1} <button onClick={() => show(r.symbol)}>{r.symbol}</button>
                      </td>
                      <td>{pct(r.score)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {!!d.skipped.length && <p>缺少数据 · {d.skipped.join(' ')}</p>}
            </Card>
            <Card>
              <b>因子检验</b>
              <table>
                <thead>
                  <tr>
                    <th>特征</th>
                    <th>增益占比</th>
                    <th>Rank IC</th>
                  </tr>
                </thead>
                <tbody>
                  {d.factors.map((r) => (
                    <tr key={r.name}>
                      <td>{r.name}</td>
                      <td>{pct(r.weight)}</td>
                      <td>{fmt(r.ic)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <p>
                训练　{d.dates.train.join(' 至 ')}
                <br />
                验证　{d.dates.valid.join(' 至 ')}
                <br />
                测试　{d.dates.test.join(' 至 ')}
              </p>
            </Card>
          </div>
        </>
      )}
      <p>
        按日期分段，间隔一个预测周期。验证集用于早停，测试集按日计算预测与实际收益的秩相关均值。标签为收盘到收盘的收益，未扣费用。自选样本和复权数据可能含幸存者偏差及前视偏差。排名仅供研究。
      </p>
    </>
  )
}
