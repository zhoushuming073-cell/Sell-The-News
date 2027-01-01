"""USD millions, millions of shares, USD/share and percentage points at the API boundary."""

import datetime as dt
import json
import math
import re
import urllib.error
import urllib.request as http
from http import client

from common import digest, encode, now, stamp, ticker

TARGET_URL = "https://finnhub.io/api/v1/stock/price-target?symbol="


def annual(store, symbol, at):
    """Offer hints from one statement only. Never infer net debt or FCFF from total liabilities or CFO."""
    row = max(
        (r for r in store.read("sec", at, symbol) if r["data"].get("form") == "10-K"),
        key=lambda r: (r["period"], r["available"], r["id"]),
        default=None,
    )
    if not row:
        return None
    data = row["data"]
    metrics = data.get("metrics", {})
    hints = {
        k: metrics[k] / 1e6
        for k in ("revenue", "income", "operating", "cash")
        if metrics.get(k) is not None
    }
    for field in ("capex", "shares", "interest"):
        if metrics.get(field) is not None:
            hints[field] = metrics[field] / 1e6
    result = {
        "period": row["period"],
        "accession": row["ref"],
        "available": row["available"],
        "values": hints,
    }
    sha = data.get("factsHash")
    raw = store.db.execute("SELECT body FROM raw WHERE sha=?", (sha,)).fetchone()
    if not raw or digest(raw[0]) != sha:
        return result
    facts = json.loads(raw[0])["facts"].get("us-gaap", {})
    for field, tag, unit in (
        ("capex", "PaymentsToAcquirePropertyPlantAndEquipment", "USD"),
        ("interest", "InterestExpenseNonOperating", "USD"),
        ("shares", "WeightedAverageNumberOfDilutedSharesOutstanding", "shares"),
    ):
        vals = set()
        for fact in facts.get(tag, {}).get("units", {}).get(unit, []):
            if (
                fact.get("accn") != row["ref"]
                or fact.get("end") != row["period"]
                or not fact.get("start")
            ):
                continue
            days = (
                dt.date.fromisoformat(row["period"])
                - dt.date.fromisoformat(fact["start"])
            ).days + 1
            if (
                330 <= days <= 380
                and type(fact.get("val")) in (float, int)
                and math.isfinite(fact["val"])
            ):
                vals.add(fact["val"])
        if len(vals) == 1:
            hints[field] = vals.pop() / 1e6
    return result


def number(v, label, low=1e-8, high=1e10):
    try:
        if isinstance(v, bool):
            raise TypeError()
        n = float(v)
        if math.isfinite(n) and low <= n <= high:
            return n
    except (ValueError, TypeError, OverflowError):
        pass
    raise ValueError(f"请检查{label}，范围 {low:g} 至 {high:g}")


def assumptions(values):
    if not isinstance(values, dict) or values.get("method") not in ("FCFF", "FCFE"):
        raise ValueError("请选择 FCFF 或 FCFE")
    firm = values["method"] == "FCFF"
    out = {
        "method": values["method"],
        "years": number(values.get("years"), "预测年限", 1, 20),
        "discount": number(values.get("discount"), "折现率 %", 0.01, 100),
        "terminal": number(values.get("terminal"), "永续增长率 %", -20, 20),
        "shares": number(values.get("shares"), "股数"),
        "bear": number(values.get("bear"), "悲观增长率 %", -99, 200),
        "growth": number(values.get("growth"), "基准增长率 %", -99, 200),
        "bull": number(values.get("bull"), "乐观增长率 %", -99, 200),
    }
    if not out["years"].is_integer():
        raise ValueError("年限必须为整数")
    out["years"] = int(out["years"])
    if out["discount"] / 100 <= out["terminal"] / 100:
        raise ValueError("折现率必须高于永续增长率")
    if not out["bear"] <= out["growth"] <= out["bull"]:
        raise ValueError("请按悲观 ≤ 基准 ≤ 乐观设置增长率")
    if firm:
        out["netDebt"] = number(values.get("netDebt"), "净债务", -1e10)
    if values.get("bridge") is True:
        out.update(
            bridge=True,
            operating=number(values.get("operating"), "经营现金流", -1e10),
            capex=number(values.get("capex"), "资本支出", 0),
        )
        accession = values.get("accession")
        if isinstance(accession, str) and re.fullmatch(
            r"[0-9]{10}-[0-9]{2}-[0-9]{6}", accession
        ):
            out["accession"] = accession
        if firm:
            out["tax"] = number(values.get("tax"), "税率 %", 0, 100)
            out["interest"] = number(values.get("interest"), "利息费用", 0)
            adjust = out["interest"] * (1 - out["tax"] / 100)
        else:
            adjust = out["netBorrowing"] = number(
                values.get("netBorrowing"), "净借款", -1e10
            )
        flow = out["operating"] - out["capex"] + adjust
    else:
        flow = values.get("flow")
    out["flow"] = number(flow, "正的基期自由现金流")
    if any(values.get(k) not in ("", None) for k in ("eps", "pe")):
        out["eps"] = number(values.get("eps"), "未来一年每股收益")
        out["pe"] = number(values.get("pe"), "目标市盈率")
    if values.get("price") not in ("", None):
        out["price"] = number(values["price"], "参考股价")
    return out


def dcf(a, growth, rate):
    """End-of-year discounting. FCFE already belongs to equity holders."""
    r, g = rate / 100, a["terminal"] / 100
    if r <= g:
        raise ValueError("折现率必须高于永续增长率")
    cash = [a["flow"] * (1 + growth / 100) ** i for i in range(1, a["years"] + 1)]
    pv = [c / (1 + r) ** i for i, c in enumerate(cash, 1)]
    terminal = pv[-1] * (1 + g) / (r - g)
    total = sum(pv) + terminal
    equity = total - a["netDebt"] if a["method"] == "FCFF" else total
    return {
        "cash": cash,
        "pv": pv,
        "terminalPV": terminal,
        "total": total,
        "equity": equity,
        "value": equity / a["shares"],
        "growth": growth,
    }


def reverse(a, price):
    """Monotonic for positive initial flows and growth above -100%."""

    price = number(price, "参考股价")

    def value(growth):
        return dcf(a, growth, a["discount"])["value"]

    lo, hi = -99.0, 200.0
    if not value(lo) <= price <= value(hi):
        return None
    for _ in range(70):
        mid = (lo + hi) / 2
        if value(mid) < price:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def model(a, price=None):
    if price is not None:
        price = number(price, "参考股价")
    cases = []
    for field in ("bear", "growth", "bull"):
        g, r = a[field], a["discount"]
        case = dcf(a, g, r)
        case.update(
            lower=dcf(a, g, r - 1)["value"]
            if (r - 1) / 100 > max(a["terminal"] / 100, 0)
            else None,
            higher=dcf(a, g, r + 1)["value"],
        )
        cases.append(case)
    return {
        "cases": cases,
        "implied": reverse(a, price) if price else None,
        "price": price,
        "multiple": a["eps"] * a["pe"] if "eps" in a else None,
    }


def calculate(inputs, price=None):
    """Pure entry point for desktop adapters. Explicit quote takes precedence."""
    a = assumptions(inputs)
    return model(a, a.get("price") if price is None else price)


class NoRedirect(http.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def fetch(symbol, key):
    if not isinstance(key, str) or not re.fullmatch(r"[a-zA-Z0-9._-]{8,256}", key):
        raise ValueError("请填写有效的 Finnhub 密钥")
    request = http.Request(TARGET_URL + symbol, headers={"X-Finnhub-Token": key})
    try:
        with http.build_opener(NoRedirect()).open(request, timeout=16) as response:
            data = json.loads(response.read(65536))
    except urllib.error.HTTPError as error:
        if error.code in (401, 403):
            raise ValueError(
                "请检查 Finnhub 密钥和美股 Price Target 订阅权限"
            ) from None
        if error.code == 429:
            raise ValueError("Finnhub 请求超限，请稍后重试") from None
        raise ValueError("Finnhub 服务暂不可用") from None
    except (OSError, ValueError, client.HTTPException):
        raise ValueError("Finnhub 请求失败，请检查网络及服务状态") from None
    if (
        not isinstance(data, dict)
        or data.get("symbol") != symbol
        or not data.get("targetMean")
    ):
        raise ValueError("Finnhub 未返回该股票的有效目标价")
    return target_fields(symbol, data)


def target_fields(symbol, data):
    if (
        not isinstance(data, dict)
        or data.get("symbol") != symbol
        or not data.get("targetMean")
    ):
        raise ValueError("Finnhub 未返回有效的目标价")
    # Persist only allowlisted, validated fields. No headers, raw responses or upstream error bodies.
    return {
        "source": TARGET_URL + symbol,
        "published": data.get("lastUpdated"),
        "mean": data.get("targetMean"),
        "median": data.get("targetMedian"),
        "high": data.get("targetHigh"),
        "low": data.get("targetLow"),
        "count": data.get("numberAnalysts"),
    }


def record_consensus(store, symbol, data, manual):
    if not isinstance(data, dict) or not isinstance(data.get("source"), str):
        raise ValueError("请提供目标价与来源")  # noqa: TRY004 - public worker validation
    source = str(data.get("source") or "").strip()
    if manual and (
        not 2 <= len(source) <= 300
        or re.search(r"[?#\r\n]|(?:token|key)\s*=", source, re.IGNORECASE)
    ):
        raise ValueError("请提供来源名称或不含查询参数的地址")
    try:
        published = stamp(data["published"])
    except (TypeError, KeyError, ValueError):
        raise ValueError("请填写目标价的有效发布时间") from None
    available = now()
    if published > available:
        raise ValueError("目标价发布时间不能晚于当前时间")
    fields = {"mean": number(data.get("mean"), "平均目标价"), "manual": manual}
    for k in ("low", "median", "high", "count"):
        if data.get(k) not in (None, ""):
            fields[k] = number(data[k], "目标价或分析师人数")
    if "count" in fields and not fields["count"].is_integer():
        raise ValueError("分析师人数须为正整数")
    for v in (fields["mean"], fields.get("median", fields["mean"])):
        if not fields.get("low", v) <= v <= fields.get("high", v):
            raise ValueError("目标价均值和中位数应介于最低与最高价之间")
    with store.db:
        store.put(
            "valuation_target",
            symbol,
            published,
            published[:10],
            published,
            available,
            source,
            encode(dict(source=source, published=published, **fields)),
            fields,
        )


def latest(store, symbol, at):
    saved = store.read("valuation_model", at, symbol)
    targets = store.read("valuation_target", at, symbol)
    target = max(targets, key=lambda row: (row["published"], row["id"]), default=None)
    return saved[0] if saved else None, target


def score(saved, target, at, price):
    parts = []

    def add(label, value, weight, row, max_days):
        age = dt.datetime.fromisoformat(at) - dt.datetime.fromisoformat(
            row["published"]
        )
        if dt.timedelta(0) <= age <= dt.timedelta(days=max_days):
            gap = value / price - 1
            parts.append(
                (
                    weight,
                    min(1, max(-1, gap / 0.5)),
                    row["available"],
                    f"{label} {gap:+.1%}",
                )
            )

    if (
        isinstance(price, (int, float))
        and not isinstance(price, bool)
        and math.isfinite(price)
        and price > 0
    ):
        if saved:
            a = saved["data"]
            add(
                "基准 DCF", dcf(a, a["growth"], a["discount"])["value"], 0.6, saved, 180
            )
        if target:
            add(
                "外部目标价"
                if target["data"].get("external")
                else ("手录目标价" if target["data"]["manual"] else "Finnhub 目标价"),
                target["data"]["mean"],
                0.4,
                target,
                90,
            )
    if not parts:
        return {
            "score": None,
            "confidence": 0,
            "available": None,
            "detail": "缺少参考价或有效期内的已保存估值与目标价",
        }
    weight = sum(p[0] for p in parts)
    return {
        "score": sum(p[0] * p[1] for p in parts) / weight,
        "confidence": weight,
        "available": max(p[2] for p in parts),
        "detail": " · ".join(p[3] for p in parts),
    }


def factor(store, symbol, at, price):
    return score(*latest(store, ticker(symbol), at), at, price)


def run(store, p, at):
    symbol = ticker(p["symbol"])
    action = p.get("action", "read")
    if action not in ("read", "calculate", "save", "manual", "sync"):
        raise ValueError("未知估值操作")
    if action in ("save", "sync", "manual") and p.get("at"):
        raise ValueError("历史模式仅支持查看和试算")
    inputs = assumptions(p.get("inputs")) if action in ("save", "calculate") else None
    if action == "save":
        at = now()
        with store.db:
            store.put(
                "valuation_model",
                symbol,
                "dcf",
                at[:10],
                at,
                at,
                "local:dcf",
                encode(dict(time=at, **inputs)),
                inputs,
            )
    elif action in ("manual", "sync"):
        data = fetch(symbol, p.get("key")) if action == "sync" else p.get("consensus")
        record_consensus(store, symbol, data, action == "manual")
        at = now()
    saved, target = latest(store, symbol, at)
    quote = p.get("quote")
    if not quote or not quote.get("available") or stamp(quote["available"]) > at:
        quote = None
    px = number(quote["price"], "行情价格") if quote else None
    inputs = inputs or (saved["data"] if saved else None)
    price = px or (inputs or {}).get("price")
    rating = score(saved, target, at, px or (saved or {}).get("data", {}).get("price"))
    if quote and rating["available"]:
        rating["available"] = max(rating["available"], stamp(quote["available"]))
    return {
        "annual": annual(store, symbol, at),
        "target": target,
        "inputs": inputs,
        "quote": quote,
        "savedAt": saved["available"] if saved else None,
        "model": model(inputs, price) if inputs else None,
        "factor": rating,
    }
