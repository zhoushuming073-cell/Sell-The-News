"""Point-in-time peer comparisons and directed supply-chain news scenarios."""

import datetime as dt
import re
from statistics import mean, median
from uuid import uuid4

import relations
from common import NY, encode, now, stamp, ticker

# Positive values indicate more favourable relative positioning.
DIRECTIONS = {"growth": 1, "margin": 1, "net": 1, "debt": -1}


def _missing(detail):
    return {"score": None, "confidence": 0, "available": None, "detail": detail}


def _pool(store, symbol, p, at):
    action = p.get("action", "read")
    if action == "read":
        rows = store.read("peer_pool", at, symbol)
        if rows:
            return rows[0]["data"], rows[0]["available"]
        return {"form": "10-Q", "peers": []}, None
    if action not in ("preview", "save"):
        raise ValueError("未知比较池操作")
    form = p.get("form", "10-Q")
    raw = p.get("peers", "")
    if form not in ("10-K", "10-Q") or not isinstance(raw, str):
        raise ValueError("请指定 10-K 或 10-Q 并输入同行代码")
    names = [ticker(s) for s in re.split(r"[,，\s]+", raw) if s]
    peers = list(dict.fromkeys(s for s in names if s != symbol))
    if len(peers) > 24:
        raise ValueError("最多比较 24 家同行")
    pool = {"form": form, "peers": peers}
    if action == "preview":
        return pool, None
    if p.get("at"):
        raise ValueError("回放期间只能预览，请返回最新时点保存")
    saved = now()
    with store.db:
        # A -> B -> A must create a third version despite content deduplication.
        store.put(
            "peer_pool",
            symbol,
            "selected",
            saved[:10],
            saved,
            saved,
            "local",
            encode(dict(**pool, version=uuid4().hex)),
            pool,
        )
    return pool, saved


def _filing(store, symbol, form, at, anchor):
    day = dt.datetime.fromisoformat(at).astimezone(NY).date()
    filings = [
        r
        for r in store.read("sec", at, symbol)
        if r["data"].get("form") == form and r["period"] <= day.isoformat()
    ]
    row = {
        "symbol": symbol,
        "period": None,
        "source": None,
        "available": None,
        "ref": None,
        "prior": None,
        "metrics": {},
        "issue": "",
    }
    if not filings:
        return dict(row, issue="无可用申报")

    def end(r):
        return dt.date.fromisoformat(r["period"])

    if anchor:
        closest = min(filings, key=lambda r: abs((end(r) - anchor).days))
    else:
        closest = max(filings, key=end)
    row.update({k: closest[k] for k in ("period", "source", "available", "ref")})
    if anchor and abs((end(closest) - anchor).days) > 45:
        return dict(row, issue="报告期相差超过 45 天")
    if (day - end(closest)).days > (500 if form == "10-K" else 230):
        return dict(row, issue="申报过旧")
    m = closest["data"].get("metrics", {})
    metrics = row["metrics"]
    revenue = m.get("revenue")
    if revenue is not None:
        metrics["revenue"] = revenue
        if revenue > 0:
            if m.get("margin") is not None:
                metrics["margin"] = m["margin"]
            elif m.get("gross") is not None:
                metrics["margin"] = m["gross"] / revenue
            if m.get("income") is not None:
                metrics["net"] = m["income"] / revenue
        last = [r for r in filings if 330 <= (end(closest) - end(r)).days <= 380]
        if last:
            prior = min(last, key=lambda r: abs((end(closest) - end(r)).days - 365))
            old = prior["data"].get("metrics", {}).get("revenue")
            if old is not None and old > 0:
                metrics["growth"] = revenue / old - 1
                row["prior"] = {
                    k: prior[k] for k in ("period", "available", "ref", "source")
                }
    if (m.get("assets") or 0) > 0 and m.get("liabilities") is not None:
        metrics["debt"] = m["liabilities"] / m["assets"]
    if not metrics:
        row["issue"] = "缺少匹配科目"
    return row


def _compare(store, symbol, at, pool, saved):
    form = pool["form"]
    target = _filing(store, symbol, form, at, None)
    anchor = dt.date.fromisoformat(target["period"]) if target["period"] else None
    others = [_filing(store, s, form, at, anchor) for s in pool["peers"]]
    summary, scores, available = {}, [], [saved or ""]
    pairs = 0
    for key in ("revenue", *DIRECTIONS):
        sample = [r for r in others if key in r["metrics"]]
        values = [r["metrics"][key] for r in sample]
        x = target["metrics"].get(key)
        comparable = anchor and values
        summary[key] = {
            "n": len(sample) if anchor else 0,
            "median": median(values) if comparable else None,
            "rank": None,
        }
        if x is None or not comparable or key == "revenue":
            continue
        differences = [(x - v) * DIRECTIONS[key] for v in values]
        better = sum(d > 0 for d in differences)
        worse = sum(d < 0 for d in differences)
        summary[key]["rank"] = 1 + worse
        scores.append((better - worse) / len(values))
        pairs += len(values)
        for row in [target, *sample]:
            available.append(row["available"])
            if key == "growth":
                available.append(row["prior"]["available"])
    peer = _missing("缺少可比同行或同期 SEC 指标")
    if scores:
        peer = {
            "score": mean(scores),
            "confidence": pairs / (len(DIRECTIONS) * max(3, len(others))),
            "available": max(available),
            "detail": f"{len(scores)} 项指标 · {pairs} 组有效对比",
        }
    return {"rows": [target, *others], "summary": summary, "peer": peer}


def _paths(store, symbol, at):
    """Breadth first, without changing economic direction mid-path."""
    graph = relations.graph(store, at, symbol)
    edges = {(r["data"]["supplier"], r["data"]["customer"]): r for r in graph["edges"]}
    up, down = {}, {}
    for link in graph["links"]:
        a, b = link["source"], link["target"]
        up.setdefault(b, []).append(a)
        down.setdefault(a, []).append(b)
    seen = {symbol}
    frontier = [(s, [symbol], []) for s in ("up", "down")]
    for _ in range(2):
        following = []
        for side, path, evidence in frontier:
            current = path[0]
            neighbors = up if side == "up" else down
            for other in sorted(neighbors.get(current, [])):
                if other in path:
                    continue
                edge = edges[(other, current) if side == "up" else (current, other)]
                route = (side, [other, *path], [edge, *evidence])
                following.append(route)
                if other not in seen:
                    seen.add(other)
                    yield route
        frontier = following


def _chain(store, symbol, at, lookup):
    try:
        routes = list(_paths(store, symbol, at))
    except ImportError:
        return [], _missing("缺少 NetworkX，无法计算传导")
    if not routes:
        return [], _missing("无有效且已核实的上下游关系")
    paths, available = [], []
    total = confidence = 0
    for side, path, evidence in routes:
        news = lookup(path[0])
        decay = 0.5 ** len(evidence)
        impact = when = None
        if (
            news["score"] is not None
            and news["confidence"] > 0
            and news["available"]
            and news["available"] <= at
        ):
            when = max(
                news["available"],
                *(max(e["available"], stamp(e["data"]["start"])) for e in evidence),
            )
            impact = news["score"] * decay
            total += impact * news["confidence"]
            confidence += news["confidence"]
            available.append(when)
        paths.append(
            {
                "side": side,
                "path": path,
                "evidence": evidence,
                "decay": decay,
                "impact": impact,
                "available": when,
                "events": news.get("events", []) if when else [],
                "confidence": news["confidence"] if when else 0,
                "detail": news["detail"] if when else "当前时点无可用新闻信号",
            }
        )
    chain = _missing("上下游暂无可用新闻信号")
    if confidence:
        chain = {
            "score": total / confidence,
            "confidence": 0.5 * confidence / len(paths),
            "available": max(available),
            "detail": f"上下游新闻覆盖 {len(available)}/{len(paths)} 家",
        }
    return paths, chain


def run(store, p, at):
    symbol = ticker(p["symbol"])
    pool, saved = _pool(store, symbol, p, at)
    # A save can cross a wall-clock second after service.cutoff().
    at = max(saved or "", at)

    def lookup(name):
        from news import factor as news_factor

        return news_factor(store, name, at)

    return _panel(store, symbol, at, pool, saved, lookup, p.get("action") == "preview")


def _panel(store, symbol, at, pool, saved, lookup, preview):
    comparison = _compare(store, symbol, at, pool, saved)
    paths, chain = _chain(store, symbol, at, lookup)
    parts = [f for f in (comparison["peer"], chain) if f["score"] is not None]
    combined = _missing("暂无可比同行指标或可用传导信号")
    if parts:
        weight = sum(f["confidence"] for f in parts)
        combined = {
            "score": sum(f["score"] * f["confidence"] for f in parts) / weight,
            "confidence": weight / 2,
            "available": max(f["available"] for f in parts),
            "detail": "；".join(f["detail"] for f in parts),
        }
    return dict(
        **comparison,
        **pool,
        saved=saved,
        at=at,
        paths=paths,
        chain=chain,
        factor=combined,
        preview=preview,
    )


def factor(store, symbol, at):
    return run(store, {"symbol": symbol}, at)["factor"]


def evaluate(symbol, at, peers, filings, edges, news, form="10-Q"):
    """Read-only integration point for external snapshots. See docs/industry.md."""
    symbol, at = ticker(symbol), stamp(at)
    pool, _ = _pool(
        None, symbol, {"action": "preview", "peers": ",".join(peers), "form": form}, at
    )

    class Snapshot:
        def read(self, kind, cutoff, name=None):
            versions = {}
            for row in filings if kind == "sec" else edges:
                if name and row["symbol"] != name:
                    continue
                when = stamp(row["available"])
                if row.get("published"):
                    when = max(when, stamp(row["published"]))
                if when > cutoff:
                    continue
                d = row["data"]
                key = row["ref"] if name else (d["supplier"], d["customer"])
                if key not in versions or versions[key]["available"] <= when:
                    versions[key] = dict(row, available=when)
            return sorted(versions.values(), key=lambda r: r["available"], reverse=True)

    def lookup(name):
        from news import aggregate

        return aggregate(news.get(name, []), at)

    return _panel(Snapshot(), symbol, at, pool, None, lookup, True)
