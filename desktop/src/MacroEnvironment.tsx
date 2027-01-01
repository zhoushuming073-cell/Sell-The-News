import { lazy, Suspense, useEffect, useRef, useState } from 'react'
import { RefreshCw } from 'lucide-react'
import { api } from './researchShared'
import { Loading } from './Loading'
import { macroTime, type MacroProgress } from './macroShared'
import type { Report, Props } from './macroReport'
import { PriceTape } from './MacroPrices'
import {
  Verdict,
  Evidence,
  SurprisePanel,
  Scenarios,
  Sources,
  Priorities,
  Method,
} from './MacroEvidence'
import { MacroHistory } from './MacroHistory'
import './macro-environment.css'

const Markets = lazy(() => import('./MacroMarkets'))
const Earnings = lazy(() => import('./MacroEarnings'))
const sections = ['环境判断', '重点监测', '市场与行业', '盈利与估值']
const etToday = () => macroTime(Date.now() / 1000).slice(0, 10)
const yesterday = () =>
  new Date(Date.parse(etToday() + 'T00:00:00Z') - 86400000).toISOString().slice(0, 10)
type Waiting = { pending: true; progress?: MacroProgress }

export default function MacroEnvironment({
  filters,
  progress,
  stamp,
  revision,
  snapshots,
  climate,
  choose,
  catalog,
}: Props) {
  const { asof, draft, topic, update } = filters
  const [area, show] = useState(0)
  const [attempt, reload] = useState(0)
  const [queued, queue] = useState(false)
  const [result, set] = useState<{ key: string; data?: Report; waiting?: Waiting; error?: string }>()
  const [warning, warn] = useState('')
  const top = useRef<HTMLDivElement>(null)
  const seq = useRef(0)
  const liveStamp = asof ? 0 : stamp
  const surveyStamp = asof ? 0 : revision
  useEffect(() => {
    const id = ++seq.current
    let timer: number
    async function read() {
      try {
        const data = await api<Report | Waiting>('macro_lab', { section: 'environment', asof })
        if (seq.current !== id) return
        if (data.pending) {
          set((prev) => ({ key: asof, waiting: data, data: prev?.key === asof ? prev.data : undefined }))
        } else {
          set({ key: asof, data })
        }
        if (data.pending || (!asof && data.head.partial && !data.head.coverage))
          timer = window.setTimeout(read, 8000)
        else if (!asof) timer = window.setTimeout(read, 300000)
      } catch (e) {
        if (seq.current === id) {
          set((prev) => ({
            key: asof,
            error: String(e),
            data: prev?.key === asof ? prev.data : undefined,
          }))
          if (!asof) timer = window.setTimeout(read, 30000)
        }
      }
    }
    void read()
    return () => {
      seq.current++
      clearTimeout(timer)
    }
  }, [asof, surveyStamp, attempt])
  useEffect(() => {
    if (!queued) return
    if (progress?.running) {
      queue(false)
      return
    }
    const t = window.setTimeout(() => {
      queue(false)
      reload((n) => n + 1)
    }, 12000)
    return () => clearTimeout(t)
  }, [queued, progress?.running])
  const current = result?.key === asof ? result : undefined
  const d = current?.data
  const head = d?.head ?? (!asof && climate?.live ? climate : undefined)
  const state = progress || current?.waiting?.progress
  const running = !!state?.running
  const retryNotice =
    state?.outage && state.retryAt
      ? (state.rateLimited ? 'FRED 限流' : 'FRED 连接中断') +
        ' · 美东 ' +
        macroTime(state.retryAt).slice(5) +
        ' 后自动重试'
      : ''
  async function refresh() {
    warn('')
    queue(true)
    try {
      await api('macro_lab', { section: 'environment', refresh: true })
      reload((n) => n + 1)
    } catch (e) {
      queue(false)
      warn(String(e))
    }
  }
  function changeDate(date: string) {
    if (date && (date < '2005-01-01' || date > yesterday())) {
      warn('请选择 2005 年 1 月 1 日至美东昨日之间的日期。')
      return
    }
    warn('')
    update({ asof: date, draft: date })
    top.current?.scrollIntoView({ block: 'start' })
  }
  const title = running ? '归档 ' + state?.done + '/' + state?.total : queued ? '已请求核对' : '核对更新'
  return (
    <div className="mx-panel mc" ref={top}>
      <div className="mc-toolbar">
        <div role="group" aria-label="宏观环境视图">
          {sections.map((s, i) => (
            <button key={s} aria-pressed={area === i} onClick={() => show(i)}>
              {s}
            </button>
          ))}
        </div>
        <form
          onSubmit={(e) => {
            e.preventDefault()
            if (draft) changeDate(draft)
          }}
        >
          <input
            aria-label="宏观回放日期"
            type="date"
            min="2005-01-01"
            max={yesterday()}
            value={draft}
            onChange={(ev) => update({ draft: ev.target.value })}
          />
          <button type="submit" disabled={!draft || draft === asof}>
            日终回放
          </button>
          {asof ? (
            <button type="button" onClick={() => changeDate('')}>
              返回最新
            </button>
          ) : (
            <button type="button" disabled={queued || running} onClick={() => void refresh()}>
              <RefreshCw size={13} />
              {title}
            </button>
          )}
        </form>
      </div>
      {warning && <p className="rs-error">{warning}</p>}
      {asof && (
        <p className="mc-replay">
          历史回放　{asof} 美东日终 · 全复权行情仅作事后描述，未归档的来源留空。
        </p>
      )}
      {area === 2 ? (
        <Suspense fallback={<Loading label="读取市场与行业" variant="page" />}>
          <Markets asof={asof} stamp={liveStamp} />
        </Suspense>
      ) : area === 3 ? (
        <Suspense fallback={<Loading label="读取企业样本" variant="cards" />}>
          <Earnings asof={asof} onChange={() => reload((x) => x + 1)} />
        </Suspense>
      ) : (
        <>
          {(!asof || d) && (
            <PriceTape key={'tape:' + asof} report={d} snapshots={snapshots} choose={choose}>
              {head ? (
                <>
                  <small>
                    {asof ? '仅使用当日已知版本' : '模型快照 · ' + macroTime(head.at) + ' 美东'}
                  </small>
                  <small>
                    {head.coverage} / {head.total} 条版本有效
                  </small>
                  {head.stale && (
                    <small>{head.partial ? '建档中 · 部分数据' : '快照过期或关键版本待核实'}</small>
                  )}
                  {!asof && (!!state?.error || state?.interrupted) && (
                    <small>{retryNotice || '上次同步未完成 · 使用已存档快照'}</small>
                  )}
                </>
              ) : (
                <small>市场观测 · 美东时间</small>
              )}
            </PriceTape>
          )}
          {area === 0 && head && <Verdict head={head} d={d} />}
          {current?.error ? (
            <p className="rs-error" role="alert">
              {current.error} {d && ' · 保留上次快照'}{' '}
              <button onClick={() => reload((n) => n + 1)}>重试</button>
            </p>
          ) : current?.waiting ? (
            <p role="status">
              {state?.error
                ? retryNotice || '请检查 FRED 设置及网络连接，采集服务会自动重试。'
                : d
                  ? '正在更新版本档案 · 暂示上次快照'
                  : '首次建立宏观版本档案，完成后自动显示。'}
            </p>
          ) : (
            !d && (
              <Loading
                label={asof ? '核对当日可见的历史版本' : '读取宏观模型与指标依据'}
                variant={head ? 'rows' : 'cards'}
              />
            )
          )}
          {d && (
            <>
              {area === 1 ? (
                <Priorities
                  key={'priorities:' + asof}
                  d={d}
                  go={(k) => {
                    if (k === 'earnings') show(3)
                    else if (k === 'markets') show(2)
                    else {
                      update({ topic: k })
                      show(0)
                    }
                    top.current?.scrollIntoView({ block: 'start' })
                  }}
                />
              ) : (
                <>
                  <Evidence d={d} topic={topic} choose={choose} select={(topic) => update({ topic })} />
                  {d.surprises && <SurprisePanel s={d.surprises} />}
                  <Scenarios d={d} />
                  <MacroHistory audit={d.audit} replay={changeDate} maxDate={yesterday()} />
                  <Method d={d} />
                </>
              )}
              <Sources d={d} catalog={catalog} />
            </>
          )}
        </>
      )}
    </div>
  )
}
