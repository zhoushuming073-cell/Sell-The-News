"""Macro series and vintage intervals. All dates are ISO dates, timestamps UTC seconds."""

import datetime as dt
import math
import re
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor

import macro_transmission

# family, display name, short unit for level, preferred transformation
CAT = {
    "CPIAUCSL": (0, "CPI · 季调", "指数", "yoy"),
    "CPILFESL": (0, "核心 CPI", "指数", "yoy"),
    "PCEPI": (0, "PCE 物价", "指数", "yoy"),
    "PCEPILFE": (0, "核心 PCE", "指数", "yoy"),
    "PPIFIS": (0, "PPI 最终需求", "指数", "yoy"),
    "PAYEMS": (1, "新增非农", "千人", "change"),
    "UNRATE": (1, "失业率", "%", "level"),
    "ICSA": (1, "初领失业金", "人", "level"),
    "CIVPART": (1, "劳动参与率", "%", "level"),
    "A191RL1Q225SBEA": (2, "实际 GDP · 环比年化", "%", "level"),
    "GDP": (2, "名义 GDP", "十亿美元", "level"),
    "INDPRO": (2, "工业产出", "指数", "yoy"),
    "RSAFS": (2, "零售销售", "百万美元", "pct"),
    "ISM_PMI": (2, "ISM 制造业 PMI", "点", "level"),
    "DFEDTARU": (3, "目标利率上限", "%", "level"),
    "DFEDTARL": (3, "目标利率下限", "%", "level"),
    "FEDFUNDS": (3, "联邦基金利率", "%", "level"),
    "SOFR": (3, "隔夜担保融资", "%", "level"),
    "DGS3MO": (3, "3 个月美债", "%", "level"),
    "DGS2": (3, "2 年美债", "%", "level"),
    "DGS5": (3, "5 年美债", "%", "level"),
    "DGS10": (3, "10 年美债", "%", "level"),
    "DGS30": (3, "30 年美债", "%", "level"),
    "DFII10": (3, "10 年实际利率", "%", "level"),
    "T10YIE": (3, "10 年盈亏平衡", "%", "level"),
    "T10Y2Y": (3, "10 年 − 2 年", "%", "level"),
    "T10Y3M": (3, "10 年 − 3 个月", "%", "level"),
    "WALCL": (4, "美联储总资产", "百万美元", "level"),
    "RRPONTSYD": (4, "隔夜逆回购", "十亿美元", "level"),
    "NFCI": (4, "芝加哥联储 NFCI", "指数", "level"),
    "VIXCLS": (4, "恐慌指数 VIX", "点", "level"),
    "M2SL": (4, "货币供应 M2", "十亿美元", "yoy"),
    "BAMLH0A0HYM2": (6, "高收益债利差", "%", "level"),
    # Trend inflation, labour breadth and demand
    "PCETRIM12M159SFRBDAL": (0, "截尾均值 PCE 同比", "%", "level"),
    "MEDCPIM158SFRBCLE": (0, "中位 CPI 月率年化", "%", "level"),
    "CUSR0000SAH1": (0, "住房 CPI", "指数", "yoy"),
    "T5YIE": (0, "5 年盈亏平衡", "%", "level"),
    "T5YIFR": (0, "5 年后 5 年通胀补偿", "%", "level"),
    "MICH": (0, "密歇根 1 年通胀预期", "%", "level"),
    "CE16OV": (1, "家庭调查就业人数", "千人", "change"),
    "U6RATE": (1, "广义失业率 U-6", "%", "level"),
    "SAHMREALTIME": (1, "实时萨姆指标", "百分点", "level"),
    "CCSA": (1, "续领失业金", "人", "level"),
    "JTSJOL": (1, "职位空缺", "千人", "level"),
    "JTSHIR": (1, "雇用率", "%", "level"),
    "CES0500000003": (1, "私人部门平均时薪", "美元", "yoy"),
    "W875RX1": (2, "实际收入 · 剔除转移支付", "十亿美元", "yoy"),
    "PCEC96": (2, "实际个人消费", "十亿美元", "yoy"),
    "CMRMTSPL": (2, "实际制造与贸易销售", "百万美元", "yoy"),
    "CFNAIMA3": (2, "芝加哥联储活动 · 3 月均", "指数", "level"),
    "CFNAIDIFF": (2, "全美活动扩散指数", "指数", "level"),
    "WEI": (2, "周度经济指数", "指数", "level"),
    "TCU": (2, "产能利用率", "%", "level"),
    "DFF": (3, "有效联邦基金日利率", "%", "level"),
    "IORB": (3, "准备金余额利率", "%", "level"),
    "GS3M": (3, "3 个月美债 · 月均", "%", "level"),
    "GS10": (3, "10 年美债 · 月均", "%", "level"),
    "WRESBAL": (4, "银行准备金余额 · 周均", "百万美元", "level"),
    "WTREGEN": (4, "财政部一般账户 · 周均", "百万美元", "level"),
    "ANFCI": (4, "调整后金融条件指数", "指数", "level"),
    "STLFSI4": (4, "圣路易斯金融压力指数", "指数", "level"),
    "PERMIT": (5, "新房营建许可", "千套", "yoy"),
    "HOUST": (5, "新屋开工", "千套", "yoy"),
    "AWHMAN": (5, "制造业生产人员周工时", "小时", "level"),
    "DGORDER": (5, "耐用品新订单", "百万美元", "yoy"),
    "UMCSENT": (5, "密歇根消费者信心", "指数", "level"),
    "BAA10Y": (6, "Baa 企业债 − 10 年美债", "%", "level"),
    "BAMLC0A0CM": (6, "投资级企业债利差", "%", "level"),
    "DRTSCILM": (6, "收紧大中企业贷款标准净占比", "%", "level"),
    "BUSLOANS": (6, "商业银行工商业贷款", "十亿美元", "yoy"),
    "DTWEXBGS": (7, "广义贸易加权美元", "指数", "level"),
    "DCOILWTICO": (7, "WTI 原油", "美元/桶", "level"),
    "DCOILBRENTEU": (7, "布伦特原油", "美元/桶", "level"),
    "DEXCHUS": (7, "美元兑人民币", "元", "level"),
    "DEXUSEU": (7, "欧元兑美元", "美元", "level"),
    "DEXJPUS": (7, "美元兑日元", "日元", "level"),
    "GFDEGDQ188S": (8, "联邦债务总额 / GDP", "%", "level"),
    "MTSDS133FMS": (8, "联邦财政盈余或赤字", "百万美元", "level"),
    "A823RL1Q225SBEA": (8, "实际联邦支出与投资 · 环比年化", "%", "level"),
    "CUSR0000SEHC": (0, "业主等价租金 CPI", "指数", "yoy"),
    "JTSQUR": (1, "主动离职率", "%", "level"),
    "TEMPHELPS": (1, "临时用工人数", "千人", "yoy"),
    "GDPNOW": (2, "亚特兰大联储 GDPNow", "%", "level"),
    "DFII5": (3, "5 年实际利率", "%", "level"),
    "VXVCLS": (4, "标普 500 三个月隐含波动率", "点", "level"),
    "WLCFLPCL": (4, "贴现窗口一级信贷", "百万美元", "level"),
    "SWPT": (4, "央行美元流动性互换", "百万美元", "level"),
    "HSN1F": (5, "新建独栋住宅销售", "千套", "yoy"),
    "MORTGAGE30US": (5, "30 年期固定房贷利率", "%", "level"),
    "NEWORDER": (5, "非国防资本品新订单 · 除飞机", "百万美元", "yoy"),
    "ISRATIO": (5, "企业库存销售比", "倍", "level"),
    "BAMLH0A3HYC": (6, "CCC 及以下债券利差", "%", "level"),
    "DEXUSUK": (7, "英镑兑美元", "美元", "level"),
    "DEXCAUS": (7, "美元兑加元", "加元", "level"),
    "DEXSDUS": (7, "美元兑瑞典克朗", "克朗", "level"),
    "DEXSZUS": (7, "美元兑瑞郎", "瑞郎", "level"),
    "RSMVPD": (11, "汽车及零部件零售", "百万美元", "pct"),
    "RSGASS": (11, "加油站零售", "百万美元", "pct"),
    "RSBMGESD": (11, "建材与园艺零售", "百万美元", "pct"),
    "RSFSDP": (11, "餐饮服务销售", "百万美元", "pct"),
    "DSPIC96": (11, "实际可支配个人收入", "十亿美元", "yoy"),
    "PSAVERT": (11, "个人储蓄率", "%", "level"),
    "DRSFRMACBS": (11, "独户住宅抵押贷款逾期率", "%", "level"),
    "DRCCLACBS": (11, "信用卡贷款逾期率", "%", "level"),
    "TDSP": (11, "家庭偿债支出 / 可支配收入", "%", "level"),
    "TOTALSL": (11, "消费信贷余额", "百万美元", "yoy"),
    **macro_transmission.CAT,
}
TERMS = ["DGS3MO", "DGS2", "DGS5", "DGS10", "DGS30"]
GDP = "A191RL1Q225SBEA"
PMI_URL = "https://www.prnewswire.com/news/institute-for-supply-management/"
UTC = dt.UTC


def key(e):
    m = re.search(r"\b[a-fA-F0-9]{32}\b", e.keytext("FRED-API-Key"))
    if not m:
        raise e.Problem("请检查 FRED 密钥")
    return m.group()


def today():
    from releases import ET

    return dt.datetime.now(ET).date()


def shift(s, n):
    d = dt.date.fromisoformat(s)
    y, m = divmod(d.year * 12 + d.month - 1 + n, 12)
    return dt.date(y, m + 1, 1).isoformat()


def day(s, n):
    return (dt.date.fromisoformat(s) + dt.timedelta(days=n)).isoformat()


def pmi_parse(raw):
    from bs4 import BeautifulSoup
    from releases import ET

    rows = {}
    for a in BeautifulSoup(raw, "lxml").select(
        'a[href^="/news-releases/manufacturing-pmi-at-"]'
    ):
        line = " ".join(a.stripped_strings).replace("®", "")
        m = re.search(
            r"(\w{3} \d{1,2}, \d{4}, \d\d?:\d\d) ET\s+Manufacturing PMI at ([\d.]+)%;?\s+(\w+) (\d{4}) ISM",
            line,
            re.I,
        )
        if not m:
            continue
        date = dt.datetime.strptime(m[1], "%b %d, %Y, %H:%M").replace(tzinfo=ET)
        ob = dt.datetime.strptime(m[3] + " " + m[4], "%B %Y").date().isoformat()
        if 0 < float(m[2]) < 100 and date.date().isoformat() > ob:
            rows[ob] = [
                float(m[2]),
                int(date.timestamp()),
                "https://www.prnewswire.com" + a["href"],
            ]
    return rows


def current_series(obj, *, now=None, end=None):
    """Project a cached or fresh series to its currently effective observations."""
    if not obj or not obj.get("rows"):
        return None
    now = time.time() if now is None else now
    end = end or str(today())
    if obj.get("code") == "ISM_PMI" or "reports" in obj:
        reports = {
            d: item for d, item in obj.get("reports", {}).items() if d <= end and item[1] <= now
        }
        if not reports:
            return None
        latest = reports[max(reports)]
        return dict(
            obj,
            reports=reports,
            url=latest[2],
            updated=dt.datetime.fromtimestamp(latest[1], UTC).isoformat(),
            rows=[[d, v[0]] for d, v in sorted(reports.items())],
        )
    rows = [r for r in obj["rows"] if r[0] <= end]
    if not rows:
        return None
    return obj if len(rows) == len(obj["rows"]) else dict(obj, rows=rows)


def pmi(e):
    import requests

    r = requests.get(PMI_URL, timeout=(4, 15))
    r.raise_for_status()
    found = pmi_parse(r.content)
    if not found:
        raise ValueError("missing ISM releases")
    reports = dict((e.cached("fred:ISM_PMI")[1] or {}).get("reports", {}))
    reports.update(found)
    now, end = time.time(), str(today())
    reports = {d: item for d, item in reports.items() if d <= end and item[1] <= now}
    if not reports:
        raise ValueError("no effective ISM release")
    latest = reports[max(reports)]
    obj = dict(
        code="ISM_PMI",
        title="ISM Manufacturing PMI · ISM / PR Newswire",
        frequency="Monthly",
        units="Index",
        seasonal="ISM",
        reports=reports,
        url=latest[2],
        updated=dt.datetime.fromtimestamp(latest[1], UTC).isoformat(),
        rows=[[d, v[0]] for d, v in sorted(reports.items())],
    )
    e.store("fred:ISM_PMI", obj)
    return obj


def load(e, code, force=False):
    import releases

    stamp, obj = e.cached("fred:" + code)
    obj = current_series(obj)
    if obj and stamp > time.time() - 21600 and not force:
        return dict(obj, fetched=stamp, cached=True)
    try:
        if code == "ISM_PMI":
            pmi(e)
        else:
            releases.update(e, key(e), code)
        refreshed, raw = e.cached("fred:" + code)
        available = current_series(raw)
        if not available:
            raise ValueError("no effective observations")
        return dict(available, fetched=refreshed, cached=False)
    except Exception:
        if obj:
            return dict(obj, fetched=stamp, cached=True, stale=True)
        raise e.Problem("暂无可用观测，请检查序列或稍后重试") from None


def history(e, code, force=False):
    """ALFRED interval rows without any latest-value substitution. Cache compactly."""
    import releases
    import requests

    cache = "alfred:v1:" + code
    stamp, data = e.cached(cache)
    latest = e.cached("fred:" + code)[1] or {}
    if (
        data
        and data["through"] == str(today())
        and not force
        and stamp > time.time() - 21600
        and latest.get("updated") == data.get("update")
    ):
        return dict(data, fetched=stamp)
    try:
        end = today().isoformat()
        daily = latest.get("frequency", "").lower().startswith(
            "daily"
        ) or code in TERMS + ["DFEDTARU", "DFEDTARL"]
        start = shift(end, -(24 if daily else 80 if code == "NFCI" else 144))
        # Daily FRED series have too many vintage dates for a single multi-year request.
        since = day(start, -1) if daily or code == "NFCI" else "1776-07-04"
        with requests.Session() as session:
            res = releases.fred(
                session,
                key(e),
                "series/observations",
                series_id=code,
                realtime_start=since,
                realtime_end="9999-12-31",
                observation_start=start,
                observation_end=end,
                output_type=1,
            )
            obs = res["observations"]
            if len(obs) != int(res["count"]):
                raise ValueError("incomplete")
            if code == "DFEDTARU":
                first = shift(end, -38)
                # Disjoint observation windows, allowing >1000 daily vintage dates.
                older = releases.fred(
                    session,
                    key(e),
                    "series/observations",
                    series_id=code,
                    realtime_start=day(first, -1),
                    realtime_end=since,
                    observation_start=first,
                    observation_end=since,
                    output_type=1,
                )
                if len(older["observations"]) != int(older["count"]):
                    raise ValueError("incomplete")
                obs.extend(older["observations"])
                # Older observations used only for event studies on their effective date.
                # Point queries spanning this boundary request the exact ALFRED snapshot.
        rows = []
        for x in obs:
            v = None if x["value"] == "." else float(x["value"])
            if v is not None and not math.isfinite(v):
                raise ValueError("nonfinite")
            if x["realtime_start"] <= end:
                rows.append([x["date"], x["realtime_start"], x["realtime_end"], v])
        if not rows:
            raise ValueError("empty")
        data = dict(
            rows=sorted(rows), start=start, through=end, update=latest.get("updated")
        )
        e.store(cache, data)
        return dict(data, fetched=int(time.time()))
    except Exception:
        if data:
            return dict(data, fetched=stamp, stale=True)
        raise e.Problem("ALFRED 暂无可用版本记录") from None


def indexed(rows):
    out = defaultdict(list)
    for d, start, end, v in rows:
        out[d].append((start, end, v))
    return dict(out)


def snapshot(idx, asof):
    return {
        d: v
        for d, versions in idx.items()
        if d <= asof
        for start, end, v in versions
        if start <= asof <= end and v is not None
    }


def transform(vals, d, method, step=1):
    v = vals.get(d)
    if v is None or method == "level":
        return v
    prev = vals.get(shift(d, -12 if method == "yoy" else -step))
    if prev is None:
        return None
    if method == "change":
        return v - prev
    return 100 * (v / prev - 1) if prev else None


def vintage(p, e):
    import releases
    import requests

    code = e.validate(p["series"], r"[A-Z0-9_]{1,60}", "序列无效")
    if code == "ISM_PMI":
        raise e.Problem("ISM 仅提供逐期公告，不提供 ALFRED 版本")
    cut = today()
    if p.get("asof"):
        try:
            cut = dt.date.fromisoformat(p["asof"])
        except ValueError:
            raise e.Problem("请输入有效日期") from None
    if cut > today() or cut.year < 1900:
        raise e.Problem("时点超出可查询范围")
    d = cut.isoformat()
    info = load(e, code)
    try:
        h = history(e, code, p.get("refresh"))
    except e.Problem:
        h = None
    idx = indexed(h["rows"]) if h else {}
    saved_stale = False
    if h and h["through"] >= d and h["start"] <= shift(d, -120):
        vals = snapshot(idx, d)
        stamp = h["fetched"]
    else:

        def read():
            with requests.Session() as s:
                r = releases.fred(
                    s,
                    key(e),
                    "series/observations",
                    series_id=code,
                    realtime_start=d,
                    realtime_end=d,
                    observation_start=shift(d, -120),
                    observation_end=d,
                )
                if int(r["count"]) != len(r["observations"]):
                    raise ValueError("incomplete")
                return dict(
                    points=[
                        [x["date"], float(x["value"])]
                        for x in r["observations"]
                        if x["value"] != "."
                    ]
                )

        try:
            saved = e.fetch("asof:" + code + ":" + d, p.get("refresh"), read)
            vals = dict(saved["points"])
            stamp = saved["fetched"]
            saved_stale = bool(saved.get("stale"))
        except Exception:
            raise e.Problem("无法确认该日历史版本，未使用最新值替代") from None
    points = []
    for ob, v in sorted(vals.items()):
        versions = [(s, x) for s, _, x in idx.get(ob, []) if s <= d and x is not None]
        if (
            not versions
            or versions[-1][1] != v
            or not any(s <= d <= t and x == v for s, t, x in idx.get(ob, []))
        ):
            versions = []
        points.append([ob, v, versions])
    cal = e.cached(releases.CAL)[1] or {}
    official = {
        str(dt.datetime.fromtimestamp(ev["at"], releases.ET).date()): [
            ev["at"],
            ev["source"],
        ]
        for ev in cal.get("events", [])
        if code in ev["codes"] and ev["group"] not in (0, 18)
    }
    return dict(
        code=code,
        asof=d,
        official=official,
        fetched=stamp,
        versionFetched=h and h["fetched"],
        stale=saved_stale or bool(h and h.get("stale")),
        points=points,
        units=info["units"],
        frequency=info["frequency"],
        updated=info["updated"],
        url="https://alfred.stlouisfed.org/series?seid=" + code,
    )


def parallel(e, codes, fn):
    def one(k):
        try:
            return k, fn(k)
        except e.Problem:
            return k, None

    with ThreadPoolExecutor(3) as pool:
        return dict(pool.map(one, codes))


def curve(p, e):
    codes = TERMS + ["DFII10", "T10YIE"]
    data = parallel(e, codes, lambda c: load(e, c, p.get("refresh")))
    vals = {c: dict((obj or {}).get("rows", [])) for c, obj in data.items()}
    shared = sorted(set.intersection(*(set(vals[c]) for c in TERMS)))
    if not shared:
        raise e.Problem("五个期限缺少共同观测日，请先同步美债序列")
    return dict(
        codes=codes,
        rows=[[d, *[vals[c].get(d) for c in codes]] for d in shared],
        sources={
            k: {a: b for a, b in obj.items() if a != "rows"} if obj else None
            for k, obj in data.items()
        },
    )
