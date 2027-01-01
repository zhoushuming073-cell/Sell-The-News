import { useEffect, useRef } from 'react'
import { basicSetup } from 'codemirror'
import { python } from '@codemirror/lang-python'
import { EditorView } from '@codemirror/view'
import { EditorState } from '@codemirror/state'
import { oneDark } from '@codemirror/theme-one-dark'
import { setDiagnostics } from '@codemirror/lint'

export default function Code({
  value,
  edit,
  line,
  message,
}: {
  value: string
  edit?: (s: string) => void
  line?: number
  message?: string
}) {
  const host = useRef<HTMLDivElement>(null)
  const update = useRef(edit)
  update.current = edit
  const instance = useRef<EditorView | null>(null)
  useEffect(() => {
    const cm = new EditorView({
      parent: host.current!,
      doc: value,
      extensions: [
        basicSetup,
        python(),
        oneDark,
        EditorState.readOnly.of(!edit),
        EditorView.editable.of(!!edit),
        EditorView.updateListener.of((e) => {
          if (e.docChanged) update.current?.(e.state.doc.toString())
        }),
      ],
    })
    instance.current = cm
    return () => cm.destroy()
  }, [])
  useEffect(() => {
    const cm = instance.current!
    if (line && message) {
      const l = cm.state.doc.line(Math.min(cm.state.doc.lines, Math.max(1, line)))
      cm.dispatch(setDiagnostics(cm.state, [{ from: l.from, to: l.to, severity: 'error', message }]))
      cm.dispatch({ effects: EditorView.scrollIntoView(l.from, { y: 'center' }) })
    } else cm.dispatch(setDiagnostics(cm.state, []))
  }, [line, message])
  return <div className="code" ref={host} />
}
