"""Point-in-time event windows for research reports.

The functions in this module are pure.  Callers provide already trusted event
and price snapshots, so a replay cannot silently fetch a later revision.
"""

import datetime as dt
import math


def _time(value):
    if not value:
        return None
    stamp = dt.datetime.fromisoformat(str(value))
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=dt.timezone.utc)
    return stamp.astimezone(dt.timezone.utc)


def _day(value):
    if not value:
        return None
    try:
        return dt.date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def _close(row):
    value = row.get("close")
    return value if type(value) in (int, float) and math.isfinite(value) and value > 0 else None


def _return(start, end):
    if not start or not end:
        return None
    return round(end / start - 1, 8)


def _visible(event, at):
    """Use the first timestamp at which the event was available to the model."""
    try:
        seen = _time(event.get("available") or event.get("published") or event.get("date"))
    except (TypeError, ValueError, OverflowError):
        return False
    return seen is not None and (at is None or seen <= at)


def _event_day(event):
    return _day(event.get("eventDate") or event.get("date") or event.get("published"))


def _surprise(event):
    actual = event.get("actual", event.get("epsActual"))
    estimate = event.get("estimate", event.get("epsEstimate"))
    if type(actual) not in (int, float) or type(estimate) not in (int, float):
        return None
    if not (math.isfinite(actual) and math.isfinite(estimate)):
        return None
    scale = abs(estimate)
    return round(actual - estimate, 8) if scale == 0 else round((actual - estimate) / scale, 8)


def study(events, bars, benchmark=None, *, at=None, windows=(1, 5, 20)):
    """Create reproducible event-window and expectation-revision observations.

    ``bars`` are daily rows with ``date`` and ``close``.  The event day's close
    is used for a 1-day window, while the prior session is the baseline.  When
    benchmark rows are supplied, each window includes abnormal return.  Events
    that were unavailable at ``at`` or lack a valid date/price are reported in
    ``warnings`` instead of being silently included.
    """
    cutoff = _time(at) if at else None
    warnings = []
    prices = {}
    for row in bars or []:
        day = _day(row.get("date"))
        close = _close(row)
        if day is not None and close is not None:
            seen = _time(row.get("available"))
            if cutoff and seen and seen > cutoff:
                continue
            prices[day] = close
    bench = {}
    for row in benchmark or []:
        day = _day(row.get("date"))
        close = _close(row)
        if day is not None and close is not None:
            seen = _time(row.get("available"))
            if cutoff and seen and seen > cutoff:
                continue
            bench[day] = close
    sessions = sorted(prices)
    result = []
    revisions = []
    for event in events or []:
        if not _visible(event, cutoff):
            continue
        day = _event_day(event)
        if day is None:
            warnings.append("事件缺少可解析日期，已排除")
            continue
        point = next((i for i, d in enumerate(sessions) if d >= day), None)
        if point is None or point == 0:
            warnings.append(f"{day} 缺少事件前收盘价，无法计算窗口")
            continue
        base_day = sessions[point - 1]
        base = prices[base_day]
        row = {
            "eventDate": str(day),
            "baseDate": str(base_day),
            "type": event.get("type") or event.get("event_type") or "news",
            "headline": str(event.get("headline") or event.get("event_summary") or "")[:180],
            "source": str(event.get("source") or "")[:120],
            "surprise": _surprise(event),
            "windows": {},
        }
        for window in sorted({int(x) for x in windows if type(x) is int and x > 0}):
            target = point + window - 1
            if target >= len(sessions):
                continue
            end_day = sessions[target]
            absolute = _return(base, prices[end_day])
            abnormal = None
            if bench:
                bench_days = sorted(bench)
                bpoint = next((i for i, d in enumerate(bench_days) if d >= day), None)
                if bpoint is not None and bpoint > 0 and bpoint + window - 1 < len(bench_days):
                    bbase = bench[bench_days[bpoint - 1]]
                    abnormal = round(absolute - _return(bbase, bench[bench_days[bpoint + window - 1]]), 8)
            row["windows"][str(window)] = {
                "endDate": str(end_day),
                "return": absolute,
                "abnormal": abnormal,
            }
        result.append(row)
        if row["surprise"] is not None:
            revisions.append(row["surprise"])
    summary = {
        "events": len(result),
        "withSurprise": len(revisions),
        "meanSurprise": round(sum(revisions) / len(revisions), 8) if revisions else None,
        "meanReturn": {
            str(window): round(sum(x["windows"][str(window)]["return"] for x in result if str(window) in x["windows"])
            / sum(str(window) in x["windows"] for x in result), 8)
            if any(str(window) in x["windows"] for x in result)
            else None
            for window in sorted({int(x) for x in windows if type(x) is int and x > 0})
        },
    }
    return {"version": 1, "cutoff": cutoff.isoformat() if cutoff else None, "summary": summary, "events": result, "warnings": warnings}
