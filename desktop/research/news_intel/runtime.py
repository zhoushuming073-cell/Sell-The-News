"""Async orchestration for news source adapters.

The runtime accepts synchronous adapters as well as coroutine and async-generator
implementations.  It limits concurrency, applies per-adapter timeouts and keeps
failures isolated so one unavailable public source cannot block the pipeline.
"""
from __future__ import annotations

import asyncio
from collections.abc import AsyncIterable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
import inspect
from typing import Any, Awaitable, Callable

from .adapters import SourceAdapter, SourceRegistry
from .contracts import NewsEvent


@dataclass(frozen=True, slots=True)
class AdapterResult:
    """Outcome of one adapter invocation."""

    adapter: str
    events: tuple[NewsEvent, ...] = ()
    error: str | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    timed_out: bool = False

    @property
    def ok(self) -> bool:
        return self.error is None and not self.timed_out


@dataclass(frozen=True, slots=True)
class RuntimeResult:
    """Aggregated runtime result preserving per-source diagnostics."""

    events: tuple[NewsEvent, ...]
    sources: tuple[AdapterResult, ...]

    @property
    def errors(self) -> tuple[AdapterResult, ...]:
        return tuple(item for item in self.sources if not item.ok)

    def to_wire(self) -> list[dict[str, Any]]:
        return [event.to_wire() for event in self.events]


async def _consume(value: Any) -> list[Any]:
    """Resolve an adapter result, including async iterators."""
    if inspect.isawaitable(value):
        value = await value
    if hasattr(value, "__aiter__"):
        output: list[Any] = []
        async for item in value:
            output.append(item)
        return output
    if value is None:
        return []
    if isinstance(value, (str, bytes, Mapping)):
        return [value]
    try:
        return list(value)
    except TypeError:
        return [value]


class AsyncNewsRuntime:
    """Run registered source adapters concurrently.

    ``collect`` returns a :class:`RuntimeResult`; ``collect_events`` is a
    convenience returning only the de-duplicated event list.  A synchronous
    ``run_sync`` bridge is provided for legacy callers.
    """

    def __init__(
        self,
        registry: SourceRegistry | Iterable[SourceAdapter] | None = None,
        *,
        max_concurrency: int = 4,
        timeout: float = 30.0,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        if max_concurrency < 1:
            raise ValueError("max_concurrency must be at least 1")
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        self.registry = registry if isinstance(registry, SourceRegistry) else SourceRegistry(registry or ())
        self.max_concurrency = max_concurrency
        self.timeout = timeout
        self.clock = clock or (lambda: datetime.now(UTC))

    async def _run_one(
        self,
        adapter: SourceAdapter,
        *,
        symbol: str | None,
        since: datetime | None,
        now: datetime | None,
        semaphore: asyncio.Semaphore,
    ) -> AdapterResult:
        started = self.clock()
        async with semaphore:
            try:
                async def invoke() -> list[Any]:
                    return await _consume(adapter.fetch(symbol, since=since, now=now))

                raw = await asyncio.wait_for(invoke(), timeout=self.timeout)
                available = now or self.clock()
                events = tuple(adapter.normalize(item, symbol=symbol, available_at=available) for item in raw)
                completed = self.clock()
                return AdapterResult(adapter=adapter.name, events=events, started_at=started, completed_at=completed)
            except asyncio.TimeoutError:
                return AdapterResult(adapter=adapter.name, error="adapter timeout", timed_out=True, started_at=started, completed_at=self.clock())
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # isolate untrusted source parser/network failures
                return AdapterResult(adapter=adapter.name, error=f"{type(exc).__name__}: {exc}", started_at=started, completed_at=self.clock())

    async def collect(
        self,
        symbol: str | None = None,
        *,
        since: datetime | None = None,
        now: datetime | None = None,
        adapters: Iterable[SourceAdapter] | None = None,
    ) -> RuntimeResult:
        selected = tuple(adapters) if adapters is not None else tuple(self.registry)
        semaphore = asyncio.Semaphore(self.max_concurrency)
        results = await asyncio.gather(*(self._run_one(adapter, symbol=symbol, since=since, now=now, semaphore=semaphore) for adapter in selected))
        # Stable event-level de-duplication by event_id, preserving source order.
        unique: dict[str, NewsEvent] = {}
        for result in results:
            for event in result.events:
                unique.setdefault(event.event_id, event)
        return RuntimeResult(events=tuple(unique.values()), sources=tuple(results))

    async def collect_events(self, symbol: str | None = None, **kwargs: Any) -> list[NewsEvent]:
        return list((await self.collect(symbol, **kwargs)).events)

    async def run(self, symbol: str | None = None, **kwargs: Any) -> RuntimeResult:
        return await self.collect(symbol, **kwargs)

    def run_sync(self, symbol: str | None = None, **kwargs: Any) -> RuntimeResult:
        """Run from synchronous code, rejecting invocation inside a live loop."""
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(self.collect(symbol, **kwargs))
        raise RuntimeError("run_sync cannot be called from an active event loop")


# Backwards-friendly aliases
NewsRuntime = AsyncNewsRuntime
