"""Deterministic model health and drift diagnostics for local research runs."""
from __future__ import annotations

import math


def _values(rows, field):
    out = []
    for row in rows or []:
        value = row.get(field) if isinstance(row, dict) else row
        try:
            value = float(value)
        except (TypeError, ValueError):
            continue
        if math.isfinite(value):
            out.append(value)
    return out


def _mean(values):
    return sum(values) / len(values) if values else None


def _std(values):
    if len(values) < 2:
        return None
    mean = _mean(values)
    return math.sqrt(sum((value - mean) ** 2 for value in values) / (len(values) - 1))


def _quantile(values, fraction):
    if not values:
        return None
    values = sorted(values)
    position = (len(values) - 1) * fraction
    lower = int(position)
    upper = min(lower + 1, len(values) - 1)
    return values[lower] + (values[upper] - values[lower]) * (position - lower)


def _psi(baseline, current, bins):
    cuts = sorted({value for value in (_quantile(baseline, i / bins) for i in range(1, bins)) if value is not None})
    if not cuts:
        return 0.0, []
    def bucket(value):
        for index, cut in enumerate(cuts):
            if value <= cut:
                return index
        return len(cuts)
    base_counts = [0] * (len(cuts) + 1)
    now_counts = [0] * (len(cuts) + 1)
    for value in baseline:
        base_counts[bucket(value)] += 1
    for value in current:
        now_counts[bucket(value)] += 1
    base_total, now_total = len(baseline), len(current)
    contributions = []
    for base_count, now_count in zip(base_counts, now_counts):
        base_share = max(base_count / base_total, 1e-6)
        now_share = max(now_count / now_total, 1e-6)
        contributions.append((now_share - base_share) * math.log(now_share / base_share))
    return sum(contributions), contributions


def report(baseline, current, *, score="score", label="label", bins=10):
    """Compare two score snapshots and return an auditable health summary."""
    if not isinstance(bins, int) or not 2 <= bins <= 20:
        raise ValueError("bins 必须在 2 到 20 之间")
    base = _values(baseline, score)
    now = _values(current, score)
    if not base or not now:
        raise ValueError("缺少可用预测分数")
    psi, contributions = _psi(base, now, bins)
    base_mean, now_mean = _mean(base), _mean(now)
    base_std, now_std = _std(base), _std(now)
    shift = None if base_mean is None else now_mean - base_mean
    z = None if not base_std else shift / base_std
    warnings = []
    if min(len(base), len(now)) < 100:
        warnings.append("样本少于 100，漂移结论只用于提示")
    if psi >= 0.25:
        warnings.append("PSI >= 0.25，预测分布发生显著漂移")
    elif psi >= 0.1:
        warnings.append("PSI >= 0.10，预测分布需要复核")
    if z is not None and abs(z) >= 2:
        warnings.append("预测均值偏移超过基线 2 个标准差")
    labels = _values(current, label)
    calibration = None
    if labels and len(labels) == len(now):
        calibration = _mean(labels) - now_mean
        if abs(calibration) >= 0.1:
            warnings.append("当前预测与实现标签的校准偏差较大")
    return {
        "schema": "stn.model-health/v1",
        "sample": {"baseline": len(base), "current": len(now)},
        "distribution": {
            "psi": round(psi, 8),
            "meanBaseline": base_mean,
            "meanCurrent": now_mean,
            "meanShift": shift,
            "stdBaseline": base_std,
            "stdCurrent": now_std,
            "zShift": z,
            "bins": len(contributions),
        },
        "calibrationGap": calibration,
        "warnings": warnings,
    }
