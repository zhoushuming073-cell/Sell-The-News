"""Source-level diagnostics and monitoring counters."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any


@dataclass
class SourceHealth:
    source: str
    attempts: int = 0
    successes: int = 0
    failures: int = 0
    events: int = 0
    last_error: str | None = None
    last_started_at: str | None = None
    last_finished_at: str | None = None
    latency_ms: float | None = None

    def record(self, *, ok: bool, events: int = 0, error: str | None = None, started_at: datetime | None = None, finished_at: datetime | None = None) -> None:
        self.attempts += 1
        self.events += max(0, int(events))
        if ok: self.successes += 1
        else: self.failures += 1; self.last_error = (error or "source failure")[:500]
        self.last_started_at = _stamp(started_at) if started_at else self.last_started_at
        self.last_finished_at = _stamp(finished_at) if finished_at else self.last_finished_at
        if started_at and finished_at:
            self.latency_ms = max(0.0, (finished_at - started_at).total_seconds() * 1000)

    def to_wire(self) -> dict[str, Any]:
        return {"source": self.source, "attempts": self.attempts, "successes": self.successes, "failures": self.failures, "events": self.events, "last_error": self.last_error, "last_started_at": self.last_started_at, "last_finished_at": self.last_finished_at, "latency_ms": self.latency_ms}


class HealthMonitor:
    def __init__(self) -> None:
        self.sources: dict[str, SourceHealth] = {}

    def record(self, source: str, **kwargs: Any) -> SourceHealth:
        item = self.sources.setdefault(source, SourceHealth(source))
        item.record(**kwargs)
        return item

    def snapshot(self) -> dict[str, Any]:
        attempts = sum(x.attempts for x in self.sources.values())
        failures = sum(x.failures for x in self.sources.values())
        events = sum(x.events for x in self.sources.values())
        return {"attempts": attempts, "failures": failures, "events": events, "failure_rate": failures / attempts if attempts else 0.0, "sources": {k: v.to_wire() for k, v in self.sources.items()}}


def _stamp(value: datetime) -> str:
    d = value if value.tzinfo else value.replace(tzinfo=UTC)
    return d.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


__all__ = ["SourceHealth", "HealthMonitor"]
