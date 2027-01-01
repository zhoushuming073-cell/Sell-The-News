"""Point-in-time stock profile assembled from Agent memory facts.

This adapter intentionally has no network or collector responsibilities.  It
combines immutable snapshot, SEC trend, news summary and relationship facts
while preserving the existing ``agent_snap``/``agent_note``/``agent_report``
compatibility tables through :func:`memory.context`.
"""
from __future__ import annotations

from typing import Any, Iterable

import memory
from common import digest, encode, now, stamp, ticker


def _latest(rows: Iterable[dict[str, Any]]) -> dict[str, Any] | None:
    rows = list(rows)
    if not rows:
        return None
    return max(rows, key=lambda row: (row.get("available_at", ""), row.get("id", 0)))


def _cutoff(value: str | None) -> str:
    return stamp(value) if value else now()


def profile(
    store: Any,
    symbol: str,
    as_of: str | None = None,
    *,
    limit: int = 100,
) -> dict[str, Any]:
    """Build a deterministic PIT profile for ``symbol``.

    Every component is read through the memory layer with the same cutoff.  A
    future snapshot, trend or event therefore cannot leak into a historical
    profile.  Missing components are represented as ``None`` or empty lists so
    callers can distinguish unavailable evidence from a negative signal.
    """
    symbol = ticker(symbol)
    cutoff = _cutoff(as_of)
    context = memory.context(store, symbol, cutoff, limit=limit)

    def read(kind: str, count: int = limit) -> list[dict[str, Any]]:
        return memory.facts(
            store,
            entity_type="symbol",
            entity_key=symbol,
            fact_type=kind,
            as_of=cutoff,
            limit=count,
        )

    snapshots = read("agent_snapshot", min(limit, 30))
    fundamentals = read("sec_fundamentals", min(limit, 30))
    trends = read("sec_financial_trend", min(limit, 30))
    summaries = read("news_summary", min(limit, 30))
    events = read("news_event", min(limit, 100))
    profile_facts = read("stock_profile", min(limit, 10))
    note_facts = read("agent_note", min(limit, 10))
    report_facts = read("agent_report", min(limit, 10))

    # New writes are mirrored into memory facts, while older installations may
    # only have the compatibility tables.  Prefer the compatibility result and
    # fall back to the PIT fact when the legacy table has no row.
    note = context.note
    if note is None and note_facts:
        latest_note = _latest(note_facts)
        value = latest_note.get("value") or {}
        note = {
            "at": latest_note.get("available_at"),
            "text": value.get("text", "") if isinstance(value, dict) else str(value),
        }
    report = context.report
    if report is None and report_facts:
        latest_report = _latest(report_facts)
        value = latest_report.get("value") or {}
        report = value if isinstance(value, dict) else {"text": str(value)}

    # Preserve all visible rows for auditability, while exposing concise latest
    # aliases for UI and Agent prompts.
    result = {
        "symbol": symbol,
        "as_of": cutoff,
        "snapshot": context.snapshot or (_latest(snapshots) and _latest(snapshots)["value"]),
        "snapshot_at": (context.snapshot or {}).get("at")
        if context.snapshot
        else (_latest(snapshots) or {}).get("available_at"),
        "fundamentals": _latest(fundamentals),
        "financial_trend": _latest(trends),
        "news_summary": _latest(summaries),
        "recent_events": events[: min(limit, 20)],
        "facts": {
            "snapshots": snapshots,
            "fundamentals": fundamentals,
            "financial_trend": trends,
            "news_summary": summaries,
            "news_events": events,
            "saved_profiles": profile_facts,
        },
        "states": list(context.states),
        "links": list(context.links),
        "note": note,
        "report": report,
    }
    return result


def remember(
    store: Any,
    symbol: str,
    as_of: str | None = None,
    *,
    source: str = "agent.profile",
    limit: int = 100,
) -> int:
    """Persist the assembled profile as an immutable memory fact.

    The content hash makes repeated refreshes idempotent.  ``available_at`` is
    the requested cutoff, so historical callers should pass the actual source
    availability time instead of silently backdating a live profile.
    """
    cutoff = _cutoff(as_of)
    data = profile(store, symbol, cutoff, limit=limit)
    payload = {
        "symbol": data["symbol"],
        "as_of": data["as_of"],
        "snapshot": data["snapshot"],
        "fundamentals": data["fundamentals"],
        "financial_trend": data["financial_trend"],
        "news_summary": data["news_summary"],
        "recent_events": data["recent_events"],
        "state_ids": [row.get("id") for row in data["states"]],
        "link_ids": [row.get("id") for row in data["links"]],
    }
    return memory.add_fact(
        store,
        entity_type="symbol",
        entity_key=data["symbol"],
        fact_type="stock_profile",
        value=payload,
        valid_from=cutoff,
        available_at=cutoff,
        observed_at=cutoff,
        source=source,
        source_ref=digest(encode(payload)),
        confidence=1.0,
    )


# Explicit alias used by some Agent integrations.
get_profile = profile
build = profile
