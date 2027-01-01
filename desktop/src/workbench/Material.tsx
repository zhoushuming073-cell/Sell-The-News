import { useEffect, useRef, useState } from 'react'
import { FileText, Sparkles, Undo2 } from 'lucide-react'
import { api } from '../researchShared'
import { messageOf } from '../platform/command'
import type { Assignments } from './TaskAssignments'

type Input = { text: string; question: string; source: string }
export type MaterialRequest = Input & { run: boolean }
type Answer = { model: string; text: string; truncated: boolean }
const blank: Input = { text: '', question: '提炼关键事实、风险与仍需核实的内容。', source: '手动输入' }
const tooLong = ({ text, question }: Input) => text.trim().length > 12000 || question.length > 400

export default function Material({
  active,
  request,
  onBusy,
}: {
  active: boolean
  request?: MaterialRequest
  onBusy: (busy: boolean) => void
}) {
  const [draft, setDraft] = useState<Input>(blank)
  const [last, setLast] = useState<Input>()
  const [queued, setQueue] = useState<MaterialRequest[]>([])
  const pending = queued[0]
  const [answer, setAnswer] = useState<{ data: Answer; input: Input }>()
  const [busy, wait] = useState(false)
  const [error, fail] = useState('')
  const [tier, model] = useState('')
  const seen = useRef<MaterialRequest | undefined>(undefined)
  useEffect(() => {
    if (!active) return
    let current = true
    model('')
    api<Assignments>('integrated', { op: 'desk', action: 'assignments' })
      .then((a) => {
        if (current) model(a.values['材料问答'] || '')
      })
      .catch(() => {
        if (current) model('')
      })
    return () => {
      current = false
    }
  }, [active])
  async function run(input: Input) {
    if (busy || !input.text.trim() || tooLong(input)) return
    wait(true)
    onBusy(true)
    fail('')
    setAnswer(undefined)
    try {
      const data = await api<Answer>('ask', { text: input.text, question: input.question })
      setAnswer({ data, input })
    } catch (e) {
      fail(messageOf(e))
    } finally {
      wait(false)
      onBusy(false)
    }
  }
  function load(input: Input) {
    if (draft.text.trim() || draft.question !== blank.question) setLast(draft)
    setDraft(input)
    setAnswer(undefined)
    fail('')
  }
  useEffect(() => {
    if (!request || request === seen.current) return
    seen.current = request
    if (busy || pending) {
      setQueue((items) => [...items, request])
      return
    }
    load(request)
    if (request.run) void run(request)
  }, [request])
  const current = answer?.input === draft ? answer.data : undefined
  return (
    <div className="rs-material">
      <section className="rs-material-input">
        <div className="rs-row">
          <FileText size={16} />
          <b>{draft.source}</b>
          <small>材料仅在本机处理</small>
          <small className="rs-end">Ollama · {tier ? 'Qwen3.5 ' + tier : '按已保存分工执行'}</small>
          {last && (
            <button
              disabled={busy}
              onClick={() => {
                setDraft(last)
                setLast(undefined)
                fail('')
              }}
            >
              <Undo2 size={14} />
              恢复草稿
            </button>
          )}
        </div>
        {pending && (
          <div role="status" className="rs-row rs-note">
            {queued.length} 份材料待载入 · 下一份来自{pending.source}
            <button
              disabled={busy}
              onClick={() => {
                setQueue((items) => items.slice(1))
                load(pending)
                if (pending.run && !tooLong(pending)) void run(pending)
              }}
            >
              {pending.run && !tooLong(pending) ? '载入并分析' : '载入材料'}
            </button>
            <button onClick={() => setQueue((items) => items.slice(1))}>跳过</button>
          </div>
        )}
        <textarea
          aria-label="待分析材料"
          placeholder="粘贴新闻或财报节选，或从财报页选择解读"
          disabled={busy}
          rows={8}
          value={draft.text}
          maxLength={12000}
          onChange={(e) => setDraft({ ...draft, text: e.target.value, source: '手动输入' })}
        />
        <label>
          研究问题
          <textarea
            aria-label="研究问题"
            rows={2}
            placeholder="研究问题"
            disabled={busy}
            maxLength={400}
            value={draft.question}
            onChange={(e) => setDraft({ ...draft, question: e.target.value })}
          />
        </label>
        <div className="rs-row">
          <small className={tooLong(draft) ? 'gold' : ''}>
            {draft.text.length.toLocaleString()} / 12,000 字 ·{' '}
            {tooLong(draft) ? '请分段后再分析' : '上下文上限 8,192 tokens，长文建议分段'}
          </small>
          <button
            className="primary rs-end"
            disabled={!draft.text.trim() || busy || tooLong(draft)}
            onClick={() => void run(draft)}
          >
            <Sparkles size={15} />
            {busy ? '分析中…' : '本地分析'}
          </button>
        </div>
      </section>
      {error && (
        <p role="alert" className="rs-error">
          {error}
        </p>
      )}
      {current && (
        <section className="rs-material-result" aria-live="polite">
          <b>分析结果</b>　<small>{current.model}</small>
          {current.truncated && <p className="gold">上下文或回复达到上限，请分段核对。</p>}
          <div className="rs-answer">{current.text.replace(/^#{1,4} +/gm, '').replaceAll('**', '')}</div>
          <small>请对照原始材料核实模型输出。</small>
        </section>
      )}
    </div>
  )
}
