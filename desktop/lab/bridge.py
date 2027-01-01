"""Adapt daily strategy callbacks to QCAlgorithm. Only LEAN can fill or update a position."""

import json
import os
import re
import time
from collections import defaultdict, deque
from copy import deepcopy
from datetime import date, timedelta
from pathlib import Path

from AlgorithmImports import (
    Resolution,
    DataNormalizationMode,
    TradeBar,
    ImmediateSettlementModel,
    NullSlippageModel,
    ConstantRiskFreeRateInterestRateModel,
    OrderStatus,
    BrokerageName,
    AccountType,
)
from clr import AddReference

AddReference("ResearchLean")
from SellTheNews import DailyFee, DailyFill
from feed import Feed
from identity import version
from strategy import Context
from reporting import Report
from requests_lab import submit
from channel_archive import SignalTape
from day_protection import settle_entries, settle_guards
from execution_audit import ExecutionAudit


def send(**obj):
    with os.fdopen(os.dup(1), "wb") as pipe:
        pipe.write(
            (
                "@STN " + json.dumps(obj, ensure_ascii=False, allow_nan=False) + "\n"
            ).encode()
        )


class Session(Report):
    def __init__(self, algo, job, callback, params, stream=None):
        self.a, self.cfg, self.callback, self.params = (
            algo,
            job["config"],
            callback,
            params,
        )
        asof = (
            job.get("channelSnapshot", {}).get("index", {}).get("priceAdjustment")
            == "asof_raw"
        )
        self.feed = Feed(job["files"], self.cfg, asof=asof)
        self.dated_income = None
        if asof:
            from timed_actions import DatedIncome

            self.dated_income = DatedIncome()
        if self.feed.fingerprint != job["fingerprint"]:
            raise ValueError("行情版本已变化")
        self.minutes = None
        if self.cfg.get("intraday"):
            from intervals import MinuteFeed

            self.minutes = MinuteFeed(self.feed)
        self.sessions = iter(self.feed)
        self.clock = self.cfg["benchmark"]
        self.symbols, self.state, self.tags = {}, {}, {}
        self.history = defaultdict(lambda: deque(maxlen=512))
        self.previous = None
        self.events = []
        self.date = ""
        self.last_send = 0
        self.count = 0
        self.export = json.loads(Path("audit.json").read_text())
        self.init_report()
        self.pending_channels = {}
        self.open_channels = {}
        self.today_signals = {}
        self.execution = None
        self.tape = None
        if self.cfg.get("signals"):
            snapshot = job.pop("channelSnapshot")
            self.tape = SignalTape(snapshot, stream, self.feed)
        if self.cfg.get("dayProtection"):
            self.execution = ExecutionAudit(self.cfg)
            self.feed.audit["execution"] = self.execution.stats
            self.feed.audit["protection"] = dict(
                checked=0, sameDayExits=0, midExits=0, timeouts=0, conflicts=0
            )
            self.warnings.add(
                "预设保护从实际开盘成交日生效。含买入日，第 N 日先判断保护再到期收盘。期末持仓按市值计。"
            )
            self.warnings.add(
                "日线触价模拟不含竞价队列或部分成交。开盘跳空优先，同日双触按所选路径处理。"
            )

    def initialize(self):
        c, a = self.cfg, self.a
        a.settings.daily_precise_end_time = True
        a.set_start_date(*map(int, c["start"].split("-")))
        a.set_end_date(*map(int, c["end"].split("-")))
        a.set_cash(c["capital"])
        if self.callback:
            a.set_brokerage_model(
                BrokerageName.QUANT_CONNECT_BROKERAGE, AccountType.CASH
            )
            a.set_benchmark(lambda _: 1.0)
            a.set_risk_free_interest_rate_model(
                ConstantRiskFreeRateInterestRateModel(0.0)
            )
            self.commission = DailyFee(
                c["feeFixed"], c["feeShare"], c["feeBps"], c["feeMin"], c["feeCap"]
            )
        if not self.callback:
            for sub in a.subscription_manager.subscriptions:
                if sub.is_internal_feed or sub.is_custom_data:
                    continue
                if sub.resolution != Resolution.DAILY:
                    raise ValueError("仅支持美股日线订阅")
                code = sub.symbol.value
                if not Path("Data/equity/usa/daily", code.lower() + ".zip").is_file():
                    raise ValueError(
                        "请将策略订阅的代码加入股票池并核对历史数据 " + code
                    )
                self.symbols[code] = sub.symbol
        self.subscribe(self.clock)
        if self.callback and not c["market"]:
            for s in c["symbols"]:
                self.subscribe(s)

    def subscribe(self, s, bar=None):
        if not isinstance(s, str) or not re.fullmatch(r"[A-Z][A-Z0-9.-]{0,14}", s):
            raise ValueError("股票代码无效")
        if s in self.symbols:
            return self.symbols[s]
        if s in self.export["skipped"]:
            raise ValueError(s + " " + self.export["skipped"][s])
        if not Path("Data/equity/usa/daily", s.lower() + ".zip").is_file():
            raise ValueError(s + " 缺少可用日线")
        a, c = self.a, self.cfg
        sec = a.add_equity(
            s,
            Resolution.DAILY,
            fill_forward=False,
            data_normalization_mode=DataNormalizationMode.RAW,
        )
        if self.callback:
            sec.set_fee_model(self.commission)
            sec.set_settlement_model(ImmediateSettlementModel())
            sec.set_slippage_model(NullSlippageModel())
            fill = DailyFill(
                a.portfolio,
                c["slipBps"],
                c["stopLoss"],
                c["takeProfit"],
                c["path"] == "optimistic",
            )
            sec.set_fill_model(fill)
            if bar is not None:
                # First subscription on a signal close. Seed this close only, never a future price.
                sec.set_market_price(
                    TradeBar(
                        a.time - timedelta(hours=6, minutes=30),
                        sec.symbol,
                        bar.open,
                        bar.high,
                        bar.low,
                        bar.close,
                        int(bar.volume),
                        timedelta(hours=6, minutes=30),
                    )
                )
        self.symbols[s] = sec.symbol
        return sec.symbol

    def order_event(self, e):
        if e.status not in (
            OrderStatus.FILLED,
            OrderStatus.PARTIALLY_FILLED,
            OrderStatus.CANCELED,
            OrderStatus.INVALID,
        ) and (self.callback or e.status != OrderStatus.SUBMITTED):
            return
        o = self.a.transactions.get_order_by_id(e.order_id)
        if o is None:
            raise ValueError("缺少 LEAN 订单记录 " + str(e.order_id))
        self.events.append(
            (e, o, self.a.time.date().isoformat(), float(self.a.portfolio.cash))
        )

    def on_data(self, data):
        if not data.bars.contains_key(self.symbols[self.clock]):
            self.collect_actions(data)
            return
        day, bars, actions, bench = next(self.sessions)
        clock = data.bars[self.symbols[self.clock]]
        if (
            clock.time.date().isoformat() != day
            or self.a.time.date().isoformat() != day
        ):
            raise ValueError(f"LEAN 与本地交易日不一致 {clock.time} / {day}")
        self.date = day
        if self.dated_income:
            self.dated_income.start(self)
        protected = set(self.pending_channels)
        if self.tape:
            protected.update(s for s, lots in self.lots.items() if lots)
        for s, reason in self.export.get("deferred", {}).get(day, {}).items():
            if self.lots.get(s):
                raise ValueError(f"{s} {day} 持仓涉及{reason}，暂停发布估值")
            if "价格低于" in reason:
                bars.pop(s, None)
        self.collect_actions(data)
        settled = tuple(self.actions)
        self.consume_actions(day)
        self.levels = {}
        self.notes = []
        self.record_events(bars)
        self.capture_positions(bars, track=not self.cfg.get("dayProtection"))
        checked = {}
        if self.execution:
            settle_entries(self)
            settle_guards(self, bars)
        if self.dated_income:
            self.dated_income.settle(self, actions, bars)
        if self.execution:
            checked = self.execution.observe(self, bars, actions, settled)
        if self.tape:
            protected.update(row["symbol"] for row in self.fills)
            self.today_signals = self.tape.at_close(
                day, bars, protected, self.feed.links
            )
            if self.tape.scope == "market":
                for code in self.tape.changed:
                    self.history.pop(code, None)
                # An issuer outside the current dynamic pool must remain priced
                # if already held, but may not become a new strategy candidate.
                visible = self.today_signals.keys() | self.positions.keys()
                bars = {s: bars[s] for s in sorted(visible) if s in bars}
                actions = [
                    item
                    for item in actions
                    if item[0] in visible or item[0] in protected
                ]
        current = date.fromisoformat(day)
        key = {"day": day, "week": current.isocalendar()[:2], "month": day[:7]}[
            self.cfg["frequency"]
        ]
        due = key != self.previous
        self.previous = key
        requests, candidates = [], []
        if self.callback:
            for s, k, f, *_ in actions:
                if k == "split" and s in self.history:
                    self.history[s] = deque(
                        (p / f for p in self.history[s]), maxlen=512
                    )
                if k == "unpriced" and s in self.positions:
                    raise ValueError(f"{s} 无可靠股息换算")
                if (
                    k not in ("split", "dividend", "late_dividend", "rename")
                    and not (self.dated_income and k == "spin_off")
                    and s in self.positions
                ):
                    self.warnings.add(f"持仓跨越未建模公司行动 {k}")
            for s, b in bars.items():
                self.history[s].append(b.close)
            # Cancel stale day orders, while keeping protective stop orders
            # alive across non-rebalance sessions. `submit` cancels a guard
            # only when that symbol receives a new strategy order.
            self.expire()
            ctx = Context(self, bars, self.params, due, actions, self.fills)
            if self.minutes:
                ctx._minutes = self.minutes.at_close(self.a.time)
            if due:
                self.callback(ctx)
            requests, candidates = deepcopy((ctx.requests, ctx.candidates))
            self.notes = ctx.notes
            submit(self, requests, bars)
        else:
            requests = [
                o
                for o in reversed(self.orders)
                if o["date"] == day and o["status"] == "已提交"
            ]
        for msg in self.notes:
            self.log(msg)
        self.count += (
            len(requests) + len(candidates) + len(self.notes) + len(self.positions)
        )
        if self.count > 250000:
            raise ValueError("审计事件超过 25 万，请缩短区间")
        if self.nav() <= 0:
            raise ValueError("账户净值非正")
        self.days.append(
            dict(
                date=day,
                equity=self.nav(),
                cash=self.cash,
                receivable=self.receivable,
                bench=bench,
                holdings=list(self.positions.values()),
                levels=self.levels,
                decisions=requests,
                candidates=candidates,
                notes=self.notes,
                rebalance=due,
                **checked,
            )
        )
        if time.monotonic() - self.last_send > 0.25:
            self.last_send = time.monotonic()
            n = len(self.feed.calendar)
            send(
                progress=0.2 + 0.79 * len(self.days) / n,
                date=day,
                detail=f"LEAN · {len(self.days)}/{n} · 净值 {self.nav():,.2f} · 平仓 {len(self.trades)}",
                logs=self.logs[-3:],
            )

    def expire(self, symbols=()):
        cancel_guards = set(symbols)
        for ticket in list(self.a.transactions.get_open_order_tickets()):
            order = self.a.transactions.get_order_by_id(ticket.order_id)
            tag = (order.tag or "") if order is not None else ""
            if tag.startswith("lab-guard:"):
                symbol = order.symbol.value if order is not None else ""
                if symbol not in cancel_guards:
                    continue
            if tag.startswith("lab-auction:"):
                ticket.cancel(tag)
            else:
                ticket.cancel("DAY 未成交")

    def finish(self):
        if self.execution:
            self.execution.finish(self)
        if self.tape:
            self.tape.finish()
        if len(self.days) != len(self.feed.calendar):
            raise ValueError(
                f"LEAN 日线覆盖不完整 {len(self.days)}/{len(self.feed.calendar)}"
            )
        if self.feed.fingerprint != version(self.feed.paths):
            raise ValueError("回测期间数据发生变化")
        if self.callback:
            self.expire()
        self.record_events({})
        result = self.result()
        Path("report.json").write_text(
            json.dumps(
                result, ensure_ascii=False, allow_nan=False, separators=(",", ":")
            )
        )
        send(progress=0.999, date=self.date, detail="LEAN 正在汇总报告")
