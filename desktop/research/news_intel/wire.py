"""Compatibility helpers for the historical ``research.integrated.news`` wire API."""
from __future__ import annotations
import datetime as dt, math
from collections.abc import Iterable, Mapping
from .contracts import NewsEvent, event

def aggregate(events: Iterable[Mapping], at) -> dict:
    """Aggregate recent events using the legacy 72h/12h-half-life contract."""
    now = _stamp(at); unique = {}
    for raw in events:
        row = event(raw)
        if row["available"] > now or row["confidence"] <= 0: continue
        age = (dt.datetime.fromisoformat(now) - dt.datetime.fromisoformat(row["published"])).total_seconds()/3600
        if age < 0 or age > 72: continue
        key = " ".join(row["headline"].casefold().split())
        weight = row["confidence"] * math.pow(2, -age/12)
        prior = unique.get(key)
        if prior is None or row["available"] > prior[0]["available"]: unique[key] = (row, weight)
    samples = sorted(unique.values(), key=lambda x:x[0]["available"], reverse=True)[:100]
    total = sum(w for _,w in samples)
    return {"score": sum(r["score"]*w for r,w in samples)/total if total else None, "confidence": min(1.0,total), "available": samples[0][0]["available"] if samples else None, "detail": f"72 小时内 {len(samples)} 条去重事件 · 半衰期 12 小时" if total else "缺少近期可识别的个股新闻", "events":[r for r,_ in samples]}

def _stamp(value):
    if isinstance(value, dt.datetime): d=value
    else: d=dt.datetime.fromisoformat(str(value).replace("Z","+00:00"))
    if d.tzinfo is None: d=d.replace(tzinfo=dt.UTC)
    return d.astimezone(dt.UTC).isoformat().replace("+00:00","Z")

__all__ = ["NewsEvent", "event", "aggregate"]
