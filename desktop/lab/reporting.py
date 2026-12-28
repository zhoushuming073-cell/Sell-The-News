"""Project LEAN order events into the existing review schema. No execution or ledger here."""

import time
from collections import defaultdict
from math import copysign
from AlgorithmImports import OrderStatus, SplitType
from metrics import summary, periods, histogram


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

    def log(self, text):
        self.logs.append(dict(date=self.date, message=str(text)[:600]))

    def collect_actions(self, data):
        for div in data.dividends.values():
            self.actions.append((div.symbol.value, "dividend", float(div.distribution)))
        for split in data.splits.values():
            if split.type == SplitType.SPLIT_OCCURRED:
                self.actions.append(
                    (split.symbol.value, "split", float(split.split_factor))
                )

    def consume_actions(self, day):
        for s, kind, f in sorted(self.actions, key=lambda t: t[1]):
            for lot in self.lots[s]:
                if kind == "split":
                    lot["qty"] /= f
                    lot["basis"] *= f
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
        self.actions.clear()
        self.due = defaultdict(float, {k: v for k, v in self.due.items() if k > day})
        self.receivable = sum(self.due.values())

    def capture_positions(self, bars):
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
            if s not in bars:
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
                stale=s not in bars,
            )
            if s in bars:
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

    def record_events(self, bars):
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
            guard = tag.startswith("lab-guard:")
            if guard and not e.fill_quantity:
                continue
            ambiguity = guard and "ambiguous" in text
            reason = md.get("reason", tag or kind)
            if guard:
                reason = "止损" if text.startswith("stop") else "止盈"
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
            if e.status == OrderStatus.SUBMITTED:
                row["status"] = "已提交"
                self.orders.append(row)
                continue
            if e.status in (OrderStatus.INVALID, OrderStatus.CANCELED):
                row["status"] = "拒绝" if e.status == OrderStatus.INVALID else "取消"
                self.orders.append(row)
                self.log(f"{s} {row['status']} {text}")
                continue
            q, px, fee = (
                float(e.fill_quantity),
                float(e.fill_price),
                float(e.order_fee.value.amount),
            )
            phase = (
                "open"
                if kind in ("open", "MarketOnOpen") or ":gap" in text
                else "close"
                if kind in ("close", "MarketOnClose")
                else "range"
            )
            slip = 0.0
            if self.callback:
                bp = self.cfg["slipBps"] / 10000
                slip = abs(q) * abs(px - px / (1 + copysign(bp, q)))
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
            cost = l["basis"] * size
            direction = copysign(1, l["qty"])
            fees = l["fee"] * a + r["fee"] * b
            gross = (px - l["basis"]) * direction * size + l["income"] * a
            ret = direction * (px / l["basis"] - 1)
            self.trades.append(
                dict(
                    symbol=s,
                    signal=l["signal"],
                    entryDate=l["date"],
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
                    split=l["factor"],
                )
            )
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
        return dict(
            version="LEAN/2.5.18356 · Lab 0.6.0",
            fingerprint=self.feed.fingerprint,
            metrics=summary(self),
            periods=periods(self.days, self.cfg["capital"]),
            distribution=histogram(self.trades),
            days=self.days,
            orders=self.orders,
            trades=self.trades,
            logs=self.logs,
            warnings=sorted(self.warnings),
            audit=dict(
                self.feed.audit,
                leanSymbols=self.export["symbols"],
                excluded=len(self.export["skipped"]),
            ),
            elapsed=time.monotonic() - self.start,
        )
