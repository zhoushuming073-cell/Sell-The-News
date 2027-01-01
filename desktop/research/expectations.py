"""Pre-release consensus ledger and independent calendar fallbacks.
Only public event fields are retained. Credentials never enter URLs, SQLite or IPC.
"""

import datetime as dt
import math
import re
import time
from urllib.parse import urlsplit

import economy
import releases as r

AV = "Algovex"
HE = "Helious"
STORE = "macro:expectations:v1"
INFO = {AV: "https://algovex.ai/economic-calendar/", HE: "https://helious.io/calendar"}
INDICATORS = {
    "us-nonfarm-payrolls": 50,
    "us-cpi-mom": 10,
    "us-gdp-qoq-ann": 53,
    "us-pce-mom": 54,
    "us-ppi-mom": 46,
    "us-retail-sales-mom": 9,
    "us-fed-rate-decision": 0,
    "us-initial-claims": 180,
}
BACKUP = {
    "Nonfarm Payrolls": 50,
    "Initial Jobless Claims": 180,
    "CPI (MoM)": 10,
    "PPI (MoM)": 46,
    "PCE Price Index (MoM)": 54,
    "Retail Sales (MoM)": 9,
    "Fed Interest Rate Decision": 0,
    "FOMC Meeting — DECISION": 0,
}


def token(e):
    for p in sorted(e.KEYS.glob("*")):
        if "algovex" not in p.stem.lower() or p.suffix.lower() not in (".rtf", ".txt"):
            continue
        raw = e.keytext(p.stem) if p.suffix.lower() == ".rtf" else p.read_text()
        m = re.search(r"\bavx_[a-zA-Z0-9_-]{10,}", raw)
        if m:
            return m[0]
    return None


def pull(e, name):
    import requests

    today = economy.today()
    if name == AV:
        key = token(e)
        if not key:
            return "未配置", None, None
        url = "https://algovex.ai/api/macro/v1/calendar/"
        params = dict(
            country="US",
            start=str(today - dt.timedelta(days=87)),
            end=str(today + dt.timedelta(days=34)),
        )
        headers = {"Authorization": "Bearer " + key}
    else:
        url = "https://api.helious.io/v1/calendar"
        params = dict(
            days_back=0, days_ahead=35, country="US", limit=1000, detail="full"
        )
        headers = {}
    res = requests.get(
        url, params=params, headers=headers, timeout=(6, 20), allow_redirects=False
    )
    if res.status_code != 200:
        return "HTTP " + str(res.status_code), None, None
    d = res.json()
    if name == AV:
        rows = d["data"]
        remaining = res.headers.get("X-RateLimit-Remaining-Day")
    else:
        rows = d["data"]["events"]
        remaining = d["meta"].get("credits_left")
    if not isinstance(rows, list) or not rows:
        raise ValueError("empty calendar")
    return "正常", rows, int(remaining) if remaining is not None else None


def normalize(name, x, now):
    if x.get("country") != "US":
        return
    if name == AV:
        group = INDICATORS.get(x.get("indicator"))
        if group is None or x.get("status") not in ("scheduled", "released"):
            return
        if x.get("unit") != ("K" if group in (50, 180) else "%"):
            return
        at = x["scheduled_at"]
        period = x.get("reference_period")
        initial = x.get("kind") == "initial"
        if not initial and group != 53:
            return
        # 'forecast' is Algovex's own model, NOT the survey.
        value = x.get("consensus")
        provider = x.get("consensus_source")
        if not provider or not isinstance(provider, str):
            value = None
        if value is not None and (
            type(value) not in (float, int) or not math.isfinite(value)
        ):
            value = None
        source_url = x.get("consensus_url") or ""
        parts = urlsplit(source_url)
        url = (
            source_url
            if parts.scheme == "https" and parts.hostname and not parts.username
            else INFO[name]
        )
        published = x["status"] == "released"
    else:
        title = x["title"]
        group = BACKUP.get(title)
        unnamed = re.fullmatch(
            r"(CPI|PPI|Retail Sales|PCE Price Index) \(([A-Z][a-z]{2})\)", title
        )
        if unnamed:
            group = BACKUP[unnamed[1] + " (MoM)"]
        if re.fullmatch(r"GDP Q[1-4] Advance Estimate", title):
            group = 53
        if (
            group is None
            or x.get("status") != "due"
            or x.get("currency") not in ("USD", None)
        ):
            return
        at = x["datetime_utc"]
        period = x.get("period")
        initial = True
        provider = "Helious"
        url = INFO[name]
        published = False
        raw = str(x.get("forecast", "")).strip()
        unit = "K" if group in (50, 180) else "%"
        m = re.fullmatch(r"([-+]?\d+(?:\.\d+)?)(K|%)?", raw)
        value = (
            float(m[1])
            if m and (m[2] or x.get("unit") or x.get("scale")) == unit
            else None
        )
        if unnamed or value is not None and not math.isfinite(value):
            value = None
    when = dt.datetime.fromisoformat(at)
    if not when.tzinfo:
        return
    et = when.astimezone(r.ET)
    stamp = int(et.timestamp())
    if stamp != et.timestamp() or et.second or et.weekday() > 4:
        return
    if published:
        if stamp > now or not period or x.get("actual") is None:
            return
    elif stamp <= now or x.get("actual") is not None:
        return
    # Only supplement missing dates at the expected release clock.
    if (et.hour, et.minute) != ((14, 0) if group == 0 else (8, 30)):
        return
    stage = " · 初值" if group == 53 and initial else ""
    ev = r.event(group, et.date(), name + " · 备用排期", INFO[name], stage=stage)
    ref = ev["target"] if group else str(et.date())
    if name == HE:
        if unnamed and unnamed[2] != dt.date.fromisoformat(ref).strftime("%b"):
            return
        if group == 53 and not title.startswith(
            "GDP Q" + str((dt.date.fromisoformat(ref).month + 2) // 3)
        ):
            return
    reported = period
    if period:
        if len(period) == 7:
            period += "-01"
        if group == 180 and name == HE and period == economy.day(ref, -1):
            # Helious labels the prior Friday. Do not present as the official Saturday period.
            period = ref
        if period != ref:
            return
    if group == 53 and not initial and not period:
        return
    return dict(
        event=ev,
        reportedPeriod=reported,
        initial=initial,
        archive=published,
        provider=(provider or "")[:90],
        value=value,
        url=url,
    )


def identity(ev):
    return f"{ev['group']}/{ev['at']}/{ev['target']}"


def ingest(state, name, rows, now):
    snapshots = state.setdefault("snapshots", {})
    extra = {}
    count = 0
    for row in rows:
        try:
            rec = normalize(name, row, now)
        except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
            continue
        if not rec:
            continue
        ev = rec["event"]
        key = identity(ev)
        if not rec["archive"]:
            extra[key] = ev
        if rec["value"] is None:
            continue
        count += 1
        trail = snapshots.setdefault(key, [])
        same = [
            x for x in trail if x["vendor"] == name and x["archive"] == rec["archive"]
        ]
        if same and (
            rec["archive"]
            or (
                same[-1]["value"] == rec["value"]
                and same[-1]["provider"] == rec["provider"]
            )
        ):
            if not rec["archive"]:
                same[-1].update(checked=now, reportedPeriod=rec["reportedPeriod"])
            continue
        # Save the archive separately, never reclassify it as an advance snapshot.
        trail.append(
            dict(
                vendor=name,
                reportedPeriod=rec["reportedPeriod"],
                source=name + (" · 历史调查" if rec["archive"] else " · 公布前快照"),
                provider=rec["provider"],
                url=rec["url"],
                value=rec["value"],
                initial=rec["initial"],
                at=None if rec["archive"] else now,
                checked=now,
                archive=rec["archive"],
            )
        )
    for old in state.setdefault("extra", {}).get(name, []):
        if now - 86400 <= old["at"] <= now:
            extra[identity(old)] = old
    state["extra"][name] = list(extra.values())
    return count


def sync(e):
    _, state = e.cached(STORE)
    state = state or {}
    feeds = state.setdefault("feeds", {})
    for name in [AV, HE]:
        now = int(time.time())
        info = feeds.setdefault(name, {})
        if info.get("next", 0) > now:
            if info.get("status") == "检查中" and now - info.get("attempt", 0) > 120:
                info["status"] = "上次请求中断"
                e.store(STORE, state)
            continue
        # Space attempts across restarts, independent of UI clicks and of other feeds.
        interval = 5400 if name == AV else 86400
        info.update(attempt=now, next=now + interval, status="检查中")
        e.store(STORE, state)
        try:
            status, rows, left = pull(e, name)
            now = int(time.time())
            if rows:
                count = ingest(state, name, rows, now)
                info.update(success=now, count=count, left=left)
            if status == "HTTP 429" or left == 0:
                utc = dt.datetime.fromtimestamp(now, dt.UTC)
                reset = (
                    (utc.date() + dt.timedelta(days=1))
                    if name == AV
                    else dt.date.fromisoformat(economy.shift(str(utc.date()), 1))
                )
                info["next"] = max(
                    info["next"],
                    int(dt.datetime.combine(reset, dt.time(0, 2), dt.UTC).timestamp()),
                )
            info["status"] = status
        except Exception:
            info["status"] = "请求失败"
            if name == AV:
                info["next"] = now + 3600
        e.store(STORE, state)


def due(e, now):
    _, state = e.cached(STORE)
    return any(
        (state or {}).get("feeds", {}).get(k, {}).get("next", 0) <= now
        or (
            (state or {}).get("feeds", {}).get(k, {}).get("status") == "检查中"
            and now - state["feeds"][k]["attempt"] > 120
        )
        for k in (AV, HE)
    )


def schedule(primary, state, now):
    result = list(primary)
    for name in [AV, HE]:
        for ev in state.get("extra", {}).get(name, []):
            if ev["at"] < now - 86400:
                continue
            if any(
                a["group"] == ev["group"]
                and (a["target"] == ev["target"] or abs(a["at"] - ev["at"]) < 86400)
                for a in result
            ):
                continue
            result.append(ev)
    return sorted(result, key=lambda x: x["at"])


def choices(ev, state, now):
    usable = []
    for item in state.get("snapshots", {}).get(identity(ev), []):
        if item["archive"]:
            if ev["at"] > now or item["checked"] < ev["at"]:
                continue
        elif not item["at"] <= now or item["at"] >= ev["at"]:
            continue
        if ev["group"] == 53 and item["initial"] != ("初值" in ev["label"]):
            continue
        usable.append(item)
    failed = state.get("feeds", {}).get(AV, {}).get("status", "正常") not in (
        "正常",
        "检查中",
    )

    def rank(x):
        if failed and not x["archive"]:
            return (False, -x["checked"], x["vendor"] != AV)
        return (x["archive"], x["vendor"] != AV, -x["checked"])

    return sorted(usable, key=rank)
