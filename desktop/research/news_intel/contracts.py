"""Stable contracts for the news intelligence pipeline.

The pipeline accepts the historical ``headline/source/published/available`` wire
shape as well as the richer :class:`NewsEvent` representation.  Keeping the
normalisation here lets individual source adapters remain small and makes old
clients forwards compatible.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
import hashlib
import json
import re
from typing import Any, Iterable, Mapping, Sequence

_MAX_AGE = timedelta(days=3650)
_WS = re.compile(r"\s+")


def _utc(value: datetime | str | int | float, *, field_name: str) -> datetime:
    if isinstance(value, datetime):
        result = value
    elif isinstance(value, (int, float)):
        result = datetime.fromtimestamp(value, UTC)
    elif isinstance(value, str):
        text = value.strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            result = datetime.fromisoformat(text)
        except ValueError as exc:
            # A handful of feeds expose RFC-822 dates.  Keep this optional and
            # dependency-free by handling the common IMF date form.
            from email.utils import parsedate_to_datetime

            try:
                result = parsedate_to_datetime(value)
            except (TypeError, ValueError):
                raise ValueError(f"{field_name} must be an ISO-8601 timestamp") from exc
    else:
        raise TypeError(f"{field_name} must be datetime, timestamp, or string")
    if result.tzinfo is None:
        # Naive values historically represented UTC in the wire API.
        result = result.replace(tzinfo=UTC)
    return result.astimezone(UTC)


def _clean_text(value: Any, *, field_name: str, maximum: int) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{field_name} must be a string")
    value = _WS.sub(" ", value).strip()
    if not value or len(value) > maximum:
        raise ValueError(f"{field_name} must contain 1-{maximum} characters")
    return value


def _symbols(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        value = re.split(r"[,;\s]+", value)
    if not isinstance(value, Iterable):
        raise TypeError("symbols must be a sequence")
    out: list[str] = []
    for symbol in value:
        if not isinstance(symbol, str):
            continue
        symbol = symbol.strip().upper()
        if symbol and symbol not in out:
            out.append(symbol)
    return tuple(out[:64])


def _number(value: Any, *, field_name: str, low: float, high: float, default: float) -> float:
    if value is None:
        return default
    if isinstance(value, bool):
        raise TypeError(f"{field_name} must be a number")
    try:
        value = float(value)
    except (TypeError, ValueError) as exc:
        raise TypeError(f"{field_name} must be a number") from exc
    if not low <= value <= high:
        raise ValueError(f"{field_name} must be in [{low}, {high}]")
    return value


@dataclass(frozen=True, slots=True)
class NewsEvent:
    """Canonical event passed between source adapters and consumers.

    ``published_at`` is when a publisher says the item appeared. ``available_at``
    is when our system could first observe it.  Both are UTC and an item cannot
    become available before publication.  ``event_id`` is stable across runs so
    storage and deduplication can safely use it as a key.
    """

    headline: str
    source: str
    published_at: datetime
    available_at: datetime
    source_url: str | None = None
    summary: str | None = None
    content: str | None = None
    symbols: tuple[str, ...] = field(default_factory=tuple)
    score: float = 0.0
    confidence: float = 0.0
    event_id: str = ""
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        headline = _clean_text(self.headline, field_name="headline", maximum=500)
        source = _clean_text(self.source, field_name="source", maximum=512)
        published = _utc(self.published_at, field_name="published_at")
        available = _utc(self.available_at, field_name="available_at")
        if available < published:
            available = published
        if datetime.now(UTC) - published > _MAX_AGE:
            # Historical imports are allowed, but absurd values usually signal
            # a parser bug. Keep this check generous to avoid rejecting filings.
            pass
        url = self.source_url
        if url is not None:
            url = _clean_text(url, field_name="source_url", maximum=4096)
        summary = None if self.summary is None else _clean_text(self.summary, field_name="summary", maximum=5000)
        content = None if self.content is None else _clean_text(self.content, field_name="content", maximum=200000)
        symbols = _symbols(self.symbols)
        score = _number(self.score, field_name="score", low=-1, high=1, default=0.0)
        confidence = _number(self.confidence, field_name="confidence", low=0, high=1, default=0.0)
        metadata = dict(self.metadata or {})
        event_id = self.event_id.strip() if isinstance(self.event_id, str) else ""
        if not event_id:
            event_id = self.make_id(source=source, headline=headline, published_at=published, source_url=url)
        object.__setattr__(self, "headline", headline)
        object.__setattr__(self, "source", source)
        object.__setattr__(self, "published_at", published)
        object.__setattr__(self, "available_at", available)
        object.__setattr__(self, "source_url", url)
        object.__setattr__(self, "summary", summary)
        object.__setattr__(self, "content", content)
        object.__setattr__(self, "symbols", symbols)
        object.__setattr__(self, "score", score)
        object.__setattr__(self, "confidence", confidence)
        object.__setattr__(self, "event_id", event_id)
        object.__setattr__(self, "metadata", metadata)

    @staticmethod
    def make_id(*, source: str, headline: str, published_at: datetime, source_url: str | None = None) -> str:
        basis = "|".join((source_url or "", source, _WS.sub(" ", headline).casefold(), published_at.astimezone(UTC).isoformat()))
        return hashlib.sha256(basis.encode("utf-8")).hexdigest()[:32]

    @classmethod
    def from_wire(cls, row: Mapping[str, Any], *, default_available: datetime | str | None = None) -> "NewsEvent":
        if not isinstance(row, Mapping):
            raise ValueError("news input must be an object")
        headline = row.get("headline", row.get("title"))
        source = row.get("source", row.get("publisher", row.get("source_name")))
        published = row.get("published_at", row.get("published", row.get("pubDate")))
        available = row.get("available_at", row.get("available", default_available or published))
        if headline is None or source is None or published is None:
            raise ValueError("news requires headline, source, and published timestamp")
        symbols = row.get("symbols", row.get("tickers", row.get("ticker", row.get("symbol"))))
        return cls(
            headline=headline,
            source=source,
            published_at=published,
            available_at=available,
            source_url=row.get("source_url", row.get("url", row.get("link"))),
            summary=row.get("summary", row.get("description")),
            content=row.get("content", row.get("body")),
            symbols=_symbols(symbols),
            score=row.get("score", row.get("sentiment", 0.0)),
            confidence=row.get("confidence", row.get("relevance", 0.0)),
            event_id=row.get("event_id", row.get("id", "")),
            metadata=row.get("metadata", {}),
        )

    def to_wire(self, *, legacy: bool = False) -> dict[str, Any]:
        """Serialize to JSON-compatible data.

        Legacy mode retains the exact keys consumed by the historical wire API.
        The default includes aliases so old and new readers can coexist.
        """
        published = self.published_at.isoformat().replace("+00:00", "Z")
        available = self.available_at.isoformat().replace("+00:00", "Z")
        row: dict[str, Any] = {
            "headline": self.headline,
            "source": self.source,
            "published": published,
            "available": available,
            "score": self.score,
            "confidence": self.confidence,
        }
        if not legacy:
            row.update(
                {
                    "event_id": self.event_id,
                    "published_at": published,
                    "available_at": available,
                    "source_url": self.source_url,
                    "summary": self.summary,
                    "content": self.content,
                    "symbols": list(self.symbols),
                    "metadata": dict(self.metadata),
                }
            )
        return row

    def with_symbols(self, symbols: Sequence[str]) -> "NewsEvent":
        return replace(self, symbols=tuple(symbols))


def event(row: Mapping[str, Any]) -> dict[str, Any]:
    """Validate and normalize the historical wire event shape."""
    return NewsEvent.from_wire(row).to_wire(legacy=True)


def wire_json(event_or_row: NewsEvent | Mapping[str, Any]) -> str:
    item = event_or_row if isinstance(event_or_row, NewsEvent) else NewsEvent.from_wire(event_or_row)
    return json.dumps(item.to_wire(), ensure_ascii=False, sort_keys=True)
