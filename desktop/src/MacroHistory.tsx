import { useState } from 'react'
import { probability } from './macroShared'

type Fit = {
  n: number
  first: string
  last: string
  recessionN: number
  episodes: number
  brier: number
  baseline: number
  auc: number | null
  missed: number
  falseAlarms: number
}
type Estimate = { p: number; base: number; period: string; target: string; n?: number; label?: string }
type Confirmation = {
  n: number
  confirmed: number
  abstained: number
  recessionN: number
  hit: number
  missed: number
  skipped: number
  falseAlarms: number
}
export type Audit = {
  history: { cut: string; truth?: number | null; cycle?: Estimate; curve?: Estimate }[]
  embargo: number
  activity: Fit | null
  forecast: Fit | null
  confirmation?: Confirmation | null
}

function Validation({ label, result: v }: { label: string; result: Fit | null }) {
  return (
    <div>
      <div className="rs-row">
        <b>{label}</b>
        {v && (
          <small className="rs-end">
            {v.first.slice(0, 7)} 至 {v.last.slice(0, 7)}
          </small>
        )}
      </div>
      {!v ? (
        <p>尚无越过隔离期的可评估月份。</p>
      ) : (
        <>
          <div className="mc-audit-numbers">
            <div>
              <small>模型误差</small>
              <strong>{v.brier.toFixed(4)}</strong>
            </div>
            <div>
              <small>基准误差</small>
              <strong>{v.baseline.toFixed(4)}</strong>
            </div>
            <div>
              <small>区分度 AUC</small>
              <strong>{v.auc?.toFixed(3) || '—'}</strong>
            </div>
          </div>
          <p>
            {v.n} 个目标月，含 {v.episodes} 轮衰退的 {v.recessionN} 个月。原始概率按 50% 切分，漏报{' '}
            {v.missed} 个月，误报 {v.falseAlarms} 个月。
          </p>
          {v.brier >= v.baseline && (
            <small className="mc-caution">误差未低于基准，避免单独据此作判断。</small>
          )}
        </>
      )}
    </div>
  )
}

function ConfirmationAudit({ result: v }: { result: Confirmation }) {
  const coverage = v.n ? ((100 * v.confirmed) / v.n).toFixed(1) + '%' : '—'
  return (
    <section className="mc-confirm" aria-label="最终方向确认检验">
      <div className="rs-row">
        <b>最终方向确认</b>
        <small>加入持续性、广度与逐项剔除检验</small>
        <strong className="rs-end">覆盖 {coverage}</strong>
      </div>
      <div className="mc-coverage" aria-hidden="true">
        <span style={{ width: coverage }} />
      </div>
      <p>
        {v.n} 个已知结果的目标月中，{v.confirmed} 个月确认方向，{v.abstained} 个月暂缓判断。
      </p>
      {!!v.recessionN && (
        <p>
          {v.recessionN} 个实际衰退月中，{v.hit} 个月确认收缩，{v.skipped} 个月暂缓判断，{v.missed}{' '}
          个月误判为扩张。 其余月份中，{v.falseAlarms} 个月误判为收缩。
        </p>
      )}
    </section>
  )
}

export function MacroHistory({
  audit,
  replay,
  maxDate,
}: {
  audit: Audit
  replay: (date: string) => void
  maxDate: string
}) {
  const [span, change] = useState(0)
  const [mode, switchMode] = useState<'cycle' | 'curve'>('cycle')
  const [point, select] = useState<number>()
  const rows = span ? audit.history.slice(-span) : audit.history
  if (rows.length === 0) return <p>所选日期尚无完整月末回放点。</p>
  const count = rows.length
  const at = Math.min(count - 1, point ?? count - 1)
  const step = 1000 / count
  const x = (i: number) => (i + 0.5) * step
  const y = (p: number) => 148 - 139 * p
  const path = rows
    .map((r, i) => {
      const item = r[mode]
      if (!item) return ''
      return (i > 0 && rows[i - 1][mode] ? 'L' : 'M') + x(i) + ',' + y(item.p)
    })
    .join(' ')
  const row = rows[at],
    reading = row[mode]
  const choose = (v: number) => select(Math.min(count - 1, Math.max(0, v)))
  return (
    <section aria-label="逐月历史检验" className="mc-history">
      <div className="rs-row">
        <b>逐月回放</b>
        <select
          aria-label="回放模型"
          value={mode}
          onChange={(e) => switchMode(e.target.value === 'curve' ? 'curve' : 'cycle')}
        >
          <option value="cycle">同期收缩概率</option>
          <option value="curve">利差观测月后第 12 个月</option>
        </select>
        <small className="mc-band">
          <i />
          事后衰退月份
        </small>
        <select
          className="rs-end"
          value={span}
          aria-label="回放跨度"
          onChange={(e) => {
            change(+e.target.value)
            select(undefined)
          }}
        >
          <option value="60">近 5 年</option>
          <option value="120">近 10 年</option>
          <option value="0">完整样本</option>
        </select>
      </div>
      <div className="mc-chart">
        <span>100%</span>
        <span>50%</span>
        <span>0%</span>
        <svg
          viewBox="0 0 1000 156"
          preserveAspectRatio="none"
          role="slider"
          tabIndex={0}
          aria-label="选择月末回放时点"
          aria-valuemin={0}
          aria-valuemax={count - 1}
          aria-valuenow={at}
          aria-valuetext={row.cut + ' ' + probability(reading?.p)}
          onPointerMove={(e) => {
            const r = e.currentTarget.getBoundingClientRect()
            choose(Math.floor(((e.clientX - r.left) / r.width) * count))
          }}
          onClick={(e) => {
            const r = e.currentTarget.getBoundingClientRect()
            choose(Math.floor(((e.clientX - r.left) / r.width) * count))
          }}
          onKeyDown={(e) => {
            const moves: Record<string, number> = {
              Home: 0,
              End: count - 1,
              ArrowLeft: at - 1,
              ArrowRight: at + 1,
            }
            if (e.key in moves) {
              e.preventDefault()
              choose(moves[e.key])
            }
            if (e.key === 'Enter' && row.cut <= maxDate) replay(row.cut)
          }}
        >
          {rows.map((r, i) =>
            r.truth === 1 ? (
              <rect
                key={r.cut}
                x={i * step}
                width={step + 0.2}
                y="8"
                height="141"
                fill="currentColor"
                opacity=".12"
              />
            ) : null,
          )}
          {[0, 0.5, 1].map((v) => (
            <line
              key={v}
              y1={y(v)}
              y2={y(v)}
              x1="0"
              x2="1000"
              stroke="var(--edge)"
              strokeDasharray={v === 0.5 ? '4 4' : undefined}
            />
          ))}
          <path
            d={path}
            fill="none"
            stroke="var(--app-accent)"
            strokeWidth="1.8"
            vectorEffect="non-scaling-stroke"
          />
          <line x1={x(at)} x2={x(at)} y1="8" y2="149" stroke="var(--app-text)" strokeDasharray="3 3" />
          {reading && <circle cx={x(at)} cy={y(reading.p)} r="3.2" fill="var(--app-accent)" />}
        </svg>
      </div>
      <div className="mc-axis">
        {Array.from({ length: Math.min(6, count) }, (_, i) => (
          <small key={i}>
            {rows[Math.round((i * (count - 1)) / Math.max(1, Math.min(5, count - 1)))].cut.slice(0, 7)}
          </small>
        ))}
      </div>
      <div className="rs-row mc-cursor">
        <span>月末 {row.cut}</span>
        <strong>{probability(reading?.p)}</strong>
        <small>
          {reading
            ? '目标 ' +
              reading.target.slice(0, 7) +
              (mode === 'cycle'
                ? ' · ' + reading.n + ' 项输入' + (reading.label ? ' · ' + reading.label : '')
                : '')
            : '该时点样本不足'}
        </small>
        <button className="rs-end" disabled={row.cut > maxDate} onClick={() => replay(row.cut)}>
          回放此月
        </button>
      </div>
      <p>
        横轴是当时的决策日，曲线按各月末可见的版本重新估计。灰带按实际发生月展示已越过隔离期的事后标签。缺值断开。
      </p>
      <div className="mc-audit">
        <Validation label="同期概率" result={audit.activity} />
        <Validation label="期限利差" result={audit.forecast} />
      </div>
      {audit.confirmation && <ConfirmationAudit result={audit.confirmation} />}
      <p>
        Brier 误差越低越好，基准为当时训练样本中的收缩月占比。相同目标月只取首次估计。标签隔离{' '}
        {audit.embargo} 个月。衰退轮次少，月度样本相互关联，回放结果无法保证未来表现。
      </p>
    </section>
  )
}
