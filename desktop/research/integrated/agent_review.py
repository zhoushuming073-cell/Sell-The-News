"""Forward-only research ledger. No brokerage operations or synthetic returns."""

import datetime as dt
import json
import math
from bisect import bisect_left
from statistics import mean

import agent_factors as af
from common import NY, encode, stamp

DAYS = {"short": 5, "medium": 21, "long": 126}
# A research scaling convention, not a return forecast.
SCALE = {"short": 0.05, "medium": 0.10, "long": 0.20}
MINIMUM = 5
VERSION = "1.1"


def setup(s):
    s.db.executescript("""
    CREATE TABLE IF NOT EXISTS agent_call(
      symbol TEXT, horizon TEXT, entry TEXT, issued TEXT NOT NULL, snap INTEGER NOT NULL REFERENCES agent_snap(id),
      body TEXT NOT NULL, PRIMARY KEY(symbol,horizon,entry));
    CREATE TABLE IF NOT EXISTS agent_outcome(
      symbol TEXT, horizon TEXT, entry TEXT, exit TEXT NOT NULL, settled TEXT NOT NULL, body TEXT NOT NULL,
      PRIMARY KEY(symbol,horizon,entry),
      FOREIGN KEY(symbol,horizon,entry) REFERENCES agent_call(symbol,horizon,entry));
    CREATE INDEX IF NOT EXISTS agent_review_time ON agent_outcome(symbol, horizon, settled);
    """)


def calendar(files):
    days = set(files.get("sessions", []))
    if files.get("calendar"):
        import duckdb

        with duckdb.connect(
            config={
                "threads": 2,
                "autoload_known_extensions": False,
                "autoinstall_known_extensions": False,
            }
        ) as c:
            days.update(
                str(r[0])
                for r in c.execute(
                    "SELECT DISTINCT trade_date::DATE FROM read_parquet(?) WHERE trade_date IS NOT NULL",
                    [files["calendar"]],
                ).fetchall()
            )
    return sorted(days)


def next_open(days, at):
    local = dt.datetime.fromisoformat(at).astimezone(NY)
    first = local.date() + dt.timedelta(days=int(local.time() >= dt.time(9, 30)))
    i = bisect_left(days, str(first))
    if i >= len(days) or (dt.date.fromisoformat(days[i]) - first).days > 4:
        return None
    return days[i]


def maturity(days, entry, horizon):
    i = bisect_left(days, entry)
    j = i + (horizon if isinstance(horizon, int) else DAYS[horizon]) - 1
    if j >= len(days) or days[i] != entry:
        return None
    # Never bridge a gap between stale and refreshed calendar partitions.
    if any(
        (dt.date.fromisoformat(b) - dt.date.fromisoformat(a)).days > 5
        for a, b in zip(days[i:j], days[i + 1 : j + 1])
    ):
        return None
    return days[j]


def lock(s, x, entry, issued):
    if not entry or not x or not x.get("day") or "行情待更新" in x["flags"]:
        return
    if not x["at"] <= issued < stamp(entry + "T09:30") or x["day"] >= entry:
        return
    for h in DAYS:
        score = x["ratings"][h]
        base = x["baseline"][h]["value"]
        if score["value"] is None or base is None:
            continue
        weights = x["weights"][h]
        signals = {
            k: round(af.clip(v["score"]) * af.confidence(k, v, x["at"]), 6)
            for k, v in x["factors"].items()
            if k in score["parts"]
        }
        info = {
            "value": score["value"],
            "base": base,
            "coverage": score["coverage"],
            "signals": signals,
            "weights": weights,
            "version": VERSION,
            "adaptive": weights != af.WEIGHTS[h],
        }
        s.db.execute(
            """INSERT INTO agent_call VALUES(?,?,?,?,?,?)
          ON CONFLICT(symbol,horizon,entry) DO NOTHING""",
            (x["symbol"], h, entry, issued, x["id"], encode(info)),
        )


def result(bars, sym, entry, end, at):
    values = {}
    seen = []
    for key in (sym, "SPY"):
        data = bars.get(key, {})
        if entry not in data or end not in data:
            return None
        first, last = data[entry], data[end]
        if max(first[3], last[3], stamp(end + "T16:00")) > at:
            return None
        price, close = first[4], last[1]
        if not all(math.isfinite(p) and p > 0 for p in (price, close)):
            return None
        values[key] = {"open": price, "close": close, "return": close / price - 1}
        seen.extend([first[3], last[3]])
    return {
        "actual": values[sym]["return"],
        "spy": values["SPY"]["return"],
        "available": max(seen),
        "prices": values,
    }


def settle(s, prices, days, at):
    pending = s.db.execute("""SELECT c.symbol,c.horizon,c.entry,c.issued FROM agent_call c
        LEFT JOIN agent_outcome o USING(symbol,horizon,entry) WHERE o.entry IS NULL""").fetchall()
    bars = {k: {r[0]: r for r in rows} for k, rows in prices.items()}
    for sym, h, entry, issued in pending:
        end = maturity(days, entry, h)
        if not end or issued >= stamp(entry + "T09:30") or stamp(end + "T16:00") > at:
            continue
        record = result(bars, sym, entry, end, at)
        if record:
            s.db.execute(
                "INSERT INTO agent_outcome VALUES(?,?,?,?,?,?)",
                (sym, h, entry, end, at, encode(record)),
            )


def ledger(s, sym, h, at):
    rows = s.db.execute(
        """SELECT c.entry,c.issued,c.snap,c.body,o.exit,o.settled,o.body
         FROM agent_call c LEFT JOIN agent_outcome o ON
         c.symbol=o.symbol AND c.horizon=o.horizon AND c.entry=o.entry AND o.settled<=?
         WHERE c.symbol=? AND c.horizon=? AND c.issued<=? ORDER BY c.entry""",
        (at, sym, h, at),
    )
    return [
        dict(
            entry=r[0],
            issued=r[1],
            snap=r[2],
            **json.loads(r[3]),
            end=r[4],
            settled=r[5],
            outcome=json.loads(r[6]) if r[6] else None,
        )
        for r in rows
    ]


def train(rows, h):
    """Only one return interval can vote for any given market session.
    Shrink error advantages toward zero, center over eligible factors only."""
    previous = ""
    samples = []
    for r in rows:
        if not r["outcome"] or r["entry"] <= previous:
            continue
        previous = r["end"]
        samples.append(r)
    observations = {k: [] for k in af.NAMES}
    for age, r in enumerate(reversed(samples[-60:])):
        target = af.clip(r["outcome"]["actual"] / SCALE[h])
        losses = {k: (v - target) ** 2 for k, v in r["signals"].items()}
        if len(losses) < 2:
            continue
        average = mean(losses.values())
        for k, v in losses.items():
            observations[k].append((2 ** (-age / 12), average - v, v))
    stats = {}
    eligible = {}
    for k, vals in observations.items():
        total = sum(v[0] for v in vals)
        edge = sum(w * gain for w, gain, _ in vals) / (total + 8)
        stats[k] = {
            "n": len(vals),
            "loss": round(sum(w * l for w, _, l in vals) / total, 5) if total else None,
            "edge": round(edge, 5) if total else None,
        }
        if len(vals) >= MINIMUM and total >= 3:
            eligible[k] = af.clip(edge)
    base = dict(zip(af.NAMES, af.WEIGHTS[h]))
    weights = base.copy()
    if len(eligible) >= 2:
        center = sum(base[k] * v for k, v in eligible.items()) / sum(
            base[k] for k in eligible
        )
        for k, v in eligible.items():
            weights[k] = round(base[k] * (1 + 0.125 * (v - center)), 4)
        largest = max(eligible, key=base.get)
        weights[largest] = round(weights[largest] + 100 - sum(weights.values()), 4)
    return {
        "weights": list(weights.values()),
        "stats": stats,
        "windows": len(samples),
        "used": [r["entry"] for r in samples[-60:]],
    }


def metrics(rows, h):
    done = [r for r in rows if r["outcome"]]
    pair = [r for r in done if r["adaptive"]]

    def measure(key, subset):
        hits = [
            (r[key] - 50) * r["outcome"]["actual"] > 0
            for r in subset
            if r[key] != 50 and r["outcome"]["actual"] != 0
        ]
        errors = [
            (af.clip((r[key] - 50) / 20) - af.clip(r["outcome"]["actual"] / SCALE[h]))
            ** 2
            for r in subset
        ]
        return {
            "hit": mean(hits) if hits else None,
            "n": len(hits),
            "loss": mean(errors) if errors else None,
        }

    return {
        "count": len(rows),
        "settled": len(done),
        "paired": len(pair),
        "issued": measure("value", done),
        "fixed": measure("base", done),
        "dynamicLoss": measure("value", pair)["loss"],
        "baseLoss": measure("base", pair)["loss"],
    }


def profile(s, sym, at, enabled):
    weights = {}
    for h in DAYS:
        weights[h] = (
            train(ledger(s, sym, h, at), h)["weights"] if enabled else af.WEIGHTS[h]
        )
    return weights


def view(s, sym, h, at, enabled, days, cut):
    if h not in DAYS:
        raise ValueError("未知复盘周期")
    rows = ledger(s, sym, h, at)
    fit = train(rows, h)
    records = []
    for r in reversed(rows[-100:]):
        r["used"] = r["entry"] in fit["used"]
        if not r["end"]:
            r["end"] = maturity(days, r["entry"], h)
        records.append(r)
    return {
        "symbol": sym,
        "horizon": h,
        "days": DAYS[h],
        "minimum": MINIMUM,
        "next": next_open(days, at),
        "scale": SCALE[h],
        "enabled": enabled,
        "base": af.WEIGHTS[h],
        "current": cut.get("weights", af.WEIGHTS)[h] if cut else af.WEIGHTS[h],
        "fit": fit,
        "summary": metrics(rows, h),
        "records": records,
    }
