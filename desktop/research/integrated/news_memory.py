"""Point-in-time memory adapter for normalized ticker news events.

The collector remains in ``news.py``.  This module only consumes its normalized
rows and writes immutable memory facts, which keeps replay and research context
independent from the live ingestion path.
"""
from __future__ import annotations

import json
from typing import Any, Iterable

try:
    import memory
    import news
    from common import digest, encode, now, stamp
except ImportError:  # package import in tests and tooling
    from . import memory, news
    from .common import digest, encode, now, stamp


def event_ref(row: dict[str, Any]) -> str:
    """Stable identity for one article revision."""
    return digest(encode([row.get("source", ""), row.get("headline", ""), row.get("published", "")]))


def remember_events(
    store: Any,
    symbol: str,
    rows: Iterable[dict[str, Any]],
    *,
    as_of: str | None = None,
    source: str = "news",
) -> list[int]:
    """Persist normalized events visible at ``as_of`` and return fact ids."""
    cutoff = stamp(as_of) if as_of else now()
    ids: list[int] = []
    for raw in rows:
        row = news.event(raw)
        if source == "news_intel":
            row["event_id"] = raw.get("event_id")
            row["source_url"] = raw.get("source_url")
            row["accession"] = (raw.get("metadata") or {}).get("accession")
        if row["available"] > cutoff:
            continue
        ids.append(
            memory.add_fact(
                store,
                entity_type="symbol",
                entity_key=symbol,
                fact_type="news_event",
                value=row,
                valid_from=row["published"],
                available_at=row["available"],
                observed_at=row["published"],
                source=source,
                source_ref=row.get("event_id") or event_ref(row),
                confidence=float(row["confidence"]),
            )
        )
    return ids


def remember_summary(
    store: Any,
    symbol: str,
    aggregate: dict[str, Any],
    *,
    as_of: str | None = None,
    event_ids: list[int] | None = None,
) -> int | None:
    """Persist the aggregate used by the factor model as an auditable fact."""
    cutoff = stamp(as_of) if as_of else now()
    available = aggregate.get("available") or cutoff
    available = max(stamp(available), cutoff) if available > cutoff else stamp(available)
    events = aggregate.get("events") or []
    payload = {
        "score": aggregate.get("score"),
        "confidence": aggregate.get("confidence", 0.0),
        "detail": aggregate.get("detail", ""),
        "event_refs": [event_ref(r) for r in events],
        "event_ids": list(event_ids or []),
    }
    # Empty aggregates are useful diagnostics, but they are not facts.
    if not events and aggregate.get("score") is None:
        return None
    return memory.add_fact(
        store,
        entity_type="symbol",
        entity_key=symbol,
        fact_type="news_summary",
        value=payload,
        available_at=available,
        observed_at=available,
        source="news.aggregate",
        source_ref=digest(encode(payload)),
        confidence=float(aggregate.get("confidence") or 0.0),
    )


def factor(store: Any, symbol: str, at: str) -> dict[str, Any]:
    """Compute the legacy news factor and mirror its evidence into memory."""
    aggregate = news.factor(store, symbol, at)
    rows = aggregate.get("events", [])
    ids = remember_events(store, symbol, rows, as_of=at)
    remember_summary(store, symbol, aggregate, as_of=at, event_ids=ids)
    return aggregate


def events(store: Any, symbol: str, as_of: str | None = None, *, limit: int = 100) -> list[dict[str, Any]]:
    """Return deduplicated news facts available at the requested cut."""
    rows = memory.facts(
        store,
        entity_type="symbol",
        entity_key=symbol,
        fact_type="news_event",
        as_of=as_of,
        limit=max(limit * 2, limit),
    )
    seen: set[str] = set()
    result: list[dict[str, Any]] = []
    for row in rows:
        ref = row.get("source_ref") or event_ref(row["value"])
        if ref in seen:
            continue
        seen.add(ref)
        result.append(row)
        if len(result) >= limit:
            break
    return result


def summaries(store: Any, symbol: str, as_of: str | None = None, *, limit: int = 20) -> list[dict[str, Any]]:
    return memory.facts(
        store,
        entity_type="symbol",
        entity_key=symbol,
        fact_type="news_summary",
        as_of=as_of,
        limit=limit,
    )
