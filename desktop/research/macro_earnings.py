"""Read-only earnings evidence and opt-in, local, versioned index data.

Current observations come only from existing desktop stores. Historical watch
membership cannot be inferred from today's settings, so a replay is limited to
actual local captures. Filing dates never override the desktop availability.
"""

from __future__ import annotations

import contextlib
import csv
import datetime as dt
import hashlib
import io
import json
import math
import re
import sqlite3
import statistics
import time
from pathlib import Path
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
FILENAME = "macro-earnings.sqlite"
VERSION_KEY = "macro:earnings:revision"
CSV_FIELDS = ("date", "source", "ntm_eps", "forward_pe", "up", "down", "flat")
QUARTER_AGE = 155
ESTIMATE_AGE = 7
SNAPSHOT_AGE = 7
INDEX_AGE = 31
SCOPE = "本机自选 · 单季"
INDEX_SCOPE = "标普 500 · 固定财年 30 日"
LOCAL_SCOPE = "自选 · 最近财年 30 日"


def _day(ts):
    return dt.datetime.fromtimestamp(ts, ET).date().isoformat()


def _date(s):
    if isinstance(s, str) and re.fullmatch(r"\d{4}-\d\d-\d\d", s):
        with contextlib.suppress(ValueError):
            return dt.date.fromisoformat(s)
    return None


def _days(end, start):
    return (dt.date.fromisoformat(end) - dt.date.fromisoformat(start)).days


def _cut(e, cut=None):
    now = int(time.time())
    today = _day(now)
    if cut in (None, ""):
        return today, now, True
    date = _date(cut)
    if not date or cut > today or date.year < 1900:
        raise e.Problem("请使用不晚于美东今天的有效日期")
    end = dt.datetime.combine(date + dt.timedelta(days=1), dt.time(), ET)
    return cut, min(now, int(end.timestamp()) - 1), cut == today


def _seen(value):
    try:
        if type(value) in (float, int):
            return int(value) if 0 < value < 10**10 else None
        t = dt.datetime.fromisoformat(value)
        if t.tzinfo is not None:
            return int(t.timestamp())
    except (ValueError, TypeError, OverflowError, OSError):
        pass
    return None


def _num(v):
    if type(v) in (float, int) and abs(v) < 1e24 and math.isfinite(v):
        return v
    return None


def _pct(n, base):
    if n is None or base is None or base <= 0:
        return None
    value = 100 * n / base
    return round(value, 4) if math.isfinite(value) else None


def _growth(current, prior):
    if current is not None and prior is not None:
        return _pct(current - prior, prior)
    return None


def _median(values):
    data = [v for v in values if v is not None]
    return round(statistics.median(data), 4) if data else None


def _serialize(data):
    return json.dumps(data, sort_keys=True, allow_nan=False, ensure_ascii=False, separators=(",", ":"))


def _digest(data):
    return hashlib.sha256(_serialize(data).encode("utf-8")).hexdigest()


@contextlib.contextmanager
def _reader(path, table):
    if not path.is_file():
        yield None
        return
    with contextlib.closing(
        sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=3)
    ) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        ok = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()
        yield db if ok else None


@contextlib.contextmanager
def _writer(e):
    root = Path(e.ROOT)
    root.mkdir(parents=True, exist_ok=True)
    with contextlib.closing(sqlite3.connect(root / FILENAME, timeout=5)) as db, db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS captures(
            id INTEGER PRIMARY KEY, at INTEGER NOT NULL,
            digest TEXT NOT NULL, payload TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS capture_clock ON captures(at,id);
        CREATE TABLE IF NOT EXISTS observations(
            id INTEGER PRIMARY KEY, at INTEGER NOT NULL, day TEXT NOT NULL,
            payload TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS observation_clock ON observations(day,at,id);
        """)
        db.execute("BEGIN IMMEDIATE")
        yield db


def _filing_valid(period, filed, seen):
    return _date(period) and _date(filed) and period <= filed <= _day(seen)


def _sec_url(url):
    return url if isinstance(url, str) and url.startswith("https://www.sec.gov/Archives/") else ""


def _integrated(e, watch, cut, end):
    """Keep only actually observed SEC records and latest estimates per company."""
    filings, estimates = {}, {}
    path = Path(e.ROOT) / "Integrated" / "research.sqlite"
    start = (dt.date.fromisoformat(cut) - dt.timedelta(days=560)).isoformat()
    with _reader(path, "records") as db:
        if db is None:
            return filings, estimates
        end_stamp = dt.datetime.fromtimestamp(end, dt.UTC).isoformat(timespec="seconds")
        codes = ",".join("?" for _ in watch)
        sql = f"""SELECT kind, symbol, period, published, available, source, ref, payload
            FROM records WHERE symbol IN ({codes}) AND available<=? AND (
                (kind='sec' AND period BETWEEN ? AND ?) OR
                (kind='estimates' AND ref='consensus')
            ) ORDER BY available DESC,id DESC"""
        for kind, sym, period, published, available, source, ref, raw in db.execute(
            sql, (*watch, end_stamp, start, cut)
        ):
            seen = _seen(available)
            if not seen or seen > end or (published and (_seen(published) or end + 1) > end):
                continue
            try:
                payload = json.loads(raw)
            except (ValueError, TypeError):
                continue
            if kind == "estimates":
                if sym not in estimates and isinstance(payload, list):
                    estimates[sym] = (seen, payload)
                continue
            if not isinstance(payload, dict) or not _filing_valid(period, payload.get("filed"), seen):
                continue
            metrics = payload.get("metrics")
            if payload.get("form") not in ("10-Q", "10-K") or not isinstance(metrics, dict):
                continue
            # Never treat an annual statement as a fourth quarter.
            filings.setdefault(sym, {}).setdefault(
                period,
                {
                    "date": period,
                    "ref": ref,
                    "filed": payload["filed"],
                    "fiscal": "",
                    "seen": seen,
                    "annual": payload["form"] == "10-K",
                    "url": _sec_url(source),
                    "values": {k: _num(metrics.get(k)) for k in ("revenue", "ebit", "income", "fcf")},
                    "origin": "SEC · 研究档案",
                },
            )
    return filings, estimates


def _cached_reports(e, watch, end, filings):
    keys = ["earnings:v1:" + ticker for ticker in watch]
    events = {}
    with _reader(Path(e.ROOT) / "research.sqlite", "cache") as db:
        if db is None:
            return events
        matches = ",".join("?" for _ in keys)
        for key, ts, raw in db.execute(
            f"SELECT id,ts,body FROM cache WHERE id IN ({matches}) AND ts<=?", (*keys, end)
        ):
            sym = key.split(":")[-1]
            seen = _seen(ts)
            if not seen or seen > end:
                continue
            try:
                document = json.loads(raw)
            except (TypeError, ValueError):
                continue
            if not isinstance(document, dict) or document.get("symbol") != sym:
                continue
            for row in document.get("quarters") or []:
                if not isinstance(row, dict) or not _filing_valid(
                    row.get("date"), row.get("filed"), seen
                ):
                    continue
                values = row.get("values")
                if not isinstance(values, dict):
                    continue
                period = row["date"]
                original = filings.setdefault(sym, {}).get(period)
                if (
                    original
                    and (original["filed"], original["seen"]) > (row["filed"], seen)
                    and (not row.get("id") or original.get("ref") != row["id"])
                ):
                    # Do not mix a later restatement into an earlier EPS observation.
                    continue
                fields = {
                    "revenue": "营业收入",
                    "ebit": "营业利润",
                    "income": "净利润",
                    "eps": "稀释每股收益",
                    "fcf": "自由现金流",
                }
                filings[sym][period] = {
                    "date": period,
                    "ref": row.get("id"),
                    "filed": row["filed"],
                    "fiscal": row.get("fiscal", ""),
                    "seen": seen,
                    "annual": False,
                    "url": _sec_url(row.get("url")),
                    "values": {k: _num(values.get(field)) for k, field in fields.items()},
                    "origin": "SEC · 公司财报",
                }
            for item in document.get("events") or []:
                if (
                    isinstance(item, dict)
                    and _date(item.get("period"))
                    and _date(item.get("date"))
                    and item["period"] < item["date"] <= _day(seen)
                ):
                    events[(sym, item["period"])] = (seen, item)
    return events


def _revision(estimate, cut, end):
    if not estimate:
        return None
    seen, rows = estimate
    if not 0 <= _days(cut, _day(seen)) <= ESTIMATE_AGE:
        return None
    possible = [
        r
        for r in rows
        if isinstance(r, dict)
        and r.get("horizon") == "fiscal year"
        and _date(r.get("period"))
        and 0 < _days(r["period"], cut) <= 375
        and (not r.get("available") or (_seen(r["available"]) or end + 1) <= seen)
    ]
    if not possible:
        return None
    closest = min(possible, key=lambda r: r["period"])
    change = _num(closest.get("change30"))
    count = _num(closest.get("epsCount"))
    expected = _num(closest.get("eps"))
    if change is None or expected is None or (count is not None and count < 1):
        return None
    # Vendor-provided 30d change is known on receipt, never 30 days earlier.
    return {
        "period": closest["period"],
        "available": _day(seen),
        "at": seen,
        "change": change,
        "eps": expected,
        "analysts": count,
        "direction": 1 if change > 0 else -1 if change < 0 else 0,
    }


def _prior(filings, row):
    label = re.fullmatch(r"FY(\d{4}) (Q[1-4])", str(row.get("fiscal", "")))
    expected = f"FY{int(label[1]) - 1} {label[2]}" if label else None
    matches = [
        previous
        for period, previous in filings.items()
        if not previous["annual"]
        and 350 <= _days(row["date"], period) <= 378
        and (not expected or not previous["fiscal"] or previous["fiscal"] == expected)
    ]
    return matches[0] if len(matches) == 1 else None


def _surprise(actual, estimate):
    if actual is None or estimate in (None, 0):
        return None
    return _pct(actual - estimate, abs(estimate))


def _company(sym, filings, events, estimate, cut, end):
    revision = _revision(estimate, cut, end)
    output = {"symbol": sym, "status": "无季度数据", "revision": revision}
    if not filings:
        return output
    period = max(filings)
    row = filings[period]
    output.update(
        period=period,
        filed=row["filed"],
        url=row["url"],
        origin=row["origin"],
        available=_day(row["seen"]),
        at=row["seen"],
        fiscal=row["fiscal"],
    )
    if row["annual"]:
        return dict(output, status="仅有年报")
    if _days(cut, period) > QUARTER_AGE:
        return dict(output, status="季度已过期")
    if not any(v is not None for v in row["values"].values()):
        return dict(output, status="缺少财务科目")
    prior = _prior(filings, row)
    previous = prior["values"] if prior else {}
    values = row["values"]
    revenue, income, earnings = (values.get(k) for k in ("revenue", "income", "eps"))
    before = previous.get("eps")
    op_margin = _pct(values.get("ebit"), revenue)
    prev_margin = _pct(previous.get("ebit"), previous.get("revenue"))
    available = max(row["seen"], prior["seen"] if prior else 0)
    event_at, event = events.get((sym, period), (0, {}))
    if event and row["fiscal"] and event.get("fiscal") != row["fiscal"]:
        event_at, event = 0, {}
    if event_at:
        available = max(available, event_at)
    vendor_eps, vendor_estimate, vendor_sales, sales_estimate = (
        _num(event.get(k)) for k in ("epsActual", "epsEstimate", "revenueActual", "revenueEstimate")
    )
    # An order-of-magnitude mismatch can indicate inconsistent per-share
    # bases, non-GAAP adjustments, or restatements. Do not invent a split.
    reason = None
    if earnings is None or before is None:
        reason = "缺少同季 EPS"
    elif before <= 0:
        reason = "扭亏" if before < 0 < earnings else "上年基数非正"
    elif vendor_eps not in (None, 0) and earnings != 0 and not 1 / 3 <= abs(vendor_eps / earnings) <= 3:
        reason = "每股口径待核"
    return dict(
        output,
        status="有效",
        at=available,
        available=_day(available),
        base=prior and prior["date"],
        eps=earnings,
        baseEPS=before,
        epsNote=reason,
        epsGrowth=_growth(earnings, before) if not reason else None,
        revenueGrowth=_growth(revenue, previous.get("revenue")),
        incomeGrowth=_growth(income, previous.get("income")),
        revenue=revenue,
        fcf=values.get("fcf"),
        netMargin=_pct(income, revenue),
        opMargin=op_margin,
        marginChange=round(op_margin - prev_margin, 4) if None not in (op_margin, prev_margin) else None,
        vendorEPS=vendor_eps,
        vendorEstimate=vendor_estimate,
        eventDate=event.get("date"),
        epsSurprise=_surprise(vendor_eps, vendor_estimate),
        revenueSurprise=_surprise(vendor_sales, sales_estimate),
    )


def _breadth(up, down, flat):
    n = up + down + flat
    return {"up": up, "down": down, "flat": flat, "n": n, "breadth": _pct(up - down, n)}


def _local(rows, captured, archived=False):
    valid = [r for r in rows if r["status"] == "有效"]
    revisions = [r["revision"] for r in rows if r.get("revision")]
    movements = [r["direction"] for r in revisions]
    revision = _breadth(movements.count(1), movements.count(-1), movements.count(0))
    dates = [r["available"] for r in revisions]
    revision.update(first=min(dates, default=None), last=max(dates, default=None))
    metrics = {}
    for key in (
        "epsGrowth",
        "revenueGrowth",
        "incomeGrowth",
        "netMargin",
        "opMargin",
        "marginChange",
        "epsSurprise",
        "revenueSurprise",
    ):
        values = [row[key] for row in valid if row.get(key) is not None]
        metrics[key] = {
            "value": _median(values),
            "n": len(values),
            "positive": sum(v > 0 for v in values),
        }
    return {
        "rows": rows,
        "count": len(rows),
        "covered": len(valid),
        "revision": revision,
        "metrics": metrics,
        "captured": captured,
        "archived": archived,
        "growthAvailable": max(
            (r["available"] for r in valid if r.get("epsGrowth") is not None), default=None
        ),
        "oldest": min((r["period"] for r in valid), default=None),
        "newest": max((r["period"] for r in valid), default=None),
    }


def _live_rows(e, cut, end):
    watch = list(
        dict.fromkeys(
            t for t in e.watchlist() if isinstance(t, str) and re.fullmatch(r"[A-Z][A-Z0-9.-]{0,14}", t)
        )
    )
    if not watch:
        return []
    filings, estimates = _integrated(e, watch, cut, end)
    events = _cached_reports(e, watch, end, filings)
    return [_company(sym, filings.get(sym, {}), events, estimates.get(sym), cut, end) for sym in watch]


def capture(e):
    """Daily or changed-input capture. This is the sole writer for local basket snapshots."""
    cut, end, _ = _cut(e)
    rows = _live_rows(e, cut, end)
    digest = _digest(rows)
    with _writer(e) as db:
        saved_at = int(time.time())
        if _day(saved_at) != cut:
            return False
        prior = db.execute("SELECT at,digest FROM captures ORDER BY at DESC,id DESC LIMIT 1").fetchone()
        if prior and (prior[0] > end or (_day(prior[0]) == cut and prior[1] == digest)):
            return False
        db.execute(
            "INSERT INTO captures(at,digest,payload) VALUES(?,?,?)", (saved_at, digest, _serialize(rows))
        )
    return True


def _read_local(e, cut, end, live):
    if live:
        return _local(_live_rows(e, cut, end), end)
    with _reader(Path(e.ROOT) / FILENAME, "captures") as db:
        result = (
            db.execute(
                "SELECT at,payload FROM captures WHERE at<=? ORDER BY at DESC,id DESC LIMIT 1", (end,)
            ).fetchone()
            if db
            else None
        )
    if not result or _days(cut, _day(result[0])) > SNAPSHOT_AGE:
        return _local([], None, True)
    captured, payload = result
    rows = json.loads(payload)
    for row in rows:
        if row.get("revision") and _days(cut, row["revision"]["available"]) > ESTIMATE_AGE:
            row["revision"] = None
        if row.get("status") == "有效" and _days(cut, row["period"]) > QUARTER_AGE:
            row.update(status="季度已过期")
    return _local(rows, captured, True)


def _parse(e, raw, cut):
    if not isinstance(raw, str) or not raw.strip() or len(raw.encode("utf-8")) > 512 * 1024:
        raise e.Problem("请粘贴不超过 512 KB 的 UTF-8 CSV")
    reader = csv.reader(io.StringIO(raw.lstrip("\ufeff").strip()), strict=True)
    data, dates = [], set()
    try:
        headers = tuple(x.strip().lower() for x in next(reader, []))
        if headers != CSV_FIELDS:
            raise e.Problem("表头与模板不一致，请保留全部七列和列序")
        for row in reader:
            if not row:
                continue
            number = reader.line_num
            if len(row) != len(CSV_FIELDS) or len(data) >= 2048:
                raise e.Problem(f"第 {number} 行列数错误或超过 2,048 条上限")
            date, source, eps, pe, up, down, flat = [v.strip() for v in row]
            if not _date(date) or date < "1900-01-01" or date > cut or date in dates:
                raise e.Problem(f"第 {number} 行日期无效、重复或晚于美东今天")
            if (
                not 1 <= len(source) <= 80
                or not source.isprintable()
                or source[0] in "=+-@"
                or "://" in source
            ):
                raise e.Problem(f"第 {number} 行需要 1 至 80 字的来源名称，勿粘贴网址或密钥")

            def decimal(value, number=number):
                if not value:
                    return None
                if not re.fullmatch(r"\d{1,7}(\.\d{1,8})?", value) or not 0 < float(value) <= 1000000:
                    raise e.Problem(f"第 {number} 行 EPS 和市盈率仅接受正数或留空")
                return float(value)

            counts = (up, down, flat)
            if any(counts):
                if not all(re.fullmatch(r"\d{1,3}", v) for v in counts):
                    raise e.Problem(f"第 {number} 行上修、下修和持平须同时提供非负整数")
                count = _breadth(*map(int, counts))
                if not 0 < count["n"] <= 500:
                    raise e.Problem(f"第 {number} 行有效公司合计应为 1 至 500")
            else:
                count = None
            if not eps and not pe and not count:
                raise e.Problem(f"第 {number} 行没有指标值")
            data.append(
                {
                    "date": date,
                    "source": source,
                    "ntmEPS": decimal(eps),
                    "forwardPE": decimal(pe),
                    "revision": count,
                }
            )
            dates.add(date)
    except csv.Error:
        raise e.Problem("CSV 引号或分隔符无效，请参照模板") from None
    if not data:
        raise e.Problem("请在表头下增加至少一条数据")
    return sorted(data, key=lambda r: r["date"])


def _index_versions(db, end):
    if db is None:
        return {}
    items = {}
    for row_id, day, seen, raw in db.execute(
        "SELECT id,day,at,payload FROM observations WHERE at<=? AND day<=? ORDER BY day DESC,at DESC,id DESC",
        (end, _day(end)),
    ):
        if day not in items:
            items[day] = (row_id, seen, json.loads(raw))
    return items


def _preview(data, existing):
    rows, counts = [], {"new": 0, "changed": 0, "same": 0}
    for row in data:
        item = existing.get(row["date"])
        before = item[2] if item else None
        status = "new" if not item else "same" if before == row else "changed"
        counts[status] += 1
        rows.append(dict(row, status=status, before=before if status == "changed" else None))
    # Bind confirmation to both the normalized content and the versions seen
    # at preview. Another window cannot silently overwrite a newer revision.
    token = _digest([(r, (existing.get(r["date"]) or [None])[0]) for r in data])
    return {"rows": rows, "counts": counts, "token": token}


def _save(e, p, data):
    if p.get("authorized") is not True:
        raise e.Problem("请核对数据授权和口径，再确认导入")
    with _writer(e) as db:
        now = int(time.time())
        batch = _preview(data, _index_versions(db, now))
        if batch["token"] != p.get("token"):
            raise e.Problem("数据或已存版本发生变化，请重新预览后再导入")
        changes = [r for r, preview in zip(data, batch["rows"]) if preview["status"] != "same"]
        db.executemany(
            "INSERT INTO observations(at,day,payload) VALUES(?,?,?)",
            [(now, row["date"], _serialize(row)) for row in changes],
        )
    if changes:
        e.store(VERSION_KEY, {"at": now, "rows": len(changes)})
    return len(changes)


def _real_yield(e, cut, date):
    """Exact date match only. A later ALFRED vintage may not enter a replay."""
    import macro_archive

    series = macro_archive.load(e, "DFII10")
    if series and series["since"] <= cut <= series["through"]:
        pair = macro_archive.visible(series, cut).get(date)
        if pair:
            return {"value": pair[0], "vintage": pair[1], "date": date}
    # No latest-vintage substitute for a historical cut.
    return None


def _decomposition(current, latest):
    """Like-source change in the product of NTM EPS and the forward multiple."""
    if not latest or not latest["ntmEPS"] or not latest["forwardPE"] or latest["stale"]:
        return None
    candidates = [
        row
        for _, _, row in current.values()
        if row["ntmEPS"]
        and row["forwardPE"]
        and row["source"] == latest["source"]
        and 25 <= _days(latest["date"], row["date"]) <= 35
    ]
    if not candidates:
        return None
    prior = min(candidates, key=lambda row: abs(_days(latest["date"], row["date"]) - 30))
    return {
        "base": prior["date"],
        "epsChange": _growth(latest["ntmEPS"], prior["ntmEPS"]),
        "peChange": _growth(latest["forwardPE"], prior["forwardPE"]),
        "impliedChange": _growth(
            latest["ntmEPS"] * latest["forwardPE"], prior["ntmEPS"] * prior["forwardPE"]
        ),
    }


def _read_index(e, cut, end, detail):
    with _reader(Path(e.ROOT) / FILENAME, "observations") as db:
        current = _index_versions(db, end)
        recent = []
        if detail and db is not None:
            for idx, ts, raw in db.execute(
                "SELECT id,at,payload FROM observations WHERE at<=? AND day<=? ORDER BY at DESC,id DESC LIMIT 32",
                (end, cut),
            ):
                row = json.loads(raw)
                recent.append(dict(row, at=ts, superseded=current[row["date"]][0] != idx))

    def latest(predicate):
        for _, seen, row in current.values():
            if predicate(row):
                return dict(
                    row, at=seen, available=_day(seen), stale=_days(cut, row["date"]) > INDEX_AGE
                )
        return None

    value = latest(lambda r: r["forwardPE"] is not None or r["ntmEPS"] is not None)
    revision = latest(lambda r: r["revision"] is not None)
    if detail and value and value["forwardPE"]:
        yield_data = _real_yield(e, cut, value["date"])
        value["decomposition"] = _decomposition(current, value)
        value["earningsYield"] = _pct(1, value["forwardPE"])
        value["realYield"] = yield_data
        value["premium"] = round(value["earningsYield"] - yield_data["value"], 4) if yield_data else None
    output = {"valuation": value, "revision": revision, "history": recent}
    if detail:
        from macro_earnings_public import snapshot

        output["implied"] = snapshot(e, cut)
    return output


def _report(e, cut, end, live, detail=False):
    local = _read_local(e, cut, end, live)
    index = _read_index(e, cut, end, detail)
    valuation = index["valuation"] or {}
    if valuation.get("stale"):
        valuation = {}
    revision = index["revision"] or {}
    if revision.get("stale"):
        revision = {}
    broad = revision.get("revision") or local["revision"]
    revision_scope = INDEX_SCOPE if revision else LOCAL_SCOPE if broad["n"] else None
    revision_at = revision["available"] if revision else local["revision"]["last"]
    growth = local["metrics"]["epsGrowth"]
    captured = _day(local["captured"]) if local["captured"] and local["count"] else None
    available = max((d for d in (captured, revision_at, valuation.get("available")) if d), default=None)
    head = {
        "asof": cut,
        "scope": SCOPE,
        "count": local["count"],
        "covered": local["covered"],
        "epsGrowth": growth["value"],
        "growthN": growth["n"],
        "growthAvailable": local["growthAvailable"],
        "revenueGrowth": local["metrics"]["revenueGrowth"]["value"],
        "revenueN": local["metrics"]["revenueGrowth"]["n"],
        "incomeGrowth": local["metrics"]["incomeGrowth"]["value"],
        "incomeN": local["metrics"]["incomeGrowth"]["n"],
        "opMargin": local["metrics"]["opMargin"]["value"],
        "revisionBreadth": broad["breadth"],
        "revisionN": broad["n"],
        "revisionScope": revision_scope,
        "revisionAvailable": revision_at,
        "revisionDate": revision.get("date") or local["revision"]["last"],
        "forwardPE": valuation.get("forwardPE"),
        "ntmEPS": valuation.get("ntmEPS"),
        "valuationDate": valuation.get("date"),
        "valuationAvailable": valuation.get("available"),
        "source": revision.get("source") or ("Alpha Vantage" if broad["n"] else None),
        "valuationSource": valuation.get("source"),
        "available": available,
    }
    return {"head": head, "local": local, "index": index, "asof": cut, "live": live}


def earnings_head(e, cut):
    """Pure read adapter for other macro modules. None means no evidence."""
    return _report(e, *_cut(e, cut))["head"]


def study(p, e):
    cut, end, live = _cut(e, p.get("asof"))
    action = p.get("action", "read")
    if action == "read":
        return _report(e, cut, end, live, detail=True)
    if action not in ("preview", "save") or not live or p.get("asof"):
        raise e.Problem("历史回放只读，导入请先返回最新时点")
    data = _parse(e, p.get("csv"), cut)
    if action == "preview":
        with _reader(Path(e.ROOT) / FILENAME, "observations") as db:
            return _preview(data, _index_versions(db, end))
    return {"saved": _save(e, p, data)}
