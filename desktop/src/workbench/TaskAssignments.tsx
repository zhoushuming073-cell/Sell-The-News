import { useState } from 'react'
import { Check, Cpu, RotateCcw } from 'lucide-react'
import { api } from '../researchShared'
import { messageOf } from '../platform/command'

export type Size = '2B' | '9B'
type Choice = Size | 'off'
type Setting = {
  id: string
  name: string
  detail: string
  group: '手动' | '新闻' | '跟踪'
  default: Size
}
type Values = Record<string, Choice>
export type Assignments = {
  values: Values
  revision: number
  tasks: Setting[]
  enabled: boolean
  agentEnabled: boolean
}
type Props = { data: Assignments; reload: () => void; commit: (change: Partial<Assignments>) => void }
const label = { '2B': '2B', '9B': '9B', off: '停用' }
const groups = [
  { name: '新闻', title: '新闻处理' },
  { name: '跟踪', title: '持续跟踪' },
  { name: '手动', title: '手动任务' },
] as const
const choices: Choice[] = ['2B', '9B', 'off']
const profile = ['推荐分工', '全部用 2B', '全部用 9B', '仅手动'] as const

export default function TaskAssignments({ data: live, reload, commit }: Props) {
  const [draft, setDraft] = useState<Assignments>()
  const [notice, setNotice] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const list = draft || live
  const diff = list.tasks.filter((t) => list.values[t.id] !== live.values[t.id]).length
  const stale = draft && draft.revision !== live.revision
  const total = (v: Choice) => list.tasks.filter((t) => list.values[t.id] === v).length
  function change(values: Values) {
    setDraft(
      list.tasks.some((t) => values[t.id] !== live.values[t.id]) || stale
        ? { ...list, values }
        : undefined,
    )
    setError('')
    setNotice('')
  }
  function apply(which: (typeof profile)[number]) {
    const next = { ...list.values }
    for (const t of list.tasks) {
      next[t.id] =
        which === '推荐分工'
          ? t.default
          : which === '全部用 2B'
            ? '2B'
            : which === '全部用 9B'
              ? '9B'
              : t.group === '手动'
                ? next[t.id]
                : 'off'
    }
    change(next)
  }
  async function save() {
    if (!diff || busy || stale) return
    setBusy(true)
    setError('')
    setNotice('')
    try {
      const result = await api<Assignments>('integrated', {
        op: 'desk',
        action: 'assign',
        revision: list.revision,
        values: list.values,
      })
      commit(result)
      setDraft(undefined)
      setNotice('已保存 · 新任务按此分配执行')
    } catch (e) {
      setError(messageOf(e))
      reload()
    } finally {
      setBusy(false)
    }
  }
  async function toggle() {
    if (busy || diff || stale) return
    setBusy(true)
    setError('')
    setNotice('')
    try {
      const { enabled } = await api<{ enabled: boolean }>('integrated', {
        op: 'desk',
        action: 'automatic',
        value: !live.enabled,
      })
      commit({ enabled })
    } catch (e) {
      setError(messageOf(e))
    } finally {
      setBusy(false)
    }
  }
  return (
    <div className="dk-assign">
      <div className="dk-row dk-header dk-assignment-bar">
        <button
          role="switch"
          className="dk-auto"
          aria-label="自动解读"
          aria-checked={live.enabled}
          title={
            diff || stale ? '请先保存或撤销分配更改' : '控制自选股的后台解读，不影响手动任务和标题快译'
          }
          disabled={busy || !!diff || !!stale}
          onClick={toggle}
        >
          <span aria-hidden="true" />
          自动解读 · {live.enabled ? '已开启' : '已暂停'}
        </button>
        <small role="status">
          {diff ? '有 ' + diff + ' 项更改待保存' : notice || '手动研究和标题快译独立运行'}
        </small>
        {(draft || error) && (
          <button
            className="dk-end"
            disabled={busy}
            onClick={() => {
              setDraft(undefined)
              setError('')
              setNotice('')
              reload()
            }}
          >
            <RotateCcw />
            {stale || error ? '重新载入' : '撤销修改'}
          </button>
        )}
        <button
          className={draft || error ? 'primary' : 'primary dk-end'}
          disabled={busy || !diff || !!stale}
          onClick={save}
        >
          <Check />
          保存分配
        </button>
      </div>
      {(error || stale) && (
        <div role="alert" className="dk-error">
          {error || '本机分配已更新，请重新载入后再修改。'}
        </div>
      )}
      <div className="dk-columns dk-assign-grid">
        <div className="dk-card">
          {groups.map((group) => (
            <section key={group.name}>
              <h3>
                {group.title}
                <small>{group.name === '手动' ? '主动操作时执行' : '后台任务'}</small>
              </h3>
              {list.tasks
                .filter((t) => t.group === group.name)
                .map((t) => (
                  <div className="dk-row dk-assignment" key={t.id}>
                    <div>
                      <b>
                        {t.name}
                        {list.values[t.id] !== live.values[t.id] && (
                          <small className="dk-green">　已修改</small>
                        )}
                      </b>
                      <small>{t.detail}</small>
                    </div>
                    <div role="group" aria-label={t.name} className="dk-switch dk-end">
                      {choices
                        .filter((v) => v !== 'off' || t.group !== '手动')
                        .map((v) => (
                          <button
                            key={v}
                            aria-label={t.name + ' · ' + label[v]}
                            aria-pressed={list.values[t.id] === v}
                            disabled={busy || !!stale}
                            data-engine={v}
                            onClick={() => change({ ...list.values, [t.id]: v })}
                          >
                            {label[v]}
                          </button>
                        ))}
                    </div>
                  </div>
                ))}
            </section>
          ))}
        </div>
        <div className="dk-assign-side">
          <section className="dk-card">
            <h3>
              <Cpu />
              本机分配 <small className="dk-end">{diff ? '预览' : '已生效'}</small>
            </h3>
            <div className="dk-assignment-summary">
              {choices.map((v) => (
                <div key={v}>
                  <small>{v === 'off' ? '已停用' : 'Qwen · ' + v}</small>
                  <b>{total(v)} 项</b>
                </div>
              ))}
            </div>
            <div className="dk-assignment-opts">
              <b>快速设置</b>
              <div>
                {profile.map((v) => (
                  <button disabled={busy || !!stale} key={v} onClick={() => apply(v)}>
                    {v}
                  </button>
                ))}
              </div>
              <small>先预览再保存。2B 适合快速筛选，复杂财务判断和反证建议用 9B。</small>
            </div>
          </section>
          <section className="dk-card dk-assignment-opts">
            <b>执行范围</b>
            <small>
              {live.enabled
                ? '后台任务受电量、内存和预算限制。标题复核依赖新闻初筛。'
                : '自动解读已暂停。保存分配不会开启后台任务。'}
            </small>
            {!live.agentEnabled && (
              <small data-tone="warn">自动研判已暂停。可前往「自选跟踪 → 跟踪设置」恢复。</small>
            )}
            <small>研究问答可临时指定主答和反证模型。标题快译在对话的「偏好与快译」中单独设置。</small>
          </section>
        </div>
      </div>
    </div>
  )
}
