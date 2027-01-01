"""Source adapter interfaces and registry for news providers."""
from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterable, Mapping
from datetime import datetime
from typing import Any

from .contracts import NewsEvent


class SourceAdapter(ABC):
    """Base class implemented by RSS, filings, IR, and web adapters.

    Adapters must only fetch publicly accessible resources and should let the
    shared HTTP client enforce robots, retries, and rate limits.  ``fetch`` may
    return an iterable or an async iterable, allowing lightweight adapters to
    remain synchronous while the runtime handles both forms.
    """

    name: str = "source"

    def __init__(self, *, source_name: str | None = None) -> None:
        if source_name:
            self.name = source_name

    @abstractmethod
    def can_handle(self, url: str) -> bool:
        """Return whether this adapter can process the URL."""

    @abstractmethod
    def fetch(self, symbol: str | None = None, *, since: datetime | None = None, now: datetime | None = None) -> Iterable[NewsEvent | Mapping[str, Any]]:
        """Fetch public records and return canonical events or wire mappings."""

    def normalize(self, item: NewsEvent | Mapping[str, Any], *, symbol: str | None = None, available_at: datetime | None = None) -> NewsEvent:
        if isinstance(item, NewsEvent):
            event = item
        else:
            event = NewsEvent.from_wire(item, default_available=available_at)
        if symbol and symbol.upper() not in event.symbols:
            event = event.with_symbols((*event.symbols, symbol.upper()))
        return event

    def collect(self, symbol: str | None = None, *, since: datetime | None = None, now: datetime | None = None) -> list[NewsEvent]:
        fetched = self.fetch(symbol, since=since, now=now)
        return [self.normalize(item, symbol=symbol, available_at=now) for item in fetched]


class SourceRegistry:
    """Deterministic registry that prevents duplicate adapter names."""

    def __init__(self, adapters: Iterable[SourceAdapter] = ()) -> None:
        self._adapters: dict[str, SourceAdapter] = {}
        for adapter in adapters:
            self.register(adapter)

    def register(self, adapter: SourceAdapter) -> SourceAdapter:
        if not isinstance(adapter, SourceAdapter):
            raise TypeError("adapter must inherit SourceAdapter")
        key = adapter.name.strip().lower()
        if not key:
            raise ValueError("adapter name cannot be empty")
        if key in self._adapters:
            raise ValueError(f"adapter already registered: {key}")
        self._adapters[key] = adapter
        return adapter

    def get(self, name: str) -> SourceAdapter:
        try:
            return self._adapters[name.strip().lower()]
        except KeyError:
            raise KeyError(f"unknown source adapter: {name}") from None

    def matching(self, url: str) -> list[SourceAdapter]:
        return [adapter for adapter in self._adapters.values() if adapter.can_handle(url)]

    def __iter__(self):
        return iter(self._adapters.values())

    def __len__(self) -> int:
        return len(self._adapters)
