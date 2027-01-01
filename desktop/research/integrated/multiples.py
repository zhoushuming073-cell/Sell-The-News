"""Observed SEC share counts and rolling cash/earnings yields. Shadow use only."""

import datetime as dt
import json
import math
from common import stamp

FIELDS = ("income", "revenue", "operating", "capex")


def gap(a, b):
    return (dt.date.fromisoformat(a) - dt.date.fromisoformat(b)).days


def periods(rows, at):
    # Each quarter in the desktop bridge is standalone. Rebuild TTM by replacing
    # the same number of elapsed quarters in the latest annual statement.
    selected = {}
    for r in rows:
        d = r["data"]
        if (
            r["available"] > at
            or d.get("filed", "") > at[:10]
            or r["period"] > at[:10]
            or d["form"] not in ("10-K", "10-Q")
        ):
            continue
        k = (d["form"], r["period"])
        if k not in selected or (d.get("filed", ""), r["available"]) > (
            selected[k]["data"].get("filed", ""),
            selected[k]["available"],
        ):
            selected[k] = r
    annual = max(
        (r for (f, _), r in selected.items() if f == "10-K"),
        key=lambda r: r["period"],
        default=None,
    )
    if not annual or gap(at[:10], annual["period"]) > 500:
        return None
    end = annual["period"]
    qs = {d: r for (form, d), r in selected.items() if form == "10-Q"}
    current = [qs[d] for d in sorted(qs) if d > end]
    if len(current) > 3:
        return None
    prior = []
    last = end
    for r in current:
        day = r["period"]
        if not 75 <= gap(day, last) <= 110:
            return None
        matched = [row for d, row in qs.items() if 350 <= gap(day, d) <= 378]
        if len(matched) != 1:
            return None
        prior.extend(matched)
        last = day
    if gap(at[:10], last) > 155:
        return None
    rows = [annual, *current, *prior]
    values = {}
    for key in FIELDS:
        nums = [r["data"]["metrics"].get(key) for r in rows]
        if all(type(z) in (float, int) and math.isfinite(z) for z in nums):
            if key == "capex" and any(v < 0 for v in nums):
                continue
            values[key] = sum(nums[: len(current) + 1]) - sum(nums[len(current) + 1 :])
    if "operating" in values and values.get("capex", -1) >= 0:
        values["fcf"] = values["operating"] - values["capex"]
    latest = (current or [annual])[-1]
    values["equity"] = latest["data"]["metrics"].get("equity")
    return dict(
        period=last,
        flows=values,
        refs=[
            dict(
                date=r["period"],
                url=r["source"],
                available=r["available"],
                subtract=i > len(current),
            )
            for i, r in enumerate(rows)
        ],
    )


def actions(files, at):
    if not files.get("actions"):
        return None
    import duckdb

    out = {}
    with duckdb.connect(
        config={
            "threads": 1,
            "memory_limit": "256MB",
            "autoload_known_extensions": False,
            "autoinstall_known_extensions": False,
        }
    ) as db:
        for sym, day in db.execute(
            """WITH latest AS (
            SELECT DISTINCT ON(action_id) symbol, action_type, coalesce(try_cast(ex_date as DATE),
            try_cast(effective_date as DATE),try_cast(process_date as DATE)) as d
            FROM read_parquet(?) WHERE ingested_at::TIMESTAMPTZ<=?::TIMESTAMPTZ
            ORDER BY action_id, ingested_at DESC)
            SELECT symbol,d FROM latest WHERE action_type in ('forward_split','reverse_split')""",
            [files["actions"], at],
        ).fetchall():
            out.setdefault(sym, []).append(str(day) if day else None)
    return out


def evaluate(s, sym, at, day, price, info, splits, rate, financial):
    result = {"metrics": {}, "signal": None, "confidence": 0}

    def stop(text):
        result["status"] = text
        return result

    if not info or info["seen"] > at:
        return stop("等待 SEC 披露股数")
    result.update(source=info["source"], seen=info["seen"])
    if not price or not day or not 0 <= gap(at[:10], day) <= 5:
        return stop("缺少近期收盘价")
    result.update(price=price, day=day)
    if splits is None:
        return stop("缺少拆股核对表")
    facts = [
        r
        for r in info["rows"]
        if r["filed"] <= at[:10]
        and r["end"] <= day
        and r["form"] in ("10-K", "10-Q", "10-K/A", "10-Q/A")
    ]
    if not facts:
        return stop("缺少单一普通股数或不适用美股口径")
    latest = max(facts, key=lambda r: (r["end"], r["filed"]))
    shares = latest["val"]
    if (
        not shares
        or shares <= 0
        or len({r["val"] for r in facts if r["end"] == latest["end"]}) > 1
    ):
        return stop("同日股数冲突")
    result.update(
        shares=shares,
        shareDate=latest["end"],
        filed=latest["filed"],
        accession=latest["accn"],
    )
    if gap(day, latest["end"]) > 150:
        return stop("股数超过 150 天")
    if any(not d or latest["end"] <= d <= day for d in splits.get(sym, [])):
        return stop("股本期间发生拆股，等待新披露")
    roll = periods(s.read("sec", at, sym), at)
    if not roll:
        return stop("缺少连续可比的财报期间")
    if abs(gap(roll["period"], latest["end"])) > 100:
        return stop("股本与财报错期")
    cap = price * shares
    result.update(period=roll["period"], refs=roll["refs"])
    v = roll["flows"]
    metrics = result["metrics"]
    metrics["披露股本市值估算"] = cap
    for name, key in (
        ("PE · TTM", "income"),
        ("PS · TTM", "revenue"),
        ("PB · 最近期", "equity"),
    ):
        if (v.get(key) or 0) > 0 and not (financial and key == "revenue"):
            metrics[name] = cap / v[key]
    if financial:
        return stop("金融业仅展示 PE、PB，现金流口径不适用")
    if v.get("fcf") is not None:
        metrics["FCF 收益率 · TTM %"] = 100 * v["fcf"] / cap
    if not (v.get("income") or 0) > 0:
        return stop("盈利缺失或非正，避免重复惩罚亏损")
    if (v.get("fcf") or 0) <= 0:
        return stop("自由现金流缺失或非正，暂停双收益率打分")
    if (
        not rate
        or rate.get("available", "") > at
        or not 0 <= gap(at[:10], rate["date"]) <= 10
    ):
        return stop("缺少近期十年期国债收益率")
    yields = [100 * v[k] / cap for k in ("income", "fcf")]
    if max(yields) > 40:
        return stop("收益率异常，核对股本与一次性项目")
    # A relative carry comparison, not a DCF or a required equity return.
    # Shrink when cash and earnings diverge. Each input is in percentage points.
    r = rate["value"]
    result.update(
        rate=r,
        rateDate=rate["date"],
        spread=sum(yields) / 2 - r,
        signal=sum(math.tanh((y - r) / 5) for y in yields) / 2,
        confidence=round(0.6 * min(yields) / max(yields), 4),
        status="盈利与现金流收益率对比美债",
    )
    return result


def read(e, at):
    with e.db() as c:
        return {
            key.split(":")[-1]: dict(
                json.loads(body),
                seen=stamp(dt.datetime.fromtimestamp(ts, dt.UTC).isoformat()),
            )
            for key, ts, body in c.execute(
                "select id,ts,body from cache where id like 'wire:shares:%' and ts<=?",
                (dt.datetime.fromisoformat(at).timestamp(),),
            )
        }
