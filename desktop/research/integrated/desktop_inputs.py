"""Bridge trusted desktop snapshots into the versioned store without rewriting the source."""

import datetime as dt
import json
import math
import re
import contextlib
from common import stamp, now, NY, encode, ticker
from regime import MACRO, BENCHMARKS


def when(ts):
    return dt.datetime.fromtimestamp(ts, dt.UTC).isoformat(timespec="seconds")


def record(store, kind, symbol, ref, day, published, at, source, data):
    # An identical re-fetch is not a revision. Retain A -> B -> A changes.
    old = store.db.execute(
        "SELECT available,payload,source FROM records WHERE kind=? AND symbol=? AND ref=? ORDER BY available DESC,id DESC LIMIT 1",
        (kind, symbol, ref),
    ).fetchone()
    if old and (at < old[0] or (encode(data) == old[1] and source == old[2])):
        return
    store.put(
        kind,
        symbol,
        ref,
        day,
        published,
        at,
        source,
        encode(dict(at=at, data=data)),
        data,
    )


def filings(store, document, ts):
    symbol = ticker(document["symbol"])
    fields = {
        "营业收入": "revenue",
        "营业利润": "ebit",
        "流动资产": "current_assets",
        "流动负债": "current_debt",
        "非流动长期债务": "debt",
        "股东权益": "equity",
        "自由现金流": "fcf",
        "净利润": "income",
        "毛利润": "gross",
        "资产": "assets",
        "负债": "liabilities",
        "现金及等价物": "cash",
        "经营现金流": "operating",
        "购建固定资产支出": "capex",
    }
    for table, form in (("rows", "10-K"), ("quarters", "10-Q")):
        for r in document.get(table, []):
            # Q4 is derived from the 10-K. Do not count it as an additional 10-Q.
            if r.get("form") != form or not r.get("id") or not r.get("filed"):
                continue
            v = r["values"]
            metrics = {
                k: v[f]
                for f, k in fields.items()
                if type(v.get(f)) in (int, float) and math.isfinite(v[f])
            }
            for field in ("shares", "interest"):
                val = r.get("valuation", {}).get(field)
                if type(val) in (float, int) and math.isfinite(val):
                    metrics[field] = val
            if "capex" not in metrics and v.get("购置生产性资产") is not None:
                metrics["capex"] = v["购置生产性资产"]
            # The original desktop cache has filing dates only. Fetched time bounds availability.
            if r["filed"] > dt.datetime.fromtimestamp(ts, NY).date().isoformat():
                continue
            record(
                store,
                "sec",
                symbol,
                r["id"],
                r["date"],
                None,
                when(ts),
                r["url"],
                dict(form=form, metrics=metrics, filed=r["filed"]),
            )


def articles(store, c, engine, at):
    start = (dt.datetime.fromisoformat(at) - dt.timedelta(hours=72)).isoformat(
        timespec="seconds"
    )
    for n, b, key in c.execute(
        """SELECT n.body,b.body,b.fingerprint FROM briefs b JOIN news n ON b.story=n.id
                   WHERE n.published>=? AND json_extract(b.body,'$.full')=1 ORDER BY json_extract(b.body,'$.at')""",
        (start,),
    ):
        n, b = json.loads(n), json.loads(b)
        if not b.get("impact") or not b.get("at") or not n.get("title"):
            continue
        if key != engine.brief_key(n, sorted(b["impact"])):
            continue
        published = stamp(n["published"])
        seen = max(published, when(b["at"]), stamp(n.get("updated") or published))
        if seen > at:
            continue
        for sym, reason in b["impact"].items():
            direction = {"利好": 1, "利空": -1, "中性": 0}.get(reason.get("direction"))
            if direction is None or sym not in n["symbols"]:
                continue
            # This coefficient discounts a single uncalibrated model. It is not a probability.
            row = dict(
                headline=n["title"][:500],
                source=(n.get("url") or n["source"])[:512],
                published=published,
                available=seen,
                score=direction,
                confidence=0.5,
            )
            record(
                store,
                "news",
                sym,
                n["id"],
                published[:10],
                published,
                seen,
                row["source"],
                row,
            )


def sync_climate(store, db, at):
    """Import the original desktop capture times, never model a past intraday release."""
    last = store.db.execute(
        "SELECT max(available) FROM records WHERE kind='macro_regime' AND symbol='US'"
    ).fetchone()[0]
    lower = dt.datetime.fromisoformat(last).timestamp() if last else 0
    for ts, body in db.execute(
        "SELECT ts,body FROM cache WHERE id GLOB 'macro:state:v1:*' AND ts>? AND ts<=? ORDER BY ts",
        (lower, dt.datetime.fromisoformat(at).timestamp()),
    ):
        head = json.loads(body)
        if (not head.get("live") or head.get("partial") or head.get("at", ts + 1) > ts
                or head["asof"] > str(dt.datetime.fromtimestamp(ts, NY).date())):
            continue
        record(store, "macro_regime", "US", "v1", head["asof"], None, when(ts),
               "ALFRED · 本机宏观环境", head)


def sync(store, engine, at, sym):
    with contextlib.closing(engine.db()) as c, store.db:
        store.db.execute("BEGIN IMMEDIATE")
        sync_climate(store, c, at)
        economic = [*MACRO, "DFII10", "BAMLH0A0HYM2", "DTWEXBGS", "INDPRO"]
        placeholders = ",".join("?" for _ in economic)
        for key, ts, body in c.execute(
            "SELECT id,ts,body FROM cache WHERE id LIKE 'earnings:v1:%' OR id IN (" + placeholders + ")",
            ["fred:" + code for code in economic],
        ):
            if when(ts) > at:
                continue
            if key.startswith("earnings:"):
                filings(store, json.loads(body), ts)
            elif (code := key[5:]) in economic:
                for period, value in json.loads(body).get("rows", [])[-16:]:
                    if value is not None and (
                        type(value) not in (int, float) or not math.isfinite(value)
                    ):
                        continue
                    record(
                        store,
                        "macro",
                        code,
                        period,
                        period,
                        None,
                        when(ts),
                        "FRED · " + code,
                        dict(value=value),
                    )
        articles(store, c, engine, at)
        for name in set((*BENCHMARKS, sym)):
            item = c.execute(
                """SELECT ts, json_extract(body,?) FROM cache WHERE id='market:sip:quotes'""",
                ('$."rows"."' + name + '"',),
            ).fetchone()
            if not item or not item[1] or when(item[0]) > at:
                continue
            q = json.loads(item[1])
            t = dt.datetime.strptime(q["time"], "%Y-%m-%d %H:%M:%S 美东").replace(
                tzinfo=NY
            )
            if not dt.time(4) <= t.time() < dt.time(9, 30) or not q.get("previous"):
                continue
            observed = stamp(t.isoformat())
            if observed > when(item[0]):
                continue
            data = dict(
                price=q["close"],
                previousClose=q["previous"],
                previousDate=q["base"],
                observed=observed,
                source="Alpaca · 延迟 SIP",
            )
            record(
                store,
                "premarket",
                name,
                observed,
                str(t.date()),
                observed,
                when(item[0]),
                data["source"],
                data,
            )


def supply(store, engine, p, at):
    import relations

    sym = ticker(p["symbol"])
    if p.get("action") == "save":
        if p.get("at"):
            raise ValueError("历史回放只读")
        if sym not in (ticker(p["supplier"]), ticker(p["customer"])):
            raise ValueError("供货关系需包含当前研究代码")
        if stamp(p["published"]) > at:
            raise ValueError("披露日期不能晚于当前时间")
        relations.add(store, p)
        at = now()
    rows = [r for r in store.read("edge", at) if sym in (r["symbol"], r["ref"])]
    candidates = []
    if not p.get("at"):
        with contextlib.closing(engine.db()) as db:
            for src, dst, note in db.execute(
                "SELECT src,dst,evidence FROM edges WHERE kind='供货' AND (src=? OR dst=?)",
                (sym, sym),
            ):
                url = re.search(r"https://[^\s]+", note)
                candidates.append(
                    dict(
                        supplier=src,
                        customer=dst,
                        evidence=note,
                        source=url[0] if url else "",
                    )
                )
    return dict(rows=rows, candidates=candidates)


def sessions(store, engine, replay, *, extended=False):
    """Use the existing market credential only on the read-only calendar endpoint."""
    import requests

    current = now()
    day = dt.datetime.fromisoformat(current).astimezone(NY).date()
    rows = store.read("sessions", replay or current, "US")
    short = (
        extended and rows and len([d for d in rows[0]["data"] if d > str(day)]) < 126
    )
    if not replay and (not rows or rows[0]["period"] != str(day) or short):
        tag = "integrated:nyse:review" if extended else "integrated:nyse"
        if dt.datetime.now(dt.UTC).timestamp() - engine.cached(tag)[0] > 300:
            engine.store(tag, True)
            try:
                key, secret = engine.alpaca()
                host = "paper-api" if key.startswith("PK") else "api"
                start, end = (
                    day - dt.timedelta(days=10),
                    day + dt.timedelta(days=215 if extended else 14),
                )
                with requests.Session() as client:
                    client.trust_env = False
                    r = client.get(
                        "https://" + host + ".alpaca.markets/v2/calendar",
                        params={"start": str(start), "end": str(end)},
                        headers={"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret},
                        timeout=(6, 12),
                        allow_redirects=False,
                    )
                    if r.status_code != 200:
                        raise ValueError
                    dates = sorted(
                        {
                            dt.date.fromisoformat(i["date"])
                            for i in r.json()
                            if i["open"] == "09:30"
                        }
                    )
                if dates and start <= dates[0] and dates[-1] <= end and dates[-1] > day:
                    data = [str(d) for d in dates]
                    with store.db:
                        record(
                            store,
                            "sessions",
                            "US",
                            "calendar",
                            str(day),
                            None,
                            now(),
                            "Alpaca · calendar",
                            data,
                        )
                    return data
            except (
                OSError,
                ValueError,
                KeyError,
                TypeError,
                engine.Problem,
                requests.RequestException,
            ):
                pass
    return rows[0]["data"] if rows else []
