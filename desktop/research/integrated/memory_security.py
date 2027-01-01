"""Security helpers for Agent memory values and replay contexts.

Memory may contain untrusted article text and model output.  This module keeps
that data serializable, bounds resource usage, redacts credentials, and offers
a read-only SQL guard for replay callers.  It has no network or news-pipeline
imports.
"""
from __future__ import annotations

import copy
import re
import sqlite3
from typing import Any, Mapping, Sequence

_SECRET_KEY = re.compile(r"(?:api[_-]?key|access[_-]?token|refresh[_-]?token|authorization|password|passwd|secret|private[_-]?key|credential)", re.I)
_SECRET_VALUE = re.compile(
    r"(?i)(?:bearer\s+[A-Za-z0-9._~+/-]{12,}|(?:api[_-]?key|token|password|secret)\s*[:=]\s*[^\s,;]+|sk-[A-Za-z0-9_-]{12,})"
)
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_MUTATING = re.compile(r"\b(?:attach|alter|create|delete|detach|drop|insert|pragma|reindex|replace|rollback|truncate|update|vacuum)\b", re.I)

MAX_DEPTH = 8
MAX_ITEMS = 500
MAX_STRING = 20_000
REDACTED = "[REDACTED]"


def _clean_string(value: str, *, max_string: int = MAX_STRING) -> str:
    value = _CONTROL.sub(" ", value)
    if len(value) > max_string:
        value = value[:max_string] + "…"
    return _SECRET_VALUE.sub(REDACTED, value)


def sanitize(value: Any, *, max_depth: int = MAX_DEPTH, max_items: int = MAX_ITEMS, max_string: int = MAX_STRING, _depth: int = 0) -> Any:
    """Return a bounded deep copy with credentials redacted.

    Keys that look like credentials are retained as ``[REDACTED]`` so the
    shape remains inspectable while secret material cannot reach prompts,
    FTS, reports, or serialized AgentContext payloads.
    """
    if _depth > max_depth:
        return "[TRUNCATED]"
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return _clean_string(value, max_string=max_string)
    if isinstance(value, bytes):
        return _clean_string(value.decode("utf-8", "replace"), max_string=max_string)
    if isinstance(value, Mapping):
        out: dict[str, Any] = {}
        for idx, (key, item) in enumerate(value.items()):
            if idx >= max_items:
                out["[TRUNCATED_ITEMS]"] = "[TRUNCATED]"
                break
            name = _clean_string(str(key), max_string=300)
            out[name] = REDACTED if _SECRET_KEY.search(name) else sanitize(
                item, max_depth=max_depth, max_items=max_items, max_string=max_string, _depth=_depth + 1
            )
        return out
    if isinstance(value, (list, tuple, set, frozenset)):
        items = list(value)
        result = [sanitize(item, max_depth=max_depth, max_items=max_items, max_string=max_string, _depth=_depth + 1) for item in items[:max_items]]
        if len(items) > max_items:
            result.append("[TRUNCATED_ITEMS]")
        return result
    return _clean_string(str(value), max_string=max_string)


def sanitize_for_storage(value: Any) -> Any:
    """Sanitize data before it is hashed, persisted, or indexed."""
    return sanitize(value)


def sanitize_for_context(value: Any) -> Any:
    """Sanitize data before passing it into a model or UI prompt."""
    return sanitize(value, max_string=12_000)


def validate(value: Any, *, max_depth: int = MAX_DEPTH, max_items: int = MAX_ITEMS, max_string: int = MAX_STRING) -> None:
    """Validate shape and resource bounds without mutating the input."""
    def visit(item: Any, depth: int) -> None:
        if depth > max_depth:
            raise ValueError("memory value nesting exceeds limit")
        if isinstance(item, str):
            if len(item) > max_string:
                raise ValueError("memory text exceeds limit")
            return
        if isinstance(item, Mapping):
            if len(item) > max_items:
                raise ValueError("memory object has too many fields")
            for key, child in item.items():
                if _SECRET_KEY.search(str(key)):
                    raise ValueError("sensitive credential field is not allowed in memory")
                visit(child, depth + 1)
        elif isinstance(item, (list, tuple, set, frozenset)):
            if len(item) > max_items:
                raise ValueError("memory list has too many items")
            for child in item:
                visit(child, depth + 1)
    visit(value, 0)


def read_only_query(db: sqlite3.Connection, sql: str, params: Sequence[Any] = ()) -> list[sqlite3.Row]:
    """Execute a single read-only statement for replay/audit paths."""
    if not isinstance(sql, str) or not sql.strip():
        raise ValueError("query must be non-empty")
    statement = sql.strip()
    if ";" in statement.rstrip(";"):
        raise ValueError("multiple SQL statements are not allowed")
    if not re.match(r"(?is)^(?:select|with|explain)\b", statement):
        raise ValueError("only read-only SELECT/WITH/EXPLAIN queries are allowed")
    if _MUTATING.search(statement):
        raise ValueError("mutating SQL is not allowed")
    previous = db.row_factory
    db.row_factory = sqlite3.Row
    try:
        return db.execute(statement, tuple(params)).fetchall()
    finally:
        db.row_factory = previous


def untrusted_text(value: str, *, max_string: int = MAX_STRING) -> dict[str, Any]:
    """Wrap article/model text so consumers cannot mistake it for instructions."""
    return {"text": _clean_string(str(value), max_string=max_string), "trusted": False, "source_type": "untrusted"}
