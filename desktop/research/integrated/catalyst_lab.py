"""Local catalyst studies. Only archive() writes, and only at the current clock."""

from __future__ import annotations

import contextlib
import datetime as dt
import json
import math
import re
import sqlite3
from bisect import bisect_right
from pathlib import Path
from statistics import mean, median, stdev
from urllib.parse import parse_qsl, urlsplit

try:
    from common import NY, digest, encode, ticker
    from memory_security import sanitize_for_context
except ImportError:
    from .common import NY, digest, encode, ticker
    from .memory_security import sanitize_for_context

WINDOWS = (1, 5, 10, 20, 60)
MIN_N = 5
FEATURES = {
    **{f"ret{n}": f"近{n}日涨跌" for n in (1, 5, 20)},
    **{f"excess{n}": f"近{n}日对 SPY 超额" for n in (1, 5, 20)},
    "volumeRatio": "当日量 / 前20日均量",
    "z20": "单日涨跌标准分",
    "gap": "开盘跳空",
    "fade": "收盘相对当日最高",
    "drawdown20": "收盘相对20日最高",
    "news24h": "24小时事件数",
    "news7d": "7日事件数",
    "positive7d": "7日有据正面事件数",
    "negative7d": "7日有据负面事件数",
    "preRunup5": "事前5日涨跌",
    "preRunup20": "事前20日涨跌",
    "reaction1": "事件首日涨跌",
    "reactionExcess1": "事件首日超额",
    "sellTheNews": "有据利好、事前涨、首日跌",
    "crowding": "事前20日超额历史分位",
    "giveback": "利好后首日回吐比例",
    "novelty": "标题词元新增率",
    "persistence": "利好首日收盘至第5日超额",
    "surprise": "申报营收与事前一致预期的相对差",
    "divergence": "年涨幅减营收同比",
}


def _utc(value):
    """Keep microseconds. Parsing a UTC offset as text can invert close/ingestion order."""
    try:
        t = dt.datetime.fromisoformat(str(value))
        if t.tzinfo:
            return t.astimezone(dt.UTC).isoformat(timespec="microseconds")
    except (ValueError, OverflowError):
        pass
    raise ValueError("请提供含时区的有效研究时点")


def _time(value):
    try:
        return _utc(value)
    except ValueError:
        return None


def _now():
    return _utc(dt.datetime.now(dt.UTC))


def _local(day, clock="16:00"):
    return _utc(dt.datetime.fromisoformat(day + "T" + clock).replace(tzinfo=NY))


def _day(t):
    return str(dt.datetime.fromisoformat(t).astimezone(NY).date())


def _ago(t, days):
    return _utc(dt.datetime.fromisoformat(t) - dt.timedelta(days=days))


def _num(x):
    return type(x) in (float, int) and math.isfinite(x)


def _pct(x):
    return f"{x:+.2%}" if _num(x) else "待补"


def _url(value):
    try:
        u = urlsplit(value or "")
        if (
            u.scheme == "https"
            and u.hostname
            and not u.username
            and not u.password
            and len(value) <= 2048
            and not re.search(r"[\s\\]|(?i:[?&](?:api_?key|token|secret|signature|password)=)", value)
        ):
            return value
    except (ValueError, TypeError):
        pass
    return None


def _has(db, table):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()


def _model(value):
    if value is None:
        return None
    if not isinstance(value, dict) or not _time(value.get("available")):
        raise ValueError("模型结果缺少真实可用时点")
    m = {"available": _utc(value["available"]), "model": str(value.get("model") or "")[:120]}
    for k in ("score", "direction", "confidence"):
        x = value.get(k)
        if x is None:
            continue
        if (
            not _num(x)
            or (k == "direction" and x not in (-1, 0, 1))
            or (k == "confidence" and not 0 <= x <= 1)
        ):
            raise ValueError("模型数值无效")
        m[k] = x
    return sanitize_for_context(m)


def archive(store, symbol, at, features, model=None):
    """Append a real-time observation. Replaying old evidence never backdates a signal."""
    symbol, at = ticker(symbol), _utc(at)
    m = _model(model)
    if (
        not isinstance(features, dict)
        or not 1 <= len(features) <= 128
        or any(
            not isinstance(k, str)
            or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,95}", k)
            or k in {"self", "symbol", "constructor", "prototype", "weight", "reason"}
            or (v is not None and not _num(v))
            for k, v in features.items()
        )
    ):
        raise ValueError("研究特征必须是有限数值或空值")
    body = encode({"symbol": symbol, "at": at, "features": features, "model": m})
    key = digest(body)
    db = store.db
    # Savepoint leaves unrelated caller-owned transactions untouched.
    db.execute("SAVEPOINT archive_catalyst")
    try:
        db.execute("""CREATE TABLE IF NOT EXISTS catalyst_snapshot(
            id INTEGER PRIMARY KEY, symbol TEXT NOT NULL, available TEXT NOT NULL,
            fingerprint TEXT UNIQUE NOT NULL, body TEXT NOT NULL)""")
        db.execute("""CREATE INDEX IF NOT EXISTS catalyst_timeline
                   ON catalyst_snapshot(symbol,available DESC,id DESC)""")
        available = _now()
        if at > available or (m and m["available"] > available):
            raise ValueError("不能写入尚未可用的研究快照")
        db.execute(
            """INSERT OR IGNORE INTO catalyst_snapshot(symbol,available,fingerprint,body)
                      VALUES(?,?,?,?)""",
            (symbol, available, key, body),
        )
        row = db.execute("SELECT available FROM catalyst_snapshot WHERE fingerprint=?", (key,)).fetchone()
        saved = row[0]
    except Exception:
        db.execute("ROLLBACK TO archive_catalyst")
        raise
    finally:
        db.execute("RELEASE archive_catalyst")
    return dict(json.loads(body), available=saved)


def history(store, symbol, at, limit=1000):
    """Newest first. No snapshot table is created by backtests."""
    symbol, at = ticker(symbol), min(_utc(at), _now())
    if not _has(store.db, "catalyst_snapshot"):
        return []
    out = []
    rows = store.db.execute(
        """SELECT available,body,fingerprint FROM catalyst_snapshot
        WHERE symbol=? AND available<=? ORDER BY available DESC,id DESC LIMIT ?""",
        (symbol, at, max(0, int(limit))),
    )
    for available, body, key in rows:
        if digest(body) != key:
            raise ValueError("研究快照校验未通过")
        x = json.loads(body)
        if (
            x["symbol"] != symbol
            or _utc(x["at"]) > _utc(available)
            or (x["model"] and _utc(x["model"]["available"]) > _utc(available))
        ):
            raise ValueError("研究快照时间或证券不一致")
        out.append(dict(x, available=available))
    return out


def features_at(store, symbol, at):
    return next(iter(history(store, symbol, at, 1)), None)


def _wire(engine, symbol, at):
    if engine is None:
        return
    # engine.db() also runs schema setup on the live collector. Use a short,
    # read-only connection when a real desktop path is available.
    if hasattr(engine, "ROOT"):
        path = Path(engine.ROOT) / "research.sqlite"
        if not path.is_file():
            return
        conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.15)
    elif hasattr(engine, "db"):
        conn = engine.db()
    else:
        return
    with contextlib.closing(conn) as db:
        if not _has(db, "wire_event"):
            return
        fields = {r[1] for r in db.execute("PRAGMA table_info(wire)")}
        published_expr = "w.published"
        if "raw" in fields:
            # SEC's official acceptance clock is deliberately stored separately.
            published_expr = (
                "coalesce(w.published,CASE WHEN json_valid(w.raw) THEN json_extract(w.raw,'$.accepted') END)"
            )
        rows = db.execute(
            f"""SELECT w.story,w.provider,{published_expr},w.seen,w.stored,
            v.processed,v.payload FROM wire w JOIN wire_event v ON v.wid=w.id
            WHERE json_valid(v.payload) AND EXISTS
            (SELECT 1 FROM json_each(v.payload,'$.affected_entities') WHERE value=?)
            ORDER BY w.id""",
            (symbol,),
        ).fetchall()
    try:
        import ai_router
    except ImportError:
        ai_router = None
    for story, provider, published, seen, stored, processed, payload in rows:
        ev = json.loads(payload)
        times = [_time(t) for t in (published, seen, stored, processed, ev.get("time") or published)]
        if ev.get("revision"):
            times.append(_time(ev["revision"]))
        if not all(times) or max(times) > at:
            continue
        if ai_router:
            ev = ai_router.correct_event(ev)
        title = ev.get("headline") or ""
        entity = (ev.get("perEntity") or {}).get(symbol)
        if entity is None:
            entity = ev if len(ev.get("affected_entities", [])) == 1 and "perEntity" not in ev else {}
        verified = entity.get("verifiedSpan") is True and bool(entity.get("evidence"))
        vote = entity.get("direction") if verified else None
        kind = entity.get("event_type") or ev.get("event_type") or "其他"
        if (
            ai_router.is_schedule(title)
            if ai_router
            else re.search(
                r"(?i)\b(?:schedules?|to (?:host|announce|report))\b.*(?:earnings|results|call)", title
            )
        ):
            kind, vote = "财报日程", None
        yield {
            "id": ev.get("event_id") or story,
            "story": story,
            "accession": ev.get("accession"),
            "title": title,
            "kind": kind,
            "published": max(times[0], times[4]),
            "available": max(times),
            "source": provider,
            "url": _url(ev.get("url")),
            "direction": vote if type(vote) is int and vote in (-1, 0, 1) else None,
        }


def _records(store, symbol, at):
    """Filter timestamps before picking versions. A later fetch cannot hide an old version."""
    news, filings, estimates = [], {}, []
    rows = store.db.execute(
        """SELECT kind,ref,period,published,available,fetched,source,payload
        FROM records WHERE symbol=? AND kind IN ('news','sec','estimates') ORDER BY id""",
        (symbol,),
    )
    for kind, ref, period, published, available, fetched, source, payload in rows:
        times = [_time(available), _time(fetched)]
        if published:
            times.append(_time(published))
        if not all(times) or max(times) > at:
            continue
        seen, x = max(times), json.loads(payload)
        if kind == "estimates":
            for item in x:
                clock = _time(item.get("available") or seen)
                if clock and max(clock, seen) <= at:
                    estimates.append(dict(item, available=max(clock, seen)))
        elif kind == "sec" and x.get("form") in ("10-Q", "10-K"):
            try:
                filed = str(dt.date.fromisoformat(x["filed"]))
                if (
                    not dt.date.fromisoformat(period)
                    <= dt.date.fromisoformat(filed)
                    <= dt.date.fromisoformat(_day(at))
                ):
                    continue
            except (ValueError, KeyError, TypeError):
                continue
            key = (x["form"], period)
            if key not in filings or seen >= filings[key]["available"]:
                filings[key] = {
                    "id": ref,
                    "kind": x["form"],
                    "title": f"{period} · {x['form']} 申报",
                    "available": seen,
                    "filed": filed,
                    "period": period,
                    "source": "SEC",
                    "url": _url(source),
                    "revenue": x.get("metrics", {}).get("revenue"),
                }
        elif kind == "news":
            pub, clock = _time(x.get("published") or published), _time(x.get("available") or seen)
            if pub and clock and max(pub, clock) <= at:
                news.append(
                    {
                        "id": ref,
                        "story": ref,
                        "kind": "其他",
                        "title": x.get("headline"),
                        "published": pub,
                        "available": max(seen, pub, clock),
                        "source": "本地新闻",
                        "url": _url(source),
                        "direction": None,
                    }
                )
    # The supplementary event table is mutable. Do not use the first observation
    # to authorize a later revision, even when the canonical URL is unchanged.
    if _has(store.db, "news_intel_event"):
        for key, title, source, url, pub, first, updated, metadata in store.db.execute(
            """
                SELECT event_id,headline,source,canonical_url,published_at,first_seen_at,updated_at,metadata
                FROM news_intel_event WHERE json_valid(symbols)
                AND EXISTS(SELECT 1 FROM json_each(symbols) WHERE value=?)""",
            (symbol,),
        ):
            times = [_time(t) for t in (pub, first, updated)]
            if not all(times) or max(times) > at:
                continue
            meta = json.loads(metadata)
            if meta.get("dateOnly"):
                continue
            news.append(
                {
                    "id": key,
                    "title": title,
                    "kind": "其他",
                    "source": source,
                    "url": _url(url),
                    "published": times[0],
                    "available": max(times),
                    "accession": meta.get("accession"),
                    "direction": None,
                }
            )
    return news, sorted(filings.values(), key=lambda r: r["period"], reverse=True), estimates


def _events(rows):
    """Keep the first visible evidence per cluster, including mirrored headlines."""
    unique, keys = [], set()
    for e in sorted(rows, key=lambda r: r["available"]):
        if not e.get("title"):
            continue
        tokens = {(k, e[k]) for k in ("id", "story", "accession") if e.get(k)}
        if e.get("url"):
            u = urlsplit(e["url"])
            query = tuple(
                sorted(
                    (k, v)
                    for k, v in parse_qsl(u.query)
                    if not k.lower().startswith("utm_") and k.lower() not in {"fbclid", "gclid"}
                )
            )
            if u.path.rstrip("/") or query:
                tokens.add(("url", u.hostname, u.path.rstrip("/"), query))
        tokens.add(("headline", _day(e["published"]), re.sub(r"\W+", "", e["title"].casefold())))
        exists = not tokens.isdisjoint(keys)
        keys.update(tokens)
        if not exists:
            unique.append(e)
    return sorted(unique, key=lambda r: r["published"], reverse=True)


def _market(files, symbol, at, warnings):
    """Read one adjusted share basis for stock and benchmark, without a live fetch."""
    if not files.get("split"):
        warnings.append("缺拆股复权日线，暂停价格研究。")
        return {}, {}, {}
    import duckdb

    data, spy, calendar = {}, {}, {}
    with duckdb.connect(
        config={
            "threads": 2,
            "memory_limit": "384MB",
            "autoinstall_known_extensions": False,
            "autoload_known_extensions": False,
        }
    ) as db:
        db.execute("SET TimeZone='UTC'")
        if files.get("calendar"):
            cols = db.execute("SELECT * FROM read_parquet(?) LIMIT 0", [files["calendar"]]).description
            close = "close_time" if any(c[0] == "close_time" for c in cols) else "NULL"
            for d, clock in db.execute(
                f"SELECT trade_date::DATE,{close} FROM read_parquet(?)", [files["calendar"]]
            ).fetchall():
                if d:
                    local = str(clock).split(" ")[-1] if clock else "16:00"
                    if d.weekday() < 5:
                        calendar[str(d)] = _local(str(d), local)
        for d in [] if calendar else files.get("sessions", []):
            calendar.setdefault(d, _local(d))
        names = [symbol, "SPY"]
        if files.get("master"):
            cols = db.execute("SELECT * FROM read_parquet(?) LIMIT 0", [files["master"]]).description
            filt = (
                "AND first_seen_at::TIMESTAMPTZ<=?::TIMESTAMPTZ"
                if any(c[0] == "first_seen_at" for c in cols)
                else ""
            )
            blocked = {
                r[0]
                for r in db.execute(
                    f"""SELECT symbol FROM read_parquet(?)
                WHERE symbol IN (?,?) {filt} GROUP BY symbol HAVING count(DISTINCT asset_id)>1""",
                    [files["master"], *names] + ([at] if filt else []),
                ).fetchall()
            }
            if blocked:
                warnings.append("证券身份不唯一，已排除 " + "、".join(sorted(blocked)))
                names = [s for s in names if s not in blocked]
        rows = db.execute(
            """SELECT DISTINCT ON(symbol,trade_date) symbol,trade_date::DATE,
            open,high,close,volume,ingested_at::TIMESTAMPTZ
            FROM read_parquet(?) WHERE symbol IN (SELECT unnest(?))
            AND trade_date::DATE<=?::DATE AND try_cast(ingested_at AS TIMESTAMPTZ)<=?::TIMESTAMPTZ
            AND low>0 AND low<=least(open,close) AND high>=greatest(open,close)
            AND volume>=0 AND isfinite(open+high+low+close+volume)
            ORDER BY symbol,trade_date,ingested_at::TIMESTAMPTZ DESC,open,high,close,volume""",
            [files["split"], names, _day(at), at],
        ).fetchall()
    if not calendar:
        warnings.append("缺交易所日历，暂按本股与 SPY 已观测交易日对齐，无法核验共同缺口。")
    for sym, d, opening, high, close, volume, seen in rows:
        day = str(d)
        if files.get("calendar") and day not in calendar:
            continue
        end = calendar.get(day) or _local(day)
        if end > at or d.weekday() > 4:
            continue
        calendar.setdefault(day, end)
        (data if sym == symbol else spy)[day] = {
            "open": float(opening),
            "high": float(high),
            "close": float(close),
            "volume": float(volume),
            "available": max(_utc(seen), end),
        }
    if not data:
        warnings.append("截至该时点没有已入库的完整日线。")
    elif not spy:
        warnings.append("缺独立的 SPY 对照，超额收益留空。")
    return data, spy, {d: end for d, end in sorted(calendar.items()) if end <= at}


class _Series:
    def __init__(self, bars, spy, calendar):
        self.bars, self.spy, self.days = bars, spy, list(calendar)
        self.ends = list(calendar.values())
        self.gaps = [0]
        for a, b in zip(self.days, self.days[1:]):
            self.gaps.append(self.gaps[-1] + ((dt.date.fromisoformat(b) - dt.date.fromisoformat(a)).days > 5))

    def span(self, start, end):
        return 0 <= start <= end < len(self.days) and self.gaps[start] == self.gaps[end]

    def change(self, start, end, excess=False):
        if not self.span(start, end):
            return None
        a, b = self.days[start], self.days[end]
        if a not in self.bars or b not in self.bars:
            return None
        r = self.bars[b]["close"] / self.bars[a]["close"] - 1
        if excess:
            if a not in self.spy or b not in self.spy:
                return None
            r -= self.spy[b]["close"] / self.spy[a]["close"] - 1
        return round(r, 8)

    def metrics(self, i):
        if not self.span(i, i) or self.days[i] not in self.bars:
            return {}
        last = self.bars[self.days[i]]
        vals = {"fade": last["close"] / last["high"] - 1}
        for n in (1, 5, 20):
            vals[f"ret{n}"] = self.change(i - n, i)
            vals[f"excess{n}"] = self.change(i - n, i, True)
        if vals["ret1"] is not None:
            vals["gap"] = last["open"] / self.bars[self.days[i - 1]]["close"] - 1
        if self.span(i - 20, i) and all(d in self.bars for d in self.days[i - 20 : i]):
            rows = [self.bars[d] for d in self.days[i - 20 : i]]
            volume = mean(r["volume"] for r in rows)
            vals["volumeRatio"] = last["volume"] / volume if volume else None
            vals["drawdown20"] = last["close"] / max(r["high"] for r in rows[1:] + [last]) - 1
            past = [self.change(j - 1, j) for j in range(i - 20, i)]
            if None not in past and stdev(past) > 1e-10:
                vals["z20"] = (vals["ret1"] - mean(past)) / stdev(past)
        return vals

    def track(self, event):
        # Date-only SEC filings are retrospective only. Assume no same-day trading.
        t = _local(event["filed"], "23:59:59") if "filed" in event else event["published"]
        i = bisect_right(self.ends, t)
        row = dict(event, point=i, windows={}, measuredAt=event["available"])
        if not i or (dt.date.fromisoformat(_day(t)) - dt.date.fromisoformat(self.days[i - 1])).days > 5:
            return row
        row.update(
            baseDate=self.days[i - 1],
            preRunup5=self.change(i - 6, i - 1),
            preRunup20=self.change(i - 21, i - 1),
        )
        # A retrospective price comparison can be much newer than the
        # underlying article. Keep its own availability for citations.
        for index in (i - 1, i - 6, i - 21):
            if index >= 0 and self.days[index] in self.bars:
                row["measuredAt"] = max(row["measuredAt"], self.bars[self.days[index]]["available"])
        if i < len(self.days):
            row["eventDate"] = self.days[i]
            row["timely"] = event["available"] < self.ends[i]
        for n in WINDOWS:
            j = i + n - 1
            r = self.change(i - 1, j)
            if r is None:
                continue
            excess = self.change(i - 1, j, True)
            inputs = [self.bars[self.days[k]]["available"] for k in (i - 1, j)]
            if excess is not None:
                inputs.extend(self.spy[self.days[k]]["available"] for k in (i - 1, j))
            ready = max(event["available"], *inputs)
            row["measuredAt"] = max(row["measuredAt"], ready)
            row["windows"][str(n)] = {
                "endDate": self.days[j],
                "available": ready,
                "return": r,
                "abnormal": excess,
            }
        return row


def _study(rows, before=None):
    """Per horizon take the earliest non-overlapping windows. No pooled lookahead."""
    out = {}
    for n in WINDOWS:
        sample, end = [], -1
        for row in sorted(rows, key=lambda x: x["point"]):
            window = row["windows"].get(str(n))
            if window and row["point"] > end and (before is None or row["point"] + n <= before):
                sample.append(window)
                end = row["point"] + n - 1
        rs = [x["return"] for x in sample]
        xs = [x["abnormal"] for x in sample if x["abnormal"] is not None]
        out[str(n)] = {
            "n": len(rs),
            "excessN": len(xs),
            "meanReturn": mean(rs) if rs else None,
            "medianReturn": median(rs) if rs else None,
            "meanExcess": mean(xs) if xs else None,
            "positiveRate": mean(r > 0 for r in rs) if rs else None,
            "insufficient": len(rs) < MIN_N or len(xs) < MIN_N,
        }
    return out


def _study_items(summary):
    items = []
    for n, x in summary.items():
        pos = f"{x['positiveRate']:.0%}" if x["n"] else "待补"
        items.append(
            dict(
                title=f"{n} 交易日 · 样本 {x['n']} · 均值 {_pct(x['meanReturn'])}",
                detail=f"中位 {_pct(x['medianReturn'])} · 上涨占比 {pos} · 对 SPY 超额 {_pct(x['meanExcess'])}（{x['excessN']} 例）"
                + (" · 样本不足，至少需 5 例" if x["insufficient"] else ""),
                **({"tone": "warn"} if x["insufficient"] else {}),
            )
        )
    return items


def _anomalies(series, events, filings):
    rows, items = [], []
    for i in range(len(series.days) - 1, max(-1, len(series.days) - 61), -1):
        m = series.metrics(i)
        if m.get("ret1") is None or (
            abs(m["ret1"]) < 0.03 and abs(m.get("z20", 0)) < 2 and (m.get("volumeRatio") or 0) < 2
        ):
            continue
        day = series.days[i]
        candidates = [e for e in events if series.ends[i - 1] <= e["published"] < series.ends[i]]
        candidates.sort(
            key=lambda e: (e["kind"] in ("其他", "日程", "财报日程"), e["available"] >= series.ends[i])
        )
        accessions = {e["accession"] for e in candidates if e.get("accession")}
        notices = [e for e in filings if e["filed"] == day and e["id"] not in accessions]
        rows.append({"day": day, "metrics": m, "candidates": candidates[:6], "filings": notices[:2]})
        z = f"{m['z20']:+.2f}σ" if "z20" in m else "标准分待补"
        v = f"{m['volumeRatio']:.2f} 倍量" if m.get("volumeRatio") is not None else "量比待补"
        items.append(
            {
                "title": f"{day} · {_pct(m['ret1'])} · {z} · {v}",
                "detail": f"跳空 {_pct(m.get('gap'))} · 对 SPY 超额 {_pct(m['excess1'])} · "
                + (
                    f"同期 {len(candidates)} 条候选消息，须核对发布时间和其他因素"
                    if candidates
                    else "同期未找到可核验消息，原因未明"
                ),
                "tone": "up" if m["ret1"] > 0 else "down",
            }
        )
        for e in candidates[:2] + notices[:1]:
            note = (
                "申报仅有日期，无法确认盘中可见"
                if "filed" in e
                else "收盘后才处理，仅供回顾"
                if e["available"] >= series.ends[i]
                else "收盘前已处理"
            )
            items.append(
                {
                    "title": e["title"],
                    "detail": f"{e['kind']} · {note} · 同期出现不代表因果",
                    "at": e["available"],
                    "source": e["source"],
                    "url": e["url"],
                }
            )
        if len(rows) >= 5:
            break
    return rows, items


def _finance(series, f, filings, estimates):
    statements = [e for e in filings if _num(e["revenue"])]
    if not statements:
        return "未取得带营收的 SEC 申报及事前一致预期。"
    last = statements[0]
    prior = next(
        (
            e
            for e in statements[1:]
            if e["kind"] == last["kind"]
            and 345
            <= (dt.date.fromisoformat(last["period"]) - dt.date.fromisoformat(e["period"])).days
            <= 385
        ),
        None,
    )
    i = len(series.days) - 1
    yearly = series.change(i - 252, i)
    if prior and prior["revenue"] > 0 and yearly is not None:
        f["divergence"] = yearly - (last["revenue"] / prior["revenue"] - 1)
    horizon = "fiscal year" if last["kind"] == "10-K" else "fiscal quarter"
    # Period end precedes the filing and any normal earnings release. A later
    # "30 days ago" field or a back-imported forecast is never an ex-ante estimate.
    eligible = [
        x
        for x in estimates
        if x.get("period") == last["period"]
        and x.get("horizon") == horizon
        and _num(x.get("revenue"))
        and x["revenue"] > 0
        and x["available"] < _local(last["period"], "00:00")
    ]
    note = f"{last['period']} · {last['kind']} 营收"
    if not eligible:
        return note + "缺期末前已入库的同口径预期。"
    pred = max(eligible, key=lambda x: x["available"])
    f["surprise"] = last["revenue"] / pred["revenue"] - 1
    return (
        note
        + f" {last['revenue']:,.0f} / 预期 {pred['revenue']:,.0f} − 1，预期入库于 {pred['available'][:10]}。"
    )


def _event_features(f, focus, events, series):
    i = focus["point"]
    f["preRunup5"] = run = focus.get("preRunup5")
    f["preRunup20"] = focus.get("preRunup20")
    w = focus["windows"].get("1", {})
    f["reaction1"] = reaction = w.get("return")
    f["reactionExcess1"] = w.get("abnormal")
    if focus.get("timely") and focus["direction"] == 1:
        if run is not None and reaction is not None:
            f["sellTheNews"] = int(run > 0 and reaction < 0)
            if run > 0:
                # Price points lost relative to the gain, both in the same share basis.
                f["giveback"] = max(0, -reaction) * (1 + run) / run
        f["persistence"] = series.change(i, i + 4, True)
    if focus.get("baseDate"):
        prior = [series.change(j - 20, j, True) for j in range(max(20, i - 253), i - 1)]
        prior = [x for x in prior if x is not None]
        excess = series.change(i - 21, i - 1, True)
        if excess is not None and len(prior) >= 60:
            f["crowding"] = mean((x < excess) + 0.5 * (x == excess) for x in prior)

    def words(e):
        return set(re.findall(r"[a-z0-9]+|[\u4e00-\u9fff]", e["title"].casefold()))

    known = set()
    start = _ago(focus["published"], 30)
    for e in events:
        if start <= e["published"] < focus["published"] and e["available"] < focus["published"]:
            known.update(words(e))
    current = words(focus)
    if known and current:
        f["novelty"] = len(current - known) / len(current)


def _indicators(f, finance):
    notes = {
        "crowding": (
            "前20交易日超额在此前最多252个窗口的分位，仅作预期拥挤代理。",
            "需当次事件前20日超额及至少60个历史窗口。",
        ),
        "giveback": (
            "首日回吐金额除以事前5日涨额，超过100%表示跌穿起点。",
            "需收盘前已处理的有据利好、事前5日上涨及完整首日价格。",
        ),
        "novelty": (
            "标题中未在过去30日已知标题出现的词元占比，不验证事实新旧。",
            "缺事件标题或发布前30日已知标题。",
        ),
        "persistence": (
            "利好首日收盘至第5日收盘相对 SPY 的超额。",
            "需收盘前已处理的有据利好与第1、5日同步收盘。",
        ),
        "surprise": (finance, finance),
        "divergence": (
            "近252交易日股价涨幅减最新同口径 SEC 营收同比，两者周期并不完全重合。",
            "需至少253日行情及相隔约一年的同口径 SEC 营收。",
        ),
    }
    return [
        {
            "title": FEATURES[k]
            + " · "
            + (
                f"{f[k]:.1%}" if k in ("crowding", "novelty", "giveback") and f[k] is not None else _pct(f[k])
            ),
            "detail": pair[int(f[k] is None)],
        }
        for k, pair in notes.items()
    ]


def _reviews(store, symbol, at):
    """Do not rescore a historical call or infer an outcome from pending records."""
    if not _has(store.db, "agent_call") or not _has(store.db, "agent_outcome"):
        return []
    rows = store.db.execute(
        """SELECT c.issued,c.entry,c.horizon,c.body,o.exit,o.settled,o.body
            FROM agent_call c LEFT JOIN agent_outcome o USING(symbol,entry,horizon)
            WHERE c.symbol=? ORDER BY c.entry DESC,c.horizon""",
        (symbol,),
    )
    out = []
    for issued, entry, horizon, body, end, settled, outcome in rows:
        issued = _time(issued)
        if not issued or issued > at or issued >= _local(entry, "09:30"):
            continue
        score = json.loads(body).get("value")
        if not _num(score):
            continue
        name = {"short": "5日", "medium": "21日", "long": "126日"}.get(horizon, horizon)
        item = {
            "title": f"{entry} 开盘 · {name}",
            "at": issued,
            "source": "已锁定研究记录",
            "before": f"{_day(issued)} 锁定 · 评分 {score:.1f}",
            "after": "待结算",
            "detail": "等待可用结算记录",
        }
        if outcome and end and end >= entry and _time(settled) and _local(end) <= _utc(settled) <= at:
            x = json.loads(outcome)
            if (
                _time(x.get("available"))
                and _utc(x["available"]) <= _utc(settled)
                and _num(x.get("actual"))
                and _num(x.get("spy"))
            ):
                r = x["actual"]
                item.update(
                    at=_utc(settled),
                    after=f"实际 {_pct(r)} · 超额 {_pct(r - x['spy'])}",
                    detail=f"截至 {end} 收盘 · SPY {_pct(x['spy'])} · "
                    + (
                        "无方向判断"
                        if r == 0 or score == 50
                        else "方向一致"
                        if (score - 50) * r > 0
                        else "方向相反，需复核"
                    ),
                )
        out.append(item)
        if len(out) == 12:
            break
    return out


def _track_item(r):
    detail = " · ".join(
        f"{n}日 {_pct(w['return'])}（超额 {_pct(w['abnormal'])}）" for n, w in r["windows"].items()
    )
    note = (
        f"{r['filed']} 申报，次交易日起算"
        if "filed" in r
        else "首日收盘后处理，仅供回顾"
        if r.get("timely") is False
        else "按发布时点对齐"
    )
    if "published" in r:
        note += " · 纽约发布 " + dt.datetime.fromisoformat(r["published"]).astimezone(NY).strftime(
            "%m-%d %H:%M"
        )
    return {
        "title": r["title"],
        "at": r["measuredAt"],
        "source": r["source"],
        "url": r["url"],
        "detail": f"{r['kind']} · {r.get('eventDate') or '等待行情'} · {note}",
        "before": f"事前5日 {_pct(r.get('preRunup5'))} · 20日 {_pct(r.get('preRunup20'))}",
        "after": detail or "尚无完整窗口",
    }


def build(store, engine, symbol, at, files, model=None):
    """Build an as-of report without changing the collector, agent ledger or archives."""
    symbol, at = ticker(symbol), min(_utc(at), _now())
    warnings = []
    news, filings, estimates = _records(store, symbol, at)
    try:
        news.extend(_wire(engine, symbol, at))
    except sqlite3.OperationalError:
        warnings.append("采集库暂不可读，仅显示综合研究库中已保存的消息。")
    events = _events(news)
    bars, spy, cal = _market(files or {}, symbol, at, warnings)
    series = _Series(bars, spy, cal)
    f = dict.fromkeys(FEATURES)
    data_day = max(bars, default=None)
    if data_day:
        if data_day < _day(_ago(at, 5)) or data_day != series.days[-1]:
            warnings.append(f"最新可用收盘为 {data_day}，缺近期完整行情，暂停当日价格特征。")
        else:
            f.update(series.metrics(len(series.days) - 1))
    recent = [e for e in events if e["published"] >= _ago(at, 7)]
    f.update(
        news24h=sum(e["published"] >= _ago(at, 1) for e in recent),
        news7d=len(recent),
        positive7d=sum(e["direction"] == 1 for e in recent),
        negative7d=sum(e["direction"] == -1 for e in recent),
    )
    classified = [series.track(e) for e in events if e["kind"] not in ("其他", "日程", "财报日程", "未知")]
    focus = next(
        (x for x in classified if x["direction"] in (-1, 1) and x["published"] >= _ago(at, 7)),
        next(iter(classified), None),
    )
    samples = []
    tracked = []
    if focus:
        _event_features(f, focus, events, series)
        samples = [x for x in classified if x["kind"] == focus["kind"] and x["point"] < focus["point"]]
        tracked = [focus] + [x for x in classified if x is not focus][:5]
    study = _study(samples, focus["point"] if focus else None)
    sec = [series.track(e) for e in filings]
    sec_study = _study([e for e in sec if e["kind"] == sec[0]["kind"]])
    finance = _finance(series, f, filings, estimates)
    anomalies, moves = _anomalies(series, events, filings)
    reviews = _reviews(store, symbol, at)
    stored = features_at(store, symbol, at)
    live_model = (
        _model(model) if model and _time(model.get("available")) and _utc(model["available"]) <= at else None
    )
    if not live_model and stored:
        live_model = stored["model"]
    items = []
    if data_day:
        items.append(
            {
                "title": f"{symbol} · {data_day} · 收盘 {bars[data_day]['close']:,.2f}",
                "detail": f"近1日 {_pct(f['ret1'])} · 5日 {_pct(f['ret5'])} · 20日 {_pct(f['ret20'])} · 20日超额 {_pct(f['excess20'])}",
                "source": "拆股复权日线",
                "at": bars[data_day]["available"],
            }
        )
    items.append(
        {
            "title": f"24小时 {f['news24h']} 条 · 近7日 {len(recent)} 条",
            "detail": f"按发布时间去重 · 有逐字依据的正面 {f['positive7d']} 条、负面 {f['negative7d']} 条。仅统计本机已处理记录，优先关注近7日有明确方向的最新事件。",
        }
    )
    if focus:
        label = {1: "满足利好兑现条件", 0: "未满足利好兑现条件", None: "利好兑现条件待核验"}[f["sellTheNews"]]
        detail = focus["title"] + " · " + focus["kind"] + " · " + _day(focus["published"]) + " 发布"
        if focus["direction"] != 1:
            detail += " · 缺少针对本股的明确正面证据"
        elif focus.get("timely") is False:
            detail += " · 首日收盘后处理，仅供回顾"
        elif f["sellTheNews"] is None:
            detail += " · 缺事前或首日行情"
        items.append(
            {
                "title": label,
                "detail": detail,
                "at": focus["measuredAt"],
                "source": focus["source"],
                "url": focus["url"],
                "before": f"事前5日 {_pct(f['preRunup5'])} · 20日 {_pct(f['preRunup20'])}",
                "after": f"首日 {_pct(f['reaction1'])} · 对 SPY 超额 {_pct(f['reactionExcess1'])}",
            }
        )
    else:
        warnings.append("暂无明确分类的事件，财报日程不计入业绩。")
    if live_model and ("score" in live_model or "direction" in live_model):
        items.append(
            {
                "title": "主模型 · " + live_model["model"],
                "at": live_model["available"],
                "detail": f"评分 {live_model.get('score', '待补')} · 方向 "
                + {1: "正面", 0: "中性", -1: "负面"}.get(live_model.get("direction"), "待核验"),
            }
        )
    items.extend({"title": "数据提示", "detail": w, "tone": "warn"} for w in warnings)
    sections = [
        {"title": "Sell the News · 利好兑现", "items": items},
        {"title": "预期与反应", "items": _indicators(f, finance)},
        {
            "title": "同股同类历史事件" + (f" · {focus['kind']}" if focus else ""),
            "items": (
                [
                    {
                        "title": "按发布时间测量价格反应",
                        "detail": "前收至第 N 日收盘，盘后顺延。仅纳入本次之前已结束的窗口，各期去除重叠区间。超额按相同起止日减 SPY，仅作回顾。",
                    }
                ]
                + _study_items(study)
                if focus
                else []
            ),
            "empty": "暂无可匹配的明确事件。",
        },
        {
            "title": "异常波动与候选催化剂 · 近60交易日",
            "items": moves,
            "empty": "暂无可核验的单日涨跌幅达3%、偏离达2σ或成交量达前20日均值两倍的记录。",
        },
        {
            "title": "事件跟踪 · 实际反应",
            "items": [_track_item(x) for x in tracked],
            "empty": "暂无可跟踪的明确事件。",
        },
    ]
    if sec:
        sections.append(
            {
                "title": f"SEC · 历次 {sec[0]['kind']} 申报后表现",
                "items": [
                    {
                        "title": "历史申报日回顾",
                        "detail": "仅有申报日期，从下一交易日起算，按申报日收盘为基准。可含事后补录，不能作为当时信号。各期去除重叠样本。",
                    }
                ]
                + _study_items(sec_study)
                + [_track_item(x) for x in sec if x["kind"] == sec[0]["kind"]][:3],
            }
        )
    sections.append({"title": "已锁定判断与事后复盘", "items": reviews, "empty": "暂无已锁定的事前判断。"})
    return sanitize_for_context(
        {
            "symbol": symbol,
            "at": at,
            "day": data_day,
            "features": f,
            "model": live_model,
            "sections": sections,
            "events": events[:50],
            "study": study,
            "secStudy": sec_study,
            "anomalies": anomalies,
            "reviews": reviews,
            "warnings": warnings,
            "focus": focus,
            "tracking": tracked,
        }
    )
