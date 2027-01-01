"""Runtime, scoring, storage and publication in one testable service."""
from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any

from .content import deduplicate
from .health import HealthMonitor
from .publish import EventPublisher
from .runtime import AsyncNewsRuntime, RuntimeResult
from .scoring import score_event
from .storage import NewsStore


class NewsIntelPipeline:
    def __init__(self, runtime: AsyncNewsRuntime, store: NewsStore, *, publisher: EventPublisher | None = None, health: HealthMonitor | None = None):
        self.runtime, self.store = runtime, store
        self.publisher, self.health = publisher or EventPublisher(), health or HealthMonitor()

    async def collect(self, symbol: str | None = None, *, since: datetime | None = None, now: datetime | None = None, adapters: Iterable | None = None) -> dict[str, Any]:
        result: RuntimeResult = await self.runtime.collect(symbol, since=since, now=now, adapters=adapters)
        rows = [score_event(e) for e in deduplicate(result.events)]
        ids = self.store.upsert(rows, now=now)
        await self.publisher.publish(rows)
        for item in result.sources:
            self.health.record(item.adapter, ok=item.ok, events=len(item.events), error=item.error, started_at=item.started_at, finished_at=item.completed_at)
        return {"events": rows, "event_ids": ids, "sources": result.sources, "health": self.health.snapshot()}

    def collect_sync(self, symbol: str | None = None, **kwargs: Any) -> dict[str, Any]:
        return self._run(self.collect(symbol, **kwargs))

    @staticmethod
    def _run(coro):
        import asyncio
        try: asyncio.get_running_loop()
        except RuntimeError: return asyncio.run(coro)
        raise RuntimeError("collect_sync cannot run inside an active event loop")


__all__ = ["NewsIntelPipeline"]
