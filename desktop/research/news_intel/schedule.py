"""Small dependency-free scheduler for periodic news collection."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Awaitable, Callable


@dataclass(slots=True)
class ScheduledJob:
    name: str
    callback: Callable[[], Any]
    interval: float
    next_run: datetime
    enabled: bool = True
    running: bool = False


class NewsScheduler:
    def __init__(self, *, clock: Callable[[], datetime] | None = None) -> None:
        self.clock = clock or (lambda: datetime.now(UTC))
        self.jobs: dict[str, ScheduledJob] = {}

    def add(self, name: str, callback: Callable[[], Any], *, interval: float, start_at: datetime | None = None) -> ScheduledJob:
        if not name or interval <= 0:
            raise ValueError("name and positive interval are required")
        job = ScheduledJob(name, callback, float(interval), start_at or self.clock())
        self.jobs[name] = job
        return job

    register = add

    def remove(self, name: str) -> None:
        self.jobs.pop(name, None)

    async def run_pending(self, *, now: datetime | None = None) -> list[Any]:
        current = now or self.clock()
        due = [job for job in self.jobs.values() if job.enabled and not job.running and job.next_run <= current]
        output: list[Any] = []
        for job in due:
            job.running = True
            try:
                result = job.callback()
                if asyncio.iscoroutine(result) or isinstance(result, Awaitable):
                    result = await result
                output.append(result)
            finally:
                job.running = False
                job.next_run = current + timedelta(seconds=job.interval)
        return output

    async def run_forever(self, *, poll_interval: float = 1.0, stop_event: asyncio.Event | None = None) -> None:
        if poll_interval <= 0:
            raise ValueError("poll_interval must be positive")
        while stop_event is None or not stop_event.is_set():
            await self.run_pending()
            await asyncio.sleep(poll_interval)
