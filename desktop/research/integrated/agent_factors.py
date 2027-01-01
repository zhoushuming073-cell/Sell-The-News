"""Versioned six-factor evidence model for live watchlist research. No trade execution."""

import datetime as dt
import statistics

import industry
import news_memory
import regime
import valuation
from common import NY, stamp
import memory

VERSION = "1.1"
NAMES = {
    "news": "新闻",
    "fund": "基本面",
    "valuation": "估值",
    "macro": "宏观",
    "market": "量价",
    "industry": "行业",
}
WEIGHTS = {
    "short": [30, 10, 5, 15, 30, 10],
    "medium": [15, 30, 15, 15, 10, 15],
    "long": [5, 35, 25, 10, 5, 20],
}


def clip(x):
    return max(-1.0, min(1.0, x))


def missing(text):
    return {"score": None, "confidence": 0.0, "available": None, "detail": text}


def age(at, seen):
    return max(
        0.0,
        (
            dt.datetime.fromisoformat(at) - dt.datetime.fromisoformat(seen)
        ).total_seconds()
        / 86400,
    )


def describe(score, conf, at, text, **extra):
    return dict(
        score=round(clip(score), 4),
        confidence=round(max(0, min(1, conf)), 4),
        available=at,
        detail=text,
        **extra,
    )


def fundamentals(store, sym, at):
    rows = store.read("sec", at, sym)
    today = dt.datetime.fromisoformat(at).astimezone(NY).date()
    # Compare matching fiscal periods, not adjacent annual and quarterly periods.
    for form, limit in (("10-Q", 230), ("10-K", 500)):
        valid = [
            r
            for r in rows
            if r["data"].get("form") == form and r["period"] <= str(today)
        ]
        if not valid:
            continue
        current = max(valid, key=lambda r: (r["period"], r["available"]))
        end = dt.date.fromisoformat(current["period"])
        if (today - end).days > limit:
            continue
        prior = [
            r
            for r in valid
            if 330 <= (end - dt.date.fromisoformat(r["period"])).days <= 380
        ]
        if not prior:
            continue
        prev = min(
            prior,
            key=lambda r: abs((end - dt.date.fromisoformat(r["period"])).days - 365),
        )
        a, b = [r["data"]["metrics"] for r in (current, prev)]
        scores = []
        lines = []
        for key, label, scale in [
            ("revenue", "营收", 0.25),
            ("income", "净利润", 0.4),
            ("operating", "经营现金流", 0.4),
        ]:
            if a.get(key) is not None and (b.get(key) or 0) > 0:
                growth = a[key] / b[key] - 1
                scores.append(clip(growth / scale))
                lines.append(f"{label} {growth:+.1%}")
        for n, d, label, sign in [
            ("gross", "revenue", "毛利率", 1),
            ("liabilities", "assets", "负债率", -1),
        ]:
            if all(m.get(n) is not None and (m.get(d) or 0) > 0 for m in (a, b)):
                delta = a[n] / a[d] - b[n] / b[d]
                scores.append(clip(sign * delta / 0.05))
                lines.append(f"{label} {delta * 100:+.1f}pp")
        if len(scores) >= 2:
            conf = len(scores) / 5 * (1 if form == "10-Q" else 0.75)
            # Period age is independent of when an old report was downloaded.
            conf *= 2 ** (
                -max(0, (today - end).days - (90 if form == "10-Q" else 180))
                / (180 if form == "10-Q" else 365)
            )
            # Preserve the exact SEC comparison as a point-in-time memory fact.
            # This is an append-only side channel and does not alter the score
            # or the legacy ``records`` table consumed by existing callers.
            memory_id = remember_sec_fundamentals(
                store, sym, current, prev, form=form, confidence=conf
            )
            return describe(
                statistics.mean(scores),
                conf,
                max(current["available"], prev["available"]),
                f"{form} · {end} 同比 " + " · ".join(lines),
                links=[current["source"], prev["source"]],
                ref=current["ref"],
                memory_fact_id=memory_id,
            )
    return missing("缺少可比 SEC 季报或年报")


def remember_sec_fundamentals(store, sym, current, prior, *, form, confidence):
    """Store a normalized SEC comparison without changing factor semantics.

    ``available_at`` is the later of the two source availability timestamps,
    so a replay can only see the comparison after both filings were available.
    ``valid_from`` is the current fiscal period and revisions remain immutable
    rows in ``memory_fact``.
    """
    cur_data = current.get("data", {})
    prev_data = prior.get("data", {})
    cur_metrics = dict(cur_data.get("metrics") or {})
    prev_metrics = dict(prev_data.get("metrics") or {})
    payload = {
        "form": form,
        "period": current.get("period"),
        "prior_period": prior.get("period"),
        "metrics": cur_metrics,
        "prior_metrics": prev_metrics,
        "current_ref": current.get("ref"),
        "prior_ref": prior.get("ref"),
        "current_source": current.get("source"),
        "prior_source": prior.get("source"),
    }
    available = max(current.get("available", ""), prior.get("available", ""))
    if not available or not current.get("period"):
        return None
    return memory.add_fact(
        store,
        entity_type="symbol",
        entity_key=sym,
        fact_type="sec_fundamentals",
        value=payload,
        valid_from=current["period"],
        available_at=available,
        observed_at=available,
        source="SEC",
        source_ref=str(current.get("ref") or ""),
        confidence=confidence,
    )


def fundamental_memory(store, sym, at, *, limit=20):
    """Return SEC fundamental facts visible at ``at`` for research contexts."""
    return memory.facts(
        store,
        entity_type="symbol",
        entity_key=sym,
        fact_type="sec_fundamentals",
        as_of=at,
        limit=limit,
    )


def financial_trend(store, sym, at, *, limit=8):
    """Build a replay-safe trend from visible SEC comparison facts.

    Each ``sec_fundamentals`` fact already contains a current fiscal period,
    its comparable prior period, and the source availability timestamp.  This
    helper only consumes facts visible at ``at`` and records the derived trend
    as another immutable memory fact.  It never reads the newest row when a
    historical cutoff would hide it.
    """
    rows = fundamental_memory(store, sym, at, limit=limit)
    rows = sorted(
        rows,
        key=lambda row: (str(row.get("value", {}).get("period", "")), row["available_at"], row["id"]),
    )
    points: dict[str, list[dict]] = {}
    growth: dict[str, list[dict]] = {}
    scales = {"revenue": 0.25, "income": 0.40, "operating": 0.40}
    scores: list[float] = []
    for row in rows:
        payload = row.get("value") or {}
        period = payload.get("period")
        metrics = payload.get("metrics") or {}
        prior = payload.get("prior_metrics") or {}
        if not period:
            continue
        for key, value in metrics.items():
            if value is None:
                continue
            item = {"period": period, "value": value, "available_at": row["available_at"]}
            points.setdefault(key, []).append(item)
            before = prior.get(key)
            if before not in (None, 0):
                try:
                    yoy = float(value) / float(before) - 1.0
                except (TypeError, ValueError, ZeroDivisionError):
                    yoy = None
                if yoy is not None:
                    growth.setdefault(key, []).append({**item, "yoy": round(yoy, 8)})
                    if key in scales:
                        scores.append(clip(yoy / scales[key]))
    available = max((row["available_at"] for row in rows), default=None)
    latest_period = max((str((row.get("value") or {}).get("period", "")) for row in rows), default=None)
    score = round(statistics.mean(scores), 4) if scores else None
    confidence = round(
        statistics.mean(float(row.get("confidence", 0.0)) for row in rows), 4
    ) if rows else 0.0
    direction = "缺失" if score is None else "改善" if score > 0.1 else "恶化" if score < -0.1 else "平稳"
    trend = {
        "symbol": sym,
        "as_of": at,
        "periods": [str((row.get("value") or {}).get("period")) for row in rows],
        "metrics": points,
        "growth": growth,
        "score": score,
        "confidence": confidence,
        "direction": direction,
    }
    if rows and available and latest_period:
        trend["memory_fact_id"] = memory.add_fact(
            store,
            entity_type="symbol",
            entity_key=sym,
            fact_type="sec_financial_trend",
            value=trend,
            valid_from=latest_period,
            available_at=available,
            observed_at=available,
            source="SEC-derived",
            source_ref="trend:" + str(rows[-1]["id"]),
            confidence=confidence,
        )
    return trend


# Explicit alias used by callers that describe the same output as a
# fundamental trend.
fundamental_trend = financial_trend


def prices(files, watch, at, first=None):
    """Only live snapshots use split-adjusted daily bars. Never backfill past assessments."""
    if not files.get("split") or not watch:
        return {}
    import duckdb

    clock = dt.datetime.fromisoformat(at).astimezone(NY)
    end = clock.date() - dt.timedelta(days=int(clock.hour < 16))
    names = sorted(set(watch) | {"SPY"})
    out = {}
    with duckdb.connect(
        config={
            "threads": 2,
            "memory_limit": "512MB",
            "autoinstall_known_extensions": False,
            "autoload_known_extensions": False,
        }
    ) as db:
        db.execute("SET TimeZone='UTC'")
        if files.get("master"):
            blocked = {
                s
                for (s,) in db.execute(
                    "SELECT symbol FROM read_parquet(?) WHERE symbol IN (SELECT unnest(?)) GROUP BY symbol HAVING count(distinct asset_id)>1",
                    [files["master"], names],
                ).fetchall()
            }
            names = [k for k in names if k not in blocked]
        if not names:
            return {}
        data = db.execute(
            """
        SELECT DISTINCT ON(symbol,trade_date) symbol,trade_date,close,volume,ingested_at::TIMESTAMPTZ,open
        FROM read_parquet(?) WHERE symbol IN (SELECT unnest(?)) AND trade_date BETWEEN ? AND ?
        AND ingested_at::TIMESTAMPTZ<=?::TIMESTAMPTZ AND open>0 AND low>0 AND low<=least(open,close) AND high>=greatest(open,close) AND isfinite(open+high+low+close) AND volume>=0 AND isfinite(volume)
        ORDER BY symbol,trade_date,ingested_at::TIMESTAMPTZ DESC,close,volume""",
            [
                files["split"],
                names,
                min(
                    end - dt.timedelta(days=150),
                    dt.date.fromisoformat(first) if first else end,
                ),
                end,
                at,
            ],
        ).fetchall()
    for sym, day, price, volume, seen, opening in data:
        available = max(stamp(str(day) + "T16:00"), stamp(seen.isoformat()))
        if available <= at:
            out.setdefault(sym, []).append(
                (str(day), float(price), float(volume), available, float(opening))
            )
    return out


def momentum(rows, spy, at):
    if len(rows) < 21:
        return missing("缺少 21 根已收盘日线")
    today = dt.datetime.fromisoformat(at).astimezone(NY).date()
    if (today - dt.date.fromisoformat(rows[-1][0])).days > 5:
        return missing("最后交易日超过 5 天")
    r = rows[-1][1] / rows[-21][1] - 1
    r5 = rows[-1][1] / rows[-6][1] - 1
    parts = [clip(r / 0.15), clip(r5 / 0.08)]
    seen = max(t[3] for t in rows[-61:])
    lines = [f"5日 {r5:+.1%}", f"20日 {r:+.1%}"]
    if len(rows) >= 61:
        r60 = rows[-1][1] / rows[-61][1] - 1
        parts.append(clip(r60 / 0.25))
        lines.append(f"60日 {r60:+.1%}")
    ref = {t[0]: t for t in spy}
    if rows[-1][0] in ref and rows[-21][0] in ref:
        a, b = ref[rows[-1][0]], ref[rows[-21][0]]
        excess = r - (a[1] / b[1] - 1)
        parts.append(clip(excess / 0.1))
        lines.append(f"超 SPY {excess * 100:+.1f}pp")
        seen = max(seen, a[3], b[3])
    volume = statistics.mean(r[2] for r in rows[-21:-1])
    if volume > 0:
        lines.append(f"量比 {rows[-1][2] / volume:.2f}")
    return describe(
        statistics.mean(parts), len(parts) / 4, seen, " · ".join(lines), day=rows[-1][0]
    )


def environment(store, at, files, *, remember=False):
    panel = regime.inputs(store, "SPY", at, files)
    if remember:
        regime.save_panel(store, at, panel)
    f = panel["macroFactor"].copy()
    f["warnings"] = (panel.get("climate") or {}).get("warnings", [])
    f["session"] = panel["session"]
    f["context"] = panel["environment"]
    return f


def confidence(k, f, at):
    if f["score"] is None or not f["available"] or f["available"] > at:
        return 0.0
    return f["confidence"] * (
        2 ** (-age(at, f["available"]) / 90) if k == "industry" else 1
    )


def rating(factors, at, profile=None):
    out = {}
    for period, weights in (profile or WEIGHTS).items():
        contrib = {}
        coverage = 0.0
        for (k, label), weight in zip(NAMES.items(), weights):
            f = factors[k]
            w = weight * confidence(k, f, at) / 100
            if not w:
                continue
            coverage += w
            contrib[k] = round(50 * w * clip(f["score"]), 3)
        enough = coverage >= 0.25 - 1e-8 and len(contrib) >= 2
        out[period] = {
            "value": round(50 + sum(contrib.values()), 1) if enough else None,
            "coverage": round(100 * coverage, 1),
            "parts": contrib,
        }
    vals = [o["value"] for o in out.values()]
    out["overall"] = (
        round((vals[0] + 2 * vals[1] + vals[2]) / 4, 1)
        if all(x is not None for x in vals)
        else None
    )
    return out


def evaluate(store, sym, at, prices_by_name, macro, weights=None):
    rows = prices_by_name.get(sym, [])
    m = momentum(rows, prices_by_name.get("SPY", []), at)
    day, price = (rows[-1][0], rows[-1][1]) if rows else (None, None)
    current = (
        price
        if day
        and (
            dt.datetime.fromisoformat(at).astimezone(NY).date()
            - dt.date.fromisoformat(day)
        ).days
        <= 5
        else None
    )
    v = valuation.factor(store, sym, at, current)
    if v["available"] and current:
        v["available"] = max(v["available"], rows[-1][3])
    # Keep the legacy factor unchanged while mirroring its normalized events
    # into the point-in-time Agent memory layer.
    nf = news_memory.factor(store, sym, at)
    events = nf.pop("events")
    f = {
        "news": nf,
        "fund": fundamentals(store, sym, at),
        "valuation": v,
        "macro": macro,
        "market": m,
        "industry": industry.factor(store, sym, at),
    }
    r = rating(f, at, weights)
    positives = [k for k in NAMES if (f[k]["score"] or 0) > 0.05]
    negatives = [k for k in NAMES if (f[k]["score"] or 0) < -0.05]
    gaps = [k for k in NAMES if f[k]["score"] is None]
    flags = []
    if r["overall"] is None:
        flags.append("覆盖不足")
    if positives and negatives:
        flags.append("信号分歧")
    if "market" in negatives and "news" in positives:
        flags.append("利好未获量价确认")
    if "market" in positives and "fund" in negatives:
        flags.append("量价强于基本面")
    if not current:
        flags.append("行情待更新")
    return {
        "symbol": sym,
        "version": VERSION,
        "at": at,
        "day": day,
        "price": price,
        "factors": f,
        "ratings": r,
        "baseline": rating(f, at),
        "weights": weights or WEIGHTS,
        "positive": positives,
        "negative": negatives,
        "missing": gaps,
        "flags": flags,
        "events": events[:5],
    }
