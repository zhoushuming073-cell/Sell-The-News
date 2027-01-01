"""Deterministic cross-sectional factor diagnostics.

This module is deliberately dependency-free.  It provides the small, auditable
piece needed between a research signal and a portfolio construction rule:
coverage, rank IC, group exposure, and industry-neutral scores.  It accepts
plain JSON rows so the desktop client can use it for both live snapshots and
backtest exports without importing a dataframe runtime.
"""

from __future__ import annotations

import math
import statistics
from collections import defaultdict
from typing import Any, Iterable

VERSION = "stn.factor-quality/v1"


def _number(value: Any) -> float | None:
    try:
        x = float(value)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _rank(values: list[float]) -> list[float]:
    """Average ranks, with deterministic handling for ties."""
    order = sorted(range(len(values)), key=lambda i: (values[i], i))
    out = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i + 1
        while j < len(order) and values[order[j]] == values[order[i]]:
            j += 1
        rank = (i + j - 1) / 2 + 1
        for k in order[i:j]:
            out[k] = rank
        i = j
    return out


def _corr(a: list[float], b: list[float]) -> float | None:
    if len(a) < 3 or len(a) != len(b):
        return None
    x, y = _rank(a), _rank(b)
    mx, my = statistics.mean(x), statistics.mean(y)
    xx = sum((v - mx) ** 2 for v in x)
    yy = sum((v - my) ** 2 for v in y)
    if xx <= 0 or yy <= 0:
        return None
    return sum((u - mx) * (v - my) for u, v in zip(x, y)) / math.sqrt(xx * yy)


def _weighted_mean(values: list[tuple[float, float]]) -> float:
    if not values:
        return 0.0
    total = sum(max(w, 0.0) for _, w in values)
    return sum(v * max(w, 0.0) for v, w in values) / total if total else statistics.mean(v for v, _ in values)


def _row_value(row: dict[str, Any], key: str) -> Any:
    value = row.get(key)
    if value is not None:
        return value
    # Common aliases keep the API convenient for exported backtest rows.
    aliases = {
        "factor": ("score", "signal", "value"),
        "forward_return": ("forward", "ret", "return", "next_return"),
        "industry": ("sector", "group", "industry_code"),
        "weight": ("capital_weight", "portfolio_weight"),
    }
    for alias in aliases.get(key, ()):
        if row.get(alias) is not None:
            return row[alias]
    return None


def _prepare(rows: Iterable[dict[str, Any]], factor: str, forward: str, group: str, weight: str):
    clean = []
    total = 0
    for row in rows:
        if not isinstance(row, dict):
            continue
        total += 1
        x = _number(_row_value(row, factor))
        y = _number(_row_value(row, forward))
        if x is None or y is None:
            continue
        g = str(_row_value(row, group) or "未分类").strip() or "未分类"
        w = _number(_row_value(row, weight))
        clean.append({"symbol": str(row.get("symbol") or row.get("ticker") or ""), "factor": x, "forward_return": y, "industry": g, "weight": max(w or 1.0, 0.0)})
    return total, clean


def _summary(values: list[float]) -> dict[str, float | int | None]:
    if not values:
        return {"n": 0, "mean": None, "std": None, "min": None, "max": None}
    return {
        "n": len(values),
        "mean": round(statistics.mean(values), 8),
        "std": round(statistics.stdev(values), 8) if len(values) > 1 else 0.0,
        "min": round(min(values), 8),
        "max": round(max(values), 8),
    }


def report(
    rows: Iterable[dict[str, Any]],
    *,
    factor: str = "factor",
    forward: str = "forward_return",
    group: str = "industry",
    weight: str = "weight",
    min_group_size: int = 2,
) -> dict[str, Any]:
    """Return a quality report and industry-neutralized observations.

    ``factor`` and ``forward`` are field names in each input row.  Rows without
    both finite values are excluded from diagnostics and counted in coverage.
    Small groups use the cross-sectional weighted mean as a stable fallback,
    which avoids creating a false neutralization signal from a single name.
    """
    if not isinstance(min_group_size, int) or min_group_size < 1 or min_group_size > 1000:
        raise ValueError("min_group_size 必须在 1 到 1000 之间")
    total, clean = _prepare(rows, factor, forward, group, weight)
    coverage = len(clean) / total if total else 0.0
    global_mean = _weighted_mean([(r["factor"], r["weight"]) for r in clean]) if clean else 0.0
    buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in clean:
        buckets[row["industry"]].append(row)
    neutralized = []
    for row in clean:
        bucket = buckets[row["industry"]]
        baseline = _weighted_mean([(r["factor"], r["weight"]) for r in bucket]) if len(bucket) >= min_group_size else global_mean
        neutralized.append({**row, "neutralized": round(row["factor"] - baseline, 10), "group_mean": round(baseline, 10), "group_size": len(bucket), "fallback": len(bucket) < min_group_size})
    raw = [r["factor"] for r in clean]
    neu = [r["neutralized"] for r in neutralized]
    returns = [r["forward_return"] for r in clean]
    grouped = {}
    for name, bucket in sorted(buckets.items()):
        vals = [r["factor"] for r in bucket]
        grouped[name] = {"n": len(bucket), "mean": round(_weighted_mean([(r["factor"], r["weight"]) for r in bucket]), 8), "std": round(statistics.stdev(vals), 8) if len(vals) > 1 else 0.0, "eligible": len(bucket) >= min_group_size}
    exposure = max((v["mean"] for v in grouped.values()), default=0.0) - min((v["mean"] for v in grouped.values()), default=0.0)
    neutral_buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in neutralized:
        neutral_buckets[row["industry"]].append(row)
    neutral_means = [
        statistics.mean([r["neutralized"] for r in neutral_buckets[name]])
        for name in grouped
        if grouped[name]["eligible"]
    ]
    neutral_exposure = (max(neutral_means) - min(neutral_means)) if neutral_means else 0.0
    warnings = []
    if total and coverage < 0.8:
        warnings.append("有效覆盖率低于 80%")
    if len(clean) < 20:
        warnings.append("样本量少于 20，IC 仅供探索")
    if len(set(raw)) <= 1 and raw:
        warnings.append("因子没有横截面变化")
    if len(buckets) > 1 and any(len(v) < min_group_size for v in buckets.values()):
        warnings.append("存在小行业，已使用全体均值回退")
    ic = _corr(raw, returns)
    neutral_ic = _corr(neu, returns)
    if ic is not None and abs(ic) < 0.03:
        warnings.append("原始 Rank IC 低于 3%")
    return {
        "version": VERSION,
        "factor": factor,
        "forward": forward,
        "group": group,
        "sample": {"total": total, "valid": len(clean), "coverage": round(coverage, 6)},
        "statistics": _summary(raw),
        "rank_ic": round(ic, 8) if ic is not None else None,
        "neutral_rank_ic": round(neutral_ic, 8) if neutral_ic is not None else None,
        "group_exposure": round(exposure, 8) if clean else None,
        "neutral_group_exposure": round(neutral_exposure, 8) if clean else None,
        "groups": grouped,
        "warnings": warnings,
        "rows": neutralized,
    }
