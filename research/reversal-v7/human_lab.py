"""Human Training Lab backend for V7.

The lab is deliberately independent from model training. Human annotations and
objective market outcomes live in separate append-only tables. Blind sessions
never expose bars beyond the current visible cursor and lock a hash of the
visible prefix into each label revision.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1


def utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def digest(value: Any) -> str:
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Bar:
    """A normalized OHLCV bar. timestamp must be an exchange-local ISO string."""

    timestamp: str
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0
    timeframe: str = "1d"

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class HumanLabel:
    """The label visible to the human at one decision point."""

    channel_valid: bool | None = None
    regime: str | None = None
    lifecycle: str | None = None
    action: str | None = None
    risk: int | None = None
    confidence: float | None = None
    reason: str | None = None
    upper_track: tuple[float, ...] | None = None
    lower_track: tuple[float, ...] | None = None
    model_override: str | None = None


@dataclass(frozen=True)
class ObjectiveOutcome:
    """Market outcome recorded after the relevant future window is visible."""

    horizon_bars: int
    return_pct: float | None = None
    max_favorable_pct: float | None = None
    max_adverse_pct: float | None = None
    first_barrier: str | None = None
    realized_action: str | None = None
    censored: bool = False
    source: str = "market"


class FutureDataError(ValueError):
    """Raised when an operation attempts to use bars beyond the blind cursor."""


class LabelStateError(ValueError):
    """Raised when an immutable or invalid label transition is requested."""


class HumanTrainingLab:
    """SQLite-backed annotation store and point-in-time replay controller."""

    def __init__(self, path: str | Path = ":memory:") -> None:
        self.path = str(path)
        self.db = sqlite3.connect(self.path)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys = ON")
        self._create_schema()

    def close(self) -> None:
        self.db.close()

    def _create_schema(self) -> None:
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS metadata (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS sessions (
                session_id TEXT PRIMARY KEY,
                symbol TEXT NOT NULL,
                timeframe TEXT NOT NULL,
                mode TEXT NOT NULL CHECK(mode IN ('blind','posthoc')),
                source_snapshot TEXT NOT NULL,
                source_hash TEXT NOT NULL,
                decision_index INTEGER NOT NULL,
                visible_index INTEGER NOT NULL,
                final_index INTEGER NOT NULL,
                status TEXT NOT NULL CHECK(status IN ('open','locked','revealed','closed')),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK(decision_index >= 0 AND decision_index <= visible_index),
                CHECK(visible_index <= final_index)
            );
            CREATE TABLE IF NOT EXISTS human_labels (
                label_id TEXT PRIMARY KEY,
                session_id TEXT NOT NULL REFERENCES sessions(session_id),
                revision INTEGER NOT NULL,
                visible_index INTEGER NOT NULL,
                visible_hash TEXT NOT NULL,
                payload TEXT NOT NULL,
                actor TEXT NOT NULL,
                created_at TEXT NOT NULL,
                locked INTEGER NOT NULL DEFAULT 0 CHECK(locked IN (0,1)),
                UNIQUE(session_id, revision)
            );
            CREATE TABLE IF NOT EXISTS objective_outcomes (
                outcome_id TEXT PRIMARY KEY,
                session_id TEXT NOT NULL REFERENCES sessions(session_id),
                horizon_bars INTEGER NOT NULL CHECK(horizon_bars > 0),
                payload TEXT NOT NULL,
                observed_through INTEGER NOT NULL,
                source TEXT NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE(session_id, horizon_bars, source)
            );
            CREATE TABLE IF NOT EXISTS preferences (
                preference_id TEXT PRIMARY KEY,
                left_session TEXT NOT NULL REFERENCES sessions(session_id),
                right_session TEXT NOT NULL REFERENCES sessions(session_id),
                winner TEXT NOT NULL CHECK(winner IN ('left','right','tie','unknown')),
                confidence REAL,
                reason TEXT,
                created_at TEXT NOT NULL,
                actor TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS audit_log (
                event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT,
                event_type TEXT NOT NULL,
                payload TEXT NOT NULL,
                created_at TEXT NOT NULL,
                actor TEXT NOT NULL
            );
            INSERT OR IGNORE INTO metadata(key,value) VALUES ('schema_version','1');
            """
        )
        self.db.commit()

    def _audit(
        self, session_id: str | None, event: str, payload: Any, actor: str
    ) -> None:
        self.db.execute(
            "INSERT INTO audit_log(session_id,event_type,payload,created_at,actor) VALUES (?,?,?,?,?)",
            (session_id, event, canonical(payload), utc_now(), actor),
        )

    @staticmethod
    def _bars_payload(bars: Sequence[Mapping[str, Any] | Bar]) -> list[dict[str, Any]]:
        out = []
        for bar in bars:
            row = bar.as_dict() if isinstance(bar, Bar) else dict(bar)
            required = {"timestamp", "open", "high", "low", "close"}
            if not required <= row.keys():
                raise ValueError(f"bar missing fields: {required - row.keys()}")
            out.append(row)
        return out

    def create_session(
        self,
        *,
        symbol: str,
        bars: Sequence[Mapping[str, Any] | Bar],
        decision_index: int,
        mode: str = "blind",
        actor: str = "user",
        visible_bars: int = 0,
        timeframe: str = "1d",
        source_snapshot: Mapping[str, Any] | None = None,
    ) -> str:
        data = self._bars_payload(bars)
        if mode not in {"blind", "posthoc"}:
            raise ValueError("mode must be blind or posthoc")
        if not data or not 0 <= decision_index < len(data):
            raise ValueError("decision_index must address a supplied bar")
        if mode == "blind" and visible_bars != decision_index + 1:
            raise ValueError(
                "blind session must start with the decision bar as its last visible bar"
            )
        visible = (
            len(data) - 1 if mode == "posthoc" else min(visible_bars - 1, len(data) - 1)
        )
        snapshot = dict(source_snapshot or {})
        snapshot.update(
            {
                "symbol": symbol,
                "timeframe": timeframe,
                "bar_count": len(data),
                "bars": data,
            }
        )
        sid = uuid.uuid4().hex
        now = utc_now()
        self.db.execute(
            "INSERT INTO sessions VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                sid,
                symbol,
                timeframe,
                mode,
                canonical(snapshot),
                digest(snapshot),
                decision_index,
                visible,
                len(data) - 1,
                "open",
                now,
                now,
            ),
        )
        self._audit(
            sid,
            "session_created",
            {"mode": mode, "decision_index": decision_index, "visible_index": visible},
            actor,
        )
        self.db.commit()
        return sid

    def _session(self, session_id: str) -> sqlite3.Row:
        row = self.db.execute(
            "SELECT * FROM sessions WHERE session_id=?", (session_id,)
        ).fetchone()
        if row is None:
            raise KeyError(session_id)
        return row

    def _bars(self, row: sqlite3.Row) -> list[dict[str, Any]]:
        return json.loads(row["source_snapshot"])["bars"]

    def view(self, session_id: str) -> dict[str, Any]:
        row = self._session(session_id)
        bars = self._bars(row)
        visible = int(row["visible_index"])
        return {
            "session_id": session_id,
            "symbol": row["symbol"],
            "mode": row["mode"],
            "decision_index": row["decision_index"],
            "visible_index": visible,
            "status": row["status"],
            "bars": bars[: visible + 1],
        }

    def advance(self, session_id: str, bars: int = 1, actor: str = "system") -> int:
        if bars <= 0:
            raise ValueError("bars must be positive")
        row = self._session(session_id)
        if row["mode"] != "blind":
            raise LabelStateError("posthoc sessions have no reveal cursor")
        if row["status"] == "closed":
            raise LabelStateError("session is closed")
        new_index = min(int(row["visible_index"]) + bars, int(row["final_index"]))
        self.db.execute(
            "UPDATE sessions SET visible_index=?,status=?,updated_at=? WHERE session_id=?",
            (
                new_index,
                "revealed" if new_index == row["final_index"] else row["status"],
                utc_now(),
                session_id,
            ),
        )
        self._audit(
            session_id,
            "future_revealed",
            {"from": row["visible_index"], "to": new_index},
            actor,
        )
        self.db.commit()
        return new_index

    def lock_label(
        self,
        session_id: str,
        label: HumanLabel | Mapping[str, Any],
        *,
        actor: str = "user",
    ) -> str:
        row = self._session(session_id)
        if row["status"] == "closed":
            raise LabelStateError("session is closed")
        if row["mode"] == "blind" and row["visible_index"] != row["decision_index"]:
            raise FutureDataError("blind label cannot be created after future reveal")
        payload = asdict(label) if isinstance(label, HumanLabel) else dict(label)
        rev = int(
            self.db.execute(
                "SELECT COALESCE(MAX(revision),0)+1 FROM human_labels WHERE session_id=?",
                (session_id,),
            ).fetchone()[0]
        )
        visible = int(row["visible_index"])
        visible_hash = digest(self._bars(row)[: visible + 1])
        lid = uuid.uuid4().hex
        self.db.execute(
            "INSERT INTO human_labels VALUES (?,?,?,?,?,?,?,?,?)",
            (
                lid,
                session_id,
                rev,
                visible,
                visible_hash,
                canonical(payload),
                actor,
                utc_now(),
                1,
            ),
        )
        self.db.execute(
            "UPDATE sessions SET status='locked',updated_at=? WHERE session_id=?",
            (utc_now(), session_id),
        )
        self._audit(
            session_id,
            "human_label_locked",
            {
                "label_id": lid,
                "revision": rev,
                "visible_index": visible,
                "visible_hash": visible_hash,
            },
            actor,
        )
        self.db.commit()
        return lid

    def record_outcome(
        self,
        session_id: str,
        outcome: ObjectiveOutcome | Mapping[str, Any],
        *,
        observed_through: int | None = None,
        actor: str = "market",
    ) -> str:
        row = self._session(session_id)
        data = (
            asdict(outcome) if isinstance(outcome, ObjectiveOutcome) else dict(outcome)
        )
        horizon = int(data["horizon_bars"])
        through = int(
            observed_through
            if observed_through is not None
            else int(row["decision_index"]) + horizon
        )
        if through > int(row["visible_index"]):
            raise FutureDataError(
                "objective outcome requires revealing its observation window first"
            )
        if through < int(row["decision_index"]):
            raise ValueError("outcome cannot precede the decision bar")
        if (
            not bool(data.get("censored", False))
            and through < int(row["decision_index"]) + horizon
        ):
            raise FutureDataError("uncensored outcome must cover its complete horizon")
        oid = uuid.uuid4().hex
        self.db.execute(
            "INSERT INTO objective_outcomes VALUES (?,?,?,?,?,?,?)",
            (
                oid,
                session_id,
                horizon,
                canonical(data),
                through,
                data.get("source", "market"),
                utc_now(),
            ),
        )
        self._audit(
            session_id,
            "objective_outcome_recorded",
            {"outcome_id": oid, "horizon_bars": horizon, "observed_through": through},
            actor,
        )
        self.db.commit()
        return oid

    def compare(
        self,
        left_session: str,
        right_session: str,
        winner: str,
        *,
        confidence: float | None = None,
        reason: str | None = None,
        actor: str = "user",
    ) -> str:
        self._session(left_session)
        self._session(right_session)
        if winner not in {"left", "right", "tie", "unknown"}:
            raise ValueError("invalid preference winner")
        pid = uuid.uuid4().hex
        self.db.execute(
            "INSERT INTO preferences VALUES (?,?,?,?,?,?,?,?)",
            (
                pid,
                left_session,
                right_session,
                winner,
                confidence,
                reason,
                utc_now(),
                actor,
            ),
        )
        self._audit(
            left_session,
            "preference_recorded",
            {"preference_id": pid, "right_session": right_session, "winner": winner},
            actor,
        )
        self.db.commit()
        return pid

    def export(self, directory: str | Path) -> Path:
        target = Path(directory)
        target.mkdir(parents=True, exist_ok=True)
        for table in (
            "sessions",
            "human_labels",
            "objective_outcomes",
            "preferences",
            "audit_log",
        ):
            rows = [dict(r) for r in self.db.execute(f"SELECT * FROM {table}")]
            (target / f"{table}.jsonl").write_text(
                "".join(canonical(r) + "\n" for r in rows), encoding="utf-8"
            )
        manifest = {
            "schema_version": SCHEMA_VERSION,
            "tables": [
                "sessions",
                "human_labels",
                "objective_outcomes",
                "preferences",
                "audit_log",
            ],
            "exported_at": utc_now(),
        }
        (target / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        return target
