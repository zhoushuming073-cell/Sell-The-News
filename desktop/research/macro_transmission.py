"""Public transmission channels for the US macro evidence panel.

No score or regime vote. Each domain's headline is tied to one dated measure.
Imports stay independent of the collection and rendering layers.
"""
from __future__ import annotations

from datetime import date, timedelta
from math import fsum

# family, display label, unit of the raw series, overview transformation
CAT = {
    "IGREA": (9, "全球工业品活动 · 偏离趋势", "%", "level"),
    "WPU30130101": (9, "美国远洋货运 PPI", "指数", "yoy"),
    "PCOPPUSDM": (9, "全球铜价 · 月均", "美元/吨", "level"),
    "DHHNGSP": (9, "亨利港天然气现货", "美元/百万英热", "level"),
    "GASREGW": (9, "美国普通汽油零售价", "美元/加仑", "level"),
    "ECBDFR": (9, "欧洲央行存款便利利率", "%", "level"),
    "IRSTCI01JPM156N": (9, "日本隔夜拆借利率", "%", "level"),
    "IRLTLT01JPM156N": (9, "日本 10 年国债收益率", "%", "level"),
    "DEXKOUS": (9, "美元兑韩元", "韩元", "level"),
    "USEPUINDXD": (10, "美国政策不确定性 · 日度", "指数", "level"),
    "EPUTRADE": (10, "贸易政策不确定性", "指数", "level"),
    "EPUNATSEC": (10, "国家安全政策不确定性", "指数", "level"),
    # SCOOS Exhibit 2, panel 1, explicitly uses net percent. FRED's
    # "Number of Respondents" metadata conflicts with the original exhibit.
    "EXHE2C1Q8NP": (10, "对冲基金加杠杆 · 净反馈", "%", "level"),
    "NFCILEVERAGE": (10, "芝加哥联储杠杆分项", "指数", "level"),
    "BOGZ1FL663067003Q": (10, "券商客户应收款", "百万美元", "level"),
}

DAILY = ["ECBDFR", "DEXKOUS", "DHHNGSP", "USEPUINDXD"]
RECENT_WEEKLY = ["NFCILEVERAGE", "GASREGW"]
MONTHLY = [
    "IGREA", "WPU30130101", "PCOPPUSDM", "IRLTLT01JPM156N",
    "IRSTCI01JPM156N", "EPUTRADE", "EPUNATSEC",
]
QUARTERLY = ["EXHE2C1Q8NP", "BOGZ1FL663067003Q"]

# Observation ages in days. IGREA and the policy categories often arrive
# two months after the reference month's first day. Quarterly Z.1 releases
# can be more than 200 days behind the reference quarter's first day.
FRESHNESS = {"IGREA": 120, "EPUTRADE": 120, "EPUNATSEC": 120, "BOGZ1FL663067003Q": 220}


def _policy(evidence):
    """No lookahead, no overlapping weeks, no filling missing calendar days."""
    code = "USEPUINDXD"
    daily = evidence.data.get(code, {})
    end = evidence.date(code)
    marks = []
    if end:
        last = date.fromisoformat(end)
        marks = [(last - timedelta(days=i)).isoformat() for i in range(53 * 7)]

    def mean(dates):
        if len(dates) != 7 or any(d not in daily for d in dates):
            return None
        return fsum(daily[d][0] for d in dates) / 7

    def fact(name, unit, val, days):
        return evidence.point(
            code, name, unit, end, val, [(code, d) for d in days],
            base=days[-1] if days else None,
        )

    current = mean(marks[:7])
    previous = [mean(marks[i:i + 7]) for i in range(7, len(marks), 7)]
    rank = None
    if current is not None and len(previous) == 52 and None not in previous:
        rank = 100 * sum((x < current) + 0.5 * (x == current) for x in previous) / 52
    return (
        fact("政策不确定性 · 7 日均值", "指数", current, marks[:7]),
        fact("7 日均值 · 前 52 周分位", "%", rank, marks),
    )


def axes(evidence, axis):
    activity = evidence.level("IGREA")
    commodity = activity["value"]
    if commodity is None:
        global_label = "工业品活动待补"
    elif commodity > 0:
        global_label = "工业品活动高于趋势"
    elif commodity < 0:
        global_label = "工业品活动低于趋势"
    else:
        global_label = "工业品活动持平于趋势"

    epu, percentile = _policy(evidence)
    rank = percentile["value"]
    if rank is None:
        policy_label = "政策周样本不足"
    elif rank >= 90:
        policy_label = "政策不确定性偏高"
    elif rank <= 10:
        policy_label = "政策不确定性偏低"
    else:
        policy_label = "政策不确定性居中"

    survey = evidence.level("EXHE2C1Q8NP")
    feedback = survey["value"]
    if feedback is None:
        leverage_label = "杠杆调查待补"
    elif feedback > 0:
        leverage_label = "加杠杆反馈占优"
    elif feedback < 0:
        leverage_label = "降杠杆反馈占优"
    else:
        leverage_label = "加减杠杆反馈相抵"

    return [
        axis(
            "global", "海外与供应链", global_label,
            "全球工业品活动以干散货运价估测，零为趋势。美国远洋货运 PPI 单列运输成本，涨价原因需另行核实。",
            [
                activity,
                evidence.change("WPU30130101", "美国远洋货运 PPI 同比", 12),
                evidence.level("PCOPPUSDM"),
                evidence.change("PCOPPUSDM", "铜价 · 3 个月变化", 3),
                evidence.level("DHHNGSP"), evidence.level("GASREGW"),
                evidence.level("ECBDFR"), evidence.level("IRSTCI01JPM156N"),
                evidence.level("IRLTLT01JPM156N"), evidence.level("DEXKOUS"),
            ],
        ),
        axis(
            "policyRisk", "政策风险", policy_label,
            "按美国新闻指数最近 7 天均值在此前 52 个整周中的分位判断，取 90 和 10 为提示线。媒体关注度不能量化事件发生概率。",
            [
                epu, percentile, evidence.level("USEPUINDXD"),
                evidence.level("EPUTRADE"),
                evidence.change("EPUTRADE", "贸易政策 · 3 个月变化", 3, diff=True, unit="点"),
                evidence.level("EPUNATSEC"),
                evidence.change("EPUNATSEC", "国家安全 · 3 个月变化", 3, diff=True, unit="点"),
            ],
        ),
        axis(
            "positioning", "杠杆调查", leverage_label,
            "美联储调查比较报告对冲基金加、减杠杆的交易商占比。芝加哥联储杠杆分项正值表示融资条件偏紧。两者均不提供实际净仓位。",
            [
                survey, evidence.level("NFCILEVERAGE"),
                evidence.level("BOGZ1FL663067003Q", "券商客户应收款（含融资贷款）", "十亿美元", 0.001),
                evidence.change("BOGZ1FL663067003Q", "券商客户应收款 · 季环比", 3),
            ],
        ),
    ]
