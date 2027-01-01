"""Watch official US release times while the desktop client is open.

Schedule timestamps are UTC seconds. Release time and FRED observation date
are deliberately separate; an HTTP success alone is never a release signal.
"""

import datetime as dt
import math
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo

import economy

ET = ZoneInfo("America/New_York")
BLS = "https://www.bls.gov/schedule/"
BEA = "https://www.bea.gov/news/schedule"
H15 = "https://www.federalreserve.gov/releases/h15/"
GROUPS = {
    10: ("消费者价格指数", ["CPIAUCSL", "CPILFESL"]),
    50: ("非农就业 · 失业率", ["PAYEMS", "UNRATE"]),
    53: ("实际 GDP", [economy.GDP, "GDP"]),
    54: ("PCE 物价", ["PCEPI", "PCEPILFE"]),
    46: ("PPI 最终需求", ["PPIFIS"]),
    9: ("零售销售", ["RSAFS"]),
    0: ("FOMC 利率决议", ["DFEDTARU", "DFEDTARL"]),
    180: ("初请失业金人数", ["ICSA"]),
    18: ("美债收益率 · H.15", economy.TERMS),
}
CODES = list(economy.CAT)
# Fallback for blocked BLS clients or dates not yet entered in FRED.
# https://www.bls.gov/schedule/2027/home.htm
# https://www.bea.gov/news/schedule/next-year
SCHEDULE_2027 = {
    10: [13, 11, 10, 13, 12, 10, 14, 11, 14, 14, 10, 10],
    50: [8, 5, 5, 2, 7, 4, 2, 6, 3, 8, 5, 3],
    53: [28, 25, 31, 29, 27, 25, 29, 25, 30, 28, 24, 22],
}


def event(group, day, source, url, clock=None, stage=""):
    hour, minute = clock or (
        (16, 15) if group == 18 else (14, 0) if group == 0 else (8, 30)
    )
    instant = dt.datetime.combine(day, dt.time(hour, minute), ET)
    name, codes = GROUPS[group]
    target = ""
    if group in (50, 10, 54, 46, 9):
        target = (day.replace(day=1) - dt.timedelta(days=1)).replace(day=1).isoformat()
    if group == 180:
        target = str(day - dt.timedelta(days=(day.weekday() - 5) % 7 or 7))
    if group == 0:
        target = economy.day(str(day), 1)
    if group == 53:
        prev = day.replace(day=1, month=((day.month - 1) // 3) * 3 + 1) - dt.timedelta(
            days=1
        )
        target = prev.replace(month=prev.month - 2, day=1).isoformat()
    return dict(
        group=group,
        at=int(instant.timestamp()),
        label=name + stage,
        codes=codes,
        source=source,
        url=url,
        target=target,
    )


def fallback():
    for group, days in SCHEDULE_2027.items():
        for month, day in enumerate(days, 1):
            stage = (
                (" · 初值", " · 二估", " · 三估")[(month - 1) % 3]
                if group == 53
                else ""
            )
            yield event(
                group,
                dt.date(2027, month, day),
                "BEA 排期快照" if group == 53 else "BLS 排期快照",
                BEA if group == 53 else BLS + "2027/home.htm",
                stage=stage,
            )


def parse_ics(text, agency, url):
    unfolded = re.sub(r"\r?\n[ \t]", "", text)
    out = []
    for record in unfolded.split("BEGIN:VEVENT")[1:]:
        record = record.split("END:VEVENT", 1)[0]
        stamp = re.search(r"^DTSTART([^:\n]*):(\d{8}T\d{6})(Z?)\s*$", record, re.M)
        summary = re.search(r"^SUMMARY[^:\n]*:(.+)", record, re.M)
        if not stamp or not summary or "STATUS:CANCELLED" in record:
            continue
        title = summary[1].strip().lower()
        if agency == "BEA" and re.match(r"(gdp\b|gross domestic product\b)", title):
            group = 53
            if "estimate" not in title:
                continue
        elif agency == "BEA" and "personal income and outlays" in title:
            group = 54
        elif agency == "BLS" and "producer price index" in title:
            group = 46
        elif agency == "BLS" and "consumer price index" in title:
            group = 10
        elif (
            agency == "BLS"
            and "employment situation" in title
            and "veterans" not in title
        ):
            group = 50
        else:
            continue
        if stamp[3]:
            zone = dt.UTC
        elif "America/New_York" in stamp[1] or "Eastern" in stamp[1]:
            zone = ET
        else:
            continue
        when = (
            dt.datetime.strptime(stamp[2], "%Y%m%dT%H%M%S")
            .replace(tzinfo=zone)
            .astimezone(ET)
        )
        stage = next(
            (
                s
                for k, s in [
                    ("advance estimate", " · 初值"),
                    ("initial estimate", " · 初值"),
                    ("updated estimate", " · 更新估计"),
                    ("second estimate", " · 二估"),
                    ("third estimate", " · 三估"),
                ]
                if k in title
            ),
            "",
        )
        item = event(group, when.date(), agency, url, (when.hour, when.minute), stage)
        # Rescheduled releases may describe an older quarter or multiple months.
        if group == 53:
            q = re.search(
                r"([1-4])(?:st|nd|rd|th) quarter (?:and year )?(\d{4})", title
            )
            if q:
                item["target"] = dt.date(int(q[2]), 3 * int(q[1]) - 2, 1).isoformat()
        if group in (54, 10, 50, 46):
            period = re.search(
                r"\b(january|february|march|april|may|june|july|august|september|october|november|december) (\d{4})",
                title,
            )
            if period:
                item["target"] = (
                    dt.datetime.strptime(period[0], "%B %Y").date().isoformat()
                )
        out.append(item)
    return out


_fred_gate = threading.Lock()
_fred_next = 0.0
_fred_paused = 0.0


class FredUnavailable(ValueError):
    """Transport or provider failure. Never retain the request URL."""

    def __init__(self, status_code, retry_after=0):
        super().__init__("FRED unavailable")
        self.status_code = status_code
        self.retry_after = retry_after


def retry_seconds(value):
    """Bound Retry-After, accepting both HTTP dates and delta seconds."""
    try:
        delay = int(value)
    except (TypeError, ValueError, OverflowError):
        try:
            delay = math.ceil(parsedate_to_datetime(value).timestamp() - time.time())
        except (TypeError, ValueError, OverflowError, AttributeError):
            return 0
    return max(0, min(3600, delay))


def fred(session, key, path, **params):
    # The calendar watcher and the archive builder share one process. Bound
    # combined starts, release the lock during network I/O and never log URLs.
    global _fred_next, _fred_paused
    with _fred_gate:
        paused = _fred_paused - time.monotonic()
        if paused > 0:
            raise FredUnavailable(429, math.ceil(paused))
        remaining = _fred_next - time.monotonic()
        if remaining > 0:
            time.sleep(remaining)
        _fred_next = time.monotonic() + 0.65
    r = session.get(
        "https://api.stlouisfed.org/fred/" + path,
        params=dict(file_type="json", api_key=key, **params),
        timeout=(5, 18),
        allow_redirects=False,
    )
    if r.status_code == 429 or 500 <= r.status_code <= 599 or r.status_code == 408:
        retry = retry_seconds(getattr(r, "headers", {}).get("Retry-After"))
        if r.status_code == 429:
            retry = retry or 60
            with _fred_gate:
                _fred_paused = max(_fred_paused, time.monotonic() + retry)
        raise FredUnavailable(r.status_code, retry)
    if r.status_code != 200:
        raise ValueError("FRED unavailable")
    return r.json()


CAL = "release:calendar:v3"
FED = "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"


def fomc(raw, today):
    from bs4 import BeautifulSoup

    out = []
    for panel in BeautifulSoup(raw, "lxml").select(".panel"):
        head = panel.select_one(".panel-heading")
        y = head and re.search(
            r"(\d{4}) FOMC Meetings", " ".join(head.stripped_strings)
        )
        if not y:
            continue
        for row in panel.select(".fomc-meeting"):
            link = row.select_one('a[href*="pressreleases/monetary"]')
            stamp = link and re.search(r"monetary(\d{8})[a-z]\.htm", link["href"])
            try:
                mo = (
                    row.select_one(".fomc-meeting__month")
                    .get_text(strip=True)
                    .split("/")[-1][:3]
                )
                day = re.findall(
                    r"\d+", row.select_one(".fomc-meeting__date").get_text()
                )[-1]
                d = dt.datetime.strptime(y[1] + mo + day, "%Y%b%d").date()
                if d < today and not stamp:
                    continue
                if stamp and d != dt.date.fromisoformat(stamp[1]):
                    continue
            except (AttributeError, ValueError, IndexError):
                continue
            url = (
                "https://www.federalreserve.gov/newsevents/pressreleases/monetary"
                + stamp[1]
                + "a.htm"
                if stamp
                else FED
            )
            item = event(0, d, "Fed 日历 · 常规时刻", url)
            item["target"] = economy.day(str(d), 1)
            out.append(item)
    return out


def sync_calendar(e, key):
    import requests

    today = dt.datetime.now(ET).date()
    start = today - dt.timedelta(days=1096)
    end = today + dt.timedelta(days=95)

    def retrieve(source):
        try:
            with requests.Session() as session:
                if isinstance(source, int):
                    result = fred(
                        session,
                        key,
                        "release/dates",
                        release_id=source,
                        realtime_start=(
                            today - dt.timedelta(days=7) if source == 18 else start
                        ).isoformat(),
                        realtime_end=end.isoformat(),
                        include_release_dates_with_no_data="true",
                    )
                    return [
                        event(
                            source,
                            dt.date.fromisoformat(r["date"]),
                            "Fed · FRED" if source == 18 else "FRED 日历 · 常规时刻",
                            H15
                            if source == 18
                            else "https://fred.stlouisfed.org/releases/calendar?rid="
                            + str(source),
                        )
                        for r in result["release_dates"]
                    ]
                if source == "Fed":
                    r = session.get(FED, timeout=(5, 18))
                    r.raise_for_status()
                    return fomc(r.content, today)
                url = (
                    BEA + "/ics/online-calendar-subscription.ics"
                    if source == "BEA"
                    else BLS + "news_release/bls.ics"
                )
                r = session.get(url, timeout=(5, 18), allow_redirects=False)
                if r.status_code == 200:
                    return parse_ics(r.text, source, BEA if source == "BEA" else BLS)
        except Exception:
            # Never log API URLs, which can contain the FRED key.
            pass
        return []

    with ThreadPoolExecutor(max_workers=3) as pool:
        batches = list(
            pool.map(retrieve, [18, 10, 50, 53, 54, 9, 46, 180, "Fed", "BEA", "BLS"])
        )
    _, old = e.cached(CAL)
    # For monthly releases prefer the agency time over the standard FRED-day time.
    events = merge(
        [list(fallback()), (old or {}).get("events", []), *batches], start, end
    )
    e.store(CAL, dict(events=events, live=any(batches)))


def merge(batches, start, end):
    chosen = {}
    for batch in batches:
        for item in batch:
            d = dt.datetime.fromtimestamp(item["at"], ET).date()
            if not start <= d <= end:
                continue
            idx = (item["group"], str(d))
            for k in list(chosen):
                if (
                    k[0] == idx[0]
                    and k[1][:7] == str(d)[:7]
                    and "快照" in chosen[k]["source"]
                    and "快照" not in item["source"]
                ):
                    del chosen[k]
            if (
                idx in chosen
                and chosen[idx]["source"] in ("BLS", "BEA")
                and "FRED" in item["source"]
            ):
                continue
            chosen[idx] = item
    return sorted(chosen.values(), key=lambda ev: ev["at"])


def cadence(age):
    if age < 0 or age >= 86400:
        return None
    if age < 300:
        return 15
    if age < 7200:
        return 60
    return 900


def confirmed(item, d):
    if not d or not d.get("rows"):
        return False
    latest = d["rows"][-1][0]
    if item["target"] and latest < item["target"]:
        return False
    try:
        posted = dt.datetime.fromisoformat(d["updated"])
        if posted.tzinfo is None:
            return False
        return posted.timestamp() >= item["at"]
    except (TypeError, ValueError, KeyError):
        return False


def update(e, key, code, release=None):
    import requests

    if code == "ISM_PMI":
        return economy.pmi(e)
    with requests.Session() as session:
        info = fred(session, key, "series", series_id=code)["seriess"][0]
        end = economy.today()
        prior = economy.current_series(e.cached("fred:" + code)[1], end=str(end))
        # The publication timestamp can stay unchanged when a previously
        # announced rate finally becomes effective on the next business day.
        expected = min(str(end), info.get("observation_end") or "")
        if (
            prior
            and "seasonal" in prior
            and prior["updated"] == info["last_updated"]
            and prior["rows"][-1][0] >= expected
        ):
            # If the metadata endpoint advanced before the observation store,
            # keep checking observations until the expected period is present.
            if (
                not release
                or not release["target"]
                or prior["rows"][-1][0] >= release["target"]
            ):
                return prior
            if dt.datetime.fromisoformat(info["last_updated"]).timestamp() < release["at"]:
                return prior
        start = end - dt.timedelta(days=3653)
        result = fred(
            session,
            key,
            "series/observations",
            series_id=code,
            observation_start=start.isoformat(),
            observation_end=str(end),
        )
        rows = [
            [x["date"], float(x["value"])]
            for x in result["observations"]
            if x["date"] <= str(end) and x["value"] != "." and math.isfinite(float(x["value"]))
        ]
        if not rows or result["count"] > len(result["observations"]):
            raise ValueError("incomplete series")
        if release and release["target"] and rows[-1][0] < release["target"]:
            # Different FRED endpoints may propagate updates at different times.
            if prior:
                return prior
        if prior and rows[-1][0] < prior["rows"][-1][0]:
            raise ValueError("older snapshot")
        d = dict(
            code=code,
            title=info["title"],
            units={
                "EXHE2C1Q8NP": "Net percent (Federal Reserve SCOOS, Exhibit 2)",
                "IGREA": "Percent deviation from trend (Dallas Fed)",
            }.get(code, info["units"]),
            frequency=info["frequency"],
            seasonal=info.get("seasonal_adjustment", ""),
            updated=info["last_updated"],
            rows=rows,
        )
        e.store("fred:" + code, d)
        return d


def series_cache(e):
    keys = [prefix + k for k in CODES for prefix in ("fred:", "release:check:")]
    if hasattr(e, "cached_many"):
        return e.cached_many(keys)
    return {k: e.cached(k) for k in keys}


def board(p, e):
    now = int(time.time())
    import expectations

    consensusAt, consensus = e.cached(expectations.STORE)
    ts, calendar = e.cached(CAL)
    if not calendar:
        ts, calendar = e.cached("release:calendar:v2")
    if not calendar:
        ts, calendar = e.cached("release:calendar")
    beat, status = e.cached("release:heartbeat")
    import macro_archive

    snapshots = {}
    full = {}
    cached = series_cache(e)
    end = str(dt.datetime.fromtimestamp(now, ET).date())
    for code in CODES:
        fetched, s = cached.get("fred:" + code, (0, None))
        s = economy.current_series(s, end=end, now=now)
        if s:
            full[code] = s
            snapshots[code] = dict(
                s,
                fetched=fetched,
                rows=s["rows"][-40:],
                failed=cached.get("release:check:" + code, (0, None))[1] is False,
            )
    events = []
    source = (calendar or {}).get("events") or list(fallback())
    for event_data in expectations.schedule(source, consensus or {}, now):
        age = now - event_data["at"]
        if age > 86400:
            continue
        hits = [
            k
            for k in event_data["codes"]
            if age >= 0 and confirmed(event_data, full.get(k))
        ]
        events.append(dict(event_data, hits=hits))
    return dict(
        snapshots=snapshots,
        catalog=economy.CAT,
        climate=macro_archive.latest(e),
        macroProgress=macro_archive.progress(e),
        events=sorted(events, key=lambda ev: ev["at"]),
        calendarAt=ts,
        pollAt=max(e.cached("release:polls")[0], consensusAt),
        live=bool(calendar and calendar.get("live")),
        status=status if now - beat < 90 else "等待服务",
        beat=beat,
    )


def monitor(e):
    """One watcher per client; kick off independent requests at deadline, no blocking board UI."""
    import expectations
    import macro_archive

    lock = threading.Lock()
    running = set()

    def job(code, fn):
        def work():
            try:
                fn()
                e.store("release:check:" + code, True)
            except Exception:
                # Only expose a boolean; third party errors may contain a key.
                e.store("release:check:" + code, False)
            finally:
                with lock:
                    running.discard(code)

        with lock:
            if code in running or (len(running) >= 4 and code not in active):
                return
            running.add(code)
        threading.Thread(target=work, daemon=True).start()

    key = ""
    key_at = 0
    while True:
        try:
            now = int(time.time())
            if now - key_at >= 3600 or not key:
                m = re.search(r"\b[a-fA-F0-9]{32}\b", e.keytext("FRED-API-Key"))
                if not m:
                    raise ValueError("key")
                key = m.group()
                key_at = now
            active = {}
            status = macro_archive.progress(e) or {}
            paused = status.get("outage") and status.get("retryAt", 0) > now
            ts, calendar = e.cached(CAL)
            if not paused and now - ts >= (21600 if calendar and calendar.get("live") else 1800):
                job("calendar", lambda credential=key: sync_calendar(e, credential))
            if (
                calendar
                and now - e.cached("release:polls")[0] >= 3600
                and now - e.cached("release:check:polls")[0] >= 600
            ):
                from macro_events import capture

                job("polls", lambda events=calendar["events"]: capture(e, events))
            if expectations.due(e, now):
                job("expectations", lambda: expectations.sync(e))
            events = expectations.schedule(
                (calendar or {}).get("events") or list(fallback()),
                e.cached(expectations.STORE)[1] or {},
                now,
            )
            active = {}
            soon = min(
                (ev["at"] - now for ev in events if ev["at"] > now), default=3600
            )
            for ev in events:
                period = cadence(now - ev["at"])
                if period:
                    for code in ev["codes"]:
                        active[code] = (period, ev)
            pending = failed = 0
            sleep = 15
            cached = series_cache(e)
            end = str(dt.datetime.fromtimestamp(now, ET).date())
            for code in CODES:
                if paused and code != "ISM_PMI":
                    continue
                fetched, d = cached.get("fred:" + code, (0, None))
                if code in active:
                    d = economy.current_series(d, now=now, end=end)
                last, ok = cached.get("release:check:" + code, (0, None))
                if ok is False:
                    failed += 1
                interval = 21600 if ok is not False else (300 if d else 60)
                if code in active:
                    freq, ev = active[code]
                    if not confirmed(ev, d):
                        pending += 1
                        interval = freq
                        if freq <= 60:
                            sleep = 3
                        if last < ev["at"]:
                            last = 0
                elif fetched > last:
                    last = fetched
                if now - last >= interval:
                    due = active.get(code, (0, None))[1]
                    job(
                        code,
                        lambda k=code, event=due, credential=key: update(
                            e, credential, k, event
                        ),
                    )
            msg = "FRED 暂停 · 将自动重试" if paused else "等待新值" if pending else "监测中"
            if failed:
                msg += f" · {failed} 项重试"
            e.store("release:heartbeat", msg)
            time.sleep(max(0.1, min(now + soon - time.time(), sleep)))
        except Exception:
            e.store("release:heartbeat", "检查 FRED 配置")
            time.sleep(60)
