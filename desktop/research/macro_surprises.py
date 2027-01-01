"""Read-only release surprises from locally captured surveys and ALFRED first vintages.

Only matching survey snapshots taken strictly before the announcement are eligible
for standardization. Later references never become pre-release observations.
"""
from __future__ import annotations

import contextlib
import datetime as dt
from decimal import Decimal, ROUND_HALF_UP
import json
import math
from pathlib import Path
import sqlite3
import statistics
import time

import economy
import expectations
import macro_events
import releases

WINDOW = 365
MIN_HISTORY = 12
POLL_STORE = "release:polls"
FIELDS = {
    # Survey group, exact series, label, quoted basis
    50: ("PAYEMS", "非农就业", "季调月增"),
    180: ("ICSA", "初请失业金", "季调周值"),
    10: ("CPIAUCSL", "CPI", "季调环比"),
    54: ("PCEPI", "PCE 物价", "季调环比"),
    46: ("PPIFIS", "最终需求 PPI", "季调环比"),
    9: ("RSAFS", "零售销售", "季调环比"),
    53: ("A191RL1Q225SBEA", "实际 GDP 初值", "季环比年化"),
    0: ("DFEDTARU", "联邦基金目标上限", "决议次日上限"),
}
FOREX = "Forex Factory"
PRIORITY = (expectations.AV, expectations.HE, FOREX)


def _read(e):
    keys = (releases.CAL, expectations.STORE, POLL_STORE)
    if not getattr(e, "ROOT", None):
        return {k: e.cached(k) for k in keys}
    path = Path(e.ROOT) / "research.sqlite"
    if not path.is_file():
        return {}
    # engine.db() initializes schemas. A historical query must never issue DDL.
    result = {}
    with contextlib.closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)) as conn:
        for key, stamp, body in conn.execute("SELECT id,ts,body FROM cache WHERE id IN (?,?,?)", keys):
            try:
                value = json.loads(body)
            except (ValueError, TypeError):
                continue
            if isinstance(value, dict):
                result[key] = (stamp, value)
    return result


def _finite(value):
    return type(value) in (float, int) and math.isfinite(value)


def _event(key):
    """Restore an adapter-validated identity without using future calendar updates."""
    try:
        group, raw, _ = key.split("/")
        g, stamp = int(group), int(raw)
        day = dt.datetime.fromtimestamp(stamp, releases.ET).date()
        if g not in FIELDS or day.weekday() >= 5:
            return None
        event = releases.event(g, day, "", "", stage=" · 初值" if g == 53 else "")
        if expectations.identity(event) == key:
            return event
    except (ValueError, TypeError, AttributeError, OverflowError, OSError):
        pass
    return None


def _surveys(ev, trail, poll, now):
    group, at = ev["group"], ev["at"]
    period = str(dt.datetime.fromtimestamp(at, releases.ET).date()) if group == 0 else ev["target"]
    pre, post = {}, {}
    for item in trail:
        if not isinstance(item, dict) or item.get("initial") is not True:
            continue
        name, source = item.get("vendor"), item.get("provider")
        if name not in PRIORITY[:2] or not isinstance(source, str) or not source.strip():
            continue
        if item.get("unit") not in (None, "K" if group in (50, 180) else "%"):
            continue
        # Older snapshots carry the exact event identity but no echoed period.
        # Reject an explicit period mismatch even if the vendor groups by Friday.
        ref = item.get("reportedPeriod")
        if ref and ref != period and not (group not in (180, 0) and ref == period[:7]):
            continue
        if not _finite(item.get("value")):
            continue
        if item.get("archive") is True:
            checked = item.get("checked")
            if not _finite(checked) or not at <= checked <= now:
                continue
            if name not in post or checked < post[name]["checked"]:
                post[name] = item
        elif item.get("archive") is False:
            taken = item.get("at")
            if not _finite(taken) or not 0 < taken < at or taken > now:
                continue
            if name not in pre or taken > pre[name]["at"]:
                pre[name] = item
    if isinstance(poll, dict) and not poll.get("archive") and _finite(poll.get("value")):
        taken = poll.get("at")
        if (poll.get("source") == "Forex Factory · 公布前快照"
                and poll.get("unit") in (None, "K" if group in (50, 180) else "%")
                and _finite(taken) and 0 < taken < at and taken <= now):
            pre[FOREX] = dict(poll, vendor=FOREX, provider=FOREX)
    return ([pre[name] for name in PRIORITY if name in pre],
            [post[name] for name in PRIORITY if name in post])


def _initial(ev, day, cut, idx):
    group, period = ev["group"], ev["target"]
    version = period if group == 0 else day
    if version > cut:
        return None
    # A later GDP estimate, delayed FRED backfill or a prior revision must not
    # be mistaken for the first printing of this exact reference period.
    start = min((s for s, _, v in idx.get(period, ()) if v is not None), default=None)
    if start != version:
        return None

    def first_day(date):
        return next((v for a, b, v in idx.get(date, ()) if a <= version <= b), None)

    value = first_day(period)
    if not _finite(value):
        return None
    if group == 180:
        return value / 1000
    if group in (0, 53):
        return value
    base = first_day(economy.shift(period, -1))
    if not _finite(base):
        return None
    if group == 50:
        return round(value - base, 4)
    if base <= 0 or value < 0:
        return None
    # Preserve published levels through the final one-decimal survey quote.
    delta = 100 * (Decimal(str(value)) / Decimal(str(base)) - 1)
    return float(delta.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


def _row(ev, surveys, actual=None, *, reference=False):
    first = surveys[0]
    group, at = ev["group"], ev["at"]
    period = ev["target"]
    code, label, basis = FIELDS[group]
    vendor, provider = first["vendor"], first["provider"]
    source = vendor if vendor == provider else f"{vendor} · {provider}"
    day = str(dt.datetime.fromtimestamp(at, releases.ET).date())
    unit = "千人" if group in (50, 180) else "%"
    values = [x["value"] for x in surveys]
    return dict(
        group=group, code=code, label=label, at=at, day=day, period=period,
        basis=basis, unit=unit, errorUnit=unit if unit == "千人" else "百分点",
        actual=actual, expected=values[0],
        error=round(actual - values[0], 5) if actual is not None else None,
        source=source, pollAt=None if reference else first["at"],
        version=None if actual is None else (period if group == 0 else day),
        n=0, z=None, range=[min(values), max(values)], sources=len(surveys),
    )


def _standardize(rows):
    # Non-centred surprise, scaled by PRIOR same-series, same-provider errors.
    # Survey provider switches and post-release references never enter the pool.
    past = {}
    for row in rows:
        key = (row["code"], row["source"])
        series = past.setdefault(key, [])
        row["n"] = len(series)
        if len(series) >= MIN_HISTORY:
            sigma = statistics.stdev(series)
            if sigma > 0:
                row["z"] = round(row["error"] / sigma, 4)
        series.append(row["error"])


def summary(e, cut, live, archives):
    """One year of compact evidence, with optional older training pairs from the ledger."""
    empty = dict(windowDays=WINDOW, count=0, rows=[], referenceCount=0, references=[],
                 pending=None, missing=0, note="暂无可核验的发布前调查与匹配初值。")
    day = dt.date.fromisoformat(cut)
    now = int(time.time())
    today = dt.datetime.fromtimestamp(now, releases.ET).date()
    if day > today or str(day) != cut:
        return empty
    next_day = day + dt.timedelta(days=1)
    end = min(now, int(dt.datetime.combine(next_day, dt.time(), releases.ET).timestamp()) - 1)
    begin = economy.day(cut, 1 - WINDOW)
    try:
        ledger = _read(e)
    except (OSError, sqlite3.Error):
        return dict(empty, note="本机调查账本暂时不可读。")
    stamp, calendar = ledger.get(releases.CAL, (0, None))
    state = ledger.get(expectations.STORE, (0, None))[1] or {}
    polls = ledger.get(POLL_STORE, (0, None))[1] or {}
    snapshots = state.get("snapshots", {})
    if not isinstance(snapshots, dict) or not isinstance(polls, dict):
        return empty

    # An event key itself records its reference period and scheduled timestamp.
    # Never infer a historical schedule from a calendar fetched after the cut.
    schedule = {}
    if calendar and 0 < stamp <= end:
        for event in calendar.get("events", []):
            g = event.get("group")
            if g not in FIELDS or not event.get("codes") or event["codes"][0] != FIELDS[g][0]:
                continue
            if g == 53 and "初值" not in event.get("label", ""):
                continue
            key = expectations.identity(event)
            if _event(key):
                schedule[(g, event["target"])] = key
    keyed = {}
    for key in set(snapshots) | set(polls) | set(schedule.values()):
        ev = _event(key)
        if not ev:
            continue
        ref = (ev["group"], ev["target"])
        if ref in schedule and schedule[ref] != key:
            continue
        trail = snapshots.get(key, [])
        pre, post = _surveys(ev, trail if isinstance(trail, list) else [], polls.get(key), end)
        if not pre and not post and ref not in schedule:
            continue
        keyed.setdefault(ref, []).append((ev, pre, post))

    rows, references, pending = [], [], None
    indexes = {}
    missing = 0
    for (group, period), choices in keyed.items():
        if len(choices) != 1:
            # Two different clocks for the same release, no reliable schedule.
            continue
        ev, pre, post = choices[0]
        event_day = str(dt.datetime.fromtimestamp(ev["at"], releases.ET).date())
        if ev["at"] > end:
            if pre and (not pending or ev["at"] < pending["at"]
                        or (ev["at"] == pending["at"] and group < pending["group"])):
                pending = _row(ev, pre)
            continue
        if event_day >= begin:
            missing += 1
        if not pre and not post and live and day == today and (group, period) in macro_events.ARCHIVE:
            # Manual transcriptions have no collection timestamp. They may
            # only appear in today's separate, descriptive reference list.
            value = macro_events.ARCHIVE[(group, period)][0]
            post = [dict(vendor="FactSet", provider="Morningstar", value=value)]
        if not pre and (not post or event_day < begin):
            continue
        code = FIELDS[group][0]
        data = archives.get(code)
        if (not data or data.get("code", code) != code or not data["since"] < event_day
                or data["through"] < cut or not ev["at"] <= data.get("at", ev["at"]) <= now):
            continue
        if code not in indexes:
            indexes[code] = economy.indexed(data["rows"])
        actual = _initial(ev, event_day, cut, indexes[code])
        if actual is None:
            continue
        if pre:
            rows.append(_row(ev, pre, actual))
            missing -= int(event_day >= begin)
        else:
            references.append(_row(ev, post, actual, reference=True))

    rows.sort(key=lambda x: (x["at"], x["group"]))
    _standardize(rows)
    rows = [x for x in reversed(rows) if x["day"] >= begin]
    references.sort(key=lambda x: (-x["at"], x["group"]))
    note = empty["note"]
    if rows:
        note = "初值减主调查。标准化需至少 12 期同源事前记录，事后参考不参与计算。"
    return dict(empty, count=len(rows), rows=rows[:6], references=references[:3],
                referenceCount=len(references), pending=pending, missing=missing, note=note)
