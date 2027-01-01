"""Official US Treasury daily par yields. No intraday quotes, storage or FRED merging."""

from __future__ import annotations

import datetime as dt
import math
import re
import time
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
BASE = "https://home.treasury.gov/resource-center/data-chart-center/interest-rates"
MAX_BYTES = 1_048_576
HISTORY = 90
ATOM = "{http://www.w3.org/2005/Atom}"
DATA = "{http://schemas.microsoft.com/ado/2007/08/dataservices}"
META = "{http://schemas.microsoft.com/ado/2007/08/dataservices/metadata}"
NOMINAL = "daily_treasury_yield_curve"
REAL = "daily_treasury_real_yield_curve"
FIELDS = {NOMINAL: {"DGS2": "BC_2YEAR", "DGS10": "BC_10YEAR"}, REAL: {"DFII10": "TC_10YEAR"}}


class Unavailable(ValueError):
    def __init__(self, retry_after=0):
        super().__init__("财政部收益率暂不可用")
        self.retry_after = retry_after


def _retry_after(value):
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        try:
            return max(0, math.ceil(parsedate_to_datetime(value).timestamp() - time.time()))
        except (TypeError, ValueError, OverflowError, AttributeError):
            return 0


def _observed(raw: str | None) -> dt.datetime | None:
    """Only an individual Atom entry can supply an update time. Never use feed/HTTP timestamps."""
    if not raw or not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d)", raw):
        return None
    try:
        return dt.datetime.fromisoformat(raw).astimezone(ET)
    except (OverflowError, ValueError):
        return None


def _parse(raw, feed, year, through):
    from defusedxml import ElementTree as xml

    try:
        root = xml.fromstring(raw, forbid_dtd=True)
    except (xml.ParseError, ValueError, LookupError) as exc:
        raise ValueError("财政部收益率 XML 无效") from exc
    if root.tag != ATOM + "feed":
        raise ValueError("财政部收益率来源格式异常")
    result = {code: {} for code in FIELDS[feed]}
    for entry in root.findall(ATOM + "entry"):
        props = entry.find(f"{ATOM}content/{META}properties")
        if props is None:
            raise ValueError("财政部收益率缺少数据字段")
        when = props.findtext(DATA + "NEW_DATE") or ""
        if not re.fullmatch(r"\d{4}-\d\d-\d\dT00:00:00", when):
            raise ValueError("财政部收益率观测日无效")
        day = dt.date.fromisoformat(when[:10])
        if day.year != year:
            raise ValueError("财政部收益率返回年份不符")
        if day > through:
            continue
        updated = _observed(entry.findtext(ATOM + "updated"))
        if updated and updated.date() > through:
            continue  # Later revision of an older curve, not available by this date.
        observed = int(updated.timestamp()) if updated and updated.date() >= day else None
        for code, column in FIELDS[feed].items():
            fields = props.findall(DATA + column)
            if len(fields) > 1:
                raise ValueError("财政部收益率字段重复")
            if not fields or fields[0].get(META + "null") == "true":
                continue
            value = (fields[0].text or "").strip()
            if not re.fullmatch(r"-?\d{1,3}(?:\.\d{1,8})?", value):
                raise ValueError(f"财政部收益率数值格式异常 · {column}")
            rate = float(value)
            if not (-20 if feed == REAL else 0) <= rate <= 100:
                raise ValueError(f"财政部收益率超出范围 · {column}")
            record = (rate, observed)
            if day in result[code] and result[code][day] != record:
                raise ValueError("财政部收益率同日记录冲突")
            result[code][day] = record
    return result


def _year(session, feed, year, through):
    params = {"data": feed, "field_tdr_date_value": str(year)}
    rollover = year == through.year and through.month == 1 and through.day <= 10
    with session.get(
        f"{BASE}/pages/xml", params=params, timeout=(4, 10), stream=True, allow_redirects=False
    ) as response:
        # The Treasury returns HTTP 404 until the year's first observation is published.
        if response.status_code == 404 and rollover:
            return {code: {} for code in FIELDS[feed]}
        if response.status_code != 200:
            delay = _retry_after(response.headers.get("Retry-After"))
            raise Unavailable(max(600, delay) if response.status_code == 429 else delay)
        mime = response.headers.get("Content-Type", "").partition(";")[0].strip().lower()
        if mime not in {"application/xml", "text/xml", "application/atom+xml"}:
            raise ValueError("财政部收益率接口未返回 XML")
        if not 0 <= int(response.headers.get("Content-Length", "0")) <= MAX_BYTES:
            raise ValueError("财政部收益率响应过大")
        raw = bytearray()
        for chunk in response.iter_content(chunk_size=32768):
            if len(raw) + len(chunk) > MAX_BYTES:
                raise ValueError("财政部收益率响应过大")
            raw.extend(chunk)
    series = _parse(bytes(raw), feed, year, through)
    if not all(series.values()) and (not rollover or any(series.values())):
        raise ValueError("财政部收益率缺少可用观测")
    return series


def fetch(session, end: str) -> dict:
    """Latest per-series daily observations through an Eastern date, plus at most 90 points per series."""
    if not isinstance(end, str) or not re.fullmatch(r"\d{4}-\d\d-\d\d", end):
        raise ValueError("财政部收益率截止日格式异常")
    through = dt.date.fromisoformat(end)
    items = {}
    failed = []
    delay = 0
    for feed, columns in FIELDS.items():
        if delay:
            # Both feeds are on the same host. A backoff applies to both.
            failed.extend(columns)
            continue
        try:
            series = _year(session, feed, through.year, through)
        except (ValueError, OSError) as exc:
            delay = getattr(exc, "retry_after", 0)
            failed.extend(columns)
            continue
        if (
            through.year > 1
            and through.month <= 5
            and any(len(rows) < HISTORY for rows in series.values())
        ):
            try:
                prior = _year(session, feed, through.year - 1, through)
            except (ValueError, OSError) as exc:
                delay = getattr(exc, "retry_after", 0)
                if any(series.values()):
                    failed.append("history")
            else:
                for code, old in prior.items():
                    series[code].update(old)
        for code, points in series.items():
            dates = sorted(points)[-HISTORY:]
            if not dates:
                failed.append(code)
                continue
            day = dates[-1]
            value, observed = points[day]
            items[code] = {
                "date": day.isoformat(),
                "value": value,
                "observed": observed,
                "url": f"{BASE}/pages/xml?data={feed}&field_tdr_date_value={day.year}",
                "rows": [[d.isoformat(), points[d][0]] for d in dates],
            }
    if not items:
        raise Unavailable(delay)
    result = {"date": max(item["date"] for item in items.values()), "items": items}
    if failed:
        result.update(failed=sorted(set(failed)), retryAfter=delay)
    return result
