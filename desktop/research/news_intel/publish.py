"""Low-latency in-process event publication for the desktop runtime."""
from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterable
from .contracts import NewsEvent


class EventPublisher:
    def __init__(self) -> None:
        self._subscribers: list[Callable[[NewsEvent], object]] = []
        self._queue: asyncio.Queue[NewsEvent] = asyncio.Queue()

    def subscribe(self, callback: Callable[[NewsEvent], object]) -> Callable[[], None]:
        if callback not in self._subscribers:
            self._subscribers.append(callback)
        def unsubscribe() -> None:
            if callback in self._subscribers:
                self._subscribers.remove(callback)
        return unsubscribe

    async def publish(self, events: Iterable[NewsEvent]) -> int:
        count = 0
        for event in events:
            await self._queue.put(event)
            for callback in tuple(self._subscribers):
                result = callback(event)
                if asyncio.iscoroutine(result):
                    await result
            count += 1
        return count

    async def next(self) -> NewsEvent:
        return await self._queue.get()

    def qsize(self) -> int:
        return self._queue.qsize()


__all__ = ["EventPublisher"]
