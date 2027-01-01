"""Stable AgentContext assembly for point-in-time research prompts.

This module only reads the research-memory projections.  It never fetches
network data and keeps all components behind the same ``as_of`` cutoff.
"""
from __future__ import annotations

from typing import Any

import memory
import memory_conflicts
import relations
import stock_profile

try:
    import macro_sensitivity
except ImportError:  # pragma: no cover
    macro_sensitivity = None

try:
    from common import now, stamp, ticker
except ImportError:  # pragma: no cover
    from .common import now, stamp, ticker

SCHEMA_VERSION = "agent-context-v1"


def _cutoff(value: str | None) -> str:
    return stamp(value) if value else now()


def _safe_call(fn, *args, default=None, **kwargs):
    try:
        return fn(*args, **kwargs)
    except (KeyError, TypeError, ValueError, AttributeError):
        return default


def _facts(store, symbol: str, kind: str, cutoff: str, limit: int) -> list[dict[str, Any]]:
    return memory.facts(
        store,
        entity_type="symbol",
        entity_key=symbol,
        fact_type=kind,
        as_of=cutoff,
        limit=limit,
    )


def build_context(store: Any, symbol: str, as_of: str | None = None, *, limit: int = 100) -> dict[str, Any]:
    """Build a deterministic, serializable context for one Agent decision.

    The schema intentionally includes both concise latest values and lists of
    source rows so a UI can render a summary while an audit can inspect every
    visible evidence item.
    """
    symbol = ticker(symbol)
    cutoff = _cutoff(as_of)
    limit = max(1, min(int(limit), 500))
    profile = _safe_call(stock_profile.profile, store, symbol, cutoff, limit=limit, default={}) or {}
    base = _safe_call(memory.context, store, symbol, cutoff, limit=limit, default=None)
    base_dict = base.as_dict() if base else {}

    events = _facts(store, symbol, "news_event", cutoff, min(limit, 100))
    summaries = _facts(store, symbol, "news_summary", cutoff, min(limit, 30))
    fundamentals = _facts(store, symbol, "sec_fundamentals", cutoff, min(limit, 30))
    trends = _facts(store, symbol, "sec_financial_trend", cutoff, min(limit, 30))
    sensitivity = []
    if macro_sensitivity is not None:
        sensitivity = _safe_call(macro_sensitivity.remembered, store, symbol, cutoff, limit=min(limit, 30), default=[]) or []

    # Macro state is keyed separately from symbol facts.  Include all visible
    # states to preserve revisions and source attribution.
    macro_states = memory.states(
        store,
        entity_type="macro",
        entity_key="macro:US",
        as_of=cutoff,
        limit=min(limit, 30),
    )
    # Older imports used macro:US. Live regime records use US.
    macro_states.extend(memory.states(
        store, entity_type="macro", entity_key="US", state_type="regime",
        as_of=cutoff, limit=min(limit, 30),
    ))
    macro_states.sort(key=lambda r: (r["as_of"], r["id"]), reverse=True)
    macro_states = macro_states[:min(limit, 30)]
    links = _safe_call(relations.remembered_graph, store, cutoff, symbol, default=[]) or []
    conflicts = _safe_call(
        memory_conflicts.conflicts,
        store,
        entity_type="symbol",
        entity_key=symbol,
        as_of=cutoff,
        limit=min(limit, 300),
        default=[],
    ) or []
    opinions = memory.episodes(
        store,
        entity_key=symbol,
        as_of=cutoff,
        include_closed=False,
        limit=min(limit, 100),
    )

    # Questions are explicit report verification prompts first, then stable
    # defaults for missing or conflicting evidence.  Keep ordering deterministic
    # and remove duplicates without changing the original wording.
    pending: list[str] = []
    report = profile.get("report") or base_dict.get("report") or {}
    if isinstance(report, dict) and report.get("verify"):
        pending.append(str(report["verify"]))
    if not fundamentals:
        pending.append("补齐下一份可比 SEC 财报并核对经营现金流")
    if not trends:
        pending.append("确认财报趋势是否持续并排除单季噪声")
    if not events:
        pending.append("等待新的全文报道独立印证事件方向")
    if conflicts:
        pending.append("核对相反来源并保留冲突证据")
    seen: set[str] = set()
    pending = [q for q in pending if q and not (q in seen or seen.add(q))]

    context = {
        "schema_version": SCHEMA_VERSION,
        "symbol": symbol,
        "as_of": cutoff,
        "profile": profile,
        "snapshot": profile.get("snapshot") or base_dict.get("snapshot"),
        "fundamentals": fundamentals or ([profile["fundamentals"]] if profile.get("fundamentals") else []),
        "financial_trend": trends or ([profile["financial_trend"]] if profile.get("financial_trend") else []),
        "macro": {"states": macro_states, "sensitivity": sensitivity},
        "events": events,
        "news_summary": summaries or ([profile["news_summary"]] if profile.get("news_summary") else []),
        "industry": {"links": links},
        "conflicts": conflicts,
        "opinions": opinions,
        "note": profile.get("note") or base_dict.get("note"),
        "report": report or None,
        "pending_questions": pending,
        "evidence": {
            "facts": list(base_dict.get("facts", ())),
            "states": macro_states + list(base_dict.get("states", ())),
            "links": links,
        },
    }
    return context


# Public aliases used by desktop and replay integrations.
context = build_context
assemble = build_context
