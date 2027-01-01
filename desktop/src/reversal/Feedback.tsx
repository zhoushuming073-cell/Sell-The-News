import { useEffect, useRef, useState } from 'react'
import { Check, CheckCheck, ChevronRight, Eye, EyeOff, History, Plus, Undo2, X } from 'lucide-react'
import {
  diff,
  fmt,
  rpc,
  sides,
  versionLabel,
  type Edits,
  type Full,
  type Saved,
  type Side,
  type Tags,
} from './studio'
import { messageOf } from '../platform/command'

export function Scores({ card }: { card: Full }) {
  const m = card.model,
    a = card.personal
  if (!m || !a)
    return (
      <div className="v7-blind">
        <EyeOff size={16} /> 独立判断中，机器双线和分数已隐藏
      </div>
    )
  return (
    <div className="v7-scores">
      {(
        [
          ['v18', '1.8 买点'],
          ['shape', '1.9 形态'],
          ['entry', '1.9 下沿'],
        ] as const
      ).map(([key, label]) => {
        const ok = key !== 'v18' || m.passed
        const before = ok ? m[key] : null
        const now = ok ? a[key] : null
        const delta = before != null && now != null ? diff(now - before) : ''
        const pending = !m.v0 && key !== 'v18' ? diff(key === 'shape' ? a.structure : a.timing) : ''
        return (
          <div
            key={key}
            title={
              key === 'v18' && !ok
                ? '未通过 1.8 结构或位置筛选'
                : '个人分仅影响偏好排序。历史回测保留原模型。'
            }
          >
            <span>{label}</span>
            <strong>{fmt(before)}</strong>
            {delta && <b className={delta.startsWith('+') ? 'up' : 'down'}>→ {fmt(now)}</b>}
            {pending && <b title="无冻结分数，个人偏好只调整复核排序">偏好 {pending}</b>}
            <div className="v7-meter">
              <i style={{ width: (now ?? 0) + '%' }} />
            </div>
          </div>
        )
      })}
    </div>
  )
}

type Props = {
  card: Full
  edits: Edits
  tags: Tags
  feedback?: Saved
  busy: boolean
  loading: boolean
  differentSnapshot: boolean
  active: boolean
  error: string
  patch: (v: Partial<Edits>) => void
  undo: () => void
  next: () => void
  toggle: () => void
  reveal: () => void
  created: (tags: Tags) => void
  jump: (symbol: string) => void
  finish: boolean
  canReveal: boolean
}
function NumberEdit({ name, value, set }: { name: string; value?: number; set: (a?: number) => void }) {
  const [draft, write] = useState(String(value ?? ''))
  useEffect(() => write(String(value ?? '')), [value])
  return (
    <label className="v7-field">
      {name}
      <input
        type="number"
        min={0}
        max={100}
        step={1}
        placeholder="未评"
        value={draft}
        aria-label={name + '评分'}
        onKeyDown={(e) => {
          if (e.key === 'Enter') {
            e.preventDefault()
            e.currentTarget.blur()
          }
        }}
        onChange={(e) => write(e.currentTarget.value)}
        onBlur={() => {
          const v = draft.trim() === '' ? undefined : Math.min(100, Math.max(0, Number(draft)))
          if (v !== value) set(v)
          write(String(v ?? ''))
        }}
      />
    </label>
  )
}

function Custom({ done }: { done: (next: Tags, name: string) => void }) {
  const [name, edit] = useState(''),
    [skill, set] = useState('形态'),
    [sign, pick] = useState(-1),
    [error, show] = useState(''),
    [busy, load] = useState(false)
  async function create() {
    load(true)
    try {
      const v = await rpc<Tags>('tag', { name, skill, sign })
      done(v, name.trim())
    } catch (e) {
      show(messageOf(e))
      load(false)
    }
  }
  return (
    <div className="v7-custom">
      <input
        autoFocus
        aria-label="新标签名"
        placeholder="自定义标签"
        maxLength={14}
        value={name}
        onChange={(e) => edit(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === 'Enter' && !e.nativeEvent.isComposing) void create()
        }}
      />
      <div>
        <select aria-label="训练对象" value={skill} onChange={(e) => set(e.target.value)}>
          {['形态', '买点', '复核'].map((k) => (
            <option key={k}>{k}</option>
          ))}
        </select>
        <select aria-label="反馈方向" value={sign} onChange={(e) => pick(+e.target.value)}>
          <option value="-1">降低</option>
          <option value="1">提高</option>
          <option value="0">仅记录</option>
        </select>
        <button disabled={!name.trim() || busy} className="primary" onClick={() => void create()}>
          添加
        </button>
      </div>
      {error && <p className="v7-error">{error}</p>}
    </div>
  )
}

export default function Feedback({
  card,
  edits,
  tags,
  feedback,
  busy,
  loading,
  differentSnapshot,
  error,
  patch,
  undo,
  toggle,
  reveal,
  created,
  jump,
  active,
  next,
  finish,
  canReveal,
}: Props) {
  const [adding, add] = useState(false),
    [note, write] = useState(edits.note || '')
  const wrap = useRef<HTMLDivElement>(null)
  const post = card.review.seen > 0
  const selected = edits.tags || []
  const isBlind = !card.model
  useEffect(() => write(edits.note || ''), [edits.note])
  useEffect(() => {
    if (!active) return
    function key(e: KeyboardEvent) {
      if (
        e.defaultPrevented ||
        e.isComposing ||
        document.querySelector('.veil,[aria-modal="true"]') ||
        (e.target as HTMLElement)?.closest('input,select,textarea,[contenteditable=true]')
      )
        return
      if (e.key.toLowerCase() === 'e') {
        e.preventDefault()
        wrap.current?.querySelector('input')?.focus()
      }
    }
    window.addEventListener('keydown', key)
    return () => window.removeEventListener('keydown', key)
  }, [active])
  function apply(name: string, table = tags) {
    if (selected.includes(name)) {
      patch({ tags: selected.filter((t) => t !== name) })
      return
    }
    const [target, sign] = table[name]
    const list = selected.filter((t) => table[t][0] !== target || !sign || sign !== -table[t][1])
    patch({ tags: [...list, name] })
  }
  const groups = [
    [
      '形态',
      Object.keys(tags).filter(
        (k) => !['位置', '时机', '晚点', '买点', '后续', '复核'].includes(tags[k][0]),
      ),
    ],
    [
      '买点',
      Object.keys(tags).filter((k) => ['位置', '时机', '晚点', '买点', '复核'].includes(tags[k][0])),
    ],
    ['后续走势', card.review.seen >= 10 ? Object.keys(tags).filter((k) => tags[k][0] === '后续') : []],
  ] as const
  const grade = (side: Side) => patch({ direction: edits.direction === side ? undefined : side })
  const decision = (d: Edits['decision']) => patch({ decision: edits.decision === d ? undefined : d })
  const effects =
    feedback && !isBlind
      ? (['shape', 'entry', 'risk', 'relevance', 'direction', 'structure', 'timing'] as const)
          .map((k, i) => {
            if (card.model?.v0 && (k === 'structure' || k === 'timing')) return ''
            const old = feedback.before?.[k],
              v = feedback.personal?.[k]
            const delta = old != null && v != null ? diff(v - old) : ''
            return delta ? ['形态', '买点', '收回', '复核', '上行', '结构', '回踩'][i] + ' ' + delta : ''
          })
          .filter(Boolean)
      : []
  const saveLabel = busy
    ? '正在保存…'
    : error
      ? '保存失败'
      : !card.review.id
        ? '点击即保存'
        : effects[0]
          ? '已存 · ' + effects[0]
          : post
            ? '复盘已存'
            : feedback?.review.undo
              ? '已撤销'
              : '已保存'
  const valid = card.bars.length > 0 && !card.review.readOnly
  return (
    <aside className="v7-feedback" ref={wrap}>
      <header>
        <b>我的判断</b>
        <span className={error ? 'down' : busy ? '' : 'ok'} role="status">
          {!busy && card.review.id > 0 && <CheckCheck size={13} />}
          {saveLabel}
        </span>
        <button
          title="撤销上次反馈 · ⌘Z"
          aria-label="撤销上次反馈"
          disabled={!valid || !card.review.canUndo || busy}
          onClick={undo}
        >
          <Undo2 size={15} />
        </button>
      </header>
      <div className="v7-feedback-scroll">
        {error && (
          <div role="alert" className="v7-error">
            {error}
          </div>
        )}
        {post && (
          <div className="v7-warning">
            <History size={14} />
            {card.review.report ? '已从回测看过交易结果。' : '已看后续 ' + card.review.seen + ' 日。'}
            {differentSnapshot ? '批次不同或无法核对，图表使用当前信号库。' : ''}
            改动仅作复盘。
            {card.review.seen >= 10 ? '后续标签独立学习。' : '揭晓完整 10 日后可标记短破或失效。'}
          </div>
        )}
        {!valid && (
          <div className="v7-warning">{card.review.readOnly || '截止日无有效日线，无法标注。'}</div>
        )}
        {card.review.converted && (
          <div className="v7-copy">手工线已按当前行情口径换算，原始标注保留。</div>
        )}
        <fieldset disabled={!valid}>
          <div className="v7-side">
            {(['up', 'down', 'range', 'absent'] as const).map((s) => (
              <button key={s} aria-pressed={edits.direction === s} onClick={() => grade(s)}>
                {sides[s]}
              </button>
            ))}
          </div>
          <div className="v7-fields">
            <NumberEdit name="形态" value={edits.shape} set={(shape) => patch({ shape })} />
            <NumberEdit name="买点" value={edits.entry} set={(entry) => patch({ entry })} />
          </div>
          {groups.map(
            ([title, group]) =>
              !!group.length && (
                <section key={title}>
                  <div className="v7-label">
                    {title}标签
                    {title === '形态' && (
                      <button onClick={() => add(!adding)} title="创建标签">
                        {adding ? <X size={13} /> : <Plus size={13} />}自定义
                      </button>
                    )}
                  </div>
                  {title === '形态' && adding && (
                    <Custom
                      done={(t, k) => {
                        created(t)
                        apply(k, t)
                        add(false)
                      }}
                    />
                  )}
                  <div className="v7-chipset">
                    {group.map((t) => {
                      const [dim, sign] = tags[t]
                      return (
                        <button
                          key={t}
                          title={
                            dim +
                            ' · ' +
                            (sign < 0 ? '降低相似样本偏好' : sign > 0 ? '增强相似样本偏好' : '仅作记录')
                          }
                          data-sign={sign}
                          onClick={() => apply(t)}
                          aria-pressed={selected.includes(t)}
                        >
                          {t}
                        </button>
                      )
                    })}
                  </div>
                </section>
              ),
          )}
          <textarea
            aria-label="卡片备注"
            rows={1}
            maxLength={800}
            placeholder="记录理由（选填）"
            value={note}
            onChange={(e) => write(e.target.value)}
            onBlur={() => {
              if (note !== (edits.note || '')) patch({ note })
            }}
          />
          <div className="v7-verdict">
            <button title="K" aria-pressed={edits.decision === 'keep'} onClick={() => decision('keep')}>
              <Check size={14} />
              保留
            </button>
            <button
              title="X"
              aria-pressed={edits.decision === 'reject'}
              onClick={() => decision('reject')}
            >
              <X size={14} />
              剔除
            </button>
            <button aria-pressed={edits.decision === 'skip'} onClick={() => decision('skip')}>
              跳过
            </button>
          </div>
        </fieldset>
        {feedback && (
          <div className="v7-effect">
            <b>
              {post
                ? '已记录复盘'
                : card.n < 60
                  ? '窗口不足，仅保存'
                  : feedback.review.undo
                    ? '已撤销上次改动'
                    : feedback.review.targets?.length === 0
                      ? '已保存，没有新增学习目标'
                      : card.mode !== 'live'
                        ? '当前固定版本 · ' + versionLabel(card.mode)
                        : !effects.length && !isBlind
                          ? '已保存本次判断'
                          : '已同步个人偏好'}
            </b>
            {!isBlind && !!feedback.review.targets?.length && (
              <small>本次学习 · {feedback.review.targets.join('、')}</small>
            )}
            {edits.drawing?.buys?.some((b) => b.date < card.day) && (
              <small>较早买点随图保存，仅截止日的买点参与当日判断学习。</small>
            )}
            {!isBlind &&
              ['shape', 'entry', 'v18'].map((k, i) => {
                const key = k as 'shape' | 'entry' | 'v18'
                if (k === 'v18' && !card.model?.passed) return null
                const a = feedback.before?.[key],
                  b = feedback.personal?.[key]
                if (a == null || b == null || !diff(b - a)) return null
                return (
                  <div key={k}>
                    {['形态', '下沿', '1.8 偏好'][i]}{' '}
                    <span>
                      {fmt(a)} → {fmt(b)}
                    </span>
                  </div>
                )
              })}
            {!!feedback.related.length && !isBlind && (
              <>
                <small>同日相似图的变化</small>
                {feedback.related.slice(0, 3).map((v) => (
                  <button key={v.symbol} onClick={() => jump(v.symbol)}>
                    {v.symbol}
                    <span>
                      {
                        (
                          {
                            shape: '形态',
                            entry: '买点',
                            risk: '修复倾向',
                            relevance: '复核',
                            direction: '上行',
                            structure: '结构偏好',
                            timing: '回踩偏好',
                          } as Record<string, string>
                        )[v.metric]
                      }{' '}
                      {fmt(v.old)} → {fmt(v.new)}
                    </span>
                    <ChevronRight size={12} />
                  </button>
                ))}
              </>
            )}
            <small>原始模型和历史信号保持不变</small>
          </div>
        )}
      </div>
      <footer>
        <div>
          <button onClick={toggle} disabled={loading || !!error}>
            {isBlind ? <Eye size={14} /> : <EyeOff size={14} />}
            {isBlind ? '看模型' : '隐藏模型'}
          </button>
          <button
            disabled={loading || !!error || (!canReveal && !card.future.length) || !valid}
            title="标注或跳过后可看后续 · 空格"
            onClick={reveal}
          >
            {card.future.length ? '收起后续' : canReveal ? '后 10 日' : '待后续'}
          </button>
        </div>
        <button
          className="primary"
          disabled={loading || !!error || !valid}
          title="提交并前进 · Enter"
          onClick={next}
        >
          {finish ? '完成本组' : Object.keys(edits).length ? '保存并下一张' : '跳过并下一张'}
          <ChevronRight size={16} />
        </button>
      </footer>
    </aside>
  )
}
