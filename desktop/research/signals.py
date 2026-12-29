"""Combine pre-open evidence using discounted Hedge, without I/O or a wall clock."""

import datetime as dt
import itertools
import math
from zoneinfo import ZoneInfo

_NY = ZoneInfo("America/New_York")
_NAMES = {
    "news": "个股新闻",
    "valuation": "企业估值",
    "macro": "市场环境",
    "industry": "行业传导",
}
_HALF_LIFE = 30
_ETA = 0.25


def _time(value):
    t = dt.datetime.fromisoformat(value)
    if t.tzinfo is None:
        raise ValueError("缺少时区")
    return t.astimezone(dt.UTC)


def _session(row, cutoff):
    day = dt.date.fromisoformat(row["date"])
    available = _time(row["available"])
    close = dt.datetime.combine(day, dt.time(16), _NY)
    if day.weekday() >= 5 or not close <= available <= cutoff:
        raise ValueError("交易日尚未结算或时间无效")
    return day, available


def _bounded(x, low=-1, high=1):
    return type(x) in (float, int) and low <= x <= high


def _observations(rows, cutoff, warnings, *, forecasts):
    """Keep the first forecast and the latest visible price revision per session."""
    chosen = {}
    ignored = 0
    for row in rows:
        try:
            day, seen = _session(row, cutoff)
            if forecasts:
                when = _time(row["asOf"])
                if when >= dt.datetime.combine(day, dt.time(9, 30), _NY):
                    raise ValueError
                y = row["actual"]
                scores = {k: row["scores"][k] for k in _NAMES if k in row["scores"]}
                if (
                    not _bounded(y)
                    or y not in (-1, 0, 1)
                    or not scores
                    or not all(_bounded(x) for x in scores.values())
                ):
                    raise ValueError
                value = (scores, y)
            else:
                when = seen
                o, h, low, c, volume = (
                    row[k] for k in ("open", "high", "low", "close", "volume")
                )
                if not all(
                    type(v) in (int, float) and math.isfinite(v)
                    for v in (o, h, low, c, volume)
                ):
                    raise ValueError
                if not (0 < low <= min(o, c) <= max(o, c) <= h and volume >= 0):
                    raise ValueError
                value = (h, low, c)
        except (KeyError, TypeError, ValueError, OverflowError):
            ignored += 1
            continue
        if day in chosen:
            ignored += 1
            prior, old = chosen[day]
            if when == prior and old != value:
                chosen[day] = (when, None)
            if (forecasts and when >= prior) or (not forecasts and when <= prior):
                continue
        chosen[day] = (when, value)
    cleaned = {day: v for day, (_, v) in chosen.items() if v is not None}
    if ignored:
        label = "预测结算" if forecasts else "日线"
        warnings.append(
            f"{label}已排除未到时点、无效或重复记录，保留 {len(cleaned)} 日。"
        )
    return cleaned


def _levels(prices, out):
    warnings = out["warnings"]
    if len(prices) >= 15:
        recent = prices[-15:]
        # Simple average of 14 true ranges, including overnight gaps.
        out["atr14"] = sum(
            (max(high, prev[2]) - min(low, prev[2])) / 14
            for prev, (high, low, _) in itertools.pairwise(recent)
        )
    else:
        warnings.append("有效日线少于 15 根，价位仅参考最近一日枢轴。")
    h, low, c = prices[-1]
    p = (h + low + c) / 3
    if not math.isfinite(p):
        warnings.append("价格超出有效范围，无法计算价位。")
        return
    out["pivot"] = p
    half_range = (out["atr14"] or 0) / 2
    support = min(2 * p - h, c - half_range)
    resistance = max(2 * p - low, c + half_range)
    if (
        0 < support < c < resistance
        and math.isfinite(resistance)
        and (h > low or half_range > 0)
    ):
        out.update(support=support, resistance=resistance)
    else:
        warnings.append("波动不足或价位异常，暂不提供支撑和压力位。")


def _prior(history, today):
    # A missing expert incurs the neutral forecast's loss. Subtract that
    # common loss from every expert before exponentiating.
    log_weight = dict.fromkeys(_NAMES, 0.0)
    for day in sorted(history):
        scores, y = history[day]
        decay = 2 ** (-(today - day).days / _HALF_LIFE)
        for k, x in scores.items():
            log_weight[k] += _ETA * decay * (y * y - (x - y) ** 2) / 4
    mass = {k: math.exp(v) for k, v in log_weight.items()}
    total = sum(mass.values())
    return {k: v / total for k, v in mass.items()}


def evaluate(at, bars, factors, history):
    """Evaluate one US equity as of an offset-aware timestamp. See docs/signals.md."""
    warnings = []
    out = {
        "buy": None,
        "sell": None,
        "support": None,
        "resistance": None,
        "weights": dict.fromkeys(_NAMES, 0.0),
        "warnings": warnings,
        "coverage": 0.0,
        "settled": 0,
        "pivot": None,
        "atr14": None,
    }
    try:
        cutoff = _time(at)
        today = cutoff.astimezone(_NY).date()
    except (TypeError, ValueError, OverflowError):
        warnings.append("评估时间无效，请提供带时区的时间。")
        return out
    prices = _observations(bars, cutoff, warnings, forecasts=False)
    if not prices:
        warnings.append("缺少截至当前时点的有效收盘日线，无法评分。")
        return out
    if (today - max(prices)).days > 5:
        warnings.append("最新收盘价已超过 5 个自然日，停止当日评分。")
        return out
    _levels([prices[d] for d in sorted(prices)], out)
    settled = _observations(history, cutoff, warnings, forecasts=True)
    out["settled"] = len(settled)
    if not settled:
        warnings.append("暂无可用的历史结算，四个来源采用等权先验。")
    prior = _prior(settled, today)
    mass = dict.fromkeys(_NAMES, 0.0)
    missing = []
    for k, label in _NAMES.items():
        try:
            f = factors[k]
            if (
                _time(f["available"]) > cutoff
                or not _bounded(f["score"])
                or not _bounded(f["confidence"], 0)
                or not f["confidence"]
            ):
                raise ValueError
            mass[k] = prior[k] * f["confidence"]
        except (KeyError, TypeError, ValueError, OverflowError):
            missing.append(label)
    if missing:
        warnings.append(
            "以下来源缺失、无效或尚不可用，已排除：" + "、".join(missing) + "。"
        )
    total = sum(mass.values())
    if not total:
        warnings.append("没有可用的方向证据，无法评分。")
        return out
    out["coverage"] = min(1.0, total)
    out["weights"] = {k: v / total for k, v in mass.items()}
    for key, sign in (("buy", 1), ("sell", -1)):
        strength = sum(
            v * max(0, sign * factors[k]["score"]) for k, v in mass.items() if v
        )
        out[key] = round(min(100.0, 100 * strength), 2)
    return out
