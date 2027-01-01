"""Point-in-time event chains, watchlist investigations and New York session briefs."""

import contextlib
import datetime as dt
import json
import re
from collections import Counter, defaultdict

import ai_router
from common import NY, digest, encode
from intelligence import _snippet, _url
from memory_security import sanitize_for_context


def setup(store):
    store.db.executescript("""
        CREATE TABLE IF NOT EXISTS desk_brief(
            slot TEXT, scope TEXT, at TEXT NOT NULL, body TEXT NOT NULL, PRIMARY KEY(slot,scope));
        CREATE INDEX IF NOT EXISTS desk_brief_time ON desk_brief(at DESC);
    """)


def phase(at, dates):
    local = dt.datetime.fromisoformat(at).astimezone(NY)
    date = local.date().isoformat()
    minutes = local.hour * 60 + local.minute
    if local.weekday() >= 5:
        name = "周末复盘"
        date = (local.date() - dt.timedelta(days=local.weekday() - 5)).isoformat()
    elif dates and dates[0] <= date <= dates[-1] and date not in dates:
        name = "休市观察"
    elif minutes < 570:
        name = "盘前"
    elif minutes < 630:
        name = "开盘观察"
    elif minutes < 960:
        name = "盘中"
    else:
        name = "盘后"
    return date + " · " + name


def session_key(slot, at):
    # Refresh the intraday cut every hour, keeping earlier snapshots immutable.
    if slot.endswith("盘中"):
        return slot + dt.datetime.fromisoformat(at).astimezone(NY).strftime(" %H时")
    return slot


def schedule_date(text):
    """Use a date only when the release explicitly contains a year."""
    hit = re.search(
        r"\b([A-Z][a-z]{2,8})\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(20\d\d)\b",
        text,
        re.IGNORECASE,
    )
    if hit:
        try:
            return (
                dt.datetime.strptime(" ".join((hit[1][:3], hit[2], hit[3])), "%b %d %Y")
                .date()
                .isoformat()
            )
        except ValueError:
            pass
    return None


def chain_key(ev, raw, sym):
    # Do not merge releases by issuer alone. A correction gets a separate step.
    if ai_router.is_schedule(ev["headline"]):
        day = schedule_date(ev["headline"]) or schedule_date(
            str(raw.get("summary") or "")
        )
        if day and len(ev.get("affected_entities") or []) == 1:
            return f"calendar:{sym}:{day}"
    return (
        ev.get("accession")
        or ev.get("event_id")
        or ev.get("story")
        or digest(ev["headline"])
    )


def chains(engine, symbols, at, days=30):
    cutoff = dt.datetime.fromisoformat(at)
    since = (cutoff - dt.timedelta(days=days)).isoformat()
    groups = defaultdict(list)
    with contextlib.closing(engine.db()) as db:
        rows = db.execute(
            """
          SELECT v.payload,w.provider,w.seen,v.processed,w.published,
                 json_extract(w.raw,'$.summary'),json_extract(w.raw,'$.source')
          FROM wire_event v JOIN wire w ON w.id=v.wid
          WHERE w.seen>=? AND julianday(w.seen)<=julianday(?)
            AND julianday(v.processed)<=julianday(?) AND json_valid(v.payload)
            AND julianday(max(w.stored,w.published))<=julianday(?)
            AND julianday(coalesce(json_extract(v.payload,'$.time'),w.published))<=julianday(?)
            AND julianday(coalesce(json_extract(v.payload,'$.revision'),w.seen))<=julianday(?)
            AND EXISTS(SELECT 1 FROM json_each(v.payload,'$.affected_entities') a
                       WHERE a.value IN (SELECT value FROM json_each(?)))
          ORDER BY w.id DESC LIMIT 6000""",
            (since, at, at, at, at, at, encode(symbols)),
        )
        for payload, provider, seen, processed, published, summary, source in rows:
            ev = ai_router.correct_event(json.loads(payload))
            if not ev.get("headline"):
                continue
            for sym in set(symbols).intersection(ev.get("affected_entities") or []):
                key = chain_key(ev, {"summary": summary}, sym)
                vote = (ev.get("perEntity") or {}).get(sym, {})
                if len(ev.get("affected_entities") or []) == 1 and not vote:
                    vote = ev
                schedule = ai_router.is_schedule(ev["headline"])
                groups[(sym, key)].append(
                    {
                        "title": ev["headline"][:370],
                        "source": str(source or provider)[:80],
                        "provider": provider,
                        "at": processed,
                        "seen": seen,
                        "published": published,
                        "url": _url(ev.get("url")),
                        "stage": "日程通知"
                        if schedule
                        else ev.get("stage") or "待核实",
                        "type": "财报日程"
                        if schedule
                        else ev.get("event_type") or "其他",
                        "weight": float(ev.get("materiality") or 0),
                        "novelty": ev.get("novelty"),
                        "direction": None if schedule else vote.get("direction"),
                        "evidence": _snippet(
                            vote.get("evidence")
                            if vote.get("verifiedSpan")
                            else summary,
                            size=265,
                        ),
                        "confirmed": bool(vote.get("verifiedSpan")) and not schedule,
                        "day": key.split(":")[-1]
                        if key.startswith("calendar:")
                        else None,
                    }
                )
    result = []
    for (sym, key), steps in groups.items():
        steps.sort(key=lambda x: (x["seen"], x["at"]))
        last = steps[-1]
        changes = []
        for row in steps:
            if changes and all(
                changes[-1][k] == row[k]
                for k in ("title", "stage", "evidence", "direction")
            ):
                continue
            changes.append(row)
        result.append(
            dict(
                **last,
                symbol=sym,
                key=key,
                first=steps[0]["seen"],
                count=len(steps),
                providers=sorted({r["provider"] for r in steps}),
                stages=list(dict.fromkeys(r["stage"] for r in changes)),
                changes=changes[-8:],
            )
        )
    return sorted(
        result, key=lambda x: (x["seen"], x["key"], x["symbol"]), reverse=True
    )


def investigating(engine, symbols, at, events):
    """Snapshot moves are leads only. Never label co-occurrence as causality."""
    ts, quotes = engine.cached("market:sip:quotes")
    if not ts or not quotes or ts > dt.datetime.fromisoformat(at).timestamp():
        return []
    found = []
    for sym in symbols:
        q = (quotes.get("rows") or {}).get(sym) or {}
        try:
            close, prev = float(q["close"]), float(q["previous"])
            t = dt.datetime.strptime(q["time"], "%Y-%m-%d %H:%M:%S 美东").replace(
                tzinfo=NY
            )
            age = (dt.datetime.fromisoformat(at) - t).total_seconds()
            if not (0 <= age <= 86400 and prev > 0 and close > 0):
                continue
            change = close / prev - 1
            if abs(change) < 0.03:
                continue
        except (ValueError, TypeError, KeyError):
            continue
        leads = [
            ev
            for ev in events
            if ev["symbol"] == sym
            and ev["type"] != "财报日程"
            and 0
            <= (t - dt.datetime.fromisoformat(ev["at"])).total_seconds()
            <= 24 * 3600
        ]
        found.append(
            {
                "symbol": sym,
                "change": round(change, 5),
                "at": t.isoformat(),
                "leads": leads[:2],
            }
        )
    return sorted(found, key=lambda r: -abs(r["change"]))


def latest_snaps(s, symbols, at):
    rows = s.db.execute(
        """SELECT symbol,body FROM agent_snap WHERE id IN (
             SELECT max(id) FROM agent_snap WHERE symbol IN (SELECT value FROM json_each(?))
             AND at<=? GROUP BY symbol)""",
        (encode(symbols), at),
    )
    return {sym: json.loads(body) for sym, body in rows}


def brief(s, e, watch, at, calendar, *, persist=False):
    slot = session_key(phase(at, calendar), at)
    scope = digest(encode(sorted(watch)))
    last = s.db.execute(
        """SELECT at,body FROM desk_brief WHERE scope=? AND slot<>?
        AND at<=? ORDER BY at DESC LIMIT 1""",
        (scope, slot, at),
    ).fetchone()
    if (
        persist
        and s.db.execute(
            "SELECT 1 FROM desk_brief WHERE scope=? AND slot=?", (scope, slot)
        ).fetchone()
    ):
        return
    old = json.loads(last[1]) if last else {}
    horizon = 7 if "周末" in slot else 1
    items = chains(e, watch, at, horizon)
    snaps = latest_snaps(s, watch, at)
    previous = old.get("scores", {})
    changes, scores = [], {}
    for sym, snap in snaps.items():
        rating = snap.get("ratings", {}).get("overall")
        scores[sym] = rating
        delta = (
            None
            if rating is None or previous.get(sym) is None
            else round(rating - previous[sym], 1)
        )
        if delta or (not previous and snap.get("delta")):
            changes.append(
                {
                    "symbol": sym,
                    "delta": delta if previous else snap["delta"],
                    "score": rating,
                    "at": snap["at"],
                    "text": snap.get("change"),
                    "flags": snap.get("flags") or [],
                }
            )
    changes.sort(key=lambda x: -abs(x["delta"] or 0))
    highlights = [r for r in items if not last or r["at"] > last[0]]
    highlights.sort(key=lambda x: (x["weight"], x["seen"]), reverse=True)
    upcoming = [r for r in items if r["day"] and r["day"] >= slot[:10]]
    import regime
    climate = regime.shared_climate(s, at, e)
    final = sanitize_for_context(
        {
            "slot": slot,
            "at": at,
            "previous": last[0] if last else None,
            "days": horizon,
            "symbols": len(watch),
            "scores": scores,
            "changes": changes[:12],
            "total": len(items),
            "incremental": len(highlights),
            "categories": dict(Counter(x["type"] for x in items).most_common(10)),
            "stories": highlights[:12],
            "calendar": upcoming[:10],
            "movers": investigating(e, watch, at, items)[:10],
            "flags": [
                {"symbol": k, "flags": v["flags"], "at": v["at"]}
                for k, v in snaps.items()
                if v.get("flags")
            ][:12],
            "macro": regime.climate_factor(climate)["detail"] if climate else next(
                (
                    v["factors"]["macro"]["detail"]
                    for v in sorted(snaps.values(), key=lambda x: x["at"], reverse=True)
                    if (v.get("factors", {}).get("macro") or {}).get("detail")
                ),
                None,
            ),
        }
    )
    if persist:
        with s.db:
            s.db.execute(
                "INSERT OR IGNORE INTO desk_brief VALUES (?,?,?,?)",
                (slot, scope, at, encode(final)),
            )
    return final
