import { useEffect, useRef, useState } from 'react'
import { ChevronLeft, ChevronRight, Info as Notice, List, RotateCcw } from 'lucide-react'
import { messageOf } from '../platform/command'
import ChannelChart from './ChannelChart'
import Feedback, { Scores } from './Feedback'
import {
  describe,
  diff,
  fmt,
  rpc,
  sides,
  versionLabel,
  type Full,
  type Edits,
  type Pool,
  type Saved,
  type Tags,
  type State,
} from './studio'

type Props = {
  active: boolean
  pool: Pool
  day: string
  symbol: string
  red: boolean
  ma?: number[]
  daily: boolean
  tags: Tags
  blindStart: boolean
  fromReport?: boolean
  differentSnapshot?: boolean
  previous: boolean
  more: boolean
  position: number
  total: number
  canReveal: boolean
  change: (delta: number, saved?: boolean) => void
  cut: (day: string) => void
  nextDay: (dir: number) => void
  updated: (state: State, done: boolean) => void
  create: (tags: Tags) => void
  jump: (symbol: string) => void
  showList: () => void
  lock: (busy: boolean) => void
}

export default function StudyCard(props: Props) {
  const {
    pool,
    day,
    symbol,
    active,
    daily,
    red,
    canReveal,
    more,
    previous,
    position,
    total,
    change,
    cut,
    updated,
    lock,
  } = props
  const [card, fill] = useState<Full>(),
    [error, fail] = useState(''),
    [saveError, warn] = useState(''),
    [pending, wait] = useState(0)
  const [feedback, reply] = useState<Saved>(),
    [edits, setEdits] = useState<Edits>({}),
    [loading, load] = useState(false)
  const [audit, see] = useState(false)
  const [horizon, project] = useState(10)
  const [railMode, display] = useState<'v0' | 'v18' | 'manual' | 'bare' | 'legacy'>('v0')
  const key = { pool, day, symbol, fromReport: props.fromReport }
  const queue = useRef(Promise.resolve(true)),
    draft = useRef<Edits>({}),
    last = useRef<Full | undefined>(undefined),
    current = useRef(0),
    round = useRef(0),
    alive = useRef(true),
    advancing = useRef(false)
  const busy = !!pending || loading
  const show = async (blind: boolean, reveal = false) => {
    const id = ++round.current
    load(true)
    fail('')
    reply(undefined)
    try {
      const data = await rpc<Full>(reveal ? 'reveal' : 'card', { ...key, blind })
      if (id !== round.current || !alive.current) return
      last.current = data
      project(data.future.length)
      fill(data)
      draft.current = data.review.doc
      setEdits(draft.current)
      queue.current = Promise.resolve(true)
      warn('')
    } catch (e) {
      if (id === round.current) fail(messageOf(e))
    } finally {
      if (id === round.current) load(false)
    }
  }
  useEffect(() => {
    alive.current = true
    void show(props.blindStart)
    return () => {
      alive.current = false
      round.current++
    }
  }, [pool, symbol, day])

  const send = (doc: Edits, undo = false) => {
    if (last.current?.review.readOnly || !last.current?.bars.length) return Promise.resolve(false)
    const revision = ++current.current
    draft.current = doc
    setEdits(doc)
    warn('')
    wait((n) => n + 1)
    lock(true)
    const request = crypto.randomUUID()
    const job = async () => {
      const base = last.current
      if (!base) return false
      try {
        const result = await rpc<Saved>(undo ? 'undo' : 'save', {
          ...key,
          request,
          blind: !base.model,
          stamp: base.stamp,
          doc,
          rev: base.review.id,
        })
        const value = { ...base, review: result.review, personal: result.personal }
        last.current = value
        if (alive.current) {
          fill(value)
          if (revision === current.current) {
            draft.current = result.review.doc
            setEdits(result.review.doc)
            reply(result)
            warn('')
            updated(result.state, Object.keys(result.review.doc).length > 0)
          }
        }
        return true
      } catch (e) {
        if (alive.current && revision === current.current) {
          warn(messageOf(e))
          draft.current = last.current?.review.doc || {}
          setEdits(draft.current)
        }
        return false
      } finally {
        if (alive.current) wait((n) => Math.max(n - 1, 0))
        if (revision === current.current) lock(false)
      }
    }
    queue.current = queue.current.then(job, job)
    return queue.current
  }
  function patch(v: Partial<Edits>) {
    if (!card?.bars.length) return
    void send({ ...draft.current, ...v })
  }
  async function afterSave(action: () => void | Promise<void>) {
    if (loading || saveError || !card || advancing.current) return
    advancing.current = true
    try {
      // A click can blur a score field and enqueue a write just before this event.
      const focus = document.activeElement
      if (focus instanceof HTMLElement && focus.matches('.v7-feedback input,.v7-feedback textarea'))
        focus.blur()
      let lastSave
      do {
        lastSave = queue.current
        if (!(await lastSave) || !alive.current) return
      } while (lastSave !== queue.current)
      await action()
    } finally {
      advancing.current = false
    }
  }
  async function advance(which?: Edits['decision']) {
    await afterSave(async () => {
      if (which || !Object.keys(draft.current).length) {
        if (!(await send({ ...draft.current, decision: which || 'skip' }))) return
      }
      if ((await queue.current) && alive.current) change(1, true)
    })
  }
  async function reveal() {
    if (!card || (!canReveal && !card.future.length)) return
    await afterSave(async () => {
      if (!card.future.length && !card.review.report && !Object.keys(draft.current).length) {
        fail('先选择一个标签、填写判断或点「跳过」，再揭晓后续。')
        return
      }
      await show(false, !card.future.length)
    })
  }
  function undo() {
    if (card?.review.canUndo && !busy) void send(draft.current, true)
  }
  useEffect(() => {
    if (!active) return
    const keydown = (event: KeyboardEvent) => {
      if (
        !event.isComposing &&
        !event.defaultPrevented &&
        (event.metaKey || event.ctrlKey) &&
        event.key.toLowerCase() === 's' &&
        event.target instanceof HTMLElement &&
        event.target.matches('.v7-feedback input,.v7-feedback textarea, .cc-edits input')
      ) {
        event.preventDefault()
        event.target.blur()
        return
      }
      if (
        event.isComposing ||
        event.defaultPrevented ||
        document.querySelector('.veil,[aria-modal="true"]') ||
        (event.target as HTMLElement)?.closest('input,textarea,select,[contenteditable=true]')
      )
        return
      const k = event.key.toLowerCase()
      if (event.metaKey || event.ctrlKey) {
        if (k === 'z') {
          event.preventDefault()
          undo()
        }
        if (k === 's') {
          event.preventDefault()
          if (card) void send(draft.current)
        }
        return
      }
      if (loading || event.altKey || event.shiftKey) return
      if (busy && k.startsWith('arrow')) return
      if (k === 'arrowleft' && previous) change(-1)
      else if (k === 'arrowright' && more) change(1)
      else if (k === 'arrowup' || k === 'arrowdown') props.nextDay(k === 'arrowup' ? -1 : 1)
      else if (k === 'k' || k === 'x') {
        if (!event.repeat) void advance(k === 'k' ? 'keep' : 'reject')
      } else if (k === 'enter') {
        if (!event.repeat) void advance()
      } else if (k === ' ') {
        if (!event.repeat) void reveal()
      } else return
      event.preventDefault()
    }
    window.addEventListener('keydown', keydown)
    return () => window.removeEventListener('keydown', keydown)
  })
  if (!card)
    return (
      <div className="v7-blank">
        {error ? (
          <>
            {error}
            <button onClick={() => void show(props.blindStart)}>重试</button>
          </>
        ) : (
          '读取日线…'
        )}
      </div>
    )
  const m = card.model
  const v1 = m && m.passed ? m.v1 : null
  const lastPrice = card.bars.at(-1)?.close
  const marked = card.future.length > 0
  const count = Math.min(horizon, card.future.length)
  const at = count === 0 ? m : card.trail?.[count - 1]?.model
  const path = count === 0 ? {} : card.trail?.[count - 1]?.outcome || card.outcome
  const has = m?.s18 || m?.s19
  const pass18 = m?.f18 && !m?.f19
  const rail = m?.v0
  const line =
    railMode === 'v18' && v1
      ? [v1[0], v1[1], v1[2]]
      : railMode === 'v0' && rail
        ? [rail[1], (rail[1] + rail[3]) / 2, rail[3]]
        : null
  const positionInRail =
    line && lastPrice != null && line[2] > line[0]
      ? ((lastPrice - line[0]) / (line[2] - line[0])) * 100
      : null
  const a = card.personal
  const prior = card.previous
  const shift =
    prior?.change && { formed: '新增通道', changed: '方向变化', lost: '通道消失' }[prior.change]
  const notes = a
    ? [
        diff(a.relevance) && '复核优先级 ' + diff(a.relevance),
        diff(a.risk) && '短破后收回倾向 ' + diff(a.risk),
        diff(a.direction) && '上行倾向 ' + diff(a.direction),
        diff(a.upper * 100) && '上轨修正 ' + diff(a.upper * 100) + '% 宽度',
        diff(a.lower * 100) && '下轨修正 ' + diff(a.lower * 100) + '% 宽度',
        !rail && diff(a.structure) && '结构偏好 ' + diff(a.structure),
        !rail && diff(a.timing) && '位置偏好 ' + diff(a.timing),
      ].filter(Boolean)
    : []
  const summary =
    m?.s18 && m.s19
      ? '两版提示'
      : m?.s18
        ? '1.8 提示'
        : m?.s19
          ? '1.9 提示'
          : m?.side === 'absent'
            ? '无通道'
            : '观察'
  return (
    <>
      <main className="v7-card">
        <div className="v7-company">
          {!daily && (
            <button className="v7-expand" aria-label="选择股票" onClick={props.showList}>
              <List size={18} />
            </button>
          )}
          <div className="v7-caption">
            <div>
              <strong>{symbol}</strong>
              {lastPrice != null && <b>{fmt(lastPrice, 2)}</b>}
              {m && m.v0 && <em data-side={m.side}>{sides[m.side]}通道</em>}
              <em className={has ? 'highlight' : ''}>
                {!m
                  ? card.review.seen
                    ? '已看后续'
                    : card.review.aided
                      ? '已看模型'
                      : '盲评'
                  : summary}
              </em>
            </div>
            <small title={card.company}>
              {day}　{shift && <span className="v7-shift">{shift}　</span>}
              {card.company || symbol}
            </small>
          </div>
          <div className="v7-arrows">
            <button
              title="上一张 · ←"
              disabled={busy || !previous}
              onClick={() => change(-1)}
              aria-label="上一张"
            >
              <ChevronLeft size={17} />
            </button>
            <span>
              {position} / {total}
            </span>
            <button
              title="下一张 · →"
              disabled={busy || !more}
              onClick={() => change(1)}
              aria-label="下一张"
            >
              <ChevronRight size={17} />
            </button>
          </div>
        </div>
        {error && (
          <button className="v7-error" onClick={() => fail('')}>
            {error}　×
          </button>
        )}
        {saveError && (
          <button className="v7-warning" onClick={() => void show(!m)}>
            <RotateCcw size={14} />
            重新读取已保存的判断
          </button>
        )}
        <div className="v7-plot">
          {card.bars.length ? (
            <ChannelChart
              symbol={symbol}
              ma={props.ma}
              bars={[...card.bars, ...card.future.slice(0, count)]}
              day={day}
              red={red}
              v0={rail || null}
              v18={v1}
              initialRail={pass18 ? 'v18' : 'v0'}
              signal={!!has}
              onMode={display}
              archive={card.archive}
              drawing={edits.drawing || {}}
              blind={!m}
              disabled={loading || !!card.review.readOnly}
              onChange={(drawing) => patch({ drawing })}
              onCut={(d) => {
                if (!busy) cut(d)
              }}
            />
          ) : (
            <div className="v7-blank">截止日缺少行情，未使用之前的旧价。</div>
          )}
        </div>
        <div className="v7-subcard">
          {marked ? (
            <div className="v7-outcomes">
              <div className="v7-trail" role="group" aria-label="逐日判断">
                {[day, ...card.future.map((b) => b.date)].map((d, i) => (
                  <button
                    key={d}
                    title={d}
                    aria-label={'回放 ' + d}
                    aria-pressed={i === count}
                    onClick={() => project(i)}
                  >
                    {i ? '+' + i : '当日'}
                  </button>
                ))}
                <small>固定 {day.slice(5)} 轨道</small>
              </div>
              {at && (
                <div className="v7-verdict-line">
                  <time>{(count ? card.future[count - 1].date : day).slice(5)}</time>
                  <em data-side={at.side}>
                    {sides[at.side]}
                    {at.v0 ? '通道' : ''}
                  </em>
                  <span className={at.s18 ? 'signal' : ''}>
                    1.8 {at.passed ? fmt(at.v18) : '—'}
                    {at.s18 ? ' 提示' : ''}
                  </span>
                  <span className={at.s19 ? 'signal' : ''}>
                    1.9 {fmt(at.shape)} / {fmt(at.entry)}
                    {at.s19 ? ' 提示' : ''}
                  </span>
                  <button
                    onClick={() => cut(count ? card.future[count - 1].date : day)}
                    disabled={!count || busy}
                    title="按这个交易日重新查看轨道"
                  >
                    看当日图
                  </button>
                </div>
              )}
              {Object.entries(path).map(([key, out]) => {
                const prompted = key === 'v18' ? m?.s18 : m?.s19
                return (
                  <div key={key} className="v7-result">
                    <b>
                      {key === 'v18' ? '1.8' : '1.9'}
                      {prompted ? '' : ' 参考'}
                    </b>
                    <span>
                      {out.blocked ? (prompted ? '次开达中线，跳过' : '次开达中线') : '次开低于中线'}
                    </span>
                    <span>{out.hit ? out.hit.slice(5) + ' 触中' : '未触中'}</span>
                    {out.broken && <span>{out.broken.slice(5)} 跌破</span>}
                    {out.recovered && <span>{out.recovered.slice(5)} 收回</span>}
                    {out.failed && <span>末三日仍破位</span>}
                  </div>
                )
              })}
            </div>
          ) : (
            <Scores card={card} />
          )}
          {m && (
            <div className="v7-context">
              {railMode === 'legacy' ? (
                <span>旧标注只读 · 已去除默认分</span>
              ) : line ? (
                <>
                  <span>
                    {railMode === 'v18' ? '1.8' : 'V0'} 下沿 <b>{fmt(line[0], 2)}</b>
                  </span>
                  <span>
                    中线 <b>{fmt(line[1], 2)}</b>
                  </span>
                  <span>
                    上沿 <b>{fmt(line[2], 2)}</b>
                  </span>
                  <span title="以图中下沿为 0%，上沿为 100%">
                    收盘位置 <b>{fmt(positionInRail, 0)}%</b>
                  </span>
                </>
              ) : (
                <span>
                  {m.side === 'insufficient'
                    ? '连续日线 ' + card.n + '/60，未评分'
                    : railMode === 'manual' && (edits.drawing?.upper || edits.drawing?.lower)
                      ? '手工修正 · 原始信号不变'
                      : rail
                        ? '模型轨道已隐藏'
                        : '未通过双边支撑和震荡识别，不展示通道'}
                </span>
              )}
              <button title="模型口径与历史标记" aria-expanded={audit} onClick={() => see(!audit)}>
                <Notice size={14} />
                {card.legacy.length ? '旧记录 ' + card.legacy.length : '详情'}
              </button>
            </div>
          )}
          {m && audit && (
            <div className="v7-detail">
              {prior && (
                <div>
                  <button className="v7-prev-day" onClick={() => cut(prior.day)} disabled={busy}>
                    {prior.day} ↗
                  </button>
                  　{sides[prior.model.side]} → {sides[m.side]}　前日 1.8{' '}
                  {prior.model.passed ? fmt(prior.model.v18) : '—'}　1.9 {fmt(prior.model.shape)} /{' '}
                  {fmt(prior.model.entry)}
                </div>
              )}
              <div>
                1.8　
                {v1
                  ? '原中线 ' +
                    fmt(v1[1], 2) +
                    ' · V1 初判反弹 ' +
                    fmt((m.hit ?? 0) * 100) +
                    '% · 短破 ' +
                    fmt((m.brief ?? 0) * 100) +
                    '% · 失效 ' +
                    fmt((m.failed ?? 0) * 100) +
                    '%'
                  : '未通过结构和位置筛选'}
              </div>
              <div>
                1.9　{rail ? 'V0 相对位置以下沿 0%、中线 50%、上沿 100% 计算' : '无双分'}　β 126 日{' '}
                {fmt(m.beta, 2)}
              </div>
              {notes.length > 0 && <div className="v7-personal-tips">{notes.join('　')}</div>}
              <div>{versionLabel(card.mode)} · 当前偏好仅供复核。原始分数不代表获利概率。</div>
              {edits && Object.keys(edits).length > 0 && <div>本次 · {describe(edits)}</div>}
              {card.legacy.map((a, i) => (
                <div key={i}>
                  {a.source} · {a.summary}
                  {a.note && ' · ' + a.note}
                </div>
              ))}
            </div>
          )}
        </div>
      </main>
      <Feedback
        card={card}
        edits={edits}
        tags={props.tags}
        feedback={feedback}
        active={active}
        busy={busy}
        loading={loading}
        differentSnapshot={!!props.differentSnapshot}
        error={saveError}
        patch={patch}
        undo={undo}
        next={() => void advance()}
        finish={!more}
        created={props.create}
        toggle={() => void afterSave(() => show(!!m))}
        reveal={() => void reveal()}
        jump={props.jump}
        canReveal={canReveal}
      />
    </>
  )
}
