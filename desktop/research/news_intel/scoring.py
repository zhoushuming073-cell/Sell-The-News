"""Rule-based event direction and time-decayed aggregation."""
from __future__ import annotations
import datetime as dt, math, re
from collections.abc import Iterable, Mapping
from dataclasses import replace
from .contracts import NewsEvent
from .content import deduplicate

_POS = re.compile(r"\b(?:beat|beats|bullish|upgrade|upgraded|approve|approved|record|surge|growth|raises?|partnership|profit|strong|buyback|dividend)\b", re.I)
_NEG = re.compile(r"\b(?:miss|misses|bearish|downgrade|downgraded|reject|rejected|recall|lawsuit|probe|loss|decline|cuts?|weak|fraud|bankrupt|layoff)\b", re.I)

def score_text(text: str) -> tuple[float,float]:
    pos=len(_POS.findall(text or "")); neg=len(_NEG.findall(text or "")); total=pos+neg
    if not total: return 0.0, 0.15
    return max(-1.0,min(1.0,(pos-neg)/max(2,total))), min(1.0,0.35+0.12*total)

def score_event(item: NewsEvent | Mapping) -> NewsEvent:
    event=item if isinstance(item, NewsEvent) else NewsEvent.from_wire(item)
    if event.metadata.get("accession"):
        return event
    score, conf=score_text(" ".join(x for x in (event.headline,event.summary,event.content) if x))
    if event.score != 0.0 or event.confidence != 0.0: score, conf = event.score, event.confidence
    return replace(event, score=score, confidence=conf)

def aggregate_events(events: Iterable[NewsEvent | Mapping], at=None, *, window_hours: float = 72.0, half_life_hours: float = 12.0) -> dict:
    now = _utc(at or dt.datetime.now(dt.UTC)); rows=[score_event(e) for e in deduplicate(events)]; samples=[]
    for e in rows:
        age=(now-e.published_at).total_seconds()/3600
        if e.available_at > now or age < 0 or age > window_hours or e.confidence <= 0: continue
        w=e.confidence*math.pow(2,-age/half_life_hours); samples.append((e,w))
    samples.sort(key=lambda x:x[0].available_at, reverse=True); samples=samples[:100]; total=sum(w for _,w in samples)
    return {"score":sum(e.score*w for e,w in samples)/total if total else None,"confidence":min(1.0,total),"available":samples[0][0].available_at.isoformat().replace("+00:00","Z") if samples else None,"events":[e.to_wire() for e,_ in samples],"detail":f"{window_hours:g} 小时内 {len(samples)} 条去重事件 · 半衰期 {half_life_hours:g} 小时" if samples else "缺少近期可识别的个股新闻"}

def _utc(value):
    if isinstance(value, dt.datetime): d=value
    else: d=dt.datetime.fromisoformat(str(value).replace("Z","+00:00"))
    if d.tzinfo is None: d=d.replace(tzinfo=dt.UTC)
    return d.astimezone(dt.UTC)

aggregate = aggregate_events
event_score = score_event
__all__=["score_text","score_event","event_score","aggregate_events","aggregate"]
