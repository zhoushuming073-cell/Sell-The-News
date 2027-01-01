"""Small, read-only views of the live wire, public adapters and Agent memory."""

import contextlib
import datetime as dt
import json
import re
import sqlite3

import ai_router
import headlines
from urllib.parse import urlsplit

from common import now, ticker
from memory_security import sanitize_for_context
from news_intel.content import canonical_url, clean_text


def _url(value):
    try:
        u = urlsplit(value or "")
        if (
            u.scheme == "https"
            and u.hostname
            and not u.username
            and not u.password
            and len(value) <= 4096
            and not re.search(r"[\s\\]", value)
            and not re.search(
                r"(?i)[?&](?:api_?key|token|secret|signature|password)=", value
            )
        ):
            return value
    except ValueError:
        pass
    return None


def _snippet(text, query="", size=320):
    text = " ".join(str(text or "").split())
    if len(text) <= size:
        return text
    start = (
        min(len(text) - size, max(0, text.lower().find(query.lower()) - 65))
        if query
        else 0
    )
    return (
        ("…" if start else "")
        + text[start : start + size]
        + ("…" if len(text) > start + size else "")
    )


def _live(engine, symbol, query, major, limit):
    # Filter against the captured revision. A newer story with the same id
    # must not supply a different title, body or ticker to a previous event.
    filters = []
    args = []
    if symbol:
        filters.append(
            "EXISTS (SELECT 1 FROM json_each(v.payload,'$.affected_entities') WHERE value=?)"
        )
        args.append(symbol)
    if major:
        filters.append(
            "json_extract(v.payload,'$.materiality')>=0.75 AND NOT is_schedule(json_extract(v.payload,'$.headline'))"
        )
    if query:
        fields = [
            "w.provider",
            "json_extract(v.payload,'$.headline')",
            "json_extract(v.payload,'$.event_type')",
            "json_extract(v.payload,'$.affected_entities')",
            "json_extract(v.payload,'$.evidence')",
            "json_extract(w.raw,'$.summary')",
            "json_extract(w.raw,'$.content')",
            "json_extract(w.raw,'$.source')",
            "json_extract(v.payload,'$.accession')",
        ]
        if hasattr(engine, "headlines"):
            fields.append("""(SELECT q.zh FROM headline_source s JOIN headline_queue q USING(title)
                           WHERE s.story=w.story AND s.title=json_extract(v.payload,'$.headline'))""")
        filters.append(
            "(" + " OR ".join(f"instr(lower({f}),lower(?))>0" for f in fields) + ")"
        )
        args.extend([query] * len(fields))
    # Match a revision without changing the cluster's first observation,
    # source list or size when a filter is applied.
    match = " AND ".join(filters) or "1"
    sql = f"""
      WITH groups AS (
        SELECT coalesce(nullif(json_extract(v.payload,'$.event_id'),''),w.story) AS cluster,
               min(w.seen) AS first_seen, max(w.id) FILTER (WHERE {match}) AS latest,
               count(*) AS versions,
               group_concat(DISTINCT w.provider) AS providers
        FROM wire w JOIN wire_event v ON v.wid=w.id
        WHERE json_valid(v.payload) AND julianday(w.seen)<=julianday('now')
        GROUP BY cluster HAVING latest IS NOT NULL ORDER BY first_seen DESC, latest DESC LIMIT ?
      )
      SELECT g.*, w.provider,w.raw,w.original,w.published,w.seen,w.stored,w.story,w.rev,v.payload,v.processed
      FROM groups g JOIN wire w ON w.id=g.latest JOIN wire_event v ON v.wid=w.id
      ORDER BY g.first_seen DESC,g.latest DESC"""
    with contextlib.closing(engine.db()) as db:
        db.row_factory = sqlite3.Row
        db.create_function("is_schedule", 1, ai_router.is_schedule, deterministic=True)
        assignments = ai_router.policy_row(db)[1]
        tags = db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='news_triage'"
        ).fetchone()
        watch = set(engine.watchlist()) if hasattr(engine, "watchlist") else set()
        for row in db.execute(sql, [*args, limit]):
            ev, raw = (
                ai_router.correct_event(json.loads(row["payload"])),
                json.loads(row["raw"]),
            )
            tag = None
            if tags:
                t = db.execute(
                    "SELECT body FROM news_triage WHERE story=?", (row["story"],)
                ).fetchone()
                if t:
                    body = json.loads(t[0])
                    if (
                        body.get("sourceRev") == row["rev"]
                        and body.get("sourceTitle") == ev["headline"]
                    ):
                        tag = body
            data = dict(
                title=ev["headline"],
                event=ev,
                published=row["published"],
                summary=raw.get("summary") or "",
            )
            decision = (tag or {}).get("decision") or ai_router.route(
                None,
                data,
                sorted(watch.intersection(ev.get("affected_entities") or [])),
                tag,
            )
            ai_router.apply_choices(decision, assignments)
            decision = dict(
                decision,
                actual=bool(tag and tag.get("decision")),
                delta=(tag or {}).get("delta"),
            )
            symbols = ev.get("affected_entities") or []
            vote = (ev.get("perEntity") or {}).get(symbol) or {}
            if not vote and len(symbols) <= 1:
                vote = ev
            # Never display an unresolved multi-issuer vote as a stock signal.
            direction = {1: "利好", -1: "利空", 0: "中性"}.get(vote.get("direction"))
            body = raw.get("summary") or raw.get("teaser") or ""
            if query and query.lower() in str(raw.get("content") or "").lower():
                body = raw["content"]
            yield dict(
                story=row["story"],
                id="wire:" + row["cluster"],
                title=ev["headline"],
                symbols=symbols[:64],
                decision=decision,
                stage=decision.get("stage") or ev.get("stage"),
                source=raw.get("source") or row["provider"],
                via=row["providers"].split(","),
                kind=ev.get("event_type") or "其他",
                direction=direction,
                importance=ev.get("materiality"),
                confidence=vote.get("confidence", ev.get("confidence")),
                url=_url(ev.get("url")),
                firstSeen=row["first_seen"],
                processed=row["processed"],
                published=None
                if raw.get("_dateOnly")
                else row["original"] or row["published"] or ev.get("time"),
                dateOnly=raw.get("_dateOnly"),
                accepted=bool(raw.get("accepted")),
                versions=row["versions"],
                accession=ev.get("accession"),
                evidence=_snippet(vote.get("evidence") or ev.get("evidence"), query),
                verified=bool(vote.get("verifiedSpan")),
                risks=vote.get("risk_flags") or ev.get("risk_flags") or [],
                summary=_snippet(clean_text(str(body)), query),
            )


def _supplement(store, symbol, query, major, limit):
    # Desktop and background jobs keep separate SQLite databases. Do not
    # manufacture a second copy of the live journal or backdate its records.
    if not store.db.execute(
        "SELECT 1 FROM sqlite_master WHERE name='news_intel_event'"
    ).fetchone():
        return
    where, args = ["julianday(first_seen_at)<=julianday('now')"], []
    if symbol:
        where.append("EXISTS (SELECT 1 FROM json_each(symbols) WHERE value=?)")
        args.append(symbol)
    if query:
        fields = (
            "headline",
            "content",
            "summary",
            "source",
            "symbols",
            "json_extract(metadata,'$.form')",
            "json_extract(metadata,'$.accession')",
        )
        where.append(
            "(" + " OR ".join(f"instr(lower({f}),lower(?))>0" for f in fields) + ")"
        )
        args.extend([query] * len(fields))
    if major:
        where.append("json_extract(metadata,'$.materiality')>=0.75")
    sql = f"""SELECT event_id,headline,source,canonical_url,published_at,first_seen_at,
        updated_at,summary,content,symbols,metadata,score,confidence FROM news_intel_event
        WHERE {" AND ".join(where)} ORDER BY first_seen_at DESC,published_at DESC,event_id LIMIT ?"""
    for row in store.db.execute(sql, [*args, limit]):
        meta = json.loads(row["metadata"])
        direction = None
        if row["confidence"] and row["score"] and not meta.get("form"):
            direction = "规则偏正" if row["score"] > 0 else "规则偏负"
        body = row["summary"] or row["content"]
        if query and query.lower() in (row["content"] or "").lower():
            body = row["content"]
        yield dict(
            id="intel:" + row["event_id"],
            title=row["headline"],
            symbols=json.loads(row["symbols"]),
            source=row["source"],
            via=[row["source"]],
            kind=meta.get("form") or meta.get("event_type") or "公开来源",
            direction=direction,
            importance=meta.get("materiality"),
            confidence=row["confidence"],
            url=_url(row["canonical_url"]),
            firstSeen=row["first_seen_at"],
            processed=row["updated_at"],
            published=row["published_at"],
            dateOnly=meta.get("dateOnly"),
            accepted=bool(meta.get("form")),
            versions=1,
            accession=meta.get("accession"),
            verified=False,
            evidence="",
            risks=[],
            summary=_snippet(clean_text(body or ""), query),
        )


def timeline(store, engine, p):
    symbol = ticker(p["symbol"]) if p.get("symbol") else None
    query = str(p.get("query") or "").strip()[:120]
    limit = min(150, max(1, int(p.get("limit", 30))))
    args = (symbol, query, p.get("major") is True, limit + 1)
    events = {}
    for row in [*_live(engine, *args), *_supplement(store, *args)]:
        key = row["accession"] or canonical_url(row["url"] or "") or row["id"]
        if ai_router.is_schedule(row["title"]) and len(row["symbols"]) == 1:
            from pulse import schedule_date

            day = schedule_date(row["title"]) or schedule_date(row.get("summary") or "")
            if day:
                key = "calendar:" + row["symbols"][0] + ":" + day
        existing = events.get(key)
        if existing:
            existing["via"] = list(dict.fromkeys(existing["via"] + row["via"]))
            existing["versions"] += row["versions"]
            existing["firstSeen"] = min(
                existing["firstSeen"], row["firstSeen"], key=dt.datetime.fromisoformat
            )
        else:
            events[key] = row
    items = sorted(
        events.values(),
        key=lambda r: dt.datetime.fromisoformat(r["firstSeen"]),
        reverse=True,
    )
    if hasattr(engine, "headlines"):
        with contextlib.closing(engine.db()) as db:
            for item in items[:limit]:
                story = item.get("story", item["id"])
                if translation := headlines.lookup(db, story, item["title"]):
                    item["headline"] = translation
    for item in items[:limit]:
        item.pop("story", None)
    return {
        "items": sanitize_for_context(items[:limit]),
        "more": len(items) > limit,
        "at": now(),
    }


def _sec_text(value):
    metrics = value.get("metrics") or {}
    parts = [value.get("form"), value.get("period")]
    for field, name in (
        ("revenue", "营收"),
        ("income", "净利润"),
        ("operating", "经营现金流"),
    ):
        if isinstance(metrics.get(field), (int, float)):
            parts.append(f"{name} {metrics[field] / 1e8:,.2f} 亿美元")
    return " · ".join(str(x) for x in parts if x)


def _fact(row, query):
    value = row["value"]
    kind = row["fact_type"]
    obj = value if isinstance(value, dict) else {}
    text = obj.get("headline") or obj.get("detail") or obj.get("text") or ""
    url = _url(obj.get("current_source") or obj.get("source_url") or obj.get("source"))
    if kind == "agent_snapshot":
        factors = [
            f.get("detail")
            for f in (obj.get("factors") or {}).values()
            if isinstance(f, dict)
        ]
        change = obj.get("change")
        text = " · ".join(
            x
            for x in [change, *factors, *(obj.get("flags") or [])]
            if isinstance(x, str) and x
        )
        # FTS can match a headline embedded in a historical snapshot. Show
        # that snapshot's evidence and link, never its serialized payload.
        if query and query.casefold() not in text.casefold():
            terms = re.findall(r"\w+", query.casefold())
            for event in obj.get("events") or []:
                if not isinstance(event, dict):
                    continue
                headline = event.get("headline") or ""
                if terms and all(t in headline.casefold() for t in terms):
                    text = " · ".join(filter(None, [change, "当时新闻", headline]))
                    url = _url(event.get("source_url") or event.get("source"))
                    break
    elif kind == "sec_fundamentals":
        text = _sec_text(obj)
    elif kind == "sec_financial_trend":
        periods = sorted(filter(None, obj.get("periods") or []))
        span = (
            " 至 ".join(dict.fromkeys([periods[0], periods[-1]])) if periods else None
        )
        text = " · ".join(filter(None, [span, obj.get("direction"), obj.get("detail")]))
    if not text:
        text = value if isinstance(value, str) else "记录已归档，暂无文字摘要"
    return dict(
        id=row["id"],
        kind=kind,
        text=_snippet(text, query),
        at=row["available_at"],
        source=row["source"],
        url=url,
        confidence=row["confidence"],
    )


def recall(store, symbol, p, engine=None):
    """Bound the renderer payload. Never serialize an entire prompt or raw filing."""
    import agent_context
    import memory

    at = now()
    query = str(p.get("query") or "").strip()[:120]
    fact_type = p.get("kind") or None
    if fact_type and fact_type not in (
        "news_event",
        "news_summary",
        "agent_snapshot",
        "agent_note",
        "sec_fundamentals",
        "sec_financial_trend",
    ):
        raise ValueError("未知记忆类型")
    if p.get("search"):
        opts = dict(
            entity_type="symbol",
            entity_key=symbol,
            fact_type=fact_type,
            as_of=at,
            limit=min(100, max(1, int(p.get("limit", 25)))),
        )
        rows = (
            memory.search(store, query, **opts)
            if query
            else memory.facts(store, **opts)
        )
        return sanitize_for_context(
            dict(symbol=symbol, at=at, items=[_fact(r, query) for r in rows])
        )
    ctx = agent_context.build_context(store, symbol, at, limit=6)
    snap = ctx.get("snapshot") or {}
    factors = snap.get("factors") or {}
    fund = next(iter(ctx["fundamentals"]), {})
    sec = fund.get("value") or {}
    state = next(iter(ctx["macro"]["states"]), {})
    macro = state.get("value") or {}
    macro_factor = macro.get("factor") or {}
    fallback = factors.get("macro") or {}
    if not macro_factor or (snap.get("at") or "") > (state.get("as_of") or ""):
        macro_factor, macro = fallback or macro_factor, {} if fallback else macro
    if engine is not None:
        import regime

        view = regime.shared_climate(store, at, engine)
        if view:
            macro_factor = regime.climate_factor(view)
            macro_factor["available"] = view["available"]
            macro = {"environment": {a["name"]: a["label"] for a in view["axes"]} if not view["stale"] else {}}
    latest = next(iter(ctx["events"]), None)
    report = ctx.get("report") or {}
    return sanitize_for_context(
        dict(
            symbol=symbol,
            at=at,
            snapshotAt=snap.get("at"),
            score=(snap.get("ratings") or {}).get("overall"),
            change=snap.get("change"),
            flags=snap.get("flags") or [],
            note=(ctx.get("note") or {}).get("text"),
            thesis=report.get("thesis"),
            risk=report.get("risk"),
            pending=ctx["pending_questions"][:3],
            fundamentals=_sec_text(sec) or (factors.get("fund") or {}).get("detail"),
            comparison=(factors.get("fund") or {}).get("detail") if sec else None,
            secUrl=_url(sec.get("current_source")),
            secAt=fund.get("available_at"),
            macro=macro_factor.get("detail"),
            macroAt=macro_factor.get("available"),
            indicators=macro.get("environment") or macro_factor.get("context") or {},
            latest=_fact(latest, "") if latest else None,
            news=(factors.get("news") or {}).get("detail"),
        )
    )
