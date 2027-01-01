"""Matched observations, market context and auditable, overlapping scenarios."""

from __future__ import annotations

import economy
import macro_assets as assets

WATCH_RATES = (
    ("10 年实际利率", "decomposition", "DFII10"),
    ("2 年美债收益率", "rates", "DGS2"),
    ("10 年美债收益率", "rates", "DGS10"),
    ("10 年通胀补偿", "decomposition", "T10YIE"),
)


def price_row(
    key, title, unit, rows, *, bp=False, source="", url="", max_age=12, cut=None, **extras
):
    rows = sorted(r for r in rows if r[1] is not None and r[0] <= cut)
    date, value = rows[-1] if rows else (None, None)
    stale = bool(date and date < economy.day(cut, -max_age))

    def delta(period):
        if len(rows) <= period or stale:
            return None
        old, base = rows[-period - 1]
        if old < economy.day(date, -max(7, period * 2)) or (not bp and not base):
            return None
        return round(100 * (value - base if bp else value / base - 1), 4)

    return dict(
        key=key,
        title=title,
        unit=unit,
        source=source,
        url=url,
        date=date,
        stale=stale,
        value=None if stale else value,
        change=delta(1),
        month=delta(20),
        deltaUnit="bp" if bp else "%",
        rows=rows[-90:],
        **extras,
    )


def with_reports(prices, extra):
    """Keep asynchronously reported positions separate from the price observations."""
    positions = extra.get("cot", {})
    return [
        dict(
            p,
            cot=positions.get(p["key"]),
            auction=extra.get("auction") if p["key"] == "DGS10" else None,
        )
        if p["key"] in assets.CONTRACTS
        else p
        for p in prices
    ]


def treasury_daily(prices, extra, cut):
    """Pick one complete daily curve per line. Never splice different tapes."""
    feed = extra.get("treasury") or {}
    official = feed.get("items", {})
    failed = set(feed.get("failed", []))
    out = []
    for p in prices:
        key = p["key"]
        compare = {"T10YIE": "DFII10", "T10Y2Y": "DGS2"}.get(key)
        base = "DGS10" if compare else key
        if base not in ("DGS10", "DGS2", "DFII10"):
            out.append(p)
            continue
        a = official.get(base)
        b = official.get(compare) if compare else None
        status = ""
        if base in failed or compare in failed:
            status = "财政部更新中断，按已有观察日列示。"
        elif compare and a and b and a["date"] != b["date"]:
            status = "财政部两条曲线尚未同日更新，不跨日推算。"
        elif "history" in failed:
            status = "财政部往年曲线暂缺。"
        if (
            not a
            or a["date"] > cut
            or a["date"] < (p["date"] or "")
            or (compare and (not b or a["date"] != b["date"]))
            # Prefer a published same-day FRED spread to an estimate. A saved
            # estimate, however, must be recomputed on either leg's revision.
            or (compare and a["date"] == p["date"] and "referenceDate" not in p)
        ):
            if status or p.get("curveStatus"):
                note = p.get("note", "").removesuffix(p.get("curveStatus", ""))
                p = dict(p, curveStatus=status, note=note + status)
            out.append(p)
            continue
        rows = a["rows"]
        if b:
            other = dict(b["rows"])
            rows = [(d, round(v - other[d], 6)) for d, v in rows if d in other]
            note = "用财政部两条同日曲线相减推算。仅供日终对照。"
        else:
            note = "财政部每日固定期限收益率，按观察日列示。XML 更新时间可能晚于发布，无法代表盘中成交时间。"
        out.append(
            price_row(
                key,
                p["title"],
                "%",
                rows,
                bp=True,
                cut=cut,
                url=a["url"],
                source="美国财政部 · 同日差值" if b else "美国财政部 · 日终曲线",
                note=note + status,
                curveStatus=status,
                revisionAt=(
                    a.get("observed")
                    if not b
                    else max(a["observed"], b["observed"])
                    if a.get("observed") and b.get("observed")
                    else None
                ),
                referenceDate=p.get("referenceDate", p["date"]),
                referenceValue=p.get("referenceValue", p["value"]),
                comparisonUrl=b["url"] if b else None,
            )
        )
    return out


def _watch_rates(prices):
    """Both panels read the same selected daily row, including missing and expired values."""
    lookup = {p["key"]: p for p in prices}
    out = []
    for label, key, code in WATCH_RATES:
        p = lookup.get(code)
        if not p:
            continue
        why = ""
        if p.get("stale"):
            why = "最近观测已过期，暂停使用。"
        elif "referenceDate" in p:
            why = "日值独立更新，模型和分项证据仍按各自的 FRED 版本。"
        out.append(
            dict(
                label=label,
                key=key,
                text=f"{p['value']:.2f}%" if p["value"] is not None else None,
                date=p.get("date") or "",
                source=p.get("source") or code,
                url=p.get("url", ""),
                proxy=False,
                why=why + p.get("curveStatus", ""),
                partial=False,
            )
        )
    return out


def live_display(report, extra, day):
    """Refresh the read-only daily display even while the ALFRED writer is in backoff."""
    prices = []
    fx = extra.get("fx")
    for p in report["prices"]:
        if p["key"] == "XAU":
            prices.append(gold_row(extra.get("gold"), day))
            continue
        if p["key"] == "DXY" and fx and (p["date"] or "") <= fx["date"] <= day:
            p = dollar_row(fx["rows"], day)
        if p["date"] and p["date"] < economy.day(day, -12):
            p = dict(p, value=None, change=None, month=None, stale=True)
        prices.append(p)
    prices = with_reports(treasury_daily(prices, extra, day), extra)
    updates = {row["label"]: row for row in _watch_rates(prices)}
    priorities = []
    for row in report.get("priorities", ()):
        if row["label"] in updates:
            row = updates[row["label"]]
        elif row["label"] in ("高收益债利差", "广义美元指数", "WTI 原油", "VIX / 3 个月隐波"):
            dates = [d for d in (row.get("date") or "").split(" / ") if d and d != "—"]
            if dates and min(dates) < economy.day(day, -12):
                row = dict(row, text=None, partial=False, why="最近观测已过期，暂停使用。")
        priorities.append(row)
    return dict(prices=prices, priorities=priorities)


def dollar_row(rows, cut, *, ecb=True):
    return price_row(
        "DXY",
        "美元指数",
        "点",
        rows,
        source="ECB 同日参考汇率" if ecb else "美联储 H.10 同日参考汇率",
        cut=cut,
        url=(
            "https://www.ecb.europa.eu/stats/policy_and_exchange_rates/euro_reference_exchange_rates/html/index.en.html"
            if ecb
            else "https://www.federalreserve.gov/releases/h10/"
        ),
        note="按 ICE 六币权重重建，参考汇率和实时成交价有差异。",
        method=assets.ICE,
    )


def board(e, extra):
    cut = e.cut

    def series(code, title, rate=False, unit=None):
        return price_row(
            code,
            title,
            unit or economy.CAT[code][2],
            [(d, v[0]) for d, v in e.data.get(code, {}).items()],
            bp=rate,
            source="FRED · " + code,
            cut=cut,
            url="https://fred.stlouisfed.org/series/" + code,
        )

    fx = extra.get("fx")
    if fx and fx.get("date", "") <= cut:
        dollar = dollar_row(fx["rows"], cut)
    else:
        dates = set.intersection(*(set(e.data.get(c, {})) for c in assets.DOLLAR))
        basket = [(d, assets.dxy({c: e.data[c][d][0] for c in assets.DOLLAR})) for d in dates]
        dollar = dollar_row(basket, cut, ecb=False)
    prices = [
        gold_row(extra.get("gold"), cut),
        series("DGS10", "10 年期美债收益率", True),
        dollar,
        series("DFII10", "10 年实际利率", True),
        series("BAMLH0A0HYM2", "高收益债利差", True),
        series("VIXCLS", "VIX 波动率"),
        series("DGS2", "2 年期美债", True),
        series("T10YIE", "10 年通胀补偿", True),
        series("DTWEXBGS", "广义美元指数"),
        series("DCOILWTICO", "WTI 原油"),
        series("VXVCLS", "三个月隐波"),
        series("T10Y2Y", "10 年 − 2 年", True),
    ]
    return treasury_daily(prices, extra, cut)


def gold_row(gold, cut):
    daily = dict(gold.get("daily", [])) if gold else {}
    if gold:
        daily[gold["date"]] = gold["value"]
        if gold.get("previousDate"):
            daily.setdefault(gold["previousDate"], gold["previous"])
    return price_row(
        "XAU",
        "黄金现货",
        "美元/盎司",
        sorted(daily.items()),
        cut=cut,
        max_age=3,
        source="Gold API · XAU/USD",
        url="https://gold-api.com/faqs",
        observed=gold and gold["observed"],
        samples=gold.get("samples", []) if gold else [],
        note="每金衡盎司美元报价，时间为供应商抓取时间。按美东日历留存本机采样，涨跌相对前一有记录日的末次报价。",
    )


def control(e):
    codes = ("RSAFS", "RSMVPD", "RSGASS", "RSBMGESD", "RSFSDP")
    date = e.date("RSAFS")
    base = economy.shift(date, -1) if date else None
    refs = [(c, d) for d in (date, base) for c in codes]
    val = None
    if all(d in e.data.get(c, {}) for c, d in refs):

        def net(d):
            return e.data[codes[0]][d][0] - sum(e.data[c][d][0] for c in codes[1:])

        if net(base) > 0 and net(date) > 0:
            val = 100 * (net(date) / net(base) - 1)
    return e.point(
        "RSAFS", "零售控制组环比 · 推算", "%", date, val, refs, base=base, components=list(codes)
    )


def matched(e, a, b, title, *, scale=1, unit="点"):
    left, right = e.data.get(a, {}), e.data.get(b, {})
    date = max(left.keys() & right.keys(), default=None)
    gap = scale * (left[date][0] - right[date][0]) if date else None
    return e.point(a, title, unit, date, gap, [(a, date), (b, date)], other=b)


def volatility_pair(e, term):
    # State the levels used to compute the slope, even when the short end
    # has already published its next quote. Never mix different trade dates.
    codes = ("VIXCLS", "VXVCLS")
    date = (
        term["date"]
        if term["value"] is not None
        else max((e.date(k) for k in codes if e.date(k)), default=None)
    )
    return [e.level(k, date=date) for k in codes]


def rate_attribution(e):
    """Same two dates for nominal, real and breakeven changes."""
    codes = ("DGS10", "DFII10", "T10YIE")
    common = sorted(set.intersection(*(set(e.data.get(c, {})) for c in codes)))
    dates = [common[-1], common[-21]] if len(common) >= 21 else [None, None]
    end, start = dates
    facts = []
    for name, c in zip(("名义收益率", "实际收益率", "盈亏平衡通胀率"), codes):
        v = None
        if end and start >= economy.day(end, -40):
            v = 100 * (e.data[c][end][0] - e.data[c][start][0])
        facts.append(
            e.point(c, name + " · 同期变化", "bp", end, v, [(c, d) for d in dates], base=start)
        )
    return facts


def enrich(e, all_axes, axis):
    by_key = {a["key"]: a for a in all_axes}
    term = matched(e, "VIXCLS", "VXVCLS", "VIX − 3 月隐含波动")
    level = term["value"]
    label = (
        "期限数据待补"
        if level is None
        else "近端倒挂"
        if level > 0
        else "远端较高"
        if level < 0
        else "期限持平"
    )
    budget = control(e)
    sales = budget["value"]
    demand = (
        "控制组待补"
        if sales is None
        else "核心零售回升"
        if sales > 0
        else "核心零售回落"
        if sales < 0
        else "核心零售持平"
    )
    moves = rate_attribution(e)
    real, breakeven = moves[1]["value"], moves[2]["value"]
    rates = "同期数据待补"
    if real is not None and breakeven is not None:
        rates = ("实际利率" if abs(real) > abs(breakeven) else "通胀补偿") + "变动较大"
        if abs(abs(real) - abs(breakeven)) < 1:
            rates = "两项变动相近"
    all_axes.extend(
        [
            axis(
                "consumer",
                "家庭需求",
                demand,
                "控制组由季调零售总额扣除汽车、加油站、建材与餐饮。同月两期五条序列齐备才推算，仍含价格影响。",
                [
                    budget,
                    e.change("RSAFS", "零售总额环比", 1),
                    e.change("DSPIC96", "实际可支配收入同比", 12),
                    e.level("PSAVERT"),
                    e.change("TOTALSL", "消费信贷同比", 12),
                    e.level("TDSP"),
                    e.level("DRCCLACBS"),
                    e.level("DRSFRMACBS"),
                ],
            ),
            axis(
                "volatility",
                "波动期限",
                label,
                "比较同日约 30 天和 3 个月的标普 500 期权隐含波动率。正差表示近端倒挂。这里不使用 VIX 期货。",
                [term, *volatility_pair(e, term)],
            ),
            axis(
                "decomposition",
                "长端分解",
                rates,
                "比较相同 20 个报价日内的 10 年美债、实际收益率和盈亏平衡通胀率。通胀补偿含风险和流动性溢价。",
                [*moves, e.level("T10YIE"), e.level("DFII5")],
            ),
        ]
    )
    additions = {
        "activity": [e.level("GDPNOW")],
        "jobs": [e.level("CIVPART"), e.level("JTSQUR"), e.change("TEMPHELPS", "临时用工同比", 12)],
        "prices": [
            e.change("PPIFIS", "最终需求 PPI 同比", 12),
            e.change("CUSR0000SEHC", "业主等价租金同比", 12),
        ],
        "leading": [
            e.level("MORTGAGE30US"),
            e.change("HSN1F", "独栋新房销售同比", 12),
            e.change("NEWORDER", "非国防资本品订单同比 · 除飞机", 12),
            e.level("ISRATIO"),
        ],
        "rates": [e.level("DGS2"), e.level("DFEDTARL"), e.level("DFEDTARU")],
        "credit": [e.level("BAMLH0A3HYC", "CCC 及以下 OAS", "bp", 100)],
        "liquidity": [e.level("WLCFLPCL"), e.level("SWPT")],
        "external": [e.level("DTWEXBGS"), *[e.level(c) for c in assets.DOLLAR]],
    }
    for key, more in additions.items():
        a = by_key[key]
        a["facts"].extend(more)
        a["covered"] += sum(r["value"] is not None for r in more)
    return budget, term


def priorities(e, extra, earnings, control_group, term):
    """Named contracts for the daily monitor. Missing vendor data stays missing."""
    out = []

    def put(
        label, key, items=(), *, source=None, text=None, date=None, url="", proxy=False, why=""
    ):
        facts = [f for f in items if f["value"] is not None]
        if not text and facts:
            text = " / ".join(
                f"{f['value']:,.2f}{f['unit']}" if f["value"] is not None else "—" for f in items
            )
        dates = [f["date"] if f["value"] is not None else "—" for f in items] if facts else []
        if len(set(dates)) == 1:
            dates = dates[:1]
        out.append(
            dict(
                label=label,
                key=key,
                text=text,
                date=date or " / ".join(dates),
                source=source if source else " · ".join(f["code"] for f in items),
                url=url,
                proxy=proxy,
                why=why,
                partial=bool(facts) and len(facts) < len(items),
            )
        )

    rates = []
    for label, _, code in WATCH_RATES:
        fact = e.level(code)
        rates.append(
            dict(
                key=code,
                title=label,
                date=fact["date"],
                value=fact["value"],
                stale=fact["status"] == "过期",
                source="FRED · " + code,
                url="https://fred.stlouisfed.org/series/" + code,
            )
        )
    out.extend(_watch_rates(treasury_daily(rates, extra, e.cut)))
    path = extra.get("path") or {}
    tenors = path.get("rows", [])
    path_text = f"{tenors[0][0][:7]}　{tenors[0][1]:.2f}%" if tenors else None
    put(
        "市场隐含利率路径",
        "rates",
        source="亚特兰大联储 · SOFR 期权",
        text=path_text,
        date=path.get("date"),
        url=assets.MPT,
        proxy=True,
        why="替代观察。联邦基金期货未接入，下方展示 SOFR 期权隐含的季度均值路径。",
    )
    put("高收益债利差", "credit", [e.level("BAMLH0A0HYM2", unit="bp", scale=100)])
    put("广义美元指数", "external", [e.level("DTWEXBGS")])
    put("WTI 原油", "external", [e.level("DCOILWTICO")])
    put(
        "VIX / 3 个月隐波",
        "volatility",
        volatility_pair(e, term),
        why="同日近端减远端 "
        + (f"{term['value']:+.2f} 点" if term["value"] is not None else "待补"),
    )
    put("等权相对市值加权 · 20 日", "markets", source="RSP / SPY · 本机全复权")
    for title, key, unit in (
        ("标普 500 未来 12 个月 EPS", "ntmEPS", "美元"),
        ("盈利预期修正广度", "revisionBreadth", "%"),
        ("标普 500 远期市盈率", "forwardPE", "倍"),
    ):
        r = key == "revisionBreadth"
        val = earnings.get(key)
        desc = earnings.get("revisionScope" if r else "valuationSource")
        if r and val is not None:
            desc = f"{desc or '可比样本'} · {earnings.get('revisionN', 0)} 家"
        put(
            title,
            "earnings",
            source=desc or "等待授权数据",
            text=f"{val:.2f}{unit}" if val is not None else None,
            date=earnings.get("revisionDate" if r else "valuationDate"),
            why="可在「盈利与估值」查看自选样本或导入有权使用的指数数据。",
        )
    put("初请失业金", "jobs", [e.level("ICSA")])
    put("月增非农就业", "jobs", [e.change("PAYEMS", "月增", 1, diff=True, unit="千人")])
    put("失业率 / 劳动参与率", "jobs", [e.level("UNRATE"), e.level("CIVPART")])
    put("CPI / 核心 CPI 同比", "prices", [e.change(k, "", 12) for k in ("CPIAUCSL", "CPILFESL")])
    put("核心 PCE 同比", "prices", [e.change("PCEPILFE", "", 12)])
    order = extra.get("orders") or {}
    put(
        "ISM 制造业新订单",
        "leading",
        source="ISM · 制造业报告",
        url=order.get("url", ""),
        date=order.get("date"),
        text=f"{order['value']:.1f} 点" if order else None,
        why=(
            f"前期 {order['prior']:.1f}，订单减库存 {order['value'] - order['inventory']:+.1f} 点。"
            if order
            else "需有当时已采集的 ISM 公开报告。"
        ),
    )
    put(
        "零售控制组环比",
        "consumer",
        [control_group],
        source="Census · 五条季调序列",
        proxy=True,
        why="从总额中按相同月份扣去汽车、加油站、建材和餐饮。",
    )
    return out


def scenarios(e, axes, head, breadth, term, earnings):
    """Falsifiable research hypotheses. All gates must hold; no ranking or score."""
    checks = []
    by_key = {a["key"]: a for a in axes}
    labor = e.level("SAHMREALTIME")["value"]
    inflation = by_key["prices"]["label"]
    lending = e.level("DRTSCILM")["value"]
    credit = e.rank("BAMLH0A0HYM2")["value"]
    stress = e.level("STLFSI4")["value"]
    move = e.change("BAMLH0A0HYM2", "", 20, freq="quotes", diff=True, scale=100)["value"]
    real = e.change("DFII10", "", 20, freq="quotes", diff=True, scale=100)["value"]
    funding = e.spread("SOFR", "IORB")["value"]
    loans = e.change("NFCI", "", 4, freq="week", diff=True)["value"]
    revisions = earnings.get("revisionBreadth") if earnings.get("revisionN", 0) >= 10 else None
    profit = earnings.get("incomeGrowth") if earnings.get("incomeN", 0) >= 10 else None
    consumption = e.change("PCEC96", "", 3)["value"]
    equipment = e.change("NEWORDER", "", 3)["value"]

    def gate(label, v, test):
        return dict(name=label, met=None if v is None else bool(test(v)))

    def rules(title, focus, *conditions):
        states = [c["met"] for c in conditions]
        state = "不符合" if False in states else "待补" if None in states else "符合"
        checks.append(dict(name=title, focus=focus, conditions=conditions, state=state))

    expand = gate(
        "扩张获确认", head["label"] if head["confirmed"] else None, lambda x: x == "扩张占优"
    )
    contract = gate(
        "收缩获确认", head["label"] if head["confirmed"] else None, lambda x: x == "收缩占优"
    )
    stable = gate("萨姆指标低于 0.50", labor, lambda x: x < 0.5)
    soft = gate("萨姆指标达到 0.50", labor, lambda x: x >= 0.5)
    inflation = (
        inflation if inflation in ("核心 PCE 加速", "核心 PCE 放缓", "核心 PCE 平稳") else None
    )
    hotter = gate("核心物价加速", inflation, lambda x: x == "核心 PCE 加速")
    cooling = gate("核心物价放缓", inflation, lambda x: x == "核心 PCE 放缓")
    deterioration = gate("高收益债利差达 90 分位", credit, lambda x: x >= 90)
    rules(
        "软着陆",
        "核对自选企业能否维持盈利和现金流。",
        expand,
        cooling,
        stable,
        gate("自选净利润同比中位数为正", profit, lambda x: x > 0),
    )
    rules(
        "需求再加速",
        "核对资本支出、可选消费与盈利上修是否同步。",
        gate("实际消费近 3 月上升", consumption, lambda x: x > 0),
        gate("核心资本品订单近 3 月上升", equipment, lambda x: x > 0),
        gate("净上修广度为正", revisions, lambda x: x > 0),
        gate("多数实体指标加速", breadth["speed"], lambda x: x == "加速"),
    )
    rules(
        "过热压力",
        "核对长久期资产的估值敏感性。",
        expand,
        hotter,
        gate("多数实体指标加速", breadth["speed"], lambda x: x == "加速"),
        gate("实际利率近 20 日上升", real, lambda x: x > 0),
    )
    rules(
        "滞胀压力",
        "核对毛利率、投入成本与提价能力。",
        hotter,
        gate("多数实体指标减速", breadth["speed"], lambda x: x == "减速"),
        gate("芝加哥联储活动低于趋势", e.level("CFNAIMA3")["value"], lambda x: x < 0),
    )
    rules(
        "温和收缩",
        "核对就业走弱是否扩散至消费与企业收入。",
        contract,
        soft,
        gate("高收益债利差低于 90 分位", credit, lambda x: x < 90),
    )
    rules(
        "深度收缩风险",
        "复核再融资、现金流覆盖和违约证据。",
        contract,
        soft,
        deterioration,
        gate("银行净收紧", lending, lambda x: x > 0),
    )
    rules(
        "流动性压力",
        "检查短期融资与对冲成本。",
        deterioration,
        gate("SOFR 高出准备金利率至少 10 bp", funding, lambda x: x >= 10),
        gate("VIX 近端倒挂", term["value"], lambda x: x > 0),
        gate("金融压力高于均值", stress, lambda x: x > 0),
    )
    rules(
        "流动性修复",
        "核对信贷传导能否持续。",
        gate("NFCI 近 4 周回落", loans, lambda x: x < 0),
        gate("高收益债利差近 20 日收窄", move, lambda x: x < 0),
        gate("VIX 近端未倒挂", term["value"], lambda x: x <= 0),
    )
    return checks
