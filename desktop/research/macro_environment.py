"""Economic evidence, independent of trading signals and intraday sentiment."""

from __future__ import annotations

import datetime as dt
import math
import time

import economy
import macro_archive as archive
import macro_model as model
import macro_transmission
import macro_signals

NAMES = dict(
    PAYEMS="非农就业",
    CE16OV="家庭调查就业",
    INDPRO="工业产出",
    W875RX1="实际收入（剔除转移）",
    CMRMTSPL="实际制造与贸易销售",
    PCEC96="实际消费",
)


def freshness(code):
    """Maximum observation age (from period start), not provider fetch age."""
    if code in macro_transmission.FRESHNESS:
        return macro_transmission.FRESHNESS[code]
    if code in archive.DAILY:
        return 12
    if code in archive.WEEKLY + archive.RECENT_WEEKLY:
        return 25
    if code in archive.QUARTERLY:
        return 200
    return (
        100
        if code
        in ("CMRMTSPL", "JTSJOL", "JTSHIR", "JTSQUR", "MICH", "UMCSENT", "ISRATIO", "TOTALSL")
        else 80
    )


def result(n):
    return round(n, 5) if n is not None and math.isfinite(n) else None


class Evidence:
    """Each transformation includes observation, comparison and availability dates."""

    def __init__(self, panel, cut):
        self.data = panel
        self.cut = cut
        self.today = dt.date.fromisoformat(cut)

    def date(self, code):
        return max(self.data.get(code, {}), default=None)

    def point(self, code, name, unit, date, value, refs, **extras):
        dates = [self.data.get(k, {}).get(t) for k, t in refs]
        version = max((item[1] for item in dates if item), default=None)
        stale = bool(date and (self.today - dt.date.fromisoformat(date)).days > freshness(code))
        val = result(value) if dates and all(dates) else None
        state = (
            "过期"
            if stale
            else "缺期"
            if date and val is None
            else "缺失"
            if val is None
            else "有效"
        )
        return dict(
            code=code,
            name=name,
            unit=unit,
            date=date,
            vintage=version,
            status=state,
            value=val if state == "有效" else None,
            **extras,
        )

    def level(self, code, name=None, unit=None, scale=1, *, date=None):
        _, title, u, _ = economy.CAT[code]
        date = date or self.date(code)
        item = self.data.get(code, {}).get(date)
        v = item[0] * scale if item else None
        return self.point(code, name or title, unit or u, date, v, [(code, date)])

    def change(
        self,
        code,
        name,
        n,
        *,
        date=None,
        annual=False,
        diff=False,
        scale=1,
        unit="%",
        freq="month",
        anchor=None,
    ):
        points = self.data.get(code, {})
        date = date or self.date(code)
        base, value = None, None
        if date:
            if freq == "week":
                base = economy.day(date, -7 * n)
            elif freq == "quotes":
                dates = sorted(d for d in points if d <= date)
                if len(dates) > n and dates[-n - 1] >= economy.day(date, -2 * n):
                    base = dates[-n - 1]
            else:
                base = economy.shift(date, -n)
            if date in points and base in points:
                new, old = points[date][0], points[base][0]
                if diff:
                    value = scale * (new - old)
                elif old > 0 and new >= 0:
                    value = 100 * ((new / old) ** (12 / n if annual else 1) - 1)
        point = self.point(
            code, name, unit, anchor or date, value, [(code, date), (code, base)], base=base
        )
        if anchor:
            point["date"] = date
            if point["value"] is not None:
                point["status"] = "比较期"
        return point

    def rolling(self, code, name, n, unit, scale, *, weekly=False):
        points = self.data.get(code, {})
        date = self.date(code)
        dates = (
            [(economy.day(date, -7 * i) if weekly else economy.shift(date, -i)) for i in range(n)]
            if date
            else []
        )
        value = sum(points[d][0] for d in dates if d in points) * scale
        return self.point(
            code,
            name,
            unit,
            date,
            value,
            [(code, d) for d in dates],
            base=dates[-1] if dates else None,
        )

    def spread(self, code, other):
        left, right = self.data.get(code, {}), self.data.get(other, {})
        date = max(left.keys() & right.keys(), default=None)
        value = 100 * (left[date][0] - right[date][0]) if date else None
        return self.point(
            code, "SOFR − 准备金利率", "bp", date, value, [(code, date), (other, date)], other=other
        )

    def rank(self, code):
        series = self.data.get(code, {})
        dates = sorted(series)[-253:]
        date, val = self.date(code), None
        if len(dates) == 253 and dates[0] >= economy.day(date, -420):
            current = series[date][0]
            val = (
                100
                * sum(
                    (series[d][0] < current) + 0.5 * (series[d][0] == current) for d in dates[:-1]
                )
                / 252
            )
        return self.point(
            code,
            "高收益利差 · 过去 252 日分位",
            "%",
            date,
            val,
            [(code, d) for d in dates],
            base=dates[0] if dates else None,
        )

    def breadth(self, period):
        rows = []
        for code in model.BREADTH:
            row = self.change(code, NAMES[code], 3, date=period)
            row["latest"] = self.date(code)
            row["one"] = self.change(code, NAMES[code], 1, date=period)["value"]
            row["earlier"] = self.change(
                code, NAMES[code], 3, date=economy.shift(period, -3), anchor=period
            )["value"]
            rows.append(row)
        pace = [
            row["value"] - row["earlier"]
            for row in rows
            if row["value"] is not None and row["earlier"] is not None
        ]
        faster = sum(v > 0 for v in pace)
        slower = sum(v < 0 for v in pace)
        speed = (
            None
            if len(pace) < 4
            else (
                "加速" if faster * 2 > len(pace) else "减速" if slower * 2 > len(pace) else "分化"
            )
        )
        vals = [r["value"] for r in rows if r["value"] is not None]
        return dict(
            period=period,
            observations=rows,
            covered=len(vals),
            speed=speed,
            faster=faster,
            slower=slower,
            comparable=len(pace),
            up=sum(v > 0 for v in vals),
            down=sum(v < 0 for v in vals),
        )

    def inflation(self):
        date = self.date("PCEPILFE")
        core = self.change("PCEPILFE", "核心 PCE · 3 月年化", 3, annual=True)
        previous = self.change(
            "PCEPILFE",
            "核心 PCE · 前 3 月年化",
            3,
            annual=True,
            date=economy.shift(date, -3) if date else None,
            anchor=date,
        )
        six = self.change("PCEPILFE", "核心 PCE · 6 月年化", 6, annual=True)
        cpi = self.change("CPILFESL", "核心 CPI · 3 月年化", 3, annual=True, date=date)
        cpi6 = self.change("CPILFESL", "核心 CPI · 6 月年化", 6, annual=True, date=date)
        pace = None
        if core["value"] is not None and previous["value"] is not None:
            pace = core["value"] - previous["value"]
        label = "核心趋势待补"
        if pace is not None:
            label = (
                "核心 PCE 加速"
                if pace > 0.2
                else "核心 PCE 放缓"
                if pace < -0.2
                else "核心 PCE 平稳"
            )
            if cpi["value"] is not None and cpi6["value"] is not None:
                other = cpi["value"] - cpi6["value"]
                if (pace > 0.2 and other < -0.1) or (pace < -0.2 and other > 0.1):
                    label = "核心通胀分化"
        return axis(
            "prices",
            "通胀",
            label,
            "比较相邻两段核心 PCE 的三个月年化率。以同月核心 CPI 交叉核对，单月中位 CPI 波动较大。",
            [
                core,
                previous,
                six,
                cpi,
                cpi6,
                self.change("PCEPI", "PCE 同比", 12),
                self.change("PCEPILFE", "核心 PCE 同比", 12),
                self.change("CPIAUCSL", "CPI 同比", 12),
                self.change("CUSR0000SAH1", "住房 CPI 同比", 12),
                self.level("PCETRIM12M159SFRBDAL"),
                self.level("MEDCPIM158SFRBCLE"),
                self.level("T5YIE"),
                self.level("T5YIFR"),
                self.level("MICH"),
            ],
        )

    def axes(self):
        def pair(a, b, positive, negative, mixed="方向分化", threshold=0):
            x, y = a["value"], b["value"]
            if x is None or y is None:
                return "证据不足"
            if x > threshold and y > threshold:
                return positive
            if x < threshold and y < threshold:
                return negative
            return mixed

        conditions, adjusted = self.level("NFCI"), self.level("ANFCI")
        credit = self.level("DRTSCILM", "收紧大中企业贷款标准净占比")
        high = self.rank("BAMLH0A0HYM2")
        risk = high["value"]
        lending = credit["value"]
        credit_label = "信用数据待补"
        if risk is not None and lending is not None:
            credit_label = (
                "利差高、银行净收紧"
                if risk >= 90 and lending > 0
                else "高收益利差偏高"
                if risk >= 90
                else "银行净收紧"
                if lending > 0
                else "银行净放宽"
                if lending < 0
                else "贷款标准持平"
            )
        elif risk is not None:
            credit_label = "高收益利差偏高" if risk >= 90 else "仅有市场利差"
        elif lending is not None:
            credit_label = (
                "银行净收紧" if lending > 0 else "银行净放宽" if lending < 0 else "贷款标准持平"
            )
        sahm = self.level("SAHMREALTIME")
        s = sahm["value"]
        jobs_label = (
            "萨姆指标待补" if s is None else "萨姆规则触发" if s >= 0.5 else "萨姆规则未触发"
        )
        perm = self.change("PERMIT", "营建许可同比", 12)
        starts = self.change("HOUST", "新屋开工同比", 12)
        permits = pair(perm, starts, "住宅建设上行", "住宅建设下行", "住宅建设分化")
        if perm["date"] != starts["date"]:
            permits = "住房数据错期"
        rate = self.change(
            "DFF",
            "有效联邦基金利率 · 20 日变动",
            20,
            diff=True,
            unit="bp",
            scale=100,
            freq="quotes",
        )
        move = rate["value"]
        rates = (
            "利率待补"
            if move is None
            else "短端上移"
            if move > 0
            else "短端下移"
            if move < 0
            else "短端持平"
        )
        reserves = self.change(
            "WRESBAL", "准备金 · 4 周变化", 4, diff=True, scale=0.001, unit="十亿美元", freq="week"
        )
        v = reserves["value"]
        liquidity = (
            "准备金待补"
            if v is None
            else "准备金增加"
            if v > 0
            else "准备金减少"
            if v < 0
            else "准备金持平"
        )
        dollar = self.change("DTWEXBGS", "广义美元 · 20 个报价日", 20, freq="quotes")
        oil = self.change("DCOILWTICO", "WTI 原油 · 20 个报价日", 20, freq="quotes")
        fiscal = self.rolling("MTSDS133FMS", "联邦财政余额 · 滚动 12 月", 12, "十亿美元", 0.001)
        balance = fiscal["value"]
        budget = (
            "财政余额待补"
            if balance is None
            else "财政赤字"
            if balance < 0
            else "财政盈余"
            if balance > 0
            else "收支平衡"
        )
        trend, diffusion = self.level("CFNAIMA3"), self.level("CFNAIDIFF")
        growth = pair(trend, diffusion, "活动高于趋势", "活动低于趋势", "活动与扩散分化")
        return [
            axis(
                "activity",
                "经济活动",
                growth,
                "芝加哥联储的三个月均值与扩散指数都以零为参照。低于趋势仍可能保持正增长。",
                [
                    trend,
                    diffusion,
                    self.level("WEI"),
                    self.level(economy.GDP),
                    self.level("TCU"),
                    self.change("PCEC96", "实际消费同比", 12),
                ],
            ),
            self.inflation(),
            axis(
                "jobs",
                "就业",
                jobs_label,
                "实时萨姆指标达到 0.50 个百分点时触发。失业率、初请和职位空缺用于交叉检查。",
                [
                    sahm,
                    self.level("UNRATE"),
                    self.level("U6RATE"),
                    self.change("PAYEMS", "月增非农就业", 1, diff=True, unit="千人"),
                    self.rolling("ICSA", "初请 · 4 周均值", 4, "人", 0.25, weekly=True),
                    self.level("CCSA"),
                    self.level("JTSJOL"),
                    self.level("JTSHIR"),
                    self.change("CES0500000003", "平均时薪同比", 12),
                ],
            ),
            axis(
                "finance",
                "金融条件",
                pair(conditions, adjusted, "条件偏紧", "条件偏松", "松紧分化"),
                "NFCI 和调整后的 ANFCI 均高于零表示偏紧，均低于零表示偏松。VIX 只反映市场波动。",
                [conditions, adjusted, self.level("STLFSI4"), self.level("VIXCLS")],
            ),
            axis(
                "credit",
                "信用",
                credit_label,
                "银行调查正值表示更多银行收紧标准。高收益债利差达到过去 252 个报价日的第 90 分位时提示异常。",
                [
                    credit,
                    self.level("BAMLH0A0HYM2", "高收益债 OAS", "bp", 100),
                    high,
                    self.level("BAMLC0A0CM", "投资级 OAS", "bp", 100),
                    self.level("BAA10Y", "Baa 企业债 − 美债", "bp", 100),
                    self.change("BUSLOANS", "工商业贷款同比", 12),
                ],
            ),
            axis(
                "leading",
                "住房与订单",
                permits,
                "比较同月营建许可和开工的同比方向。耐用品订单含运输设备，可能受大单影响。",
                [
                    perm,
                    starts,
                    self.change("DGORDER", "耐用品订单同比", 12),
                    self.level("AWHMAN"),
                    self.level("UMCSENT"),
                ],
            ),
            axis(
                "rates",
                "利率",
                rates,
                "用有效联邦基金利率识别短端变化。实际长端来自通胀保值债券，曲线采用期限匹配的美债。",
                [
                    rate,
                    self.level("DFF"),
                    self.level("FEDFUNDS"),
                    self.level("DFII10"),
                    self.level("DGS10"),
                    self.level("T10Y2Y"),
                    self.level("GS10"),
                    self.level("GS3M"),
                ],
            ),
            axis(
                "liquidity",
                "流动性",
                liquidity,
                "观察四周准备金变动。SOFR 与准备金利率只在相同观测日做差，财政部账户与逆回购分列。",
                [
                    reserves,
                    self.spread("SOFR", "IORB"),
                    self.level("WRESBAL", "准备金 · 周均", "十亿美元", 0.001),
                    self.level("WTREGEN", "财政部账户 · 周均", "十亿美元", 0.001),
                    self.level("WALCL", "美联储总资产", "十亿美元", 0.001),
                    self.level("RRPONTSYD"),
                    self.change("M2SL", "M2 同比", 12),
                ],
            ),
            axis(
                "external",
                "美元与能源",
                pair(dollar, oil, "美元与油价同升", "美元与油价同降", "美元与油价分化"),
                "分列美元与能源价格的近期变动。20 个有效报价日可能覆盖不同日历区间。",
                [dollar, oil, self.level("DCOILWTICO"), self.level("DCOILBRENTEU")],
            ),
            axis(
                "fiscal",
                "财政",
                budget,
                "按连续 12 个月财政收支合计判断盈余与赤字。债务率使用季度数据。",
                [fiscal, self.level("GFDEGDQ188S"), self.level("A823RL1Q225SBEA")],
            ),
        ] + macro_transmission.axes(self, axis)


def axis(key, name, label, note, facts):
    return dict(
        key=key,
        name=name,
        label=label,
        note=note,
        facts=facts,
        covered=sum(r["value"] is not None for r in facts),
    )


def describe(activity, breadth):
    """Public wording comes from persistence, sensitivity and breadth checks."""
    if not activity:
        return "证据不足", False, "缺少足够的就业与实体活动版本，暂缓周期判断。"
    p = activity["probability"]
    prev = activity["previous"]
    down = p >= 0.5
    label = "收缩" if down else "扩张"
    if any((v >= 0.5) != down for v in activity["leaveOneOut"].values()):
        return "方向敏感", False, "移除一项当月观测即可改变方向，等待更多独立数据。"
    if prev is None or (prev >= 0.5) != down:
        return label + "待确认", False, "本月与同版本前月尚未得到一致支持。"
    if breadth["covered"] < 4:
        return label + "待确认", False, "同月有效的三个月变化少于四项，广度不足。"
    aligned = breadth["down" if down else "up"]
    if 2 * aligned <= breadth["covered"]:
        return "证据分化", False, "月度模型偏向" + label + "，近三个月的多数指标尚未同向。"
    return (
        label + "占优",
        True,
        f"同版近两月偏向{label}，近三个月有 {aligned}/{breadth['covered']} 项实体指标同向。",
    )


def confirm_at(cut, current, points):
    """Run the same decision rule on that origin's exact vintage and period."""
    breadth = Evidence(points, cut).breadth(current["period"])
    label, confirmed, _ = describe(current, breadth)
    return label, confirmed


def build(archives, cut, *, live, failed=(), partial=False, extra=None, earnings=None):
    extra, earnings = extra or {}, earnings or {}
    blocked = set(failed)
    # A cached open interval does not prove that an observation was still valid
    # after the last successful download. A failed series cannot vote.
    usable = {
        k: d for k, d in archives.items() if k not in blocked and d["since"] <= cut <= d["through"]
    }
    matrix = model.VintagePanel(usable)
    activity, curve, labels = matrix.estimate(cut)
    history = model.VintagePanel(archives)
    if "USREC" in blocked:
        _, _, labels = history.estimate(cut)
    audit = model.walk(history, cut, labels, confirm=confirm_at)
    selected = {k: archive.visible(d, cut) for k, d in usable.items()}
    evidence = Evidence(selected, cut)
    axes = evidence.axes()
    control, term = macro_signals.enrich(evidence, axes, axis)
    priorities = macro_signals.priorities(evidence, extra, earnings, control, term)
    prices = macro_signals.with_reports(macro_signals.board(evidence, extra), extra)
    by_key = {a["key"]: a for a in axes}
    period = activity["period"] if activity else model.iso(model.month(cut) - 1)
    breadth = evidence.breadth(period)
    label, confirmed, narrative = describe(activity, breadth)
    # The independent curve estimate cannot suppress a valid coincident signal.
    stale = bool(blocked.intersection((*model.ACTIVITY, "USREC"))) or partial
    if stale:
        confirmed = False
        label = "建档中" if partial else "关键版本待核实"
        narrative = "等待完整核验，仅展示目前可读的观测与试算。"
    compare = audit["forecast"]
    if curve:
        curve["beatsBase"] = (compare["brier"] < compare["baseline"]) if compare else None
    warnings = []
    if by_key["jobs"]["label"] == "萨姆规则触发":
        warnings.append("实时萨姆规则已触发，需与非农和实际收入核对。")
    if by_key["credit"]["label"] in ("利差高、银行净收紧", "高收益利差偏高"):
        warnings.append("高收益债利差处在过去一年的高位，留意融资压力。")
    if (
        confirmed
        and activity["probability"] < 0.5
        and by_key["activity"]["label"] == "活动低于趋势"
    ):
        warnings.append("实体活动偏向扩张，但芝加哥联储活动与扩散指标低于趋势。")
    if by_key["prices"]["label"] == "核心通胀分化":
        warnings.append("核心 PCE 和核心 CPI 的近期动量方向相反。")
    if curve and curve["extrapolated"]:
        warnings.append("本期利差超出历史训练范围，远期估计涉及外推。")
    if len(blocked):
        warnings.append(f"最近有 {len(blocked)} 条版本更新失败，已从当前判断中排除。")
    sources = []
    for code in archive.CODES:
        entry = archives.get(code)
        seen = evidence.date(code)
        status = (
            "更新失败"
            if code in blocked
            else "无档案"
            if not entry
            else "覆盖期外"
            if code not in usable
            else "尚无版本"
            if not seen
            else "过期"
            if (dt.date.fromisoformat(cut) - dt.date.fromisoformat(seen)).days > freshness(code)
            else "有效"
        )
        sources.append(
            dict(
                code=code,
                status=status,
                date=seen,
                at=entry["at"] if entry else None,
                since=entry["since"] if entry else None,
                through=entry["through"] if entry else None,
                vintage=selected[code][seen][1] if seen else None,
            )
        )
    summary = []
    for a in axes:
        first = next((f for f in a["facts"] if f["status"] == "有效"), None)
        summary.append(dict(key=a["key"], name=a["name"], label=a["label"], fact=first))
    head = dict(
        version=1,
        at=int(time.time()),
        asof=cut,
        live=live,
        partial=partial,
        label=label,
        confirmed=confirmed,
        narrative=narrative,
        warnings=warnings,
        period=period if activity else None,
        probability=activity["probability"] if activity else None,
        inputs=activity["available"] if activity else [],
        coverage=sum(s["status"] == "有效" for s in sources),
        total=len(sources),
        up=breadth["up"],
        down=breadth["down"],
        covered=breadth["covered"],
        axes=summary,
        future=curve
        and dict(
            period=curve["period"],
            target=curve["target"],
            probability=curve["probability"],
            beatsBase=curve["beatsBase"],
        ),
        stale=stale,
    )
    scenarios = macro_signals.scenarios(evidence, axes, head, breadth, term, earnings)
    head["scenarios"] = [s["name"] for s in scenarios if s["state"] == "符合"]
    head["speed"] = breadth["speed"]
    head["markets"] = [
        dict(
            code=p["key"],
            name=p["title"],
            date=p["date"],
            value=p["value"],
            unit=p["unit"],
            source=p["source"],
            observed=p.get("observed"),
        )
        for p in prices[:6]
        if p["value"] is not None
    ]
    head["profits"] = {
        k: earnings.get(k)
        for k in ("incomeGrowth", "incomeN", "revisionBreadth", "revisionN", "revisionScope")
    }
    return dict(
        head=head,
        breadth=breadth,
        axes=axes,
        activity=activity,
        curve=curve,
        scenarios=scenarios,
        prices=prices,
        priorities=priorities,
        ratePath=extra.get("path"),
        earnings=earnings,
        sources=sources,
        audit=audit,
        pending=False,
    )
