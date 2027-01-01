import { useEffect, useState } from 'react'
import {
  ArrowUpRight,
  CheckCircle2,
  ChevronRight,
  Download,
  Play,
  SlidersHorizontal,
  Undo2,
} from 'lucide-react'
import {
  describe,
  fmt,
  historyTitle,
  rpc,
  versionLabel,
  when,
  type Center,
  type History,
  type Info,
  type Legacy,
  type Mode,
  type Pool,
  type State,
  type Target,
} from './studio'
import { messageOf } from '../platform/command'

type Props = {
  info: Info
  logs: boolean
  active: boolean
  jump: (symbol: string, day: string, pool: Pool) => void
  train: () => void
  reload: () => void
  lab: (model: Target) => void
}
const humanState = (state: string) =>
  (
    ({
      passed: '通过对照',
      few: '独立样本不足',
      review: '暂未改善',
      changed: '训练时样本变更',
    }) as Record<string, string>
  )[state] || state

export default function LearningCenter({ info, logs, active, jump, train, reload, lab }: Props) {
  const [model, set] = useState<Center>(),
    [error, fail] = useState(''),
    [source, select] = useState(''),
    [archive, read] = useState<Legacy[]>([]),
    [text, search] = useState('')
  const [switching, working] = useState(false)
  const [offset, page] = useState(0)
  const [recent, show] = useState<{ rows: History[]; count: number }>()
  const [copying, writing] = useState(false)
  const [copy, saved] = useState('')
  const s = info.state
  useEffect(() => {
    if (!logs || source || !active || !model) return
    let cancelled = false
    if (!offset && !text.trim()) {
      show({ rows: model.history, count: model.events })
      return
    }
    show(undefined)
    const timer = window.setTimeout(
      () =>
        rpc<{ rows: History[]; count: number }>('records', { text, offset })
          .then((v) => {
            if (!cancelled) show(v)
          })
          .catch((e) => {
            if (!cancelled) fail(messageOf(e))
          }),
      100,
    )
    return () => {
      cancelled = true
      window.clearTimeout(timer)
    }
  }, [active, model, logs, source, text, offset])
  async function backup() {
    writing(true)
    saved('')
    fail('')
    try {
      const v = await rpc<{ name: string; count: number }>('backup')
      saved('已备份到「下载」 · ' + v.name + ' · 含 ' + v.count + ' 次修改、旧归档与偏好版本')
    } catch (e) {
      fail(messageOf(e))
    } finally {
      writing(false)
    }
  }
  useEffect(() => {
    if (!active) return
    let cancelled = false
    rpc<Center>('center')
      .then((v) => {
        if (!cancelled) set(v)
      })
      .catch((e) => fail(messageOf(e)))
    return () => {
      cancelled = true
    }
  }, [active, info])
  useEffect(() => {
    if (!logs || !source || !active) return
    let cancelled = false
    const t = setTimeout(
      () =>
        rpc<Legacy[]>('history', { source: source === '*' ? '' : source, text })
          .then((res) => {
            if (!cancelled) read(res)
          })
          .catch((e) => fail(messageOf(e))),
      90,
    )
    return () => {
      cancelled = true
      clearTimeout(t)
    }
  }, [active, source, text, logs])
  async function change(mode: Mode | boolean) {
    working(true)
    fail('')
    try {
      if (typeof mode === 'boolean') await rpc<State>('auto', { on: mode })
      else await rpc<State>('switch', { mode })
      reload()
    } catch (e) {
      fail(messageOf(e))
    } finally {
      working(false)
    }
  }
  const oldCount = Object.values(model?.legacy || {}).reduce((x, y) => x + y, 0)
  if (!model) return <div className="empty">{error || '读取反馈与训练记录…'}</div>
  if (logs)
    return (
      <div className="v7-scroll">
        <div className="v7-inner">
          <div className="v7-title">
            <div>
              <h2>标注记录</h2>
              <small>本机保存 · 修改和撤销均保留原始记录</small>
            </div>
            <input
              type="search"
              aria-label="查询标注"
              placeholder="代码、日期或标签"
              value={text}
              onChange={(e) => {
                page(0)
                search(e.target.value)
              }}
            />
            <select
              value={source}
              aria-label="标注来源"
              onChange={(e) => {
                page(0)
                select(e.target.value)
              }}
            >
              <option value="">全部修改 · {model.events}</option>
              <option value="*">全部旧归档 · {oldCount}</option>
              {Object.entries(model.legacy).map(([k, n]) => (
                <option value={k} key={k}>
                  {k} · {n}
                </option>
              ))}
            </select>
            <button
              className="v7-ghost"
              onClick={() => void backup()}
              disabled={copying}
              title="将全部标注、旧归档和偏好版本保存为独立的 SQLite 文件"
            >
              <Download size={15} />
              {copying ? '正在备份…' : '备份到下载'}
            </button>
          </div>
          {error && <div className="v7-error">{error}</div>}
          {copy && (
            <p className="v7-copy" role="status">
              {copy}
            </p>
          )}
          {source ? (
            <>
              <p className="v7-copy">
                已保留旧记录的来源、时间和原值。打开原行情后可重新复核。未评分、默认分和跳过的卡片均不自动转成训练目标。
              </p>
              {!archive.length && <div className="v7-blank">没有符合条件的旧标注</div>}
              <div className="v7-records">
                {archive.map((a) => {
                  const pool: Pool =
                    info.catalog.fixed?.days.includes(a.day) &&
                    info.catalog.fixed?.symbols?.includes(a.symbol)
                      ? 'fixed'
                      : 'market'
                  const ok = info.catalog[pool]?.days.includes(a.day) && !!a.symbol
                  return (
                    <button
                      key={a.ref + a.source}
                      disabled={!ok}
                      onClick={() => jump(a.symbol, a.day, pool)}
                    >
                      <b>{a.symbol || '—'}</b>
                      <time>{a.day || '未注明'}</time>
                      <em>{a.source}</em>
                      <span title={a.summary}>{a.summary}</span>
                      {ok && <ChevronRight size={15} />}
                    </button>
                  )
                })}
              </div>
            </>
          ) : (
            <>
              <p className="v7-copy">
                {model.reviewed} 张有记录，{model.blind} 张独立判断，{model.post}{' '}
                张已看过后续。旧版归档共 {oldCount} 条。
              </p>
              {!model.history.length && (
                <div className="v7-blank">
                  还没有新的判断。去「每日学习」选一个标签，或{' '}
                  <button onClick={() => select('*')}>查看旧归档</button>
                </div>
              )}
              {model.events > 0 &&
                recent &&
                (!recent.count ? (
                  <div className="v7-blank">没有符合条件的修改</div>
                ) : (
                  <div className="v7-records-pages">
                    <span>
                      第 {offset + 1}–{offset + recent.rows.length} 条 · 共 {recent.count} 次修改
                    </span>
                    {recent.count > 100 && (
                      <>
                        <button disabled={!offset} onClick={() => page(offset - 100)}>
                          上一页
                        </button>
                        <button
                          disabled={offset + 100 >= recent.count}
                          onClick={() => page(offset + 100)}
                        >
                          下一页
                        </button>
                      </>
                    )}
                  </div>
                ))}
              <div className="v7-records">
                {recent?.rows.map((r) => (
                  <button key={r.id} onClick={() => jump(r.symbol, r.day, r.pool)}>
                    <b>{r.symbol}</b>
                    <time>{r.day}</time>
                    <em>{r.undo ? '撤销' : r.seen ? '事后' : historyTitle(r.pool)}</em>
                    <span title={describe(r.doc)}>{describe(r.doc)}</span>
                    <small>{when(r.stamp)}</small>
                    <ChevronRight size={15} />
                  </button>
                ))}
              </div>
            </>
          )}
        </div>
      </div>
    )
  return (
    <div className="v7-scroll">
      <div className="v7-inner">
        <div className="v7-title">
          <div>
            <h2>模型中心</h2>
            <small>两款冻结模型 · 本机偏好训练 · 可回退</small>
          </div>
          <button
            className="v7-ghost"
            onClick={() => void change('base')}
            disabled={switching || s.mode === 'base'}
          >
            <Undo2 size={15} />
            只看原版
          </button>
          <button
            className="primary"
            onClick={train}
            disabled={!!info.progress.running || !Object.keys(s.examples).length}
          >
            <Play size={14} />
            训练候选版
          </button>
        </div>
        {error && <div className="v7-error">{error}</div>}
        <div className="v7-models">
          {(['1.8', '1.9'] as const).map((v, i) => (
            <section key={v}>
              <div>
                <em>V{v}</em>
                <b>{i ? '形态与下沿双评分' : '方向与反弹判断'}</b>
                <button onClick={() => lab(v)}>
                  去回测
                  <ArrowUpRight size={15} />
                </button>
              </div>
              <p>
                {i
                  ? '使用确认后的 V0 双线。形态和下沿分别打分，原始提示要求双分至少 70 且收盘低于中线。'
                  : '使用上行与下行分别训练的 V1 模型。保留 V1 决策中线，并由 V0 复核结构和方向。'}
              </p>
              <small>原 100 股复现 · 2026 年 6–12 月 · {i ? '90' : '71'} 轮首次提示</small>
            </section>
          ))}
        </div>
        <section className="v7-box">
          <div className="v7-box-title">
            <b>
              <SlidersHorizontal size={17} />
              个人偏好 · {versionLabel(s.mode)}
            </b>
            {s.mode !== 'live' && (
              <button className="v7-ghost" disabled={switching} onClick={() => void change('live')}>
                恢复即时学习
              </button>
            )}
            <label>
              <input type="checkbox" checked={s.auto} onChange={(e) => void change(e.target.checked)} />
              每累计 10 条变更自动训练候选版
            </label>
          </div>
          <div className="v7-counters">
            {[
              ['已复核', model.reviewed],
              ['参与偏好学习', s.total],
              ['待批量验证', s.pending],
              ['已揭晓后续', model.post],
            ].map(([k, n]) => (
              <div key={k}>
                <small>{k}</small>
                <strong>{n}</strong>
              </div>
            ))}
          </div>
          <p>
            点标签后，相似图的个人偏好分立即更新。形态和位置分开学，保留和剔除只调整复核顺序。无通道时的补评分单独学习，用于找漏判。原始提示和回测保留冻结分数。看过后续的改动只用于复盘和走势学习。
          </p>
          {Object.keys(s.examples).length ? (
            <div className="v7-skills">
              {Object.entries(s.examples).map(([skill, n]) => (
                <span key={skill}>
                  {skill} <strong>{n}</strong>
                </span>
              ))}
            </div>
          ) : (
            <small>还没有有效训练样本。可从每日学习开始，先选标签，不必逐张打分。</small>
          )}
        </section>
        <section className="v7-box">
          <div className="v7-box-title">
            <b>
              <CheckCircle2 size={16} />
              版本与验证
            </b>
            <small>可用版本需主动启用</small>
          </div>
          <p>
            留出较新的判断，训练集排除这些股票。表内显示各项偏好修正值的平均绝对误差，越低越好。改分按分数计算，定性标签按方向计算。至少需
            8 张不同的留出卡。启用后，未验证的项目保留原始评分。
          </p>
          {!model.versions.length && (
            <div className="v7-blank">候选版尚未训练 · 样本不足时会明确标记</div>
          )}
          {model.versions.map((v) => (
            <details className="v7-release" key={v.id}>
              <summary>
                偏好版 #{v.id}{' '}
                <small>
                  {when(v.stamp)} · {v.count} 条 · {v.origin === 'manual' ? '手动' : '自动'}
                </small>
                <span>
                  {humanState(v.state)}
                  {s.mode === v.id ? ' · 当前' : ''}
                </span>
              </summary>
              <div className="v7-metrics">
                <b>能力</b>
                <b>可用</b>
                <b>验证</b>
                <b>原始</b>
                <b>即时</b>
                <b>候选</b>
                {Object.entries(v.report).map(([k, r]) => (
                  <div key={k}>
                    <span>{k}</span>
                    <span>{r.n}</span>
                    <span>{r.tested}</span>
                    {r.tested ? (
                      <>
                        <span>{fmt(r.baseline, 3)}</span>
                        <span>{fmt(r.online, 3)}</span>
                        <span>{fmt(r.loss, 3)}</span>
                      </>
                    ) : (
                      <small>{r.reason}</small>
                    )}
                  </div>
                ))}
              </div>
              {Object.entries(v.report).map(([k, r]) =>
                r.examples?.length ? (
                  <details className="v7-checks" key={k}>
                    <summary>
                      {k} · 留出 {r.tested} 张　改善 {r.improved}　变差 {r.worse} <small>查看样例</small>
                    </summary>
                    <p>
                      训练 {r.trained} 张，{r.cut} 起留出 {r.issuers}{' '}
                      组股票。下面列出相对原版改善最少和最多的样例，点击回到对应股票日。
                    </p>
                    <div className="v7-pairs">
                      <b>股票</b>
                      <b>日期</b>
                      <b>原始误差</b>
                      <b>即时误差</b>
                      <b>候选误差</b>
                    </div>
                    {r.examples.map((e) => (
                      <button
                        className="v7-pairs"
                        key={e.id}
                        onClick={() => jump(e.symbol, e.day, e.pool)}
                      >
                        <b>{e.symbol}</b>
                        <span>{e.day}</span>
                        <span>{fmt(e.base, 3)}</span>
                        <span>{fmt(e.online, 3)}</span>
                        <span
                          className={e.candidate < e.base ? 'up' : e.candidate > e.base ? 'down' : ''}
                        >
                          {fmt(e.candidate, 3)}
                        </span>
                      </button>
                    ))}
                  </details>
                ) : null,
              )}
              {v.digest && (
                <small className="v7-manifest" title={v.digest}>
                  训练清单　{v.digest.slice(0, 12)}
                </small>
              )}
              <button
                disabled={v.state !== 'passed' || switching || s.mode === v.id}
                onClick={() => void change(v.id)}
                className="v7-ghost"
              >
                启用该版
              </button>
            </details>
          ))}
        </section>
        <section className="v7-box">
          <b>信号字典</b>
          {Object.entries(info.catalog).map(([k, c]) => (
            <p key={k}>
              {historyTitle(k as Pool)}　{c.days[0]} 至 {c.days.at(-1)}　·　{c.rows.toLocaleString()}{' '}
              条　·　{c.priceAdjustment === 'asof_raw' ? '原始日线，按当时已知事件调整' : '供应商全复权'}
              　·　行情指纹 {c.revision.slice(0, 10)}
            </p>
          ))}
          <small>
            模型使用过 2026
            年的标注，历史回放不代表独立样本外表现。动态市场按当时已有的名录筛选，身份不明的代码不参与。公司行动用业务处理日和生效日中较晚者近似可知时间，早期退市映射可能不全。
            {info.catalog.market?.quarantined
              ? '已隔离连续五日行情重复的 ' +
                info.catalog.market.quarantined.toLocaleString() +
                ' 条记录。'
              : ''}
          </small>
        </section>
      </div>
    </div>
  )
}
