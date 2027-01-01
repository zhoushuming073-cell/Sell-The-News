"""Independently reconcile LEAN's T-close / next-open reports.

Read-only. Reconstruct quantities, cash and marks from raw quotes, corporate
actions and fills. This state never reaches either LEAN or the strategy.
"""

from collections import defaultdict
from math import ceil, copysign, floor, isclose


def price(px):
    return round(px * 10000) / 10000


def fee_for(c, qty, px):
    fee = max(
        c["feeMin"],
        c["feeFixed"] + abs(qty) * (c["feeShare"] + px * c["feeBps"] / 10000),
    )
    return min(fee, abs(qty) * px * c["feeCap"] / 100) if c["feeCap"] else fee


def bracket(c, rule, bar):
    """Rebuild an attached exit without the fill model or its status flags."""
    o, h, l, end = map(price, bar[:4])
    age = rule["age"]
    fresh = rule.get("fresh", age == 1)
    stop = rule["stop"]
    target = rule["take"]
    if target:
        scale = 100 if target >= 1 else 10000
        target = ceil(target * scale - 1e-9) / scale
    down = bool(stop and l <= stop + 1e-10)
    up = bool(target and h >= target)
    if up and fresh and o >= target and h == o and end < target:
        up = False
    is_mid = rule["mid"] is not None and rule["mid"] == rule["take"]
    take = "mid" if is_mid else "take"
    if (c["maxDays"] and age > c["maxDays"]) or (
        rule["mid"] is not None and rule["mid"] <= 0
    ):
        return "timeout:gap", o, 0
    if not fresh:
        if down and o <= stop:
            return "stop:gap", o, 0
        if up and o >= target:
            return take + ":gap", o, target
    suffix = ":ambiguous" if down and up else ":range"
    if down and (not up or c["path"] == "conservative"):
        return "stop" + suffix, min(stop, o), 0
    if up:
        return take + suffix, max(l, target), target
    if c["maxDays"] and age == c["maxDays"]:
        return "timeout:close", end, 0
    return None


class ExecutionAudit:
    def __init__(self, cfg):
        self.cfg = cfg
        self.cash = float(cfg["capital"])
        self.positions = {}
        self.entitlements = {}
        self.marks = {}
        self.stale = set()
        self.open_total = 0.0
        self.stats = dict(
            days=0,
            fills=0,
            openUtilization=0.0,
            maxOpenExposure=0.0,
            staleDays=0,
            staleSymbols=[],
            terminalStale=0.0,
            maxStaleValue=0.0,
            maxCashError=0.0,
            maxNavError=0.0,
            maxFeeError=0.0,
            checkedPrices=0,
            checkedOpenEntries=0,
            checkedBracketExits=0,
            checkedBracketDays=0,
            checkedActions=0,
            lateDistributions=0,
            lateIncome=0.0,
            dividendDelta=0.0,
            dividendRounding=0.0,
            cashInLieu=0.0,
        )

    def actions(self, day, actions, settled):
        # Input ratios are new/old. Dividends accrue on pre-split holdings,
        # whether available cash is credited on ex date or on payment.
        splits = defaultdict(lambda: 1.0)
        dividends = defaultdict(float)
        for s, kind, amount, *info in actions:
            if kind == "split":
                splits[s] *= amount
            elif kind == "dividend":
                dividends[s] += amount
            elif kind in ("late_dividend", "rename"):
                continue
            elif (
                kind == "spin_off"
                and len(info) == 3
                and not any(
                    s in owners and info[1] <= t <= info[2]
                    for t, owners in self.entitlements.items()
                )
            ):
                continue
            elif s in self.positions:
                raise ValueError(
                    f"{day} {s} 持仓跨越未支持的公司行动 {kind}，无法可靠结算"
                )
        paid = defaultdict(float)
        for s, kind, amount in settled:
            if kind == "dividend":
                paid[s] += amount
        for s, qty in self.positions.items():
            if s in dividends or s in paid:
                # LEAN rounds American equity distributions per share to
                # cents, including half-cent ties. Keep that cost visible.
                delta = paid.get(s, 0.0) - dividends[s]
                if abs(delta) > 0.00500001 or (dividends[s] and s not in paid):
                    raise ValueError(f"{day} {s} LEAN 股息与公司行动表不符")
                self.stats["dividendDelta"] += qty * delta
                self.stats["dividendRounding"] += qty * abs(delta)
                self.cash += qty * paid[s]
                self.stats["checkedActions"] += 1
            if s in splits:
                self.positions[s] *= splits[s]
                self.marks[s] /= splits[s]
                if not self.cfg["fractional"]:
                    ideal = self.positions[s]
                    if abs(ideal - round(ideal)) >= 1e-8:
                        if ideal < 1:
                            raise ValueError(
                                f"{day} {s} 拆股后不足整股，须核对全额现金替代"
                            )
                        self.positions[s] = floor(ideal)
                        cash = (ideal - self.positions[s]) * self.marks[s]
                        self.cash += cash
                        self.stats["cashInLieu"] += cash
                self.stats["checkedActions"] += 1
        return splits, paid

    def verify_guard(self, day, symbol, rule, bar, filled):
        """Count the non-fills too, so a missed protection cannot disappear."""
        expected = bracket(self.cfg, rule, bar)
        if bool(expected) != filled:
            raise ValueError(f"{day} {symbol} 日线保护成交状态与触价条件不符")
        self.stats["checkedBracketDays"] += 1

    def fill(self, row, bars, day, previous, splits, dividends):
        sym = row["symbol"]
        label = f"{day} {sym}"
        qty, px = row["qty"], row["fill"]
        bar = bars.get(sym)
        if not bar or not bar.volume or row["date"] != day:
            raise ValueError(label + " 成交与当日有效行情不一致")
        c, stats = self.cfg, self.stats
        slip = c["slipBps"] / 10000
        if row["kind"] in ("channel", "open"):
            if row["signal"] != previous or row["phase"] != "open":
                raise ValueError(label + " 委托未在信号次日开盘执行")
            raw = price(bar.open)
            expected = raw * (1 + copysign(slip, qty))
            if row["kind"] == "channel":
                info = row["factors"]
                auction = info["openingLimit"]
                if auction is not None:
                    limit = (auction - dividends[sym]) / splits[sym]
                    middle = (info["nextMiddle"] - dividends[sym]) / splits[sym]
                    if raw > limit + 1e-8 or raw >= middle:
                        raise ValueError(label + " 开盘触中或超过限价仍买入")
                    expected = min(limit, expected)
            stats["checkedOpenEntries"] += int(qty > 0)
        elif row["kind"] == "guard":
            if qty >= 0:
                raise ValueError(label + " 保护单方向不正确")
            check = bracket(c, row["factors"], bar)
            if not check or row["detail"] != check[0]:
                raise ValueError(label + " 保护单未触发或触价顺序不一致 " + str(check))
            _, raw, floor = check
            expected = max(floor, raw * (1 - slip))
            stats["checkedBracketExits"] += 1
        else:
            raise ValueError(label + " 首日保护中存在未支持的成交类型")
        if not isclose(px, expected, rel_tol=1e-10, abs_tol=1e-7):
            raise ValueError(f"{label} 成交价对账失败 {px} / {expected}")
        stats["checkedPrices"] += 1
        fee = fee_for(c, qty, px)
        error = abs(fee - row["fee"])
        stats["maxFeeError"] = max(stats["maxFeeError"], error)
        if error > 1e-6:
            raise ValueError(label + " 成交费用不匹配")
        self.cash -= qty * px + fee
        n = self.positions.get(sym, 0) + qty
        if n < -1e-5:
            raise ValueError(label + " 多头卖出数量超过实仓")
        if n <= 1e-8:
            self.positions.pop(sym, None)
            self.marks.pop(sym, None)
        else:
            self.positions[sym] = n
        stats["fills"] += 1

    def observe(self, x, bars, actions, settled=()):
        day = x.date
        previous = x.days[-1]["date"] if x.days else None
        self.entitlements[day] = self.positions.copy()
        splits, dividends = self.actions(day, actions, settled)
        # Opening gap exits count in the auction, before any intraday hits.
        for r in x.fills:
            if r["phase"] == "open":
                self.fill(r, bars, day, previous, splits, dividends)
        gross = sum(
            qty
            * (price(bars[s].open) if s in bars and bars[s].volume else self.marks[s])
            for s, qty in self.positions.items()
        )
        if self.cash + gross <= 0:
            raise ValueError(day + " 开盘净值非正")
        opened = gross / (self.cash + gross)
        for r in x.fills:
            if r["phase"] != "open":
                self.fill(r, bars, day, previous, splits, dividends)
        for symbol, kind, rate, *info in actions:
            if kind == "late_dividend":
                ex = info[1]
                amount = self.entitlements.get(ex, {}).get(symbol, 0) * rate
                if amount:
                    self.cash += amount
                    self.stats["checkedActions"] += 1
                    self.stats["lateDistributions"] += 1
                    self.stats["lateIncome"] += amount
        if set(x.positions) != set(self.positions):
            raise ValueError(day + " 收盘持仓代码不匹配")
        stale = 0.0
        value = 0.0
        for s, qty in self.positions.items():
            h = x.positions[s]
            if abs(qty - h["qty"]) > 1e-5:
                raise ValueError(f"{day} {s} 持仓数量对账失败")
            if s in bars and bars[s].volume:
                self.marks[s] = price(bars[s].close)
            else:
                self.stale.add(s)
                stale += h["value"]
            value += qty * self.marks[s]
        stats = self.stats
        cash_error = abs(self.cash - x.cash - x.receivable)
        nav_error = abs(self.cash + value - x.nav())
        stats["maxCashError"] = max(stats["maxCashError"], cash_error)
        stats["maxNavError"] = max(stats["maxNavError"], nav_error)
        if max(cash_error, nav_error) > max(0.01, x.nav() * 1e-9):
            raise ValueError(
                f"{day} 独立对账失败，现金差 {cash_error:.6f}，净值差 {nav_error:.6f}"
            )
        self.open_total += opened
        stats["days"] += 1
        stats["openUtilization"] = self.open_total / stats["days"]
        stats["maxOpenExposure"] = max(stats["maxOpenExposure"], opened)
        stats["staleDays"] += int(stale > 0)
        stats["staleSymbols"] = sorted(self.stale)
        stats["terminalStale"] = stale
        stats["maxStaleValue"] = max(stats["maxStaleValue"], stale)
        return dict(openInvested=opened, staleValue=stale)

    def finish(self, x):
        stats = self.stats
        if stats["dividendRounding"] > 1e-6:
            x.warnings.add(
                f"LEAN 每股股息取整至美分，与原始公司行动累计相差 {stats['dividendDelta']:+,.4f} 美元。"
            )
        if stats["staleDays"]:
            x.warnings.add(
                f"持仓缺失有效报价共 {stats['staleDays']} 天，按最近有效价估值。"
                f"最高涉及 {stats['maxStaleValue']:,.2f} 美元，期末 {stats['terminalStale']:,.2f} 美元。"
            )
        if stats["terminalStale"]:
            x.warnings.add(
                f"若期末无报价持仓全部归零，期末净值降至 {x.nav() - stats['terminalStale']:,.2f} 美元。"
            )
