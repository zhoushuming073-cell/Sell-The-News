import { useState, useRef, useEffect, type ReactNode } from 'react'
import { command, messageOf } from './platform/command'
import { BookOpen, Globe, X } from 'lucide-react'
import { createPortal } from 'react-dom'
export const fmt = (n: number | null) =>
  n == null ? '—' : n.toLocaleString('zh-CN', { maximumFractionDigits: 4 })
export const date = (t: number | string) =>
  new Date(typeof t === 'number' ? t * 1000 : t).toLocaleString('zh-CN', { hour12: false })
export const api = <T,>(op: string, data: object = {}) => command<T>('research', op, data)
// Defer the first render, then preserve local selections, readers and drafts.
// Callers pause data effects independently when a view becomes hidden.
export function RetainedView({ visible, children }: { visible: boolean; children: ReactNode }) {
  const [visited, visit] = useState(visible)
  useEffect(() => {
    if (visible) visit(true)
  }, [visible])
  if (!visible && !visited) return null
  return <div hidden={!visible}>{children}</div>
}
export function useTask<T>(op: string) {
  const [data, set] = useState<T>()
  const [busy, wait] = useState(false)
  const [error, fail] = useState('')
  const [requestKey, identify] = useState('')
  const serial = useRef(0)
  useEffect(
    () => () => {
      serial.current += 1
    },
    [],
  )
  async function run(input: object, key = '') {
    const n = ++serial.current
    identify(key)
    wait(true)
    fail('')
    try {
      const next = await api<T>(op, input)
      if (serial.current === n) {
        set(next)
        return next
      }
    } catch (e) {
      if (serial.current === n) fail(messageOf(e))
    } finally {
      if (serial.current === n) wait(false)
    }
  }
  return {
    data,
    run,
    busy,
    requestKey,
    notice: error ? (
      <div role="alert" className="rs-error">
        {error}
      </div>
    ) : busy ? (
      <div className="rs-note">处理中，可切换页面…</div>
    ) : null,
  }
}
type Reference = { host: string; title: string; text: string }
function ReferenceReader({ page, close }: { page: Reference; close: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const el = dialog.current!
    el.showModal()
    return () => el.close()
  }, [])
  return createPortal(
    <dialog
      className="rs-original rs-reference"
      ref={dialog}
      aria-label="已导入的研究资料"
      onCancel={close}
      onClick={(event) => {
        if (event.target === dialog.current) close()
      }}
    >
      <section>
        <div className="rs-reader-tools">
          <BookOpen size={16} /> 研究资料
          <div className="rs-end" />
          <button aria-label="关闭研究资料" onClick={close}>
            <X size={16} />
          </button>
        </div>
        <article>
          <small>
            {page.host}　·　已导入 {page.text.length.toLocaleString()} 字符
          </small>
          <h2>{page.title}</h2>
          <div>{page.text}</div>
        </article>
      </section>
    </dialog>,
    document.body,
  )
}
export function Link({ url }: { url: string }) {
  const [busy, setBusy] = useState(false)
  const [page, setPage] = useState<Reference>()
  async function openBrowser() {
    setBusy(true)
    try {
      const result = await api<Reference | null>('link', { url })
      if (result) setPage(result)
    } catch (e) {
      alert(messageOf(e))
    } finally {
      setBusy(false)
    }
  }
  return url.startsWith('https://') ? (
    <>
      <button
        type="button"
        title="在内置浏览器中打开原文，可导入可见正文"
        onClick={openBrowser}
        disabled={busy}
      >
        {busy ? '浏览中' : '原文'} <Globe />
      </button>
      {page && <ReferenceReader page={page} close={() => setPage(undefined)} />}
    </>
  ) : null
}
export function Card({ children, className = '' }: { children: ReactNode; className?: string }) {
  return <div className={['rs-card', className].filter(Boolean).join(' ')}>{children}</div>
}
export type Stamp = { fetched: number; stale?: boolean; cached?: boolean }
export function Time({ data }: { data: Stamp }) {
  return (
    <small className={data.stale ? 'gold' : ''}>
      {data.stale ? '刷新失败 · 旧缓存' : data.cached ? '本地缓存' : '获取时间'} · {date(data.fetched)}
    </small>
  )
}
