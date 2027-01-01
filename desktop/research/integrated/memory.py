"""Point-in-time Agent memory primitives.

The memory layer is append-only and deliberately independent from the news
collection pipeline.  Existing ``agent_snap``, ``agent_note`` and
``agent_report`` tables remain the compatibility surface.  Every read accepts
an ``as_of`` timestamp so replay code cannot observe data that was unavailable
at the simulated time.
"""
from __future__ import annotations

import dataclasses
import datetime as dt
import hashlib
import json
import re
import sqlite3
from typing import Any, Iterable, Mapping

try:  # module is imported both as a package and as a loose script
    from common import encode, now, stamp
except ImportError:  # pragma: no cover
    from .common import encode, now, stamp
try:
    from memory_security import sanitize_for_storage, sanitize_for_context
except ImportError:  # pragma: no cover
    from .memory_security import sanitize_for_storage, sanitize_for_context


_SCHEMA_VERSION = 1
_EPISODE_STATUSES = frozenset({"active", "expired", "settled", "superseded", "cancelled"})


@dataclasses.dataclass(frozen=True)
class MemoryFact:
    id: int
    entity_type: str
    entity_key: str
    fact_type: str
    value: Any
    valid_from: str | None
    valid_to: str | None
    available_at: str
    observed_at: str | None
    source: str
    source_ref: str | None
    content_hash: str
    confidence: float
    revision_of: int | None = None


@dataclasses.dataclass(frozen=True)
class MemoryState:
    id: int
    entity_type: str
    entity_key: str
    state_type: str
    value: Any
    as_of: str
    available_at: str
    source: str
    confidence: float


@dataclasses.dataclass(frozen=True)
class MemoryEpisode:
    id: int
    entity_key: str
    episode_type: str
    body: Any
    status: str
    created_at: str
    available_at: str
    expires_at: str | None
    outcome: Any | None


@dataclasses.dataclass(frozen=True)
class AgentContext:
    """Serializable context assembled for one Agent decision."""

    symbol: str
    as_of: str
    facts: tuple[dict[str, Any], ...] = ()
    states: tuple[dict[str, Any], ...] = ()
    episodes: tuple[dict[str, Any], ...] = ()
    links: tuple[dict[str, Any], ...] = ()
    snapshot: dict[str, Any] | None = None
    note: dict[str, Any] | None = None
    report: dict[str, Any] | None = None

    def as_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)


def _utc(value: str | None) -> str | None:
    if value is None or value == "":
        return None
    try:
        return stamp(value)
    except (TypeError, ValueError):
        raise ValueError(f"无效时间戳: {value}") from None


def _required_text(value: str, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} 不能为空")
    value = value.strip()
    if len(value) > 300:
        raise ValueError(f"{name} 过长")
    return value


def _confidence(value: float) -> float:
    try:
        out = float(value)
    except (TypeError, ValueError):
        raise ValueError("confidence 必须是数字") from None
    if not 0 <= out <= 1:
        raise ValueError("confidence 必须位于 0 到 1")
    return out


def _hash_fact(payload: Mapping[str, Any]) -> str:
    return hashlib.sha256(encode(dict(payload)).encode("utf-8")).hexdigest()


def setup(store_or_db: Any) -> None:
    """Create memory tables on an existing ``Store`` or sqlite connection."""
    db = getattr(store_or_db, "db", store_or_db)
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS memory_schema_meta(
          key TEXT PRIMARY KEY, value TEXT NOT NULL
        );
        INSERT OR IGNORE INTO memory_schema_meta(key,value)
          VALUES ('version','1');
        CREATE TABLE IF NOT EXISTS memory_fact(
          id INTEGER PRIMARY KEY,
          entity_type TEXT NOT NULL,
          entity_key TEXT NOT NULL,
          fact_type TEXT NOT NULL,
          value TEXT NOT NULL,
          valid_from TEXT,
          valid_to TEXT,
          available_at TEXT NOT NULL,
          observed_at TEXT,
          source TEXT NOT NULL,
          source_ref TEXT,
          content_hash TEXT NOT NULL UNIQUE,
          confidence REAL NOT NULL CHECK(confidence >= 0 AND confidence <= 1),
          revision_of INTEGER REFERENCES memory_fact(id),
          created_at TEXT NOT NULL,
          CHECK(valid_to IS NULL OR valid_from IS NULL OR valid_to > valid_from)
        );
        CREATE INDEX IF NOT EXISTS memory_fact_entity_time
          ON memory_fact(entity_type,entity_key,fact_type,available_at DESC,id DESC);
        CREATE INDEX IF NOT EXISTS memory_fact_origin ON memory_fact(source,source_ref);
        CREATE INDEX IF NOT EXISTS memory_fact_pit
          ON memory_fact(entity_type,entity_key,available_at,valid_from);
        CREATE INDEX IF NOT EXISTS memory_fact_query
          ON memory_fact(entity_type,entity_key,fact_type,available_at DESC,valid_from,valid_to,id DESC);
        CREATE TABLE IF NOT EXISTS memory_state(
          id INTEGER PRIMARY KEY,
          entity_type TEXT NOT NULL,
          entity_key TEXT NOT NULL,
          state_type TEXT NOT NULL,
          value TEXT NOT NULL,
          as_of TEXT NOT NULL,
          available_at TEXT NOT NULL,
          source TEXT NOT NULL,
          confidence REAL NOT NULL CHECK(confidence >= 0 AND confidence <= 1),
          content_hash TEXT NOT NULL UNIQUE,
          created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS memory_state_pit
          ON memory_state(entity_type,entity_key,state_type,available_at DESC,id DESC);
        CREATE TABLE IF NOT EXISTS memory_episode(
          id INTEGER PRIMARY KEY,
          entity_key TEXT NOT NULL,
          episode_type TEXT NOT NULL,
          body TEXT NOT NULL,
          status TEXT NOT NULL DEFAULT 'active',
          created_at TEXT NOT NULL,
          available_at TEXT NOT NULL,
          expires_at TEXT,
          outcome TEXT,
          invalid_when TEXT,
          closed_at TEXT,
          closed_reason TEXT,
          source TEXT NOT NULL DEFAULT 'agent',
          content_hash TEXT NOT NULL UNIQUE
        );
        CREATE INDEX IF NOT EXISTS memory_episode_pit
          ON memory_episode(entity_key,available_at DESC,id DESC);
        CREATE TABLE IF NOT EXISTS memory_link(
          id INTEGER PRIMARY KEY,
          src_type TEXT NOT NULL,
          src_key TEXT NOT NULL,
          relation TEXT NOT NULL,
          dst_type TEXT NOT NULL,
          dst_key TEXT NOT NULL,
          valid_from TEXT,
          valid_to TEXT,
          available_at TEXT NOT NULL,
          confidence REAL NOT NULL CHECK(confidence >= 0 AND confidence <= 1),
          source TEXT NOT NULL,
          content_hash TEXT NOT NULL UNIQUE,
          created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS memory_link_src
          ON memory_link(src_type,src_key,relation,available_at DESC);
        CREATE INDEX IF NOT EXISTS memory_link_dst
          ON memory_link(dst_type,dst_key,relation,available_at DESC);
        """
    )
    # Existing research stores may predate lifecycle columns.  Additive
    # migration keeps those databases readable without rewriting episodes.
    columns = {r[1] for r in db.execute("PRAGMA table_info(memory_episode)")}
    for name, sql_type in (("invalid_when", "TEXT"), ("closed_at", "TEXT"), ("closed_reason", "TEXT")):
        if name not in columns:
            db.execute(f"ALTER TABLE memory_episode ADD COLUMN {name} {sql_type}")
    # FTS5 is available in the supported SQLite builds.  Keep a graceful
    # fallback flag so a stripped SQLite can still use structured retrieval.
    try:
        db.execute(
            """CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts USING fts5(
                 entity_key, fact_type, text, source, fact_id UNINDEXED,
                 tokenize='unicode61'
            )"""
        )
        db.execute(
            "INSERT OR IGNORE INTO memory_schema_meta(key,value) VALUES('fts5','1')"
        )
    except sqlite3.OperationalError:
        db.execute(
            "INSERT OR REPLACE INTO memory_schema_meta(key,value) VALUES('fts5','0')"
        )
    # ``executescript`` leaves the metadata INSERT open under sqlite's default
    # isolation level.  Finish that bootstrap transaction so callers do not
    # inherit a surprising ``in_transaction`` state.
    db.commit()


def _db(store_or_db: Any) -> sqlite3.Connection:
    db = getattr(store_or_db, "db", store_or_db)
    # Avoid re-running schema DDL inside an active caller transaction.  The
    # Agent setup path creates the schema once, while writes can safely reuse
    # the connection without committing an outer transaction.
    ready = db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='memory_fact'"
    ).fetchone()
    if not ready:
        setup(db)
    return db


def _write(db: sqlite3.Connection, callback):
    """Run one write atomically without committing a caller's transaction."""
    own = not db.in_transaction
    if own:
        db.execute("BEGIN")
    try:
        result = callback()
    except Exception:
        if own:
            db.rollback()
        raise
    else:
        if own:
            db.commit()
        return result


def add_fact(
    store_or_db: Any,
    *,
    entity_type: str,
    entity_key: str,
    fact_type: str,
    value: Any,
    available_at: str,
    source: str,
    valid_from: str | None = None,
    valid_to: str | None = None,
    observed_at: str | None = None,
    source_ref: str | None = None,
    confidence: float = 1.0,
    revision_of: int | None = None,
) -> int:
    """Insert an immutable fact and return its id.

    Re-ingesting the same canonical value is idempotent.  A revised value is a
    new row and may point to the replaced row through ``revision_of``.
    """
    db = _db(store_or_db)
    entity_type = _required_text(entity_type, "entity_type")
    entity_key = _required_text(entity_key, "entity_key")
    fact_type = _required_text(fact_type, "fact_type")
    source = _required_text(source, "source")
    available = _utc(available_at)
    if not available:
        raise ValueError("available_at 不能为空")
    valid_from = _utc(valid_from)
    valid_to = _utc(valid_to)
    observed_at = _utc(observed_at)
    if valid_to and valid_from and valid_to <= valid_from:
        raise ValueError("valid_to 必须晚于 valid_from")
    confidence = _confidence(confidence)
    # Facts can contain article text or model output.  Sanitize before hashing
    # and indexing so credentials never persist through any memory path.
    value = sanitize_for_storage(value)
    value_json = encode(value)
    content_hash = _hash_fact(
        {
            "entity_type": entity_type,
            "entity_key": entity_key,
            "fact_type": fact_type,
            "value": sanitize_for_storage(value),
            "valid_from": valid_from,
            "valid_to": valid_to,
            "available_at": available,
            "observed_at": observed_at,
            "source": source,
            "source_ref": source_ref,
        }
    )
    row = db.execute(
        "SELECT id FROM memory_fact WHERE content_hash=?", (content_hash,)
    ).fetchone()
    if row:
        return int(row[0])
    def insert():
        cur = db.execute(
            """INSERT INTO memory_fact
            (entity_type,entity_key,fact_type,value,valid_from,valid_to,
             available_at,observed_at,source,source_ref,content_hash,
             confidence,revision_of,created_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                entity_type,
                entity_key,
                fact_type,
                value_json,
                valid_from,
                valid_to,
                available,
                observed_at,
                source,
                source_ref,
                content_hash,
                confidence,
                revision_of,
                now(),
            ),
        )
        fact_id = int(cur.lastrowid)
        try:
            text = _fts_text(value)
            db.execute(
                "INSERT INTO memory_fts(entity_key,fact_type,text,source,fact_id) VALUES(?,?,?,?,?)",
                (entity_key, fact_type, text, source, fact_id),
            )
        except sqlite3.OperationalError:
            pass
        return fact_id
    return _write(db, insert)


def add_facts(store_or_db: Any, rows: Iterable[Mapping[str, Any]]) -> list[int]:
    """Insert many facts in one transaction.

    Each mapping uses the same keyword names as :func:`add_fact`.  Existing
    rows remain idempotent.  Validation and FTS updates happen through the
    canonical single-row path, while one outer transaction avoids per-row
    commit/fsync overhead during news or SEC backfills.
    """
    db = _db(store_or_db)
    batch = list(rows)
    if not batch:
        return []

    def insert_all() -> list[int]:
        return [add_fact(db, **dict(row)) for row in batch]

    return _write(db, insert_all)


def _fts_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _fact_dict(row: sqlite3.Row | tuple[Any, ...]) -> dict[str, Any]:
    keys = [
        "id",
        "entity_type",
        "entity_key",
        "fact_type",
        "value",
        "valid_from",
        "valid_to",
        "available_at",
        "observed_at",
        "source",
        "source_ref",
        "content_hash",
        "confidence",
        "revision_of",
        "created_at",
    ]
    data = dict(zip(keys, row))
    data["value"] = json.loads(data["value"])
    return data


def facts(
    store_or_db: Any,
    *,
    entity_type: str,
    entity_key: str,
    as_of: str | None = None,
    fact_type: str | None = None,
    limit: int = 200,
) -> list[dict[str, Any]]:
    """Return latest visible revision for each fact type and valid period."""
    db = _db(store_or_db)
    cutoff = _utc(as_of) or now()
    args: list[Any] = [entity_type, entity_key, cutoff, cutoff]
    where = "entity_type=? AND entity_key=? AND available_at<=? AND (valid_from IS NULL OR valid_from<=?) AND (valid_to IS NULL OR valid_to>?)"
    # The second cutoff parameter applies to the valid-time upper bound.
    args.insert(4, cutoff)
    if fact_type:
        where += " AND fact_type=?"
        args.append(fact_type)
    args.append(max(1, min(int(limit), 5000)))
    rows = db.execute(
        f"""SELECT * FROM (
          SELECT f.*, row_number() OVER (
            -- Facts without a valid period are independent observations.  A
            -- revision chain always carries valid_from, so only those rows
            -- collapse to the latest available revision.
            PARTITION BY fact_type,
              CASE WHEN valid_from IS NULL THEN printf('id:%d',id) ELSE valid_from END,
              CASE WHEN fact_type='news_event' THEN source_ref END
            ORDER BY available_at DESC,id DESC) rn
          FROM memory_fact f WHERE {where}
        ) WHERE rn=1 ORDER BY available_at DESC,id DESC LIMIT ?""",
        args,
    ).fetchall()
    return [_fact_dict(r[:-1]) for r in rows]  # hide rn


def search(
    store_or_db: Any,
    query: str,
    *,
    as_of: str | None = None,
    entity_type: str | None = None,
    entity_key: str | None = None,
    fact_type: str | None = None,
    limit: int = 20,
) -> list[dict[str, Any]]:
    """Search fact text with FTS5 and enforce point-in-time visibility.

    FTS5's ``bm25`` score is lower for a better match.  Results first collapse
    revisions of the same fact period, then sort by relevance and confidence.
    Query operators are escaped so user text cannot alter the MATCH expression.
    """
    db = _db(store_or_db)
    query = str(query or "").strip()
    if not query:
        return []
    cutoff = _utc(as_of) or now()
    args: list[Any] = [cutoff, cutoff, cutoff]
    where = "f.available_at<=? AND (f.valid_from IS NULL OR f.valid_from<=?) AND (f.valid_to IS NULL OR f.valid_to>?)"
    if entity_type:
        where += " AND f.entity_type=?"
        args.append(entity_type)
    if entity_key:
        where += " AND f.entity_key=?"
        args.append(entity_key)
    if fact_type:
        where += " AND f.fact_type=?"
        args.append(fact_type)
    terms = re.findall(r"\w+", query)[:12]
    if not terms:
        return []
    # Select the revision *before* matching. An obsolete fact must not
    # reappear when only its old text contains the search term.
    latest = f"""WITH visible AS (
        SELECT f.id, row_number() OVER (
          PARTITION BY f.entity_type,f.entity_key,f.fact_type,
            CASE WHEN f.valid_from IS NULL THEN printf('id:%d',f.id) ELSE f.valid_from END,
            CASE WHEN f.fact_type='news_event' THEN f.source_ref END
          ORDER BY f.available_at DESC,f.id DESC) AS rn
        FROM memory_fact f WHERE {where}
    ) """
    bound = max(1, min(int(limit), 200))
    fts = db.execute("SELECT 1 FROM sqlite_master WHERE name='memory_fts'").fetchone()
    # unicode61 indexes entire runs of Chinese characters. Substrings in
    # Chinese notes need a literal match even on FTS-enabled SQLite builds.
    if fts and query.isascii():
        match = ' AND '.join(f'"{term}"' for term in terms)
        rows = db.execute(latest + """
            SELECT f.* FROM memory_fts JOIN memory_fact f ON f.id=memory_fts.fact_id
            JOIN visible v ON v.id=f.id AND v.rn=1 WHERE memory_fts MATCH ?
            ORDER BY bm25(memory_fts), f.confidence DESC,f.available_at DESC,f.id DESC
            LIMIT ?""", [*args, match, bound]).fetchall()
    else:
        predicates = " AND ".join("instr(lower(f.value),lower(?))>0" for _ in terms)
        rows = db.execute(latest + f"""
            SELECT f.* FROM memory_fact f JOIN visible v ON v.id=f.id AND v.rn=1
            WHERE {predicates} ORDER BY f.available_at DESC,f.id DESC LIMIT ?""",
            [*args, *terms, bound]).fetchall()
    return [_fact_dict(r) for r in rows]


def add_state(
    store_or_db: Any,
    *,
    entity_type: str,
    entity_key: str,
    state_type: str,
    value: Any,
    as_of: str,
    available_at: str,
    source: str,
    confidence: float = 1.0,
) -> int:
    db = _db(store_or_db)
    payload = {
        "entity_type": _required_text(entity_type, "entity_type"),
        "entity_key": _required_text(entity_key, "entity_key"),
        "state_type": _required_text(state_type, "state_type"),
        "value": sanitize_for_storage(value),
        "as_of": _utc(as_of),
        "available_at": _utc(available_at),
        "source": _required_text(source, "source"),
        "confidence": _confidence(confidence),
    }
    if not payload["as_of"] or not payload["available_at"]:
        raise ValueError("state 时间不能为空")
    content_hash = _hash_fact(payload)
    row = db.execute(
        "SELECT id FROM memory_state WHERE content_hash=?", (content_hash,)
    ).fetchone()
    if row:
        return int(row[0])
    def insert():
        cur = db.execute(
            """INSERT INTO memory_state(entity_type,entity_key,state_type,value,
               as_of,available_at,source,confidence,content_hash,created_at)
               VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (
                payload["entity_type"],
                payload["entity_key"],
                payload["state_type"],
                encode(payload["value"]),
                payload["as_of"],
                payload["available_at"],
                payload["source"],
                payload["confidence"],
                content_hash,
                now(),
            ),
        )
        return int(cur.lastrowid)
    return _write(db, insert)


def states(
    store_or_db: Any,
    *,
    entity_type: str,
    entity_key: str,
    as_of: str | None = None,
    state_type: str | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    db = _db(store_or_db)
    cutoff = _utc(as_of) or now()
    args: list[Any] = [entity_type, entity_key, cutoff, cutoff]
    where = "entity_type=? AND entity_key=? AND available_at<=? AND as_of<=?"
    if state_type:
        where += " AND state_type=?"
        args.append(state_type)
    args.append(max(1, min(int(limit), 1000)))
    rows = db.execute(
        f"""SELECT * FROM (
            SELECT s.*, row_number() OVER (PARTITION BY state_type,as_of
              ORDER BY available_at DESC,id DESC) rn
            FROM memory_state s WHERE {where}
          ) WHERE rn=1 ORDER BY as_of DESC,id DESC LIMIT ?""",
        args,
    ).fetchall()
    out = []
    for row in rows:
        d = dict(row)
        d["value"] = json.loads(d["value"])
        out.append(d)
    return out


def add_episode(
    store_or_db: Any,
    *,
    entity_key: str,
    episode_type: str,
    body: Any,
    available_at: str,
    status: str = "active",
    expires_at: str | None = None,
    invalid_when: Any | None = None,
    source: str = "agent",
) -> int:
    db = _db(store_or_db)
    entity_key = _required_text(entity_key, "entity_key")
    episode_type = _required_text(episode_type, "episode_type")
    status = _required_text(status, "status").lower()
    if status not in _EPISODE_STATUSES:
        raise ValueError("无效观点状态")
    available = _utc(available_at)
    if not available:
        raise ValueError("available_at 不能为空")
    expires = _utc(expires_at)
    payload = {
        "entity_key": entity_key,
        "episode_type": episode_type,
        "body": sanitize_for_storage(body),
        "available_at": available,
        "status": status,
        "expires_at": expires,
        "invalid_when": invalid_when,
        "source": source,
    }
    content_hash = _hash_fact(payload)
    row = db.execute(
        "SELECT id FROM memory_episode WHERE content_hash=?", (content_hash,)
    ).fetchone()
    if row:
        return int(row[0])
    def insert():
        cur = db.execute(
            """INSERT INTO memory_episode(entity_key,episode_type,body,status,
               created_at,available_at,expires_at,invalid_when,source,content_hash)
               VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (
                entity_key,
                episode_type,
                encode(payload["body"]),
                status,
                now(),
                available,
                expires,
                encode(invalid_when) if invalid_when is not None else None,
                source,
                content_hash,
            ),
        )
        return int(cur.lastrowid)
    return _write(db, insert)


def update_episode_outcome(store_or_db: Any, episode_id: int, outcome: Any, *, status: str = "settled", closed_reason: str | None = None, closed_at: str | None = None) -> None:
    db = _db(store_or_db)
    status = _required_text(status, "status").lower()
    if status not in _EPISODE_STATUSES or status == "active":
        raise ValueError("结案状态必须为 expired、settled、superseded 或 cancelled")
    closed = _utc(closed_at) or now()
    def update():
        db.execute(
            "UPDATE memory_episode SET outcome=?,status=?,closed_at=?,closed_reason=? WHERE id=?",
            (encode(sanitize_for_storage(outcome)), status, closed, closed_reason, int(episode_id)),
        )
    _write(db, update)


def expire_episodes(store_or_db: Any, at: str | None = None) -> int:
    """Close active episodes whose explicit expiry has passed at ``at``."""
    db = _db(store_or_db)
    cutoff = _utc(at) or now()
    closed = now()
    def update():
        cur = db.execute(
            """UPDATE memory_episode SET status='expired',closed_at=?,closed_reason='expires_at'
               WHERE status='active' AND expires_at IS NOT NULL AND expires_at<=?""",
            (closed, cutoff),
        )
        return int(cur.rowcount)
    return _write(db, update)


def invalidate_episode(store_or_db: Any, episode_id: int, *, at: str | None = None, reason: str = "invalidated", outcome: Any | None = None) -> None:
    """Explicitly invalidate an active viewpoint while retaining its history."""
    reason = _required_text(reason, "reason")
    update_episode_outcome(store_or_db, episode_id, outcome, status="expired", closed_reason=reason, closed_at=at)


def settle_episode(store_or_db: Any, episode_id: int, outcome: Any, *, at: str | None = None, reason: str = "settled") -> None:
    """Mark a viewpoint as settled with an immutable outcome payload."""
    update_episode_outcome(store_or_db, episode_id, outcome, status="settled", closed_reason=reason, closed_at=at)


def episodes(
    store_or_db: Any,
    *,
    entity_key: str,
    as_of: str | None = None,
    episode_type: str | None = None,
    limit: int = 100,
    include_closed: bool = False,
) -> list[dict[str, Any]]:
    db = _db(store_or_db)
    cutoff = _utc(as_of) or now()
    args: list[Any] = [entity_key, cutoff]
    where = "entity_key=? AND available_at<=?"
    if not include_closed:
        where += " AND (expires_at IS NULL OR expires_at>=?)"
        args.append(cutoff)
    if episode_type:
        where += " AND episode_type=?"
        args.append(episode_type)
    args.append(max(1, min(int(limit), 1000)))
    rows = db.execute(
        f"SELECT * FROM memory_episode WHERE {where} ORDER BY available_at DESC,id DESC LIMIT ?",
        args,
    ).fetchall()
    out = []
    for row in rows:
        d = dict(row)
        d["body"] = json.loads(d["body"])
        d["outcome"] = json.loads(d["outcome"]) if d["outcome"] else None
        d["invalid_when"] = json.loads(d["invalid_when"]) if d.get("invalid_when") else None
        out.append(d)
    return out


def add_link(
    store_or_db: Any,
    *,
    src_type: str,
    src_key: str,
    relation: str,
    dst_type: str,
    dst_key: str,
    available_at: str,
    source: str,
    valid_from: str | None = None,
    valid_to: str | None = None,
    confidence: float = 1.0,
) -> int:
    db = _db(store_or_db)
    payload = {
        "src_type": _required_text(src_type, "src_type"),
        "src_key": _required_text(src_key, "src_key"),
        "relation": _required_text(relation, "relation"),
        "dst_type": _required_text(dst_type, "dst_type"),
        "dst_key": _required_text(dst_key, "dst_key"),
        "available_at": _utc(available_at),
        "source": _required_text(source, "source"),
        "valid_from": _utc(valid_from),
        "valid_to": _utc(valid_to),
        "confidence": _confidence(confidence),
    }
    if not payload["available_at"]:
        raise ValueError("available_at 不能为空")
    if payload["valid_from"] and payload["valid_to"] and payload["valid_to"] <= payload["valid_from"]:
        raise ValueError("valid_to 必须晚于 valid_from")
    h = _hash_fact(payload)
    row = db.execute("SELECT id FROM memory_link WHERE content_hash=?", (h,)).fetchone()
    if row:
        return int(row[0])
    def insert():
        cur = db.execute(
            """INSERT INTO memory_link(src_type,src_key,relation,dst_type,dst_key,
               valid_from,valid_to,available_at,confidence,source,content_hash,created_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                payload["src_type"], payload["src_key"], payload["relation"],
                payload["dst_type"], payload["dst_key"], payload["valid_from"],
                payload["valid_to"], payload["available_at"], payload["confidence"],
                payload["source"], h, now(),
            ),
        )
        return int(cur.lastrowid)
    return _write(db, insert)


def links(store_or_db: Any, *, entity_key: str, as_of: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
    db = _db(store_or_db)
    cutoff = _utc(as_of) or now()
    rows = db.execute(
        """SELECT * FROM memory_link
           WHERE (src_key=? OR dst_key=?) AND available_at<=?
             AND (valid_from IS NULL OR valid_from<=?)
             AND (valid_to IS NULL OR valid_to>?)
           ORDER BY available_at DESC,id DESC LIMIT ?""",
        (entity_key, entity_key, cutoff, cutoff, cutoff, max(1, min(int(limit), 1000))),
    ).fetchall()
    return [dict(r) for r in rows]


def context(store_or_db: Any, symbol: str, as_of: str | None = None, *, limit: int = 100) -> AgentContext:
    """Assemble a deterministic AgentContext from memory and legacy tables."""
    db = _db(store_or_db)
    cutoff = _utc(as_of) or now()
    symbol = _required_text(symbol, "symbol")
    fact_rows = facts(db, entity_type="symbol", entity_key=symbol, as_of=cutoff, limit=limit)
    state_rows = states(db, entity_type="symbol", entity_key=symbol, as_of=cutoff, limit=limit)
    episode_rows = episodes(db, entity_key=symbol, as_of=cutoff, limit=limit)
    link_rows = links(db, entity_key=symbol, as_of=cutoff, limit=limit)
    snap = note = report = None
    # Compatibility reads are guarded because callers may use the memory module
    # before the older Agent tables have been created.
    try:
        row = db.execute(
            "SELECT id,at,body FROM agent_snap WHERE symbol=? AND at<=? ORDER BY at DESC,id DESC LIMIT 1",
            (symbol, cutoff),
        ).fetchone()
        if row:
            snap = {"id": row[0], "at": row[1], **json.loads(row[2])}
        row = db.execute(
            "SELECT at,body FROM agent_note WHERE symbol=? AND at<=? ORDER BY at DESC,id DESC LIMIT 1",
            (symbol, cutoff),
        ).fetchone()
        if row:
            note = {"at": row[0], "text": row[1]}
        if snap:
            row = db.execute(
                "SELECT at,model,body FROM agent_report WHERE snap=? AND at<=?",
                (snap["id"], cutoff),
            ).fetchone()
            if row:
                report = {"at": row[0], "model": row[1], **json.loads(row[2])}
    except sqlite3.OperationalError:
        pass
    return AgentContext(
        symbol=symbol,
        as_of=cutoff,
        facts=tuple(fact_rows),
        states=tuple(state_rows),
        episodes=tuple(episode_rows),
        links=tuple(link_rows),
        snapshot=snap,
        note=note,
        report=report,
    )


def migrate_legacy(store_or_db: Any, *, limit: int = 10000) -> int:
    """Idempotently expose legacy Agent tables through the memory layer.

    Snapshots and notes become immutable facts.  Reports become episodes so
    the opinion lifecycle APIs can expire or settle them without changing the
    original ``agent_report`` row.  The migration is safe to run at every
    startup and tolerates databases that do not yet have the legacy tables.
    """
    db = _db(store_or_db)
    inserted = 0
    try:
        rows = db.execute(
            """SELECT id,symbol,at,body FROM agent_snap a
               WHERE NOT EXISTS (SELECT 1 FROM memory_fact f
                  WHERE f.source='agent_snap' AND f.source_ref=CAST(a.id AS TEXT))
               ORDER BY a.id LIMIT ?""", (limit,)
        ).fetchall()
        for row in rows:
            add_fact(
                db,
                entity_type="symbol",
                entity_key=row[1],
                fact_type="agent_snapshot",
                value=json.loads(row[3]),
                available_at=row[2],
                observed_at=row[2],
                source="agent_snap",
                source_ref=str(row[0]),
            )
            inserted += 1
        rows = db.execute(
            """SELECT id,symbol,at,body FROM agent_note a
               WHERE NOT EXISTS (SELECT 1 FROM memory_fact f
                  WHERE f.source='agent_note' AND f.source_ref=CAST(a.id AS TEXT))
               ORDER BY a.id LIMIT ?""", (limit,)
        ).fetchall()
        for row in rows:
            add_fact(
                db,
                entity_type="symbol",
                entity_key=row[1],
                fact_type="agent_note",
                value={"text": row[3]},
                available_at=row[2],
                observed_at=row[2],
                source="agent_note",
                source_ref=str(row[0]),
            )
            inserted += 1
        # Reports reference a snapshot rather than a symbol directly.  Join
        # through the snapshot to preserve the original entity and PIT cut.
        rows = db.execute(
            """SELECT r.snap,r.at,r.model,r.body,s.symbol,s.at AS snapshot_at
               FROM agent_report r JOIN agent_snap s ON s.id=r.snap
               ORDER BY r.snap LIMIT ?""",
            (limit,),
        ).fetchall()
        for row in rows:
            try:
                body = json.loads(row[3])
            except (TypeError, ValueError):
                body = {"text": str(row[3])}
            body = dict(body) if isinstance(body, dict) else {"value": body}
            body.setdefault("snapshot_id", int(row[0]))
            body.setdefault("model", row[2])
            before = db.execute(
                """SELECT id FROM memory_episode
                   WHERE entity_key=? AND episode_type='agent_report'
                     AND source='agent_report'
                     AND json_extract(body,'$.snapshot_id')=?""",
                (row[4], int(row[0])),
            ).fetchone()
            if before:
                continue
            available = row[1] or row[5]
            if not available:
                continue
            add_episode(
                db,
                entity_key=row[4],
                episode_type="agent_report",
                body=body,
                available_at=available,
                source="agent_report",
            )
            inserted += 1
    except sqlite3.OperationalError:
        return inserted
    return inserted
