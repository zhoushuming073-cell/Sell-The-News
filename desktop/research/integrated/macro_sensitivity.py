"""Point-in-time macro sensitivity estimates for Agent research.

This module stores the exposure of a symbol to macro series such as VIXCLS,
DGS10 and FEDFUNDS as immutable ``memory_fact`` rows.  Estimation accepts
already aligned observations and uses only observations available at the
requested cutoff.  It does not fetch data or alter the news pipeline.
"""
from __future__ import annotations

import datetime as dt
import math
from typing import Any, Iterable, Mapping

import memory
from common import stamp

DEFAULT_FACTORS = ("VIXCLS", "DGS10", "FEDFUNDS", "CPIAUCSL", "UNRATE")


def _utc(value: str) -> str:
    return stamp(value)


def _finite(value: Any) -> bool:
    return type(value) in (int, float) and math.isfinite(float(value))


def _normalise_observations(observations: Iterable[Mapping[str, Any]], cutoff: str | None = None) -> list[dict[str, Any]]:
    """Validate and normalize aligned return observations.

    Each row contains ``available`` and ``symbol_return`` plus one or more
    macro factor values.  Rows available after ``cutoff`` are omitted.
    """
    limit = _utc(cutoff) if cutoff else None
    result: list[dict[str, Any]] = []
    for raw in observations:
        if not isinstance(raw, Mapping):
            continue
        available = raw.get("available")
        if not isinstance(available, str):
            continue
        try:
            available = _utc(available)
        except (TypeError, ValueError):
            continue
        if limit and available > limit:
            continue
        ret = raw.get("symbol_return", raw.get("return"))
        if not _finite(ret):
            continue
        row = {"available": available, "symbol_return": float(ret)}
        for key, value in raw.items():
            if key in {"available", "symbol_return", "return", "symbol", "date"}:
                continue
            if _finite(value):
                row[str(key)] = float(value)
        result.append(row)
    result.sort(key=lambda r: r["available"])
    return result


def _stats(xs: list[float], ys: list[float]) -> tuple[float, float, float]:
    n = len(xs)
    if n < 2:
        return 0.0, 0.0, 0.0
    mx, my = sum(xs) / n, sum(ys) / n
    cov = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    vx = sum((x - mx) ** 2 for x in xs)
    vy = sum((y - my) ** 2 for y in ys)
    if vx <= 1e-18:
        return 0.0, 0.0, 0.0
    beta = cov / vx
    corr = cov / math.sqrt(vx * vy) if vy > 1e-18 else 0.0
    # Standard error is descriptive only.  It is useful for ranking but never
    # treated as causal confidence by callers.
    residual = sum((y - (my + beta * (x - mx))) ** 2 for x, y in zip(xs, ys))
    stderr = math.sqrt(residual / max(1, n - 2) / vx) if n > 2 else 0.0
    return beta, max(-1.0, min(1.0, corr)), stderr


def estimate(
    symbol: str,
    observations: Iterable[Mapping[str, Any]],
    *,
    as_of: str | None = None,
    factors: Iterable[str] = DEFAULT_FACTORS,
) -> list[dict[str, Any]]:
    """Estimate per-factor beta/correlation from aligned visible observations."""
    rows = _normalise_observations(observations, as_of)
    selected = [str(f) for f in factors]
    result: list[dict[str, Any]] = []
    for factor in selected:
        pairs = [(r[factor], r["symbol_return"]) for r in rows if factor in r]
        xs, ys = [p[0] for p in pairs], [p[1] for p in pairs]
        beta, corr, stderr = _stats(xs, ys)
        visible = [r["available"] for r in rows if factor in r]
        result.append(
            {
                "symbol": symbol,
                "factor": factor,
                "beta": round(beta, 8) if pairs else None,
                "correlation": round(corr, 8) if pairs else None,
                "stderr": round(stderr, 8) if pairs else None,
                "samples": len(pairs),
                "available_from": min(visible) if visible else None,
                "available": max(visible) if visible else None,
                "as_of": _utc(as_of) if as_of else (max(visible) if visible else None),
                "method": "ols-v1",
            }
        )
    return result


def remember(
    store: Any,
    symbol: str,
    observations: Iterable[Mapping[str, Any]],
    *,
    as_of: str | None = None,
    source: str = "macro_sensitivity",
    factors: Iterable[str] = DEFAULT_FACTORS,
) -> list[int]:
    """Estimate and persist sensitivity rows as immutable memory facts."""
    rows = estimate(symbol, observations, as_of=as_of, factors=factors)
    ids: list[int] = []
    for row in rows:
        if row["beta"] is None or not row["available"]:
            continue
        ids.append(
            memory.add_fact(
                store,
                entity_type="symbol",
                entity_key=symbol,
                fact_type="macro_sensitivity",
                value=row,
                valid_from=row["available_from"],
                available_at=row["available"],
                observed_at=row["available"],
                source=source,
                source_ref=f"{symbol}:{row['factor']}:{row['available_from']}",
                confidence=min(1.0, row["samples"] / 60),
            )
        )
    return ids


def remembered(store: Any, symbol: str, at: str, *, factor: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
    """Read only sensitivity facts available at the historical cutoff."""
    return memory.facts(
        store,
        entity_type="symbol",
        entity_key=symbol,
        fact_type="macro_sensitivity",
        as_of=at,
        limit=limit,
    ) if factor is None else [
        row for row in memory.facts(
            store,
            entity_type="symbol",
            entity_key=symbol,
            fact_type="macro_sensitivity",
            as_of=at,
            limit=limit,
        ) if row["value"].get("factor") == factor
    ]


# Explicit aliases make the API discoverable beside regime.remember_state.
remember_sensitivity = remember
remembered_sensitivities = remembered
