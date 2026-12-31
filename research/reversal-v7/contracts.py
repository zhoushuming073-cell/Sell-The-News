"""Versioned point-in-time contracts used by the V7 research loop."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from enum import Enum
from typing import Any


class Mode(str, Enum):
    BLIND = "blind"
    POSTHOC = "posthoc"


class MarketState(str, Enum):
    RANGE = "range"
    UPTREND_RANGE = "uptrend_range"
    DOWNTREND_RANGE = "downtrend_range"
    ONE_WAY_UP = "one_way_up"
    ONE_WAY_DOWN = "one_way_down"
    RANDOM = "random"
    FORMING = "forming"
    DECAYING = "decaying"
    INVALIDATED = "invalidated"
    INSUFFICIENT = "insufficient"
    UNKNOWN = "unknown"


class Action(str, Enum):
    BUY = "buy"
    SELL = "sell"
    WAIT = "wait"
    PASS = "pass"
    OBSERVE = "observe"


def utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def canonical(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


@dataclass(frozen=True)
class HumanLabel:
    action: Action
    state: MarketState
    valid_channel: bool | None = None
    lifecycle: str | None = None
    confidence: float | None = None
    risk: float | None = None
    reason_codes: tuple[str, ...] = ()
    upper: tuple[tuple[str, float], ...] = ()
    lower: tuple[tuple[str, float], ...] = ()
    note: str = ""

    def __post_init__(self) -> None:
        for value in (self.confidence, self.risk):
            if value is not None and not 0 <= value <= 1:
                raise ValueError("confidence and risk must be in [0, 1]")


@dataclass(frozen=True)
class MarketOutcome:
    horizon: int
    entry_price: float | None
    max_favorable: float | None
    max_adverse: float | None
    first_barrier: str | None
    close_return: float | None
    observed_until: str
    complete: bool


@dataclass(frozen=True)
class ModelPrediction:
    sample_id: str
    as_of: str
    model_version: str
    channel_probability: float | None
    invalidation_probability: float | None
    rebound_probabilities: Mapping[str, float]
    buy_strength: float | None
    sell_strength: float | None
    wait_value: float | None
    uncertainty: float | None
    information_coverage: float
    decision: Action
    reason_codes: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not 0 <= self.information_coverage <= 1:
            raise ValueError("information_coverage must be in [0, 1]")
        for value in (
            self.channel_probability,
            self.invalidation_probability,
            self.buy_strength,
            self.sell_strength,
            self.wait_value,
            self.uncertainty,
        ):
            if value is not None and not 0 <= value <= 1:
                raise ValueError("probability/strength fields must be in [0, 1]")


@dataclass(frozen=True)
class EvidenceSnapshot:
    sample_id: str
    as_of: str
    source: str
    event_type: str
    direction: str
    credibility: float | None
    surprise: float | None
    half_life_hours: float | None
    body_hash: str
    payload: Mapping[str, Any]

    @classmethod
    def from_payload(
        cls,
        sample_id: str,
        as_of: str,
        source: str,
        payload: Mapping[str, Any],
        **fields: Any,
    ) -> EvidenceSnapshot:
        return cls(
            sample_id=sample_id,
            as_of=as_of,
            source=source,
            body_hash=hashlib.sha256(canonical(payload).encode()).hexdigest(),
            payload=dict(payload),
            **fields,
        )


def sample_id(
    symbol: str, as_of: str, feature_version: str, data_fingerprint: str
) -> str:
    return hashlib.sha256(
        f"{symbol}|{as_of}|{feature_version}|{data_fingerprint}".encode()
    ).hexdigest()[:24]


def to_dict(record: Any) -> dict[str, Any]:
    result = asdict(record)
    for key in ("mode", "action", "state"):
        if key in result and hasattr(result[key], "value"):
            result[key] = result[key].value
    return result
