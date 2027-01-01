"""Corporate actions for the dated raw-price channel dictionary.

Legacy callbacks retain their original handling. In this mode adjustments
are applied only after both their effective and processing dates arrive.
"""

from bisect import bisect_left
from datetime import date
from itertools import groupby
from math import isclose, isfinite
import json
from quote_links import proven_rename


def confirmed_spinoff(payload, symbol, ex, record):
    """Conservatively bound eligibility, including transferred rights."""
    if not payload or not ex or not record:
        return None
    try:
        fields = json.loads(payload)
    except (TypeError, ValueError):
        return None
    if not (
        isinstance(fields, dict)
        and fields.get("source_symbol") == symbol
        and fields.get("ex_date") == ex
        and fields.get("record_date") == record
        and "due_bill_redemption_date" in fields
    ):
        return None
    redeem = fields["due_bill_redemption_date"]
    due = [fields.get(k) for k in ("due_bill_on_date", "due_bill_off_date")]
    if any(due) and not redeem:
        return None
    bounds = [ex, record]
    if redeem:
        bounds.extend(d for d in (redeem, *due, fields.get("payable_date")) if d)
    try:
        if any(date.fromisoformat(d).isoformat() != d for d in bounds):
            return None
    except (TypeError, ValueError):
        return None
    return min(bounds), max(bounds)


def read_timed_actions(feed):
    dates = feed.calendar
    sessions = set(dates)
    paths = feed.files["actions"]
    columns = {
        r[0]
        for r in feed.db.execute(
            "DESCRIBE SELECT * FROM read_parquet(?)", [paths]
        ).fetchall()
    }
    optional = ",".join(
        c if c in columns else f"NULL AS {c}"
        for c in (
            "special",
            "related_symbol",
            "cusip",
            "related_cusip",
            "cash_rate",
            "record_date",
        )
    )
    payload = (
        "CASE WHEN action_type='spin_off' THEN raw_json END"
        if "raw_json" in columns
        else "NULL"
    )
    # For a named subset also load the possible replacement feeds. They
    # are neither tradable nor visible unless independently selected in
    # today's immutable signal snapshot.
    if not feed.cfg["market"] and "related_symbol" in columns:
        targets = feed.db.execute(
            """SELECT DISTINCT related_symbol FROM read_parquet(?)
            WHERE action_type='name_change' AND symbol IN (SELECT unnest(?))
            AND process_date BETWEEN ? AND ? AND related_symbol IS NOT NULL""",
            [paths, feed.names, dates[0], dates[-1]],
        ).fetchall()
        feed.names = sorted(set(feed.names).union(s for (s,) in targets))
    scope = "" if feed.cfg["market"] else "AND symbol IN (SELECT unnest(?))"
    args = [] if feed.cfg["market"] else [feed.names]
    query = f"""WITH e AS (
      SELECT coalesce(ex_date,effective_date,process_date)::VARCHAR AS ex,
        process_date::VARCHAR AS stamp, symbol,action_type,rate,new_rate,old_rate,
        payable_date::VARCHAR AS payable,action_id,{optional}, {payload} AS payload
      FROM read_parquet(?) WHERE symbol IS NOT NULL {scope})
      SELECT ex,symbol,greatest(ex,stamp) AS known,action_type,rate,new_rate,old_rate,
             payable,action_id,special,stamp,related_symbol,cusip,related_cusip,cash_rate,
             record_date::VARCHAR,payload
      FROM e WHERE greatest(ex,stamp) BETWEEN ? AND ?
      ORDER BY ex,symbol,known,action_type,action_id,rate,new_rate,old_rate,payable"""
    cur = feed.db.execute(query, [paths, *args, dates[0], dates[-1]])

    def stream():
        while batch := cur.fetchmany(8192):
            yield from batch

    audit = feed.audit
    late_symbols = set()
    audit.update(actions=0, lateCash=0, blockedActions=0, duplicateActions=0)
    for (ex, symbol), rows in groupby(stream(), key=lambda r: (r[0], r[1])):
        split = None
        cash = set()
        ids = set()
        for (
            _,
            _,
            known,
            kind,
            rate,
            new,
            old,
            payable,
            key,
            extra,
            stamp,
            target,
            cusip,
            related,
            cash_rate,
            record,
            payload,
        ) in rows:
            day = dates[bisect_left(dates, known)]
            audit["actions"] += 1
            if key is not None and key in ids:
                action = (symbol, "unverified_action", 0.0, ex)
            elif not stamp:
                action = (symbol, "unknown_action_date", 0.0, ex)
            elif (
                kind == "name_change"
                and ex == day
                and proven_rename(
                    symbol, target, cusip, related, key, (rate, new, old, cash_rate)
                )
            ):
                action = (symbol, "rename", 0.0, ex, target, cusip, str(key))
            elif (
                kind == "spin_off"
                and ex < day
                and (ex in sessions or ex < dates[0])
                and (window := confirmed_spinoff(payload, symbol, ex, record))
                and window[1] <= day
            ):
                # A post-record purchase has no entitlement. Accounts with
                # record-day exposure must still stop for valuation.
                action = (symbol, kind, 0.0, ex, *window)
            elif kind in ("forward_split", "reverse_split", "stock_dividend"):
                ratio = (
                    rate
                    if kind == "stock_dividend"
                    else (new / old if old and new else None)
                )
                if split is not None and ratio and isclose(split, ratio, rel_tol=1e-10):
                    # E.g. DIT has both a stock dividend and a forward split.
                    audit["duplicateActions"] += 1
                    continue
                if (
                    split is not None
                    or cash
                    or not ratio
                    or not isfinite(ratio)
                    or ratio <= 0
                    or kind == "reverse_split"
                    and ratio >= 1
                    or kind != "reverse_split"
                    and ratio <= 1
                ):
                    action = (symbol, "unverified_split", 0.0, ex)
                elif day != ex:
                    # Do not infer the date of a delayed split from later prices.
                    action = (symbol, "late_split", 0.0, ex)
                    late_symbols.add(symbol)
                else:
                    split = ratio
                    action = (symbol, "split", ratio)
            elif kind == "cash_dividend":
                if ex <= dates[0]:
                    continue
                if (rate, extra) in cash:
                    audit["duplicateActions"] += 1
                    continue
                if (
                    not rate
                    or not isfinite(rate)
                    or rate <= 0
                    or split is not None
                    or ex not in sessions
                ):
                    action = (symbol, "unverified_dividend", 0.0, ex)
                elif day == ex:
                    cash.add((rate, extra))
                    action = (symbol, "dividend", float(rate), payable)
                else:
                    cash.add((rate, extra))
                    audit["lateCash"] += 1
                    action = (symbol, "late_dividend", float(rate), payable, ex)
            else:
                audit[kind] = audit.get(kind, 0) + 1
                action = (symbol, kind, 0.0, ex)
            if action[1] not in ("split", "dividend", "late_dividend", "rename"):
                audit["blockedActions"] += 1
                if symbol in feed.bench:
                    raise ValueError(
                        f"{day} {symbol} 基准公司行动日期或对价不明，无法估值"
                    )
            if key is not None:
                ids.add(key)
            feed.actions[day].append(action)
    # Some notices are corrections published years after the old ticker was
    # retired. Keep the dated exchange evidence private. It can only validate
    # an independently observed NEW issuer epoch when that notice arrives.
    feed.retirements = {}
    if (
        late_symbols
        and {"cusip", "related_cusip", "related_symbol", "cash_rate"} <= columns
    ):
        for s, boundary, target, cusip, related, key, *terms in feed.db.execute(
            """SELECT symbol,process_date::VARCHAR,related_symbol,cusip,related_cusip,
                      action_id,rate,new_rate,old_rate,cash_rate
               FROM read_parquet(?) WHERE action_type='name_change'
               AND symbol IN (SELECT unnest(?)) AND process_date <= ?
               AND coalesce(ex_date,effective_date,process_date)=process_date""",
            [paths, sorted(late_symbols), dates[-1]],
        ).fetchall():
            event = (s, boundary)
            if event not in feed.retirements and proven_rename(
                s, target, cusip, related, key, terms
            ):
                feed.retirements[event] = dict(
                    date=boundary, old=s, new=target, cusip=cusip, actionId=str(key)
                )
            else:
                # Conflicting or duplicate evidence cannot clear an unresolved event.
                feed.retirements[event] = None
    feed.warnings.add(
        "公司行动最早在生效日及处理日都已到达后可见。迟报现金股息按除息日前持股在获知日收盘入账，基准同口径。"
    )
    if audit["duplicateActions"]:
        feed.warnings.add("同日同倍率送股与拆股、重复同额同类别现金股息仅计一次。")


class DatedIncome:
    """Map an ex-date to its preceding owners without knowing future amounts."""

    def __init__(self):
        self.owners = {}
        self.last_held = {}
        self.exposure = {}

    def remember(self, x, s, fill=None):
        self.last_held[s] = x.date
        prior, epoch, _ = getattr(getattr(x, "tape", None), "identities", {}).get(
            s, ("", None, None)
        )
        confirmed = (
            epoch if epoch and epoch != "origin" and epoch <= prior < x.date else None
        )
        state = self.exposure.setdefault(s, {}).setdefault(
            x.date,
            dict(
                day=x.date,
                epoch=confirmed,
                knownOn=prior,
                openingQty=0.0,
                openingCost=0.0,
                tradedQty=0.0,
                tradedNotional=0.0,
                netQty=0.0,
            ),
        )
        if fill is None:
            state["openingQty"] = sum(lot["qty"] for lot in x.lots[s])
            state["openingCost"] = sum(lot["qty"] * lot["basis"] for lot in x.lots[s])
        else:
            state["tradedQty"] += abs(fill["qty"])
            state["tradedNotional"] += abs(fill["qty"] * fill["fill"])
            state["netQty"] += fill["qty"]

    def separate_issuer(self, x, s, ex):
        """A delayed correction can be unrelated to a reused ticker.

        Require independently dated security changes and complete closed
        ownership cycles. The quantity and FIFO basis must carry overnight
        exactly, including days with a same-session entry and exit.
        """
        if s in getattr(x, "positions", {}):
            return False
        dates = self.exposure.get(s, {})
        after = [r for t, r in dates.items() if t >= ex]
        if not after or self.last_held.get(s) != after[-1]["day"]:
            return False
        proof = {}
        qty = cost = 0.0
        for r in after:
            epoch = r["epoch"]
            evidence = x.feed.retirements.get((s, epoch))
            if not (
                epoch
                and ex < epoch <= r["knownOn"] < r["day"] < x.date
                and evidence
                and isclose(qty, r["openingQty"], abs_tol=1e-7, rel_tol=1e-12)
                and isclose(cost, r["openingCost"], abs_tol=1e-6, rel_tol=1e-12)
                and r["openingQty"] + r["tradedQty"] > 0
                and r["openingCost"] + r["tradedNotional"] > 0
                and isclose(
                    r["openingQty"] + r["netQty"],
                    r["closingQty"],
                    abs_tol=1e-7,
                    rel_tol=1e-12,
                )
            ):
                return False
            qty, cost = r["closingQty"], r["closingCost"]
            if (qty > 0) != (cost > 0):
                return False
            proof[epoch] = evidence
        if qty or cost:
            return False
        x.feed.audit.setdefault("priorIssuerCorrections", []).append(
            dict(
                symbol=s,
                ex=ex,
                reported=x.date,
                exposure=after,
                changes=list(proof.values()),
            )
        )
        return True

    def start(self, x):
        current = {}
        for s, lots in x.lots.items():
            if lots:
                self.remember(x, s)
                current[s] = [(l["id"], l["qty"], l["factor"]) for l in lots]
        self.owners[x.date] = current

    def settle(self, x, actions, bars):
        # An opening order may fill and close again during this session.
        for row in x.fills:
            self.remember(x, row["symbol"], row)
        for s in set(self.owners.get(x.date, {})) | {row["symbol"] for row in x.fills}:
            state = self.exposure[s][x.date]
            lots = getattr(x, "lots", {}).get(s, ())
            state["closingQty"] = sum(lot["qty"] for lot in lots)
            state["closingCost"] = sum(lot["qty"] * lot["basis"] for lot in lots)
        total = 0.0
        for s, kind, rate, *info in actions:
            if kind in ("split", "dividend"):
                continue
            if kind == "rename":
                ex, target, cusip, uid = info
                if self.last_held.get(target, "") >= ex:
                    raise ValueError(
                        f"{x.date} {s} 更名时 {target} 存在原持仓或成交，不能合并发行人"
                    )
                if any(r["symbol"] == s and r["qty"] > 0 for r in x.fills):
                    raise ValueError(f"{x.date} {s} 更名时原代码买单无法确认延续")
                lots = self.owners.get(ex, {}).get(s)
                if lots:
                    qty = sum(n for _, n, _ in lots)
                    detail = f"{x.date} 持仓 {s} 更名为 {target}，CUSIP {cusip} 未变，沿用原持仓与成本，按 {target} 真实行情撮合"
                    x.log(detail)
                    x.warnings.add(detail)
                    x.feed.audit.setdefault("renames", []).append(
                        dict(
                            date=ex,
                            symbol=s,
                            quoteSymbol=target,
                            cusip=cusip,
                            actionId=uid,
                            qty=qty,
                            close=bars[s].close if s in bars else None,
                        )
                    )
                x.history.pop(target, None)
                continue
            if kind != "late_dividend":
                ex = info[0]
                if kind == "late_split" and self.separate_issuer(x, s, ex):
                    detail = f"{s} 的 {ex} 拆股于 {x.date} 补录，已核对更名记录与每笔成交身份，旧发行人事件不调新持股"
                    x.log(detail)
                    x.warnings.add(detail)
                    continue
                x.history.pop(s, None)
                if kind == "spin_off" and len(info) == 3:
                    _, first, last = info
                    if any(first <= t <= last for t in self.exposure.get(s, {})):
                        raise ValueError(
                            f"{x.date} {s} 涉及 spin_off 权益区间 {first} 至 {last}，无法可靠计价"
                        )
                    if self.last_held.get(s, "") > ex:
                        detail = f"{s} 于 {x.date} 收到 {ex} 分拆通知，权益区间 {first} 至 {last} 无持仓或成交，不计派股"
                        x.log(detail)
                        x.warnings.add(detail)
                    continue
                if self.last_held.get(s, "") >= ex:
                    raise ValueError(
                        f"{x.date} {s} 确认跨越未可靠建模的公司行动 {kind}，原始日期 {ex}，无法结算"
                    )
                continue
            payable, ex = info
            lots = self.owners.get(ex, {}).get(s, ())
            if not lots:
                continue
            amount = 0.0
            for entry, qty, factor in lots:
                gross = qty * rate
                per_original = rate * factor
                allocated = 0.0
                for lot in x.lots.get(s, ()):
                    if lot["id"] != entry:
                        continue
                    earned = lot["qty"] / lot["factor"] * per_original
                    lot["income"] += earned
                    allocated += earned
                    if s in x.open_channels:
                        from day_protection import adjust

                        adjust(
                            x.open_channels[s]["rail"],
                            "dividend",
                            per_original / lot["factor"],
                        )
                for trade in x.trades:
                    if trade["entryOrder"] != entry or trade["exitDate"] < ex:
                        continue
                    earned = trade["entryQty"] * per_original
                    trade["gross"] += earned
                    trade["net"] += earned
                    trade["income"] += earned
                    trade["ret"] = trade["net"] / (
                        trade["entryQty"] * trade["entry"] + trade["entryFee"]
                    )
                    allocated += earned
                if not isclose(gross, allocated, abs_tol=1e-6, rel_tol=1e-10):
                    raise ValueError(f"{x.date} {s} 除息日前持股无法与原成交逐笔匹配")
                amount += gross
            if x.cfg["dividend"] == "payable" and (not payable or payable > x.date):
                if not payable:
                    x.warnings.add("股息缺少发放日，保留为应收")
                x.due[payable or "9999-12-31"] += amount
            total += amount
            x.log(f"{s} 迟报股息 {amount:.6f} 美元，按 {ex} 除息日前持股结算")
        if total:
            # LEAN's built-in dividend applies to today's holdings. A late
            # notice instead credits the original beneficiaries, including
            # closed lots, directly through LEAN's native USD cash book.
            x.a.portfolio.cash_book["USD"].add_amount(total)
            x.a.portfolio.invalidate_total_portfolio_value()
            x.receivable = sum(x.due.values())
            x.capture_positions(bars, track=False)
