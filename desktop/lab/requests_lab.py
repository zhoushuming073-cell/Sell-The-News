"""Translate legacy strategy intents into LEAN tickets. No local fills."""

from math import floor, isfinite
import re
from day_protection import affordable, auction_limit, midpoint, rail_for


def submit(x, requests, bars):
    a, c = x.a, x.cfg
    nav = x.nav()
    planned = {s: p["qty"] for s, p in x.positions.items()}
    held = {s: p["price"] for s, p in x.positions.items()}
    changes = {}
    day_protection = c.get("dayProtection", False)
    links = getattr(getattr(x, "feed", None), "links", {})
    transferred = {links[old][0] for old in x.positions if old in links}
    next_day = (
        x.feed.calendar[len(x.days) + 1]
        if day_protection and len(x.days) + 1 < len(x.feed.calendar)
        else None
    )

    def finite_number(value):
        return type(value) in (int, float) and isfinite(value)

    def reject(r, description):
        x.orders.append(
            dict(r, date=x.date, signal=x.date, status="拒绝", detail=description)
        )
        x.log(r["symbol"] + " 拒绝 · " + description)

    for s, lots in list(x.lots.items()):
        if (
            not day_protection
            and lots
            and c["maxDays"]
            and len(x.days) - lots[0]["index"] + 1 >= c["maxDays"]
        ):
            changes[s] = dict(kind="open", symbol=s, qty=-planned[s], reason="持有期限")
    for req in requests:
        if (
            not isinstance(req, dict)
            or not isinstance(req.get("symbol"), str)
            or not re.fullmatch(r"[A-Z][A-Z0-9.-]{0,14}", req["symbol"])
        ):
            raise ValueError("委托缺少有效股票代码")
        s = req["symbol"]
        kind = req.get("kind")
        if not isinstance(kind, str):
            raise ValueError("委托类型无效")
        if kind == "cancel":
            if s in changes and changes[s]["reason"] != "持有期限":
                x.orders.append(
                    dict(
                        changes.pop(s),
                        date=x.date,
                        signal=x.date,
                        status="取消",
                        detail="主动撤单",
                    )
                )
            else:
                reject(req, "没有可撤委托")
            continue
        if s in changes:
            reject(req, "重复下单或风控优先")
            continue
        if s not in bars or bars[s].volume <= 0:
            reject(req, "缺失行情或零成交量")
            continue
        if kind == "market":
            kind = c["execution"]
        if day_protection and kind not in ("open", "channel"):
            raise ValueError("首日保护只适用于开盘入场，其他委托请关闭首日保护")
        if day_protection and not next_day:
            reject(req, "期末没有下一交易日，未提交")
            continue
        if kind not in ("open", "close", "stop", "limit", "take", "channel"):
            raise ValueError("未知委托类型 " + kind)
        if kind in ("limit", "take", "stop") and not (
            finite_number(req.get("price")) and req["price"] > 0
        ):
            raise ValueError("无效委托价格")
        old = planned.get(s, 0.0)
        if kind == "channel":
            if not day_protection or not c.get("signals"):
                raise ValueError("通道委托需要启用信号和首日保护")
            if old > 0:
                reject(req, "通道不重复建仓")
                continue
            rail = rail_for(req, x.today_signals.get(s, {}), len(x.days))
            if not rail or midpoint(rail, 1) <= 0:
                reject(req, "当日未通过该模型的结构审核或轨道交叉")
                continue
            if not finite_number(req.get("weight")) or req["weight"] <= 0:
                reject(req, "通道仓位必须为正")
                continue
            limit = auction_limit(midpoint(rail, 1)) if req["skip_mid"] else None
            if limit is not None and limit <= 0:
                reject(req, "中线以下没有有效报价档")
                continue
            req = dict(req, rail=rail, price=limit)
        if "weight" in req:
            w = req["weight"]
            if not finite_number(w) or w < 0:
                raise ValueError("持仓权重需为非负有限值")
            target = nav * min(w, c["maxWeight"]) / bars[s].close
            units = 1000000 if c["fractional"] else 1
            q = floor(target * units + 1e-9) / units - old
        else:
            if "qty" not in req:
                raise ValueError("委托缺少股数或目标权重")
            q = req["qty"]
        if (
            not finite_number(q)
            or old + q < -1e-7
            or (
                not c["fractional"] and abs(q - round(q)) > 1e-7 and abs(q + old) > 1e-7
            )
        ):
            reject(req, "无效股数或超出持仓")
            continue
        if kind == "take" and q > 0:
            raise ValueError("止盈只接受卖出委托")
        if q > 0 and (s in links or s in transferred):
            reject(req, "证券更名，不能重复建仓")
            continue
        if abs(q) > 1e-8:
            changes[s] = dict(req, kind=kind, qty=q)
        elif kind == "channel":
            reject(req, "目标金额不足最小委托量")
    # A rebalance or forced expiry supersedes that symbol's prior protective
    # order. Unchanged positions retain their guards across daily callbacks.
    x.expire(changes)
    cash = x.cash if day_protection else 0
    for s, r in sorted(changes.items(), key=lambda t: t[1]["qty"] > 0):
        q, k = r["qty"], r["kind"]
        if s not in bars:
            reject(r, "缺行情，无法提交")
            continue
        px = bars[s].close
        cost = 0.0
        if k == "channel":
            cap = r["price"] or px * (1 + c["slipBps"] / 10000)
            budget = min(cash, nav * min(c["maxWeight"], r["weight"]))
            q, cost = affordable(budget, max(px, cap), x.commission, c["fractional"])
            if q <= 0:
                reject(r, "预留成本后不足最小委托量")
                continue
            r.update(
                qty=q,
                factors=dict(
                    r.get("factors", {}),
                    model=r["version"],
                    openingLimit=r["price"],
                    nextMiddle=midpoint(r["rail"], 1),
                    reserved=cost,
                ),
            )
        elif q > 0 and day_protection and s in x.open_channels:
            reject(r, "已有通道持仓不支持加仓")
            continue
        held[s] = px
        new = planned.get(s, 0.0) + q
        if q > 0:
            gross = sum(held[t] * v for t, v in planned.items()) + px * q
            names = sum(v > 1e-8 for v in planned.values()) + int(
                planned.get(s, 0.0) <= 1e-8
            )
            if (
                new * px > nav * c["maxWeight"] + 1e-6
                or gross > nav * c["maxGross"] + 1e-6
                or names > c["maxNames"]
            ):
                reject(r, "信号日仓位上限")
                continue
        sym = x.subscribe(s, bars[s])
        model = a.securities[sym].fill_model
        model.reserved = x.receivable
        auction = k == "channel" and r["price"] is not None
        tag = ("lab-auction:" if auction else "lab:") + str(len(x.tags))
        x.tags[tag] = dict(r, signal=x.date, reference=px)
        if auction:
            model.opening(int(next_day.replace("-", "")))
            t = a.limit_order(sym, q, r["price"], tag=tag)
        elif k in ("open", "close", "channel"):
            fn = a.market_on_close_order if k == "close" else a.market_on_open_order
            t = fn(sym, q, tag=tag)
        else:
            fn = a.stop_market_order if k == "stop" else a.limit_order
            t = fn(sym, q, r["price"], tag=tag)
        x.orders.append(dict(x.tags[tag], id=t.order_id, date=x.date, status="已提交"))
        if k == "channel":
            cash -= cost
            x.pending_channels[s] = dict(
                rail=r["rail"].copy(), ticket=t, tag=tag, limit=r["price"]
            )
        # Market-on-close sells are expected to execute in this session too.
        # Keep the planned ledger in sync so a same-signal rebalance can reuse
        # the released gross exposure when checking a later buy.
        if q > 0 or k in ("open", "close"):
            planned[s] = new
    if not day_protection and (c["stopLoss"] or c["takeProfit"]):
        for s, h in x.positions.items():
            stop = h["basis"] * (1 - c["stopLoss"]) if c["stopLoss"] else None
            take = h["basis"] * (1 + c["takeProfit"]) if c["takeProfit"] else None
            x.levels[s] = dict(stop=stop, take=take)
            if s in changes or s not in bars:
                continue
            # The previous day's guard is still open when no strategy order
            # supersedes it. Replace it before creating today's guard so
            # weekly/monthly schedules do not accumulate duplicate stops.
            x.expire({s})
            tag = "lab-guard:" + str(len(x.tags))
            x.tags[tag] = dict(signal=x.date, kind="guard", reason="保护单")
            a.stop_market_order(x.symbols[s], -h["qty"], stop or h["basis"], tag=tag)
