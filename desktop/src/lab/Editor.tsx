import { lazy, Suspense, useEffect, useRef, useState } from 'react'
import { FilePlus2, FolderOpen, FileInput, Copy, Trash2, History, Save, Play } from 'lucide-react'
import { Loading } from '../Loading'
import { api, type Actions, type Check, type Strategy, type Project } from './types'

const Code = lazy(() => import('./Code'))

const starter =
  'PARAMS = {"weight": 0.5}\n\n\ndef on_close(ctx):\n    for symbol in ctx.bars:\n        ctx.target(symbol, ctx.params["weight"] / len(ctx.bars), "等权")\n'
export function Editor({
  list,
  pending,
  current,
  active,
  actions: a,
  onActive,
}: {
  list?: Strategy[]
  pending: string
  current?: Strategy
  active: boolean
  actions: Actions
  onActive: (s: Strategy) => void
}) {
  const [doc, set] = useState<Strategy | undefined>(current)
  const [importing, setImporting] = useState(false)
  const importRequest = useRef(0)
  const currentDoc = useRef(doc)
  currentDoc.current = doc
  const [file, focus] = useState('main.py'),
    [rev, reload] = useState(0)
  const [check, report] = useState<Check | undefined>(doc?.check)
  const [dirty, modify] = useState(false),
    [versions, history] = useState<Strategy[]>([])
  const [workspace, local] = useState<{ name: string }[]>([])
  const [notice, note] = useState('')
  const selected = doc?.project || {}
  const issue = check?.issues[0]
  const choose = (s: Strategy | undefined, changed = false) => {
    currentDoc.current = s
    set(s)
    focus('main.py')
    reload((x) => x + 1)
    report(s?.check)
    modify(changed)
    history([])
    note('')
    if (s?.id && !changed && (s.id !== current?.id || s.version !== current?.version)) onActive(s)
  }
  useEffect(() => {
    // A library refresh must not replace the document awaiting the native file picker.
    if (!importing && !dirty && (current?.id !== doc?.id || current?.version !== doc?.version))
      choose(current)
  }, [current?.id, current?.version, importing])
  function leave(fn: () => void) {
    if (dirty) a.ask('放弃修改', '当前编辑尚未保存，确定切换？', fn)
    else fn()
  }
  function inspect(project: Project) {
    api<Check>('check', { project })
      .then((x) => {
        if (currentDoc.current?.project === project) report(x)
      })
      .catch((e) => {
        if (currentDoc.current?.project === project) note(String(e))
      })
  }
  useEffect(() => {
    if (!doc || !dirty) return
    let active = true
    const t = setTimeout(
      () =>
        api<Check>('check', { project: doc.project })
          .then((x) => {
            if (active) report(x)
          })
          .catch((e) => {
            if (active) note(String(e))
          }),
      450,
    )
    return () => {
      active = false
      clearTimeout(t)
    }
  }, [doc, dirty])
  async function save(source = doc, run = false) {
    if (!source || !list) return
    try {
      const s = await api<Strategy>('save', source)
      if (currentDoc.current === doc) {
        choose(s)
        note('已保存 v' + s.version)
        if (run && !s.check.issues.length) a.configure(s)
      }
      await a.refresh()
    } catch (e) {
      a.fail(e)
    }
  }
  useEffect(() => {
    if (!active) return
    function shortcut(e: KeyboardEvent) {
      if (e.defaultPrevented || document.querySelector('[aria-modal="true"]')) return
      if (e.metaKey && e.key === 's' && document.querySelector('.lab-editor')?.clientWidth) {
        e.preventDefault()
        save()
      }
    }
    window.addEventListener('keydown', shortcut)
    return () => window.removeEventListener('keydown', shortcut)
  })
  function load(folder: boolean, name?: string) {
    leave(async () => {
      const request = ++importRequest.current
      setImporting(true)
      try {
        const x = await api<Strategy | null>(name ? 'local' : 'import', { folder, name })
        if (!x || request !== importRequest.current || currentDoc.current !== doc) return
        choose({ ...x, id: '', version: 0 }, true)
        note('仅静态检查 · 未执行，保存后可配置回测')
      } catch (e) {
        if (request === importRequest.current && currentDoc.current === doc) a.fail(e)
      } finally {
        if (request === importRequest.current) setImporting(false)
      }
    })
  }
  function scan() {
    api<{ name: string }[]>('workspace')
      .then((x) => {
        local(x)
        note(x.length ? '选择工作区文件载入副本' : '工作区为空，可放入 .py 或含 main.py 的目录')
      })
      .catch(a.fail)
  }
  return (
    <div className="lab-editor split">
      <section className="lib">
        <h3>
          策略库{' '}
          <button
            title="新建策略"
            onClick={() =>
              leave(() =>
                a.ask(
                  '新建策略',
                  '策略名称',
                  (name) =>
                    choose(
                      {
                        name,
                        project: { 'main.py': starter },
                        version: 0,
                        id: '',
                        updated: '',
                        check: { params: { weight: 0.5 }, issues: [], imports: [] },
                      },
                      true,
                    ),
                  '我的策略',
                ),
              )
            }
          >
            <FilePlus2 />
          </button>
        </h3>
        {list?.map((s) => (
          <button
            key={s.id}
            className={s.id === doc?.id ? 'active' : ''}
            onClick={() => leave(() => choose(s))}
          >
            <span title={s.name}>{s.name}</span>
            <small>v{s.version}</small>
          </button>
        ))}
        {!list && pending && (
          <div className="help" role="status">
            正在读取策略…
          </div>
        )}
        <details className="import-source" open={!list?.length || undefined}>
          <summary>导入本地源码</summary>
          {importing && <p role="status">正在导入策略…</p>}
          <button onClick={() => load(false)}>
            <FileInput />
            导入 .py
          </button>
          <button onClick={() => load(true)}>
            <FolderOpen />
            导入项目
          </button>
          <button onClick={() => api('openWorkspace').catch(a.fail)}>打开策略目录</button>
          <button onClick={scan}>读取策略目录</button>
          {workspace.map((w) => (
            <button key={w.name} onClick={() => load(false, w.name)}>
              {w.name}
            </button>
          ))}
        </details>
      </section>
      {!doc ? (
        !list && pending ? (
          <Loading label="正在读取策略库，可先新建或导入草稿…" />
        ) : (
          <div className="blank">请新建或导入策略</div>
        )
      ) : (
        <section className="editor-pane grow">
          <div className="tools">
            <input
              aria-label="策略名称"
              className="title-input"
              value={doc.name}
              onChange={(e) => {
                set({ ...doc, name: e.target.value })
                modify(true)
              }}
            />
            <small>{dirty ? '未保存' : 'v' + doc.version}</small>
            <button
              title="复制策略"
              disabled={!list}
              onClick={() =>
                a.ask(
                  '复制策略',
                  '新策略名称',
                  (name) => save({ ...doc, id: '', name }),
                  doc.name + ' 副本',
                )
              }
            >
              <Copy />
            </button>
            <button
              title="历史版本"
              disabled={!doc.id}
              onClick={() =>
                versions.length
                  ? history([])
                  : api<Strategy[]>('versions', { id: doc.id })
                      .then((x) => {
                        if (
                          currentDoc.current?.id === doc.id &&
                          currentDoc.current.version === doc.version
                        )
                          history(x)
                      })
                      .catch((e) => {
                        if (currentDoc.current?.id === doc.id) note(String(e))
                      })
              }
            >
              <History />
            </button>
            <button
              title="删除策略"
              disabled={!doc.id}
              onClick={() =>
                a.ask('删除策略', '删除该策略及版本？历史运行快照保留。', () =>
                  api('delete', { kind: 'strategy', id: doc.id })
                    .then(() => {
                      if (currentDoc.current === doc) choose(list?.find((s) => s.id !== doc.id))
                      return a.refresh()
                    })
                    .catch(a.fail),
                )
              }
            >
              <Trash2 />
            </button>
            <button disabled={!list} onClick={() => save()} title="⌘S">
              <Save />
              保存
            </button>
            <button
              className="primary"
              onClick={() => (dirty ? save(doc, true) : a.configure(doc))}
              disabled={!list || !!issue}
            >
              <Play />
              配置回测
            </button>
          </div>
          {versions.length > 0 && (
            <div className="versions">
              {versions.map((s) => (
                <button
                  key={s.version}
                  onClick={() =>
                    a.ask('回滚版本', '使用 v' + s.version + ' 新建一个版本？', () => save(s))
                  }
                >
                  恢复 v{s.version} · {s.updated.replace('T', ' ')}
                </button>
              ))}
            </div>
          )}
          <div className="files">
            {Object.keys(selected).map((k) => (
              <button key={k} className={k === file ? 'active' : ''} onClick={() => focus(k)}>
                {k}
              </button>
            ))}
          </div>
          <Suspense
            fallback={
              <div className="scroll">
                <div className="help" role="status">
                  正在载入编辑器，源码仅供预览…
                </div>
                <pre>{selected[file]}</pre>
              </div>
            }
          >
            <Code
              key={rev + file}
              value={selected[file]}
              edit={(text) => {
                modify(true)
                set({ ...doc, project: { ...selected, [file]: text } })
                note('')
              }}
              line={issue?.file === file ? issue.line : undefined}
              message={issue?.message}
            />
          </Suspense>
          <div className="check">
            <button
              onClick={() => (issue ? focus(issue.file) : inspect(selected))}
              className={issue ? 'neg' : 'pos'}
            >
              {issue
                ? issue.file + ' · ' + issue.line + ' 行 ' + issue.message
                : '静态检查 · ' + Object.keys(check?.params || {}).length + ' 个参数'}
            </button>
            <small>{!list ? '策略库载入后可保存' : notice || '⌘F 搜索 · ⌘S 保存'}</small>
          </div>
          <details className="help">
            <summary>策略接口与依赖</summary>
            {check?.native
              ? 'LEAN · QCAlgorithm · ' + check.native
              : 'LEAN 日线适配 · on_close(ctx)　·　ctx.history(s, n) 收盘序列　·　ctx.target(s, w) 目标仓位'}
            <br />
            依赖 {check?.imports.join(', ') || '无'}　·　支持 AlgorithmImports、NumPy、pandas 和本地
            Python 模块，导入检查不执行代码。
          </details>
        </section>
      )}
    </div>
  )
}
