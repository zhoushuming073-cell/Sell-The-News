"""Replay-safe memory access for historical backtests.

The live Agent context defaults to the current instant for convenience.  A
backtest must provide an explicit cutoff.  This module wraps the context
assembler and checks every timestamp-bearing row before returning it.
"""
from __future__ import annotations

from typing import Any

try:
    from common import stamp
    import agent_context
except ImportError:  # pragma: no cover
    from .common import stamp
    from . import agent_context


class ReplayIsolationError(ValueError):
    """Raised when a context contains data newer than its simulation cutoff."""


def _cutoff(value: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ReplayIsolationError("回测必须显式提供 as_of 时点")
    return stamp(value)


def _walk(value: Any, cutoff: str, path: str = "context") -> None:
    """Reject timestamp fields that are newer than the replay cutoff."""
    if isinstance(value, dict):
        for key, child in value.items():
            # ``created_at`` is ingestion metadata and may legitimately be
            # later than the source's available_at.  Replay decisions only
            # depend on source visibility and observation timestamps.
            if key in {"available_at", "published", "observed_at", "closed_at", "at", "as_of"} and isinstance(child, str):
                try:
                    parsed = stamp(child)
                except ValueError:
                    # Non-ISO labels are left to the owning schema validator.
                    parsed = None
                if parsed is not None and parsed > cutoff:
                        raise ReplayIsolationError(f"未来记忆泄漏: {path}.{key}")
            _walk(child, cutoff, f"{path}.{key}")
    elif isinstance(value, (list, tuple)):
        for i, child in enumerate(value):
            _walk(child, cutoff, f"{path}[{i}]")


def replay_context(store: Any, symbol: str, as_of: str, *, limit: int = 100) -> dict[str, Any]:
    """Build an Agent context frozen at an explicit historical instant.

    The returned object is detached from the database and is safe to hand to a
    backtest model.  Any future timestamp discovered in a component causes a
    hard failure instead of silently dropping evidence.
    """
    cutoff = _cutoff(as_of)
    context = agent_context.build_context(store, symbol, cutoff, limit=limit)
    _walk(context, cutoff)
    if context.get("as_of") != cutoff:
        raise ReplayIsolationError("AgentContext cutoff 不一致")
    return context


# Alias names used by replay callers.
context_at = replay_context
build = replay_context


class ReplayMemory:
    """Small explicit-cutoff facade for callers that need multiple reads."""

    def __init__(self, store: Any, as_of: str):
        self.store = store
        self.as_of = _cutoff(as_of)

    def context(self, symbol: str, *, limit: int = 100) -> dict[str, Any]:
        return replay_context(self.store, symbol, self.as_of, limit=limit)

    def facts(self, *, entity_type: str, entity_key: str, fact_type: str | None = None, limit: int = 200):
        try:
            import memory
        except ImportError:  # pragma: no cover
            from . import memory
        rows = memory.facts(
            self.store,
            entity_type=entity_type,
            entity_key=entity_key,
            fact_type=fact_type,
            as_of=self.as_of,
            limit=limit,
        )
        _walk(rows, self.as_of, "facts")
        return rows
