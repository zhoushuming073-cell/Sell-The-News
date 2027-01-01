"""Event ledger. A survey must refer to the same event, units and release stage."""

import datetime as dt
import statistics
import time
import re
import economy as m
import releases as r
import markets
import expectations

FEED = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
TITLES = {
    "Non-Farm Employment Change": 50,
    "Unemployment Claims": 180,
    "CPI m/m": 10,
    "PCE Price Index m/m": 54,
    "Advance GDP q/q": 53,
    "Federal Funds Rate": 0,
    "PPI m/m": 46,
    "Retail Sales m/m": 9,
}
# Published advance surveys, transcribed by observation month. Never used in PIT factors.
ARCHIVE = {
    (50, "2026-11-01"): (
        90,
        "https://www.morningstar.com/economy/november-jobs-report-expected-show-slower-steady-hiring",
    ),
    (50, "2026-10-01"): (
        65,
        "https://www.morningstar.com/economy/october-jobs-report-seen-showing-resilient-labor-market",
    ),
    (50, "2026-09-01"): (
        95,
        "https://www.morningstar.com/economy/september-jobs-report-seen-showing-hiring-plateau-after-august-surge",
    ),
    (50, "2026-07-01"): (
        100,
        "https://www.morningstar.com/economy/july-jobs-report-show-moderate-hiring-bounce",
    ),
    (50, "2026-08-01"): (
        65,
        "https://www.morningstar.com/economy/august-jobs-report-seen-showing-modest-bounce-slow-hiring-market",
    ),
    (10, "2026-10-01"): (
        0.24,
        "https://www.morningstar.com/economy/october-cpi-forecasts-show-inflation-softening-december-rate-hike-still-looks-likely",
    ),
    (10, "2026-11-01"): (
        -0.1,
        "https://www.morningstar.com/economy/falling-gas-prices-seen-driving-november-cpi-down-core-inflation-remains-elevated",
    ),
    (54, "2026-09-01"): (
        0.5,
        "https://www.morningstar.com/economy/september-pce-expected-show-rising-inflation",
    ),
}


identity = expectations.identity


def collect(rows, events, now):
    out = {}
    for row in rows:
        g = TITLES.get(row.get("title"))
        if g is None or row.get("country") != "USD":
            continue
        try:
            when = dt.datetime.fromisoformat(row["date"])
            if when.tzinfo is None or when.timestamp() <= now:
                continue
            v = re.fullmatch(
                r"([+-]?\d{1,6}(?:\.\d{1,5})?)" + ("K" if g in (50, 180) else "%"),
                row["forecast"],
            )
            if not v:
                continue
            for ev in events:
                if (
                    ev["group"] == g
                    and ev["at"] == when.timestamp()
                    and (g != 53 or "初值" in ev["label"])
                ):
                    out[identity(ev)] = dict(
                        value=float(v[1]),
                        source="Forex Factory · 公布前快照",
                        at=now,
                        url=FEED,
                    )
        except (TypeError, KeyError, ValueError):
            continue
    return out


def capture(e, events):
    import requests

    res = requests.get(FEED, timeout=(5, 12))
    res.raise_for_status()
    rows = res.json()
    if not isinstance(rows, list) or not rows:
        raise ValueError("calendar unavailable")
    now = int(time.time())
    old = e.cached("release:polls")[1] or {}
    old.update(collect(rows, events, now))
    e.store("release:polls", old)


def measure(ev, idx, latest, now, polls):
    g = ev["group"]
    d = str(dt.datetime.fromtimestamp(ev["at"], r.ET).date())
    before = m.snapshot(idx, min(m.day(d, -1), str(m.today())))
    after = m.snapshot(idx, d) if ev["at"] <= now else {}
    ob = ev["target"]
    method = {180: "level", 0: "level", 53: "level", 50: "change"}.get(g, "pct")

    def calc(table, ob):
        val = m.transform(table, ob, method)
        if g == 180 and val is not None:
            return val / 1000
        return round(val, 1 if method == "pct" else 4) if val is not None else None

    if g == 0:
        # The upper target generally takes effect the following day. Never substitute the old rate.
        after = m.snapshot(idx, ob) if ob <= str(m.today()) else {}
        prior = d
        if d not in before:
            prior = max(before, default=d)
    else:
        if (
            after
            and max(after) > max(before, default="")
            and not (g == 53 and ev["source"] == "BEA")
        ):
            ob = max(after)
        prior = m.day(ob, -7) if g == 180 else m.shift(ob, -3 if g == 53 else -1)
    previous = calc(before, prior)
    actual = calc(after, ob)
    same_quarter = g == 53 and ob in before
    if g not in (0, 53) and ob in before:
        actual = None
    if same_quarter and "初值" in ev["label"]:
        actual = None
    if (
        same_quarter
        and ev["source"] != "BEA"
        and not any(s == d for s, _, _ in idx.get(ob, []))
    ):
        actual = None
    if g == 0 and actual is not None:
        latest = after
    revised = calc(after, prior) if actual is not None else None
    poll = polls.get(identity(ev)) if ob == ev["target"] else None
    if poll and poll["at"] is not None and poll["at"] >= ev["at"]:
        poll = None
    if not poll and (g, ob) in ARCHIVE and actual is not None:
        v, url = ARCHIVE[(g, ob)]
        poll = dict(
            value=v, url=url, source="FactSet / Morningstar · 历史调查", at=None
        )
    error = round(actual - poll["value"], 5) if poll and actual is not None else None
    version = (
        next(
            (
                s
                for s, t, x in idx.get(ob, [])
                if s <= (ob if g == 0 else d) <= t and x is not None
            ),
            None,
        )
        if actual is not None
        else None
    )
    return dict(
        ev,
        ob=ob,
        day=d,
        unit="千人" if g in (50, 180) else "%",
        basis={
            180: "周度 · 季调",
            0: "次日目标上限",
            53: "实际环比年化",
            50: "季调月增",
        }.get(g, "季调环比"),
        previous=previous,
        revised=revised,
        actual=actual,
        latest=calc(latest, ob) if actual is not None else None,
        estimate=calc(before, ob) if same_quarter else None,
        poll=poll,
        error=error,
        version=version,
        z=None,
        n=0,
    )


def scores(rows):
    pool = {}
    for row in rows:
        if row["error"] is None:
            continue
        key = (
            row["group"],
            row["poll"]["source"],
            row["label"] if row["group"] == 53 else "",
        )
        past = pool.setdefault(key, [])
        row["n"] = len(past)
        if len(past) >= 3 and statistics.stdev(past):
            row["z"] = (row["error"] - statistics.mean(past)) / statistics.stdev(past)
        past.append(row["error"])


def events(p, e):
    ts, cal = e.cached(r.CAL)
    if not cal:
        r.sync_calendar(e, m.key(e))
        ts, cal = e.cached(r.CAL)
    now = int(time.time())
    pollTime, polls = e.cached("release:polls")
    state = e.cached(expectations.STORE)[1] or {}
    raw = [
        ev
        for ev in expectations.schedule(cal["events"], state, now)
        if ev["group"] != 18
    ]
    codes = {ev["codes"][0] for ev in raw}

    def get(c):
        stamp = e.cached("alfred:v1:" + c)[0]
        hot = any(ev["codes"][0] == c and now >= ev["at"] > stamp for ev in raw)
        return m.history(e, c, hot or p.get("refresh"))

    histories = m.parallel(e, codes, get)
    indices = {c: m.indexed((h or {}).get("rows", [])) for c, h in histories.items()}
    latest = {c: m.snapshot(idx, str(m.today())) for c, idx in indices.items()}
    bars = markets.prices(p)
    rows = []
    for ev in raw:
        c = ev["codes"][0]
        items = expectations.choices(ev, state, now)
        key = identity(ev)
        preferred = (
            next((x for x in items if not x["archive"]), None)
            or (polls or {}).get(key)
            or next(iter(items), None)
        )
        row = measure(ev, indices[c], latest[c], now, {key: preferred})
        row["trail"] = items if row["ob"] == ev["target"] else []
        if (
            histories[c]
            and histories[c].get("stale")
            and histories[c]["fetched"] < ev["at"]
        ):
            row.update(actual=None, revised=None, error=None, latest=None, version=None)
        row["returns"] = markets.reaction(bars, row["day"]) if row["at"] <= now else {}
        rows.append(row)
    scores(rows)
    return dict(
        rows=rows,
        calendarAt=ts,
        pollTime=pollTime,
        feeds=state.get("feeds", {}),
        assets=markets.ASSETS,
        market=bars["meta"],
        sources={
            k: dict(fetched=h["fetched"], stale=bool(h.get("stale"))) if h else None
            for k, h in histories.items()
        },
    )
