import { macroTime } from './macroShared'
import { Link } from './researchShared'
import { num, type Price } from './macroReport'

function contracts(x: number | null, signed = false) {
  if (x == null) return '—'
  return (signed && x > 0 ? '+' : '') + num(x, 0) + ' 手'
}

export function MarketReports({ price: p }: { price: Price }) {
  const { cot, auction } = p
  return (
    <>
      {auction && (
        <section className="mc-disclosure" aria-label="10 年期国债拍卖">
          <div className="rs-row">
            <b>美国财政部 · 10 年期国债{auction.reopening ? '续发' : '新发'}</b>
            <small>
              拍卖日 {auction.date}　到期日 {auction.maturity}
            </small>
            <small className="rs-end">
              本机取得 {macroTime(auction.at)} 美东 <Link url={auction.url} />
            </small>
          </div>
          <dl>
            <div>
              <dt>公告面值</dt>
              <dd>{num(auction.amount / 1e8, 1)} 亿美元</dd>
            </div>
            <div>
              <dt>最高中标收益率</dt>
              <dd>{num(auction.highYield, 3)}%</dd>
            </div>
            <div>
              <dt>投标倍数</dt>
              <dd>
                {num(auction.bidCover)} <small>前次 {num(auction.previousBidCover)}</small>
              </dd>
            </div>
            <div>
              <dt>间接投标获配占比</dt>
              <dd>{auction.indirect == null ? '—' : num(auction.indirect) + '%'}</dd>
            </div>
          </dl>
          <small>占比以发行规模内竞争性获配额为分母。间接投标人包含多类机构，不代表海外需求总量。</small>
        </section>
      )}
      {cot && (
        <section className="mc-disclosure" aria-label="CFTC 期货持仓">
          <div className="rs-row">
            <b>CFTC · {cot.name}</b>
            <small>
              {cot.group}　持仓日 {cot.date}
            </small>
            <small className="rs-end">
              本机取得 {macroTime(cot.at)} 美东 <Link url={cot.url} />
            </small>
          </div>
          <dl>
            <div>
              <dt>净持仓</dt>
              <dd>{contracts(cot.net, true)}</dd>
            </div>
            <div>
              <dt>较上周增减</dt>
              <dd>{contracts(cot.weekly, true)}</dd>
            </div>
            <div>
              <dt>未平仓合约</dt>
              <dd>{contracts(cot.openInterest)}</dd>
            </div>
            <div>
              <dt>净持仓占未平仓量</dt>
              <dd>{num(cot.share)}%</dd>
            </div>
          </dl>
          <small>
            仅含期货，正值为净多，负值为净空。
            {p.key === 'DGS10'
              ? '美债期货头寸对应价格方向，收益率通常与价格反向。'
              : '持仓可用于对冲，不能直接推断价格方向。'}
          </small>
        </section>
      )}
    </>
  )
}
