"""Translate legacy strategy intents into LEAN tickets. No local fills."""

from math import floor, isfinite


def submit(x, requests, bars):
    a, c = x.a, x.cfg
    nav = x.nav()
    planned = {s: p["qty"] for s, p in x.positions.items()}
    held = {s: p["price"] for s, p in x.positions.items()}
    changes = {}

    def reject(r, description):
        x.orders.append(
            dict(r, date=x.date, signal=x.date, status="拒绝", detail=description)
        )
        x.log(r["symbol"] + " 拒绝 · " + description)

    for s, lots in list(x.lots.items()):
        if lots and c["maxDays"] and len(x.days) - lots[0]["index"] + 1 >= c["maxDays"]:
            changes[s] = dict(kind="open", symbol=s, qty=-planned[s], reason="持有期限")
    for req in requests:
        s = req["symbol"]
        kind = req["kind"]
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
        if kind not in ("open", "close", "stop", "limit", "take"):
            raise ValueError("未知委托类型 " + kind)
        if kind in ("limit", "take", "stop") and not (
            req.get("price") and 0 < req["price"] < float("inf")
        ):
            raise ValueError("无效委托价格")
        old = planned.get(s, 0.0)
        if "weight" in req:
            w = req["weight"]
            if not isfinite(w) or w < 0:
                raise ValueError("持仓权重需为非负有限值")
            target = nav * min(w, c["maxWeight"]) / bars[s].close
            units = 1000000 if c["fractional"] else 1
            q = floor(target * units + 1e-9) / units - old
        else:
            q = req["qty"]
        if (
            not isfinite(q)
            or old + q < -1e-7
            or (
                not c["fractional"] and abs(q - round(q)) > 1e-7 and abs(q + old) > 1e-7
            )
        ):
            reject(req, "无效股数或超出持仓")
            continue
        if kind == "take" and q > 0:
            raise ValueError("止盈只接受卖出委托")
        if abs(q) > 1e-8:
            changes[s] = dict(req, kind=kind, qty=q)
    for s, r in sorted(changes.items(), key=lambda t: t[1]["qty"] > 0):
        q, k = r["qty"], r["kind"]
        if s not in bars:
            reject(r, "缺行情，无法提交")
            continue
        px = bars[s].close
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
        tag = "lab:" + str(len(x.tags))
        x.tags[tag] = dict(r, signal=x.date, reference=px)
        if k in ("open", "close"):
            fn = a.market_on_open_order if k == "open" else a.market_on_close_order
            t = fn(sym, q, tag=tag)
        else:
            fn = a.stop_market_order if k == "stop" else a.limit_order
            t = fn(sym, q, r["price"], tag=tag)
        x.orders.append(dict(x.tags[tag], id=t.order_id, date=x.date, status="已提交"))
        if q > 0 or k == "open":
            planned[s] = new
    if c["stopLoss"] or c["takeProfit"]:
        for s, h in x.positions.items():
            stop = h["basis"] * (1 - c["stopLoss"]) if c["stopLoss"] else None
            take = h["basis"] * (1 + c["takeProfit"]) if c["takeProfit"] else None
            x.levels[s] = dict(stop=stop, take=take)
            if s in changes or s not in bars:
                continue
            tag = "lab-guard:" + str(len(x.tags))
            x.tags[tag] = dict(signal=x.date, kind="guard", reason="保护单")
            a.stop_market_order(x.symbols[s], -h["qty"], stop or h["basis"], tag=tag)
