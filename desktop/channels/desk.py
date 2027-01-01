"""Read-only day queries, review deck and explicit future reveal."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections import Counter

import numpy as np

from . import personal, point
from . import reviews as rv

POOLS = {"market": "market.sqlite", "fixed": "signals.sqlite"}


def connect(root, pool):
    f = root / POOLS[pool]
    if not f.is_file():
        raise ValueError("信号库准备中，请完成更新后重试")
    db = sqlite3.connect(f.resolve().as_uri() + "?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    db.execute("pragma query_only=ON")
    db.execute("pragma trusted_schema=OFF")
    return db


def catalog(root):
    result = {}
    for k, file in POOLS.items():
        if not (root / file).exists():
            continue
        db = connect(root, k)
        data = {
            r[0]: json.loads(r[1]) for r in db.execute("select key,value from metadata")
        }
        days = [r[0] for r in db.execute("select day from sessions order by day")]
        if days:
            result[k] = {
                "days": days,
                "created": data["created"],
                "revision": data["revision"],
                "source": data["source"],
                "rows": db.execute("select sum(scanned) from sessions").fetchone()[0],
                "quarantined": data.get("quarantined", 0),
                "symbols": data.get("lab_catalog", {}).get("symbols", [])
                if k == "fixed"
                else [],
                "priceAdjustment": data.get("priceAdjustment", "all"),
            }
        db.close()
    return result


def raw(row):
    v0 = (
        [row[k] for k in ("v0_lo0", "v0_lo", "v0_hi0", "v0_hi")]
        if row["v0_lo"] is not None
        else None
    )
    rails = (
        [row[k] for k in ("v18_lo", "v18_mid", "v18_hi", "v18_slope")]
        if row["v18_side"]
        else None
    )
    return {
        "v0": v0,
        "v1": rails,
        "side": row["v0"],
        "quality": row["v0_score"],
        "pos": row["v0_close_pos"],
        "shape": row["v19_shape"],
        "entry": row["v19_entry"],
        "v18": row["v18_quality"] * 100 if rails else None,
        "passed": bool(row["v18_pass"]),
        "s18": bool(row["v18_signal"]),
        "s19": bool(row["v19_signal"]),
        "f18": bool(row["v18_first"]),
        "f19": bool(row["v19_first"]),
        "beta": row["beta"],
        "hit": row["v18_hit"],
        "brief": row["v18_brief"],
        "failed": row["v18_failed"],
    }


def dated(db):
    return (
        db.execute("select 1 from sqlite_master where name='dated_names'").fetchone()
        is not None
    )


def rolling(db):
    return (
        db.execute("select 1 from sqlite_master where name='adjustments'").fetchone()
        is not None
    )


def company_query(db):
    if dated(db):
        return """select a.*,coalesce(n.company,a.symbol) company from signals a
        left join dated_names n on n.symbol=a.symbol and n.known=a.known"""
    return """select a.*,coalesce(n.company,a.symbol) company from signals a
        left join names n on n.asset_id=a.asset_id"""


def day_rows(db, day):
    return db.execute(
        company_query(db) + " where a.day=? order by a.symbol",
        (day,),
    ).fetchall()


def adjustments(weights, rows):
    if not weights:
        return {}
    marked = [r for r in rows if r["profile"]]
    out = {}
    for i in range(0, len(marked), 512):
        chunk = marked[i : i + 512]
        x = np.frombuffer(b"".join(r["profile"] for r in chunk), dtype="<f4").reshape(
            -1, 26
        )
        effects = personal.effects(weights, x)
        for j, r in enumerate(chunk):
            out[r["symbol"]] = {k: float(v[j]) for k, v in effects.items()}
    return out


def done(db, day):
    return {
        r[0]
        for r in db.execute(
            """select h.symbol from heads h join revisions r on r.id=h.id
          where h.day=? and r.doc!='{}'""",
            (day,),
        )
    }


def deck(db, pool, day, rows, latest=False):
    stored = db.execute(
        "select symbols from decks where pool=? and day=?", (pool, day)
    ).fetchone()
    available = {r["symbol"] for r in rows if r["profile"]}
    chosen = [s for s in json.loads(stored[0]) if s in available] if stored else []
    if len(chosen) < min(10, len(available)):
        # Stable selection. No price or model result after T enters this choice.
        candidates = [r for r in rows if r["symbol"] in available]

        def source_key(r):
            return hashlib.sha256((day + "/" + r["symbol"]).encode()).hexdigest()

        # Avoid spoiling a blind card the user has already viewed in another workspace.
        exposed = {
            r[0]
            for r in db.execute(
                "select symbol from heads where day=? and (seen>0 or aided>0 or id>0)",
                (day,),
            )
        }
        candidates.sort(key=lambda r: (r["symbol"] in exposed, source_key(r)))
        graded = sorted(
            (r for r in candidates if r["v0_lo"] is not None),
            key=lambda r: abs(min(r["v19_shape"], r["v19_entry"]) - 70),
        )
        first = [r for r in candidates if r["v18_first"] or r["v19_first"]]
        absent = [r for r in candidates if r["v0"] == "absent"]
        effects = adjustments(rv.active(db), first + absent) if latest else {}

        def score(r):
            adjusted = personal.scores(raw(r), effects.get(r["symbol"], {}))
            return (
                max(
                    adjusted["v18"] if r["v18_first"] else 0,
                    min(adjusted["shape"], adjusted["entry"]) if r["v19_first"] else 0,
                )
                + adjusted["relevance"]
            )

        first.sort(key=lambda r: -score(r))
        if effects:

            def missed(r):
                a = personal.scores(raw(r), effects.get(r["symbol"], {}))
                return a["structure"] + a["timing"] + a["relevance"]

            absent.sort(key=missed, reverse=True)
        for window, quota in [
            (first, 4),
            ([r for r in candidates if r["v18_signal"] != r["v19_signal"]], 2),
            (graded, 2),
            (absent, 1),
            ([r for r in candidates if r["v0"] == "absent"], 1),
            (graded, 10),
            (candidates, 10),
        ]:
            for r in sorted(window, key=lambda r: r["symbol"] in exposed):
                if len(chosen) >= 10 or quota <= 0:
                    break
                if r["symbol"] not in chosen:
                    chosen.append(r["symbol"])
                    quota -= 1
        chosen.sort(key=lambda s: hashlib.sha256((s + day).encode()).hexdigest())
        db.execute(
            "insert or replace into decks values(?,?,?)", (pool, day, rv.encode(chosen))
        )
    return chosen


def previous_session(db, day):
    return db.execute("select max(day) from sessions where day<?", (day,)).fetchone()[0]


def change_of(row, previous):
    """Compare two adjacent confirmed sessions of the same listing only."""
    if previous is None or row["asset_id"] != previous["asset_id"]:
        return None
    old, new = previous["v0"], row["v0"]
    if "insufficient" in (old, new):
        return None
    if old != new:
        if old == "absent":
            return "formed"
        if new == "absent":
            return "lost"
        return "changed"
    return None


def board(db, learn, p):
    day = p["day"]
    session = db.execute("select * from sessions where day=?", (day,)).fetchone()
    if session is None:
        raise ValueError("信号库未覆盖此日期")
    rows = day_rows(db, day)
    saved = done(learn, day)
    picks = []
    if p.get("filter") == "daily":
        picks = deck(
            learn,
            p["pool"],
            day,
            rows,
            day == db.execute("select max(day) from sessions").fetchone()[0],
        )
        return {
            "rows": [{"symbol": s, "done": s in saved} for s in picks],
            "count": len(picks),
            "totals": {},
            "session": dict(session),
            "completed": sum(s in saved for s in picks),
            "size": len(picks),
            "mode": rv.mode(learn),
        }
    watch = set(p.get("watch", []))
    selection = p.get("filter", "all")
    text = p.get("text", "").strip().upper()[:50]
    direction = p.get("direction", "all")
    order = p.get("sort", "rank")
    personal_mode = rv.mode(learn)
    past = {}
    if selection in ("formed", "changed", "lost"):
        past = {
            r["symbol"]: r
            for r in db.execute(
                "select symbol,asset_id,v0 from signals where day=?",
                (previous_session(db, day),),
            )
        }
    selected = []
    counts = Counter()
    for row in rows:
        s = row["symbol"]
        f18, f19, s18, s19 = (
            row["v18_first"],
            row["v19_first"],
            row["v18_signal"],
            row["v19_signal"],
        )
        flags = {
            "first": f18 or f19,
            "active": s18 or s19,
            "follow": (s18 or s19) and not (f18 or f19),
            "consensus": s18 and s19,
            "split": s18 != s19,
            "channel": row["v0_lo"] is not None,
            "v18": s18,
            "v19": s19,
            "strict": s19 and row["v19_shape"] > 80 and row["v19_entry"] > 80,
            "personal": bool(row["profile"]),
            "history": s in saved,
            "watch": s in watch,
            "all": True,
        }
        if change := change_of(row, past.get(s)):
            flags[change] = True
        counts.update(name for name, on in flags.items() if on)
        counts[row["v0"]] += 1
        if not flags.get(selection, False):
            continue
        if direction != "all" and row["v0"] != direction:
            continue
        if text and text not in s and text not in (row["company"] or "").upper():
            continue
        selected.append(row)
    effects = adjustments(rv.active(learn), selected)
    result = []
    for row in selected:
        s = row["symbol"]
        r = raw(row)
        adjusted = personal.scores(r, effects.get(s, {}))
        shift = max(
            abs(adjusted[name])
            for name in ("structure", "timing", "relevance", "risk", "direction")
        )
        if selection == "personal" and shift < 0.05:
            continue
        strength = max(
            (adjusted["v18"] or 0) if r["passed"] else 0,
            min(adjusted["shape"] or 0, adjusted["entry"] or 0),
        )
        result.append(
            {
                "symbol": s,
                "company": row["company"],
                "close": row["close"],
                "side": r["side"],
                "beta": r["beta"],
                "s18": r["s18"],
                "s19": r["s19"],
                "f18": r["f18"],
                "f19": r["f19"],
                "passed": r["passed"],
                "v18": r["v18"] if r["passed"] else None,
                "shape": r["shape"],
                "entry": r["entry"],
                "adjusted": adjusted,
                "effect": shift,
                "previousSide": past[s]["v0"] if s in past else None,
                "rank": strength
                + adjusted["relevance"]
                + (adjusted["structure"] + adjusted["timing"] if not r["v0"] else 0),
                "pos": r["pos"],
                "done": s in saved,
            }
        )

    if selection == "personal":
        counts["personal"] = len(result)

    def sort(r):
        if order == "symbol":
            return r["symbol"]
        if order in ("shape", "entry", "v18"):
            if order == "v18" and not r["passed"]:
                return 1
            a = r["adjusted"][order]
            return -a if a is not None else 1
        if order == "pos":
            return abs(r["pos"]) if r["pos"] is not None else 99999
        if order == "beta":
            return -r["beta"] if r["beta"] is not None else 99999
        if selection == "personal":
            return -r["effect"]
        if selection == "strict":
            return -min(r["shape"], r["entry"])
        return (
            not (r["f18"] or r["f19"]),
            not (r["s18"] and r["s19"]),
            not (r["s18"] or r["s19"]),
            -r["rank"],
        )

    result.sort(key=sort)
    if text:
        result.sort(
            key=lambda r: (r["symbol"] != text, not r["symbol"].startswith(text))
        )
    offset = max(0, min(int(p.get("offset", 0)), max(0, len(result) - 1)))
    return {
        "rows": result[offset : offset + 100],
        "count": len(result),
        "totals": counts,
        "session": dict(session),
        "completed": sum(s in saved for s in picks),
        "size": len(picks),
        "mode": personal_mode,
    }


def read_card(db, s, d):
    row = db.execute(
        company_query(db) + " where a.symbol=? and a.day=?",
        (s, d),
    ).fetchone()
    if not row:
        raise ValueError("当日股票池中没有该证券，可能缺行情或身份未确认")
    cut = (
        db.execute(
            "select max(day) from boundaries where symbol=? and day<=?", (s, d)
        ).fetchone()[0]
        if dated(db)
        else ""
    )
    if rolling(db):
        stop = db.execute(
            "select max(known) from discontinuities where symbol=? and known<=?", (s, d)
        ).fetchone()[0]
        cut = max(cut or "", stop or "")
    bars = [
        dict(b)
        for b in db.execute(
            """select day date,open,high,low,close,volume from prices
        where symbol=? and day<=? and day>=? order by day desc limit 66""",
            (s, d, cut or ""),
        )
    ][::-1]
    if not bars or bars[-1]["date"] != d:
        bars = []
    if bars and rolling(db):
        steps = db.execute(
            "select known,ex,price,volume from adjustments where symbol=? and known<=? and ex>? order by known,ex",
            (s, d, bars[0]["date"]),
        ).fetchall()
        point.basis(bars, steps)
    return row, bars


def after(db, s, day, row):
    bars = []
    cut = (
        db.execute(
            "select min(day) from boundaries where symbol=? and day>?", (s, day)
        ).fetchone()[0]
        if dated(db)
        else None
    )
    if rolling(db):
        stop = db.execute(
            "select min(known) from discontinuities where symbol=? and known>?",
            (s, day),
        ).fetchone()[0]
        if stop:
            cut = min(stop, cut or stop)
    for z in db.execute(
        """select a.day date,p.open,p.high,p.low,p.close,p.volume,g.asset_id
          from sessions a left join prices p on p.symbol=? and p.day=a.day
          left join signals g on g.day=a.day and g.symbol=? where a.day>? order by a.day limit 10""",
        (s, s, day),
    ):
        if z["open"] is None or not z["asset_id"] or (cut and z["date"] >= cut):
            break
        if z["asset_id"] != row["asset_id"] and not (
            "@" in row["asset_id"] and "@" not in z["asset_id"]
        ):
            break
        bar = dict(z)
        bar.pop("asset_id")
        bars.append(bar)
    if bars and rolling(db):
        steps = db.execute(
            "select known,ex,price,volume from adjustments where symbol=? and known<=? and ex>? order by known,ex",
            (s, bars[-1]["date"], day),
        ).fetchall()
        point.basis(bars, steps, False)
    return bars


def outcome(row, bars):
    out = {}
    for key in ("v18", "v19"):
        if key == "v18" and not row["v18_pass"] or key == "v19" and not row["v0_lo"]:
            continue
        hit = closed = broken = recovered = None
        under = 0
        previous = row["close"] < (row["v18_lo"] if key == "v18" else row["v0_lo"])
        if previous:
            broken = row["day"]
        for n, b in enumerate(bars, 1):
            if key == "v18":
                step = np.exp(row["v18_slope"] * n / 39)
                lo = row["v18_lo"] * step
                mid = row["v18_mid"] * step
            else:
                lo = row["v0_lo"] + (row["v0_lo"] - row["v0_lo0"]) * n / 39
                hi = row["v0_hi"] + (row["v0_hi"] - row["v0_hi0"]) * n / 39
                mid = (lo + hi) / 2
            if n == 1:
                out[key] = {"blocked": bool(b["open"] >= mid), "mid": float(mid)}
            if not hit and b["high"] >= mid:
                hit = b["date"]
            if not closed and b["close"] >= mid:
                closed = b["date"]
            if b["close"] < lo:
                if not broken:
                    broken = b["date"]
                under += 1
            else:
                if broken and not recovered:
                    recovered = b["date"]
                under = 0
        if bars:
            out[key].update(
                hit=hit,
                closed=closed,
                broken=broken,
                recovered=recovered,
                failed=(under >= 3 if len(bars) == 10 else None),
            )
    return out


def legacy_details(learn, s, d, bars, pool):
    """Recover intentional annotations only as read-only context, never as implied votes."""
    rows = []
    archive = {}
    dates = {b["date"] for b in bars}
    for item in learn.execute(
        "select source,summary,data from legacy where symbol=? and day=? order by source,ref",
        (s, d),
    ):
        detail = {"source": item["source"], "summary": item["summary"]}
        doc = json.loads(item["data"])
        if doc.get("note"):
            detail["note"] = str(doc["note"])[:800]
        if item["source"] == "箱体审核" and doc.get("confirmed"):
            r = doc["row"].get("review") or {}
            detail["note"] = " · ".join(
                str(v) for v in (r.get("tag"), r.get("note")) if v
            )
        if item["source"] == "日线标注":
            payload = doc.get("payload") or {}
            buys = [
                {"date": b["point"]["time"]}
                for b in payload.get("buy_marks", [])
                if b.get("point", {}).get("time") in dates
            ]
            if buys:
                detail["note"] = (
                    "标过 "
                    + "、".join(b["date"][5:] for b in buys)
                    + "，未采用默认评分"
                )
                archive["buys"] = buys
            if pool == "fixed":
                # The original program stored its lines on full-adjusted charts.
                for line in payload.get("lines", []):
                    k = {"auto_upper": "upper", "auto_lower": "lower"}.get(
                        line.get("role")
                    )
                    points = line.get("points") or []
                    if (
                        k
                        and len(points) == 2
                        and all(x.get("time") in dates for x in points)
                    ):
                        a, b = sorted(points, key=lambda p: p["time"])
                        if a["time"] < b["time"] and min(a["price"], b["price"]) > 0:
                            archive[k] = {
                                "start": a["time"],
                                "end": b["time"],
                                "a": a["price"],
                                "b": b["price"],
                            }
        rows.append(detail)
    return rows, archive or None


def card(db, learn, p):
    s, d = p["symbol"], p["day"]
    row, bars = read_card(db, s, d)
    blind = bool(p.get("blind", False))
    reveal = p.get("op") == "reveal"
    following = []
    if p.get("fromReport"):
        rv.from_report(learn, s, d)
    if reveal:
        state = rv.head(learn, s, d)
        if not state["doc"] and not state.get("report"):
            raise ValueError("先保存判断或明确跳过，再揭晓走势")
        following = after(db, s, d, row)
        if not following:
            raise ValueError("暂无连续的后续交易日")
        blind = False
    if reveal or not blind:
        rv.record_view(learn, s, d, not blind, len(following))
    review = rv.head(learn, s, d, bars)
    info = {
        "day": d,
        "symbol": s,
        "company": row["company"],
        "bars": bars,
        "n": row["n_bars"],
        "future": following,
        "review": review,
        "stamp": signature(row, bars),
        "model": None,
        "personal": None,
        "mode": rv.mode(learn),
        "outcome": {},
        "trail": [],
        "legacy": [],
    }
    if not blind:
        info["legacy"], info["archive"] = legacy_details(learn, s, d, bars, p["pool"])
        prev_day = previous_session(db, d)
        prev = db.execute(
            "select * from signals where day=? and symbol=?", (prev_day, s)
        ).fetchone()
        if prev and prev["asset_id"] == row["asset_id"]:
            info["previous"] = {
                "day": prev_day,
                "model": raw(prev),
                "change": change_of(row, prev),
            }
        r = raw(row)
        changes = adjustments(rv.active(learn), [row]).get(s, {})
        info.update(
            model=r,
            personal=personal.scores(r, changes),
            outcome=outcome(row, following),
        )
        for i, bar in enumerate(following, 1):
            next_row = db.execute(
                "select * from signals where day=? and symbol=?", (bar["date"], s)
            ).fetchone()
            info["trail"].append(
                {
                    "date": bar["date"],
                    "model": raw(next_row),
                    "outcome": outcome(row, following[:i]),
                }
            )
    return info


def signature(row, bars):
    return hashlib.sha256(
        rv.encode(
            [row["day"], row["symbol"], row["asset_id"], row["known"], raw(row), bars]
        ).encode()
    ).hexdigest()


def commit(db, learn, p):
    row, bars = read_card(db, p["symbol"], p["day"])
    if p.get("stamp") != signature(row, bars):
        raise ValueError("行情或模型发生变化，请重新打开此卡")
    old = rv.active(learn)
    revision = json.loads(
        db.execute("select value from metadata where key='revision'").fetchone()[0]
    )
    state = rv.save(
        learn,
        {**p, "snapshot": (revision, row["asset_id"], row["known"])},
        raw(row),
        row["profile"],
        bars,
    )
    status = rv.status(learn)
    new = rv.active(learn)
    ret = {
        "review": state,
        "state": status,
        "related": [],
        "personal": None,
        "before": None,
    }
    if p.get("blind"):
        return ret
    prior = adjustments(old, [row]).get(row["symbol"], {})
    now = adjustments(new, [row]).get(row["symbol"], {})
    ret["personal"] = personal.scores(raw(row), now)
    ret["before"] = personal.scores(raw(row), prior)
    # Only show actual changes on other symbols from this same day.
    names = [
        z
        for z in day_rows(db, p["day"])
        if z["symbol"] != p["symbol"]
        and z["profile"]
        and bool(z["v0_lo"]) == bool(row["v0_lo"])
    ]
    before, after = adjustments(old, names), adjustments(new, names)
    for x in names:
        k = x["symbol"]
        r = raw(x)
        b = personal.scores(r, before.get(k, {}))
        a = personal.scores(r, after.get(k, {}))
        metrics = ("shape", "entry") if r["v0"] else ("structure", "timing")
        metric = max(
            (*metrics, "risk", "relevance", "direction"), key=lambda f: abs(b[f] - a[f])
        )
        diff = a[metric] - b[metric]
        if abs(diff) > 0.05:
            ret["related"].append(
                {
                    "symbol": k,
                    "metric": metric,
                    "old": b[metric],
                    "new": a[metric],
                    "change": round(diff, 2),
                }
            )
    ret["related"].sort(key=lambda z: -abs(z["change"]))
    ret["related"] = ret["related"][:4]
    return ret


def rounds(db, learn, p):
    """Page through first signals without loading the market history into a web view."""
    start = p.get("start") or p["day"][:4] + "-01-01"
    end = p["day"]
    if start > end:
        raise ValueError("开始日不能晚于截止日")
    kinds = {
        "v18": "a.v18_first=1",
        "v19": "a.v19_first=1",
        "consensus": "a.v18_first=1 and a.v19_first=1",
        "split": "a.v18_first!=a.v19_first",
    }
    where = "(a.v18_first=1 or a.v19_first=1)"
    if p.get("filter") in kinds:
        where += " and " + kinds[p["filter"]]
    args = [start, end]
    if p.get("direction", "all") != "all":
        where += " and a.v0=?"
        args.append(p["direction"])
    if text := p.get("text", "").strip().upper()[:24]:
        where += " and instr(a.symbol,?)>0"
        args.append(text)
    source = " from signals a where a.day>=? and a.day<=? and " + where
    n = db.execute("select count(*)" + source, args).fetchone()[0]
    offset = max(0, min(int(p.get("offset", 0)), max(0, n - 1)))
    rows = db.execute(
        "select a.*" + source + " order by a.day desc,a.symbol desc limit 100 offset ?",
        args + [offset],
    ).fetchall()
    reviewed = set(
        learn.execute(
            "select h.symbol,h.day from heads h join revisions r on h.id=r.id where r.doc!='{}'"
        ).fetchall()
    )
    reviewed = set(map(tuple, reviewed))
    result = []
    for row in rows:
        s, d = row["symbol"], row["day"]
        r = raw(row)
        result.append(
            {
                "day": d,
                "symbol": s,
                "company": "",
                "close": row["close"],
                "side": r["side"],
                "beta": r["beta"],
                "s18": r["s18"],
                "s19": r["s19"],
                "f18": r["f18"],
                "f19": r["f19"],
                "passed": r["passed"],
                "v18": r["v18"] if r["passed"] else None,
                "shape": r["shape"],
                "entry": r["entry"],
                "adjusted": personal.scores(r, {}),
                "rank": 0,
                "pos": r["pos"],
                "done": (s, d) in reviewed,
            }
        )
    return {
        "rows": result,
        "count": n,
        "totals": {},
        "completed": 0,
        "size": 0,
        "mode": "base",
    }
