"""Translate predeclared opening and bracket rules into native LEAN requests.

This module does not update cash, holdings or fills and does not select stocks.
"""

from math import ceil, exp, isfinite, floor


def midpoint(rail, age):
    """The signal day's own lines, extended by exchange sessions."""
    if rail["version"] == "1.8":
        return rail["mid"] * exp(rail["slope"] * age / 39) - rail.get("dividend", 0)
    lo = rail["lo"] + (rail["lo"] - rail["lo0"]) * age / 39
    hi = rail["hi"] + (rail["hi"] - rail["hi0"]) * age / 39
    return (lo + hi) / 2 if hi > lo > 0 else 0


def auction_limit(price):
    """Highest tradable tick strictly below T+1's midpoint."""
    unit = 100 if price > 1 else 10000
    return (ceil(price * unit - 1e-9) - 1) / unit


def rail_for(request, row, i):
    version = request["version"]
    if (
        version == "1.8"
        and row.get("v18_pass")
        and row.get("v18_side") == row.get("v0")
    ):
        values = {"mid": row["v18_mid"], "slope": row["v18_slope"]}
    elif (
        version == "1.9"
        and row.get("v0") in ("up", "down", "range")
        and row["v0_close_pos"] < 0.5
    ):
        values = {k: row["v0_" + k] for k in ("lo0", "lo", "hi0", "hi")}
    else:
        return None
    return dict(**values, version=version, start=i, take=request["take_mid"])


def adjust(rail, kind, amount):
    # The split factor is old shares / new shares, as reported by LEAN.
    if rail["version"] == "1.8":
        if kind == "dividend":
            rail["dividend"] = rail.get("dividend", 0) + amount
        else:
            rail["mid"] *= amount
            rail["dividend"] = rail.get("dividend", 0) * amount
    else:
        for key in ("lo0", "lo", "hi0", "hi"):
            if kind == "dividend":
                rail[key] -= amount
            else:
                rail[key] *= amount


def affordable(budget, price, commission, fractional):
    """Size against a known price cap including the actual minimum/capped fee."""
    if budget <= 0 or not isfinite(price) or price <= 0:
        return 0, 0
    units = 1_000_000 if fractional else 1
    lo, hi = 0, floor(budget * units / price + 1e-8)

    def cost(n):
        q = n / units
        return q * price + float(commission.cost(q, price)) if q else 0.0

    while lo < hi:
        mid = (lo + hi + 1) // 2
        if cost(mid) <= budget + 1e-8:
            lo = mid
        else:
            hi = mid - 1
    return lo / units, cost(lo)


def before_bar(x, s, kind, value):
    """Consume only corporate actions LEAN has actually issued."""
    for book in (x.pending_channels, x.open_channels):
        if s in book:
            adjust(book[s]["rail"], kind, value)
    if s in x.pending_channels and kind == "dividend":
        model = x.a.securities[x.symbols[s]].fill_model
        model.opening_dividend = float(model.opening_dividend) + value


def settle_entries(x):
    """Identify filled/expired auctions before any new decisions or submissions."""
    for symbol, p in list(x.pending_channels.items()):
        if symbol in x.positions:
            x.open_channels[symbol] = p
            x.tape.stats["entered"] += 1
        else:
            order = x.a.transactions.get_order_by_id(p["ticket"].order_id)
            model = x.a.securities[x.symbols[symbol]].fill_model
            if p["limit"] and str(model.opening_miss) == "above_limit":
                x.tape.stats["skippedOpen"] += 1
                reason = "开盘达到中线或超过限价"
            else:
                reason = "次开无可用报价或订单未通过 LEAN"
            if order is not None:
                x.tags[p["tag"]]["expiry"] = reason
            x.log(f"{symbol} {reason} · 未追单")
        del x.pending_channels[symbol]
    for s in list(x.open_channels):
        if s not in x.positions:
            del x.open_channels[s]


def settle_guards(x, bars):
    """Settle day-attached protection before the current callback can see the bar."""
    from AlgorithmImports import (
        SubmitOrderRequest,
        SecurityType,
        OrderType,
        OrderStatus,
    )

    c, a = x.cfg, x.a
    stats = x.feed.audit["protection"]
    for s, h in list(x.positions.items()):
        if s not in bars or bars[s].volume <= 0:
            continue
        oldest = x.lots[s][0]
        age = len(x.days) - oldest["index"] + 1
        limit = c["maxDays"]
        rail = x.open_channels.get(s, {}).get("rail")
        exit_mid = bool(rail and rail["take"])
        target = midpoint(rail, len(x.days) - rail["start"]) if exit_mid else 0.0
        if not (c["stopLoss"] or c["takeProfit"] or exit_mid or limit and age >= limit):
            continue
        if h["qty"] <= 0:
            raise ValueError("日线保护仅支持多头")
        sym = x.symbols[s]
        model = a.securities[sym].fill_model
        model.reserved = x.receivable
        model.bracket_day = int(x.date.replace("-", ""))
        # Rebalancing into an existing lot also changes its basis. A new
        # target derived from that price cannot join the same auction.
        fresh = age == 1 or any(r["symbol"] == s and r["qty"] > 0 for r in x.fills)
        model.new_position = fresh
        model.expiring = bool(limit and age >= limit)
        model.overdue = bool(limit and age > limit or exit_mid and target <= 0)
        model.midpoint = max(target, 0.0)
        stop = h["basis"] * (1 - c["stopLoss"]) if c["stopLoss"] else None
        take = h["basis"] * (1 + c["takeProfit"]) if c["takeProfit"] else None
        if exit_mid and target > 0:
            take = min(take, target) if take else target
        x.levels[s] = dict(stop=stop, take=take)
        # A prior declaration controls the native child even when the emitted
        # timestamp is the daily close. It never lingers into the next day.
        tag = "lab-bracket:" + str(len(x.tags))
        info = dict(
            age=age, fresh=fresh, stop=stop, take=take, mid=target if exit_mid else None
        )
        x.tags[tag] = dict(
            signal=oldest["signal"], kind="guard", reason="日线保护", factors=info
        )
        req = SubmitOrderRequest(
            OrderType.MARKET,
            SecurityType.EQUITY,
            sym,
            -h["qty"],
            0.0,
            0.0,
            a.utc_time,
            tag,
        )
        ticket = a.transactions.add_order(req)
        if ticket.status == OrderStatus.SUBMITTED:
            ticket.cancel(tag)
        if ticket.status not in (
            OrderStatus.FILLED,
            OrderStatus.CANCELED,
            OrderStatus.CANCEL_PENDING,
        ):
            raise ValueError(f"{s} 挂接保护单失败 {ticket.status}")
        stats["checked"] += 1
        x.execution.verify_guard(
            x.date, s, info, bars[s], ticket.status == OrderStatus.FILLED
        )
        if ticket.status == OrderStatus.FILLED:
            x.tags[tag]["slippage"] = float(model.last_slippage)
            if age == 1:
                stats["sameDayExits"] += 1
                if x.tape and s in x.open_channels:
                    x.tape.stats["sameDayExits"] += 1
            if s in x.open_channels:
                del x.open_channels[s]
        elif model.expiring or model.overdue:
            raise ValueError(f"{s} 期限已到但保护单未成交")
    x.record_events(bars, append=True)
    # Mark only surviving holdings to this session's high/low. A pre-protection
    # intraday exit cannot be credited with a later move in the same daily bar.
    x.capture_positions(bars)
