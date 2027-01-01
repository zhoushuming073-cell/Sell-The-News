import { useMemo, useState } from 'react'
import { num, pct, type RecordRow, type Result, type Run, type RunManifest } from './types'
import { Rows } from './Review'
import { replayCaveat, shortId } from './planBuilder'
import './executionAudit.css'

const priceError = (n: number) => (n === 0 ? '0' : n > 0 && n < 0.0001 ? '< 0.0001' : num(n, 4))

export function ExecutionSummary({
  res,
  run,
  manifest,
}: {
  res: Result
  run: Run
  manifest?: RunManifest
}) {
  const { channels: rows, protection: p, execution: x, renames } = res.audit || {}
  const id = manifest?.channels?.fingerprint
  const config = run.config
  return (
    <>
      {rows && (
        <>
          <h3>信号覆盖与订单</h3>
          <p>{replayCaveat(config, rows.priceAdjustment ?? manifest?.channels?.priceAdjustment)}</p>
          <p>
            {config.signalSource === 'market' ? '动态市场' : '固定名单'} · {num(rows.symbols, 0)} 个代码
            · {rows.days} 日{'　'}
            <span title={rows.fingerprint}>内容指纹 {shortId(rows.fingerprint)}</span>
            {id && (
              <strong className={id === rows.fingerprint ? 'pos' : 'neg'}>
                　{rows.fingerprint === id ? '与封存清单一致' : '与封存清单不符'}
              </strong>
            )}
          </p>
          <p>
            封存 {num(rows.rows, 0)} 条，策略可读 {num(rows.covered, 0)} 条，历史不足{' '}
            {num(rows.missing, 0)} 条，无可交易报价 {num(rows.noQuote, 0)} 条。
          </p>
          <p>
            {rows.priceAdjustment === 'asof_raw' && rows.checkedRaw != null
              ? '与执行日线核对 ' +
                num(rows.checkedRaw, 0) +
                ' 条收盘原价，最大差额 ' +
                priceError(rows.maxCloseError ?? 0) +
                ' 美元。'
              : num(rows.scaled, 0) + ' 条已按当日原价换算价位。'}
            {manifest?.channels?.omitted
              ? '另有 ' + num(manifest.channels.omitted, 0) + ' 条记录未纳入封存。'
              : ''}
            可读行包含无通道的判断。
          </p>
          <p>
            通道买入 {rows.entered} 笔，次开到中线或超限价跳过 {rows.skippedOpen} 笔。
          </p>
          {!!rows.identityChanges && <p>同代码出现不同发行人 {rows.identityChanges} 次，已隔离历史。</p>}
        </>
      )}
      {!!renames?.length && (
        <>
          <h3>持仓更名</h3>
          <p>保留原持仓、成本和交易代码。更名日起使用新代码行情，不再按原代码单独建仓。</p>
          {renames.map((event) => (
            <p key={event.actionId}>
              {event.date}　{event.symbol} → {event.quoteSymbol}　{num(event.qty, 4)} 股　CUSIP{' '}
              {event.cusip}
            </p>
          ))}
        </>
      )}
      {p && (
        <>
          <h3>日线成交假设</h3>
          <p>
            次日开盘成交，建仓当天计第 1 日。
            {config.maxDays
              ? '持有满 ' + config.maxDays + ' 个交易日仍未卖出，收盘退出。'
              : '不限持有天数。'}
            隔夜跳空优先，日内双触按{config.path === 'optimistic' ? '止盈' : '止损'}优先处理。
          </p>
          <p>
            检查 {num(p.checked, 0)} 次，触中线 {p.midExits} 笔，到期 {p.timeouts} 笔，首日离场{' '}
            {p.sameDayExits} 笔，路径冲突 {p.conflicts} 笔。各项可重叠。
          </p>
          <p>日线无法还原盘中先后顺序、竞价排队和部分成交。期末持仓按估值计入净值。</p>
        </>
      )}
      {x && (
        <>
          <h3>交易与账户复核</h3>
          <p>
            复核 {x.days} 个交易日、{x.fills} 笔成交。核对价格 {x.checkedPrices} 笔，其中开盘入场{' '}
            {x.checkedOpenEntries} 笔、保护单退出 {x.checkedBracketExits} 笔。
          </p>
          <p>
            最大差额（美元）　现金 {priceError(x.maxCashError)}　净值 {priceError(x.maxNavError)}　费用{' '}
            {priceError(x.maxFeeError)}
          </p>
          {x.checkedActions != null && (
            <p>
              持仓股息和拆股复核 {num(x.checkedActions, 0)} 次。
              {config.dividend === 'payable'
                ? '股息发放前计入应收，缺少发放日的保留为应收。'
                : '股息按除息日可用。'}
              {rows?.priceAdjustment === 'asof_raw' && '迟报股息按除息前持股在获知日收盘入账。'}
              {!!x.lateDistributions &&
                '迟报股息 ' + x.lateDistributions + ' 笔，共 ' + num(x.lateIncome, 4) + ' 美元。'}
            </p>
          )}
          <p>
            平均开盘仓位 {pct(x.openUtilization)}　平均收盘仓位 {pct(res.metrics.utilization)}
            　最高开盘仓位 {pct(x.maxOpenExposure)}
          </p>
          <p className={x.terminalStale ? 'neg' : ''}>
            持仓缺价 {x.staleDays} 日，涉及 {x.staleSymbols.length} 个代码，最高 {num(x.maxStaleValue)}{' '}
            USD，期末 {num(x.terminalStale)} USD。
            {x.terminalStale ? '终值包含沿用的历史价格，实际可变现价值不确定。' : ''}
          </p>
          {x.staleSymbols.length > 0 && <p>缺价代码　{x.staleSymbols.join('、')}</p>}
        </>
      )}
    </>
  )
}

const phases: Record<string, string> = { open: '开盘', range: '盘中', close: '收盘' }
const kinds: Record<string, string> = {
  guard: '保护单',
  channel: '通道入场',
  open: '开盘单',
  close: '收盘单',
  target: '目标持仓',
}
function viewOrder(o: RecordRow): RecordRow {
  const f = (o.factors || {}) as RecordRow
  return {
    ...o,
    score: f.score,
    model: f.model,
    nextMiddle: f.nextMiddle,
    openingLimit: f.openingLimit,
    age: f.age,
    stop: f.stop,
    take: f.take,
    mid: f.mid,
    phase: String(o.detail || '').includes(':gap') ? '开盘跳空' : phases[String(o.phase)] || o.phase,
    kind: kinds[String(o.kind)] || o.kind,
    reason: o.status !== '成交' && o.detail ? o.detail : o.reason,
  }
}
const filters: Record<string, (o: RecordRow) => boolean> = {
  全部: () => true,
  开仓成交: (o) => o.status === '成交' && Number(o.qty) > 0,
  次开超限: (o) => o.status !== '成交' && String(o.detail || o.reason || '').includes('开盘达到中线'),
  触中线: (o) => o.reason === '触中线',
  当日离场: (o) => o.status === '成交' && (o.factors as RecordRow | undefined)?.age === 1,
  到期离场: (o) => o.reason === '持有期限',
  跳空: (o) => String(o.detail || '').includes(':gap'),
  双触发: (o) => !!o.ambiguous,
  未成交: (o) => ['拒绝', '取消'].includes(String(o.status)),
}
export function ExecutionAudit({
  res,
  run,
  manifest,
}: {
  res: Result
  run: Run
  manifest?: RunManifest
}) {
  const [which, filter] = useState('全部')
  const [query, setQuery] = useState('')
  const events = useMemo(
    () => res.orders.filter((o) => ['成交', '拒绝', '取消'].includes(String(o.status))),
    [res.orders],
  )
  const selection = useMemo(() => {
    const q = query.trim().toUpperCase()
    return events
      .filter(
        (o) =>
          filters[which](o) &&
          (!q ||
            [o.date, o.signal, o.symbol, o.quoteSymbol, o.reason, o.detail].some((v) =>
              String(v || '')
                .toUpperCase()
                .includes(q),
            )),
      )
      .map(viewOrder)
  }, [events, which, query])
  const x = res.audit?.execution
  const p = res.audit?.protection
  const ch = res.audit?.channels
  const stats = [
    ['平均开盘仓位', pct(x?.openUtilization ?? res.metrics.openUtilization)],
    ['平均收盘仓位', pct(res.metrics.utilization)],
    ...(ch
      ? [
          ['通道买入', num(ch.entered, 0), '开仓成交'],
          ['次开超限跳过', num(ch.skippedOpen, 0), '次开超限'],
          ['触中线退出', num(ch.midExits, 0), '触中线'],
        ]
      : [
          ['到期离场', num(p?.timeouts, 0), '到期离场'],
          ['日线保护检查', num(p?.checked, 0)],
          ['双触发', num(p?.conflicts, 0), '双触发'],
        ]),
    ['当日离场', num(p?.sameDayExits, 0), '当日离场'],
  ]
  return (
    <div className="execution-audit">
      <div className="strip">
        {stats.map(([name, value, key]) => (
          <div key={name}>
            {key ? (
              <button onClick={() => filter(key === which ? '全部' : key)} aria-pressed={key === which}>
                <small>{name}</small>
                <b>{value}</b>
              </button>
            ) : (
              <>
                <small>{name}</small>
                <b>{value}</b>
              </>
            )}
          </div>
        ))}
      </div>
      {x && x.terminalStale > 0 && (
        <div className="help neg">期末持仓缺价 {num(x.terminalStale)} USD，终值包含历史估价。</div>
      )}
      <div className="tools">
        <select aria-label="核验类别" value={which} onChange={(e) => filter(e.target.value)}>
          {Object.keys(filters)
            .filter((k) => !!ch || !['触中线', '次开超限'].includes(k))
            .map((k) => (
              <option key={k}>{k}</option>
            ))}
        </select>
        <input
          type="search"
          aria-label="筛选核验记录"
          placeholder="代码、日期或原因"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
        <small>
          {selection.length} / {events.length} 条
        </small>
        <div className="spacer" />
        <button
          onClick={() => {
            setQuery('')
            filter('全部')
          }}
        >
          清空筛选
        </button>
      </div>
      <div className="scroll">
        <details className="run-audit">
          <summary>
            成交规则与二次核算 {x ? ' · ' + x.fills + ' 笔成交 · ' + x.staleDays + ' 个持仓缺价日' : ''}
          </summary>
          <ExecutionSummary res={res} run={run} manifest={manifest} />
        </details>
        <Rows
          key={which + query}
          rows={selection}
          keys={
            'date symbol status reason fill phase signal ' +
            (ch ? 'model score nextMiddle openingLimit mid ' : '') +
            'take stop age ambiguous qty fee slip id'
          }
        />
      </div>
    </div>
  )
}
