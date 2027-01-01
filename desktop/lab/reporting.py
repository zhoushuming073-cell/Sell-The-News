"""Project LEAN order events into the existing review schema. No execution or ledger here."""

import hashlib
import json
import time
from collections import defaultdict
from math import copysign, floor
from AlgorithmImports import OrderStatus, SplitType
from metrics import summary, periods, histogram, _stress, _attribution


class Report:
    def init_report(self):
        self.start = time.monotonic()
        self.days, self.orders, self.trades, self.logs = [], [], [], []
        self.notional = self.fees = self.slippage = self.receivable = 0.0
        self.conflicts = 0
        self.due = defaultdict(float)
        self.lots = defaultdict(list)
        self.warnings = self.feed.warnings
        self.actions = []
        self.feed.audit["staleSplits"] = self.export.get("staleSplits", 0)
        self.feed.audit["unpricedEvents"] = sum(
            len(rows) for rows in self.export.get("deferred", {}).values()
        )
        self.warnings.add(
            "LEAN 日线按万分之一美元编码，股息和拆股按 LEAN 因子精度。缺少完整历史代码映射。"
        )
        if self.export["skipped"]:
            self.warnings.add(
                "存在缺少可靠因子的证券。涉及相应委托时中止，请核对数据。"
            )
        if not self.callback:
            self.warnings.add(
                "原生 QCAlgorithm 自管订单、复权、成本、仓位与风控，账户按 LEAN 口径。"
            )

    def nav(self):
        return float(self.a.portfolio.total_portfolio_value)

    def log(self, text, day=None):
        self.logs.append(dict(date=day or self.date, message=str(text)[:600]))

    def collect_actions(self, data):
        from day_protection import before_bar

        for div in data.dividends.values():
            if self.cfg.get("signals"):
                before_bar(self, div.symbol.value, "dividend", float(div.distribution))
            self.actions.append((div.symbol.value, "dividend", float(div.distribution)))
        for split in data.splits.values():
            if split.type == SplitType.SPLIT_OCCURRED:
                if self.cfg.get("signals"):
                    before_bar(
                        self, split.symbol.value, "split", float(split.split_factor)
                    )
                self.actions.append(
                    (split.symbol.value, "split", float(split.split_factor))
                )

    def consume_actions(self, day):
        for s, kind, f in sorted(self.actions, key=lambda t: t[1]):
            for lot in self.lots[s]:
                if kind == "split":
                    lot["qty"] /= f
                    lot["basis"] *= f
                    lot["nominalFactor"] = lot.get("nominalFactor", lot["factor"]) / f
                    lot["factor"] /= f
                else:
                    amount = lot["qty"] * f
                    lot["income"] += amount
                    if self.callback and self.cfg["dividend"] == "payable":
                        payable = next(
                            (
                                a[3]
                                for a in self.feed.actions[day]
                                if a[:2] == (s, "dividend")
                            ),
                            None,
                        )
                        if not payable:
                            self.warnings.add("股息缺少发放日，保留为应收")
                        self.due[payable or "9999-12-31"] += amount
            if kind == "split" and self.execution and self.lots[s]:
                self.split_remainder(s, day, f)
        self.actions.clear()
        self.due = defaultdict(float, {k: v for k, v in self.due.items() if k > day})
        self.receivable = sum(self.due.values())

    def split_remainder(self, s, day, factor):
        """Attribute LEAN's own cash-in-lieu without booking a fictitious sale.

        Across multiple FIFO lots the fraction redeemed is shared pro rata.
        Quantity, cash and NAV are independently checked against raw actions
        and prices before publishing anything to the strategy or the report.
        """
        lots = self.lots[s]
        ideal = sum(lot["qty"] for lot in lots)
        if self.cfg["fractional"] or abs(ideal - round(ideal)) < 1e-8:
            return
        previous = self.positions.get(s)
        actual = float(self.a.portfolio[self.symbols[s]].quantity) - sum(
            float(e.fill_quantity)
            for e, _, d, _ in self.events
            if d == day and e.symbol.value == s
        )
        if (
            actual <= 0
            or abs(actual - floor(ideal)) > 1e-8
            or not previous
            or previous["stale"]
        ):
            raise ValueError(f"{day} {s} 拆股后无法核对剩余整股与碎股现金替代")
        ref = previous["price"] * factor
        remainder = ideal - actual
        amount = remainder * ref
        for lot in lots:
            part = remainder * (lot["qty"] / ideal)
            lot["splitCash"] = lot.get("splitCash", 0.0) + part * ref
            lot["splitCost"] = lot.get("splitCost", 0.0) + part * lot["basis"]
            lot["qty"] -= part
            lot["factor"] *= actual / ideal
        self.feed.audit.setdefault("cashInLieu", []).append(
            dict(
                date=day,
                symbol=s,
                quantity=actual,
                fraction=remainder,
                previousClose=previous["price"],
                factor=factor,
                amount=amount,
            )
        )
        self.warnings.add(
            "LEAN 对拆股碎股按拆股后的前收盘价折现。这是模拟入账，实际券商对价可能不同。"
        )
        self.log(f"{s} 拆股后保留 {actual:g} 股，LEAN 碎股折现 {amount:.6f} 美元")

    def capture_positions(self, bars, track=True):
        self.cash = float(self.a.portfolio.cash) - self.receivable
        self.positions = {}
        for h in self.a.portfolio.values():
            if not h.invested:
                continue
            s = h.symbol.value
            lots = self.lots[s]
            if (
                self.callback
                and abs(float(h.quantity) - sum(l["qty"] for l in lots)) > 1e-5
            ):
                raise ValueError(s + " 成交与持仓数量不同步，请核对拆股/现金替代")
            stale = s not in bars or not bars[s].volume
            if stale:
                self.warnings.add(
                    "持仓缺少交易日行情，沿用 LEAN 估值，请检查停牌或退市"
                )
            value = float(h.holdings_value)
            self.positions[s] = dict(
                symbol=s,
                qty=float(h.quantity),
                price=float(h.price),
                value=value,
                weight=value / self.nav(),
                basis=float(h.average_price),
                since=lots[0]["date"] if lots else self.date,
                stale=stale,
            )
            if s in self.feed.links:
                self.positions[s]["quoteSymbol"] = self.feed.links[s][0]
            if track and not stale:
                for lot in lots:
                    b = bars[s]
                    full = lot["date"] != self.date or lot["phase"] == "open"
                    for px in (b.high, b.low) if full else (b.close,):
                        r = (px / lot["basis"] - 1) * copysign(1, lot["qty"])
                        lot["mfe"] = max(lot["mfe"], r)
                        lot["mae"] = min(lot["mae"], r)
        if self.callback:
            if self.cash < -1e-5:
                raise ValueError("可用现金不足，拒绝发布透支结果")
            if (
                abs(
                    self.nav()
                    - self.cash
                    - self.receivable
                    - sum(h["value"] for h in self.positions.values())
                )
                > 1e-4
            ):
                raise ValueError("LEAN 账户与持仓估值对账失败")

    def record_events(self, bars, append=False):
        if not append:
            self.fills = []
        for e, o, d, cash in self.events:
            s = e.symbol.value
            tag = o.tag or ""
            md = self.tags.get(tag, {})
            raw_kind = str(o.type)
            kind = md.get(
                "kind",
                {"MARKET_ON_OPEN": "open", "MARKET_ON_CLOSE": "close"}.get(
                    raw_kind, raw_kind
                ),
            )
            text = str(e.message or "")
            bracket = tag.startswith("lab-bracket:")
            guard = bracket or tag.startswith("lab-guard:")
            if guard and not e.fill_quantity:
                continue
            ambiguity = guard and "ambiguous" in text
            reason = md.get("reason", tag or kind)
            if guard:
                reason = {
                    "stop": "止损",
                    "mid": "触中线",
                    "take": "止盈",
                    "timeout": "持有期限",
                }.get(text.split(":")[0], "保护单")
                if bracket:
                    stats = self.feed.audit["protection"]
                    stats["midExits"] += int(reason == "触中线")
                    stats["timeouts"] += int(reason == "持有期限")
                    stats["conflicts"] += int(ambiguity)
                    if self.tape:
                        self.tape.stats["midExits"] += int(reason == "触中线")
                if ambiguity:
                    self.conflicts += 1
                    self.log(s + " 止盈止损路径不确定 · " + self.cfg["path"])
            signal = md.get("signal", o.time.date().isoformat())
            row = dict(
                id=e.order_id,
                date=d,
                symbol=s,
                kind=kind,
                signal=signal,
                reason=reason,
                factors=md.get("factors", {}),
                detail=text,
                qty=float(o.quantity),
                ambiguous=ambiguity,
            )
            if s in self.feed.links and d >= self.feed.links[s][1]:
                row["quoteSymbol"] = self.feed.links[s][0]
            if e.status == OrderStatus.SUBMITTED:
                row["status"] = "已提交"
                self.orders.append(row)
                continue
            if e.status in (OrderStatus.INVALID, OrderStatus.CANCELED):
                row["status"] = "拒绝" if e.status == OrderStatus.INVALID else "取消"
                if md.get("expiry") and e.status == OrderStatus.CANCELED:
                    row.update(reason=md["expiry"], detail=md["expiry"])
                self.orders.append(row)
                # settle_entries already logged a missed auction on its
                # execution date. LEAN can emit the cancellation one slice later.
                if not md.get("expiry") or e.status == OrderStatus.INVALID:
                    self.log(f"{s} {row['status']} {row['detail'] or row['reason']}", d)
                continue
            q, px, fee = (
                float(e.fill_quantity),
                float(e.fill_price),
                float(e.order_fee.value.amount),
            )
            phase = (
                "open"
                if kind in ("open", "MarketOnOpen", "channel") or ":gap" in text
                else "close"
                if kind in ("close", "MarketOnClose") or ":close" in text
                else "range"
            )
            slip = 0.0
            if self.callback:
                bp = self.cfg["slipBps"] / 10000
                slip = abs(q) * abs(px - px / (1 + copysign(bp, q)))
                if bracket:
                    slip = md.get("slippage", slip)
                if kind == "channel" and s in bars:
                    slip = abs(q) * abs(px - round(bars[s].open, 4))
                if kind in ("limit", "take") and s in bars:
                    slip = (
                        min(
                            slip,
                            abs(q) * max(0.0, (px - bars[s].open) * copysign(1, q)),
                        )
                        if phase == "open"
                        else 0.0
                    )
            elif s in bars and phase != "range" and self.cfg["mode"] == "raw":
                # A native strategy may use adjusted prices. Do not compare them to raw bars.
                sym = self.a.transactions.get_order_by_id(e.order_id).symbol
                from AlgorithmImports import DataNormalizationMode

                if any(
                    sub.symbol == sym
                    and sub.data_normalization_mode == DataNormalizationMode.RAW
                    for sub in self.a.subscription_manager.subscriptions
                ):
                    slip = abs(q) * abs(px - getattr(bars[s], phase))
            row.update(
                qty=q,
                fill=px,
                fee=fee,
                slip=slip,
                cash=cash,
                phase=phase,
                status="成交",
            )
            self.orders.append(row)
            self.fills.append(row)
            self.fees += fee
            self.slippage += slip
            self.notional += abs(px * q)
            self.attribute(row)
        self.events.clear()

    def attribute(self, r):
        """FIFO performance attribution from confirmed executions, including partial exits."""
        s, q, px = r["symbol"], r["qty"], r["fill"]
        lots = self.lots[s]
        while abs(q) > 1e-8 and lots and q * lots[0]["qty"] < 0:
            l = lots[0]
            size = min(abs(q), abs(l["qty"]))
            a, b = size / abs(l["qty"]), size / abs(r["qty"])
            redeemed_cost = l.get("splitCost", 0.0) * a
            redeemed_cash = l.get("splitCash", 0.0) * a
            cost = l["basis"] * size + redeemed_cost
            direction = copysign(1, l["qty"])
            fees = l["fee"] * a + r["fee"] * b
            gross = (
                (px - l["basis"]) * direction * size
                + l["income"] * a
                + redeemed_cash
                - redeemed_cost
            )
            ret = direction * (px / l["basis"] - 1)
            self.trades.append(
                dict(
                    symbol=s,
                    signal=l["signal"],
                    entryDate=l["date"],
                    entryOrder=l["id"],
                    entryFee=l["fee"] * a,
                    entry=l["fill"],
                    exitSignal=r["signal"],
                    exitDate=r["date"],
                    exit=px,
                    qty=size,
                    entryQty=size / l["factor"],
                    weight=l["weight"] * a,
                    days=len(self.days) - l["index"] + 1,
                    fee=fees,
                    slip=l["slip"] * a + r["slip"] * b,
                    gross=gross,
                    net=gross - fees,
                    ret=(gross - fees) / (cost + l["fee"] * a),
                    mfe=max(l["mfe"], ret),
                    mae=min(l["mae"], ret),
                    buyReason=l["reason"],
                    sellReason=r["reason"],
                    factors=l["factors"],
                    exitFactors=r["factors"],
                    ambiguous=r["ambiguous"],
                    phase=r["phase"],
                    income=l["income"] * a,
                    split=l.get("nominalFactor", l["factor"]),
                )
            )
            if "quoteSymbol" in r:
                self.trades[-1]["exitSymbol"] = r["quoteSymbol"]
            if redeemed_cash:
                self.trades[-1].update(splitCash=redeemed_cash, splitCost=redeemed_cost)
                l["splitCash"] *= 1 - a
                l["splitCost"] *= 1 - a
            q += direction * size
            for key in ("qty", "fee", "slip", "weight", "income"):
                l[key] *= 1 - a
            if abs(l["qty"]) < 1e-8:
                lots.pop(0)
        if abs(q) > 1e-8:
            lots.append(
                dict(
                    r,
                    qty=q,
                    basis=px,
                    factor=1.0,
                    mfe=0.0,
                    mae=0.0,
                    income=0.0,
                    index=len(self.days),
                    weight=px * q / self.nav(),
                    fee=r["fee"] * q / r["qty"],
                    slip=r["slip"] * q / r["qty"],
                )
            )

    def result(self):
        if len(self.days) < 63:
            self.warnings.add(
                "样本少于 63 个交易日，滚动风险指标不可用且年化统计不稳定"
            )
        if len(self.days) < 252:
            self.warnings.add(
                "样本少于 252 个交易日，Sharpe 置信区间与年化收益仅为近似估计"
            )
        if len(self.trades) < 30:
            self.warnings.add("已平仓批次少于 30 笔，胜率与尾部统计仅供参考")
        config_digest = hashlib.sha256(
            json.dumps(
                self.cfg, ensure_ascii=False, sort_keys=True, allow_nan=False
            ).encode()
        ).hexdigest()
        metrics = summary(self)
        if self.feed.audit.get("execution"):
            metrics["openUtilization"] = self.feed.audit["execution"]["openUtilization"]
            error = abs(
                metrics["final"]
                - self.cfg["capital"]
                - sum(t["net"] for t in self.trades)
                - metrics["openPnl"]
            )
            self.feed.audit["execution"]["pnlError"] = error
            if error > max(0.01, self.nav() * 1e-9):
                raise ValueError(f"总权益与已平仓、未平仓损益不符，差额 {error:.6f}")
        return dict(
            version="LEAN/2.5.18356 · Lab 0.7.0",
            fingerprint=self.feed.fingerprint,
            metrics=metrics,
            periods=periods(self.days, self.cfg["capital"]),
            distribution=histogram(self.trades),
            stress=_stress([row["daily"] for row in self.days], metrics["final"], self),
            attribution=_attribution(self.trades, self.cfg["capital"]),
            days=self.days,
            orders=self.orders,
            trades=self.trades,
            logs=self.logs,
            warnings=sorted(self.warnings),
            audit=dict(
                self.feed.audit,
                leanSymbols=self.export["symbols"],
                excluded=len(self.export["skipped"]),
                configDigest=config_digest,
            ),
            elapsed=time.monotonic() - self.start,
        )
