import { useState, useRef, useLayoutEffect } from 'react'
import { BookOpen, Sparkles, Globe, Minus, Plus, X } from 'lucide-react'
import { date, useTask } from './researchShared'
type Digest = {
  title: string
  at?: number
  model?: string
  full: boolean
  reason: string
  summary: string
  points: string[]
  textId?: string
  checkNumbers: boolean
}
type Item = {
  dateOnly?: string | null
  filing?: string | null
  brief?: Digest
  id: string
  title: string
  url: string
  source: string
  published: string
}
type Article = Item & { textId: string; host: string; text: string }
export function Original({ story, refresh }: { story: Item; refresh?: () => void }) {
  const [opened, setOpened] = useState<Item>()
  return (
    <>
      <button
        type="button"
        title="在客户端阅读原文"
        aria-haspopup="dialog"
        onClick={() => setOpened(story)}
      >
        原文
        <BookOpen />
      </button>
      {opened && (
        <Reader
          story={opened}
          close={() => {
            setOpened(undefined)
            refresh?.()
          }}
        />
      )}
    </>
  )
}
function Reader({ story, close }: { story: Item; close: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null)
  const t = useTask<Article>('reader')
  const browser = useTask<Article | null>('reader')
  const [imported, setImported] = useState<Article>()
  const article = imported || t.data
  const digest = useTask<Digest>('article')
  const cached =
    article && story.brief?.full && story.brief.textId === article.textId ? story.brief : undefined
  const result = article && digest.data?.textId === article.textId ? digest.data : cached
  const canBrowse = (article?.url || story.url).startsWith('https://')
  const [mode, setMode] = useState<'reader' | 'paste'>('reader')
  const [body, setBody] = useState('')
  async function openBrowser() {
    const copy = await browser.run({
      id: story.id,
      title: article?.title || story.title,
      mode: 'browser',
    })
    if (!copy) return
    setImported(copy)
    setShow(false)
    setBody('')
    content.current?.scrollTo(0, 0)
  }
  async function loadArticle(method: typeof mode) {
    setMode(method)
    const data = await t.run({
      id: story.id,
      title: story.title,
      mode: method,
      ...(method === 'paste' ? { body } : {}),
    })
    if (data) setBody('')
  }
  const [show, setShow] = useState(false)
  const content = useRef<HTMLElement>(null)
  async function summarize() {
    if (!article) return
    setShow(true)
    content.current?.scrollTo(0, 0)
    if (!result) await digest.run({ id: story.id, textId: article.textId })
  }
  const [size, resize] = useState(17)
  useLayoutEffect(() => {
    const el = dialog.current!
    el.showModal()
    t.run({ id: story.id })
    return () => el.close()
  }, [story.id])
  return (
    <dialog
      className="rs-original"
      aria-label="新闻原文"
      ref={dialog}
      onCancel={close}
      onClick={(e) => {
        if (e.target === dialog.current) close()
      }}
    >
      <section>
        <div className="rs-reader-tools">
          <BookOpen size={16} /> 新闻原文
          <div className="rs-end" />
          {article && (
            <button
              className="primary"
              disabled={digest.busy || browser.busy}
              onClick={() => (show && result ? setShow(false) : summarize())}
            >
              <Sparkles size={15} />
              {digest.busy
                ? '本机解读中…'
                : result
                  ? show
                    ? '收起解读'
                    : '查看本篇解读'
                  : '用此原文解读'}
            </button>
          )}
          <button
            aria-label="缩小字号"
            title="缩小字号"
            disabled={size <= 14}
            onClick={() => resize(size - 1)}
          >
            <Minus size={15} />
          </button>
          <small aria-live="polite">{size} px</small>
          <button
            aria-label="放大字号"
            title="放大字号"
            disabled={size >= 24}
            onClick={() => resize(size + 1)}
          >
            <Plus size={15} />
          </button>
          {canBrowse && (
            <button
              type="button"
              disabled={t.busy || browser.busy || digest.busy}
              onClick={openBrowser}
              title="在内置浏览器中打开，可导入可见正文"
            >
              <Globe size={15} />
              {browser.busy ? '浏览器已打开' : '打开内置浏览器'}
            </button>
          )}
          <button aria-label="关闭原文" onClick={close}>
            <X size={15} />
          </button>
        </div>
        <article ref={content}>
          <small>
            {article?.host || story.source}　·　
            {story.dateOnly
              ? story.dateOnly + ' · 仅日期'
              : (story.filing ? '受理 ' : '发布 ') +
                date(article?.published || story.published) +
                '（本机时间）'}
          </small>
          <h2>{article?.title || story.title}</h2>
          {browser.busy ? (
            <div className="rs-note">请在内置浏览器中点击「导入可见正文」。直接关窗会保留当前内容。</div>
          ) : (
            browser.notice
          )}
          {show && (
            <div className="rs-reading-result">
              {digest.busy ? (
                <small>已将本篇正文交给本机解读队列，无需再次访问发布方。</small>
              ) : (
                digest.notice
              )}
              {result?.full ? (
                <>
                  <strong>{result.title}</strong>
                  <p>{result.summary}</p>
                  <ul>
                    {result.points.map((point, i) => (
                      <li key={i}>{point}</li>
                    ))}
                  </ul>
                  {result.checkNumbers && <small className="gold">数字或单位请对照原文。</small>}
                  <div>
                    <small>
                      {[result.model, result.at && '本机生成于 ' + date(result.at)]
                        .filter(Boolean)
                        .join(' · ')}
                    </small>
                  </div>
                </>
              ) : (
                result && <small>{result.reason}</small>
              )}
            </div>
          )}
          {!article && t.busy ? (
            <div className="rs-note">
              {mode === 'paste' ? '正在检查正文…' : '正在读取原文，遇到 403 时会自动尝试后台网页…'}
            </div>
          ) : article ? (
            <div style={{ fontSize: size }}>
              {article.text.split('\n').map((line, i) => (
                <p key={i}>{line}</p>
              ))}
            </div>
          ) : (
            <>
              {t.notice}
              <div className="rs-fallback">
                <p>暂未取得可用全文。{canBrowse && '可从上方内置浏览器导入可见正文，登录状态独立。'}</p>
                <div className="rs-row">
                  <button disabled={browser.busy} onClick={() => loadArticle('reader')}>
                    重新读取原文
                  </button>
                </div>
                <details open={mode === 'paste' || !!body}>
                  <summary>手动粘贴原文</summary>
                  <p>
                    请核对上方标题，只粘贴本篇已获授权的完整正文。导入后自选股新闻可按当前设置自动解读。
                  </p>
                  <textarea
                    aria-label="本篇新闻完整正文"
                    rows={8}
                    placeholder="在此粘贴正文，不含登录信息或评论"
                    value={body}
                    onChange={(e) => setBody(e.target.value)}
                  />
                  <div className="rs-row">
                    <small className={body.length > 120000 ? 'gold' : undefined}>
                      {body.length.toLocaleString()} / 120,000 字符
                    </small>
                    <button
                      className="primary"
                      disabled={browser.busy || !body.trim() || body.length > 120000}
                      onClick={() => loadArticle('paste')}
                    >
                      确认是本篇全文并导入
                    </button>
                  </div>
                </details>
              </div>
            </>
          )}
        </article>
      </section>
    </dialog>
  )
}
