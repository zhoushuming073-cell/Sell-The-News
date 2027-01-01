import { useEffect, useState } from 'react'
import { BriefcaseBusiness, Plus, RefreshCw, ShieldCheck, TriangleAlert } from 'lucide-react'
import { Loading } from '../Loading'
import { api, num, pct, type Actions, type PaperPortfolio } from './types'

export function Portfolio({ actions, initial }: { actions: Actions; initial?: PaperPortfolio[] }) {
  const [books, setBooks] = useState(initial)
  const [selected, select] = useState('')
  const [revision, refresh] = useState(0)
  const [loading, setLoading] = useState(!initial)
  const [error, fail] = useState('')
  const id = books?.find((b) => b.id === selected)?.id ?? books?.[0]?.id
  // Either list can finish first. Only the first load may use a library snapshot.
  const seed = revision === 0 ? initial : undefined
  useEffect(() => {
    if (seed) {
      setBooks((previous) => previous ?? seed)
      fail('')
      setLoading(false)
      return
    }
    let current = true
    setLoading(true)
    fail('')
    api<PaperPortfolio[]>('paper', { action: 'list' })
      .then((next) => {
        if (current) setBooks(next)
      })
      .catch((e) => {
        if (current) fail(String(e))
      })
      .finally(() => {
        if (current) setLoading(false)
      })
    return () => {
      current = false
    }
  }, [revision, seed])
  const load = () => refresh((r) => r + 1)
  const create = () => {
    actions.ask(
      '新建纸面组合',
      '输入组合名称和初始资金，格式为 核心组合,100000',
      async (text) => {
        const [name, capital] = text.split(',').map((x) => x.trim())
        const value = Number(capital)
        if (!name || !Number.isFinite(value) || value <= 0) {
          actions.fail('请输入有效的组合名称和初始资金')
          return
        }
        try {
          await api('paper', { action: 'create', name, capital: value })
          load()
          await actions.refresh()
        } catch (e) {
          actions.fail(e)
        }
      },
      '核心组合,100000',
    )
  }
  return (
    <section className="portfolio-page">
      <div className="tools">
        <strong>
          <BriefcaseBusiness size={17} /> 纸面组合
        </strong>
        <small>本地账本 · 只记录模拟交易，不连接券商</small>
        <button onClick={load} disabled={loading}>
          <RefreshCw size={14} /> 刷新
        </button>
        <button className="primary" onClick={create}>
          <Plus size={14} /> 新建组合
        </button>
      </div>
      {error && (
        <div className="banner" role="alert">
          组合列表读取失败 · {error}
        </div>
      )}
      <div className="portfolio-grid">
        {books && books.length > 0 && (
          <aside className="portfolio-list">
            <h3>
              组合列表 <small>{books.length}</small>
            </h3>
            {books.map((book) => (
              <button
                key={book.id}
                className={id === book.id ? 'selected' : ''}
                onClick={() => select(book.id)}
              >
                <b>{book.name}</b>
                <small>{num(book.capital, 0)}</small>
              </button>
            ))}
          </aside>
        )}
        <div className="portfolio-detail">
          {id ? (
            <Book key={id} id={id} revision={revision} />
          ) : loading ? (
            <Loading label="正在读取组合列表…" variant="cards" />
          ) : (
            !error && (
              <div className="blank">
                <BriefcaseBusiness size={30} />
                <h2>暂无纸面组合</h2>
                <p>点击「新建组合」建立本地模拟账本。</p>
              </div>
            )
          )}
        </div>
      </div>
    </section>
  )
}

function Book({ id, revision }: { id: string; revision: number }) {
  const [selected, setSelected] = useState<PaperPortfolio>()
  const [error, fail] = useState('')
  useEffect(() => {
    let current = true
    fail('')
    api<PaperPortfolio>('paper', { action: 'snapshot', id })
      .then((next) => {
        if (current) setSelected(next)
      })
      .catch((e) => {
        if (current) fail(String(e))
      })
    return () => {
      current = false
    }
  }, [id, revision])
  if (error)
    return (
      <div className="banner" role="alert">
        组合快照读取失败 · {error}
      </div>
    )
  if (!selected) return <Loading label="正在读取组合快照…" variant="cards" />
  return (
    <>
      <div className="portfolio-kpis">
        <div>
          <small>净资产</small>
          <b>{num(selected.equity ?? selected.capital)}</b>
        </div>
        <div>
          <small>现金</small>
          <b>{num(selected.cash)}</b>
        </div>
        <div>
          <small>已实现盈亏</small>
          <b className={(selected.realizedPnl ?? 0) < 0 ? 'neg' : 'pos'}>{num(selected.realizedPnl)}</b>
        </div>
        <div>
          <small>组合暴露</small>
          <b>{pct(selected.risk?.grossRatio)}</b>
        </div>
      </div>
      <div className="section-title">
        <strong>持仓与限额</strong>
        <span className={selected.risk?.ok ? 'risk-ok' : 'risk-bad'}>
          {selected.risk?.ok ? (
            <>
              <ShieldCheck size={14} /> 风险限额正常
            </>
          ) : (
            <>
              <TriangleAlert size={14} /> 有限额触发
            </>
          )}
        </span>
      </div>
      {selected.positions?.length ? (
        <table>
          <thead>
            <tr>
              <th>标的</th>
              <th>数量</th>
              <th>市值</th>
              <th>浮动盈亏</th>
              <th>权重</th>
            </tr>
          </thead>
          <tbody>
            {selected.positions.map((row) => (
              <tr key={row.symbol}>
                <td>{row.symbol}</td>
                <td>{num(row.qty, 4)}</td>
                <td>{num(row.marketValue)}</td>
                <td className={row.pnl < 0 ? 'neg' : 'pos'}>{num(row.pnl)}</td>
                <td>{pct(row.weight)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <p className="help">当前没有持仓。交易录入接口会拒绝现金不足、库存不足和风险限额超限的操作。</p>
      )}
    </>
  )
}
