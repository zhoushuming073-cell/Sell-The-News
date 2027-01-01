"""Durable event storage for the public news intelligence pipeline.

The store is deliberately SQLite based so the desktop bundle has no service
dependency.  It keeps the original wire payload, the first discovery instant,
and a searchable normalized projection.  FTS5 is used when available and a
bounded LIKE query is used on SQLite builds without FTS5.
"""
from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .content import canonical_url, deduplicate
from .contracts import NewsEvent


def _utc(value: datetime | str | None) -> str:
    if value is None:
        value = datetime.now(UTC)
    if isinstance(value, datetime):
        dt = value
    else:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _tokens(value: str | None) -> set[str]:
    return {x for x in re.findall(r"[\w$.-]{2,}", (value or "").casefold())}


def _similarity(left: str, right: str) -> float:
    a, b = _tokens(left), _tokens(right)
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


class NewsStore:
    """Append-safe SQLite store with first-seen and checkpoint semantics."""

    def __init__(self, path: str | Path | sqlite3.Connection):
        self._owns = not isinstance(path, sqlite3.Connection)
        if self._owns:
            p = Path(path)
            if p.suffix != ".sqlite":
                p.mkdir(parents=True, exist_ok=True)
                p = p / "news_intel.sqlite"
            else:
                p.parent.mkdir(parents=True, exist_ok=True)
            self.db = sqlite3.connect(p, timeout=20)
        else:
            self.db = path
        self.db.row_factory = sqlite3.Row
        self.fts = False
        self.setup()

    def setup(self) -> None:
        self.db.executescript(
            """
            PRAGMA journal_mode=WAL;
            PRAGMA busy_timeout=20000;
            CREATE TABLE IF NOT EXISTS news_intel_event(
              event_id TEXT PRIMARY KEY,
              canonical_url TEXT,
              headline TEXT NOT NULL,
              source TEXT NOT NULL,
              published_at TEXT NOT NULL,
              first_seen_at TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              summary TEXT,
              content TEXT,
              symbols TEXT NOT NULL,
              score REAL NOT NULL,
              confidence REAL NOT NULL,
              metadata TEXT NOT NULL,
              raw_payload TEXT NOT NULL
            );
            CREATE UNIQUE INDEX IF NOT EXISTS news_intel_url
              ON news_intel_event(canonical_url) WHERE canonical_url IS NOT NULL AND canonical_url <> '';
            CREATE INDEX IF NOT EXISTS news_intel_time
              ON news_intel_event(published_at DESC, first_seen_at DESC);
            CREATE INDEX IF NOT EXISTS news_intel_symbol
              ON news_intel_event(symbols);
            CREATE TABLE IF NOT EXISTS news_intel_alias(
              alias TEXT PRIMARY KEY,
              event_id TEXT NOT NULL REFERENCES news_intel_event(event_id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS news_intel_checkpoint(
              source TEXT PRIMARY KEY,
              cursor TEXT,
              etag TEXT,
              last_modified TEXT,
              updated_at TEXT NOT NULL
            );
            """
        )
        try:
            self.db.execute(
                """CREATE VIRTUAL TABLE IF NOT EXISTS news_intel_fts USING fts5(
                   event_id UNINDEXED, headline, summary, content, source,
                   tokenize='unicode61 remove_diacritics 2'
                )"""
            )
            self.fts = True
        except sqlite3.OperationalError:
            self.fts = False
        self.db.commit()

    def close(self) -> None:
        if self._owns:
            self.db.close()

    def _find_near(self, event: NewsEvent) -> str | None:
        # A short form title (e.g. "4") can occur many times on the same day.
        if event.metadata.get("accession"):
            return None
        # Limit the comparison to the recent source window.  This avoids an
        # expensive all-history scan and prevents old recurring headlines from
        # collapsing into one record.
        rows = self.db.execute(
            """SELECT event_id,headline,content FROM news_intel_event
               WHERE published_at BETWEEN datetime(?, '-3 days') AND datetime(?, '+3 days')
               ORDER BY published_at DESC LIMIT 500""",
            (_utc(event.published_at), _utc(event.published_at)),
        )
        body = event.content or event.summary or ""
        for row in rows:
            if _similarity(event.headline, row["headline"]) >= 0.88:
                return row["event_id"]
            if body and row["content"] and _similarity(body[:2000], row["content"][:2000]) >= 0.93:
                return row["event_id"]
        return None

    def upsert(self, events: Iterable[NewsEvent | Mapping[str, Any]], *, now: datetime | str | None = None) -> list[str]:
        """Insert events and return canonical IDs.

        Exact URL and stable event IDs are primary keys.  A conservative title
        or body similarity check catches syndicated copies while preserving the
        longer payload and earliest first-seen timestamp.
        """
        received = _utc(now)
        rows = [e if isinstance(e, NewsEvent) else NewsEvent.from_wire(e) for e in events]
        ids: list[str] = []
        with self.db:
            for event in deduplicate(rows):
                existing = self.db.execute(
                    "SELECT event_id,first_seen_at,content FROM news_intel_event WHERE event_id=? OR (canonical_url=? AND canonical_url<>'') LIMIT 1",
                    (event.event_id, canonical_url(event.source_url or "")),
                ).fetchone()
                target = existing["event_id"] if existing else self._find_near(event)
                first = existing["first_seen_at"] if existing else _utc(event.available_at)
                if target and target != event.event_id:
                    self.db.execute("INSERT OR REPLACE INTO news_intel_alias(alias,event_id) VALUES(?,?)", (event.event_id, target))
                target = target or event.event_id
                raw = json.dumps(event.to_wire(), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
                payload = (
                    target,
                    canonical_url(event.source_url or "") or None,
                    event.headline,
                    event.source,
                    _utc(event.published_at),
                    first,
                    received,
                    event.summary,
                    event.content,
                    json.dumps(list(event.symbols), ensure_ascii=False),
                    event.score,
                    event.confidence,
                    json.dumps(dict(event.metadata), ensure_ascii=False, sort_keys=True),
                    raw,
                )
                self.db.execute(
                    """INSERT INTO news_intel_event
                       (event_id,canonical_url,headline,source,published_at,first_seen_at,updated_at,summary,content,symbols,score,confidence,metadata,raw_payload)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                       ON CONFLICT(event_id) DO UPDATE SET
                         canonical_url=COALESCE(excluded.canonical_url,news_intel_event.canonical_url),
                         headline=excluded.headline, source=excluded.source,
                         published_at=MIN(news_intel_event.published_at,excluded.published_at),
                         first_seen_at=MIN(news_intel_event.first_seen_at,excluded.first_seen_at),
                         updated_at=excluded.updated_at,
                         summary=COALESCE(excluded.summary,news_intel_event.summary),
                         content=CASE WHEN length(COALESCE(excluded.content,'')) > length(COALESCE(news_intel_event.content,'')) THEN excluded.content ELSE news_intel_event.content END,
                         symbols=excluded.symbols, score=excluded.score, confidence=excluded.confidence,
                         metadata=excluded.metadata, raw_payload=excluded.raw_payload""",
                    payload,
                )
                if self.fts:
                    self.db.execute("DELETE FROM news_intel_fts WHERE event_id=?", (target,))
                    merged = self.db.execute(
                        "SELECT headline,summary,content,source FROM news_intel_event WHERE event_id=?",
                        (target,),
                    ).fetchone()
                    self.db.execute(
                        "INSERT INTO news_intel_fts(event_id,headline,summary,content,source) VALUES(?,?,?,?,?)",
                        (target, merged["headline"], merged["summary"] or "", merged["content"] or "", merged["source"]),
                    )
                ids.append(target)
        return ids

    def get(self, event_id: str) -> dict[str, Any] | None:
        row = self.db.execute("SELECT * FROM news_intel_event WHERE event_id=?", (event_id,)).fetchone()
        return self._row(row) if row else None

    def recent(self, *, symbol: str | None = None, limit: int = 100, as_of: datetime | str | None = None) -> list[dict[str, Any]]:
        where, args = ["1=1"], []
        if symbol:
            where.append("symbols LIKE ?"); args.append(f'%"{symbol.upper()}"%')
        if as_of:
            where.append("first_seen_at<=?"); args.append(_utc(as_of))
        args.append(max(1, min(1000, int(limit))))
        rows = self.db.execute(f"SELECT * FROM news_intel_event WHERE {' AND '.join(where)} ORDER BY published_at DESC,first_seen_at DESC LIMIT ?", args)
        return [self._row(row) for row in rows]

    def search(self, query: str, *, symbol: str | None = None, limit: int = 100, as_of: datetime | str | None = None) -> list[dict[str, Any]]:
        query = str(query or "").strip()
        if not query:
            return self.recent(symbol=symbol, limit=limit, as_of=as_of)
        args: list[Any] = []
        if self.fts:
            terms = " AND ".join(f'"{word}"' for word in re.findall(r"\w+", query)[:12])
            if terms:
                sql = "SELECT e.* FROM news_intel_fts f JOIN news_intel_event e ON e.event_id=f.event_id WHERE news_intel_fts MATCH ?"
                args.append(terms)
            else:
                return []
        else:
            needle = f"%{query}%"
            sql = "SELECT * FROM news_intel_event WHERE (headline LIKE ? OR summary LIKE ? OR content LIKE ? OR source LIKE ?)"
            args.extend([needle] * 4)
        if symbol:
            sql += " AND e.symbols LIKE ?" if self.fts else " AND symbols LIKE ?"
            args.append(f'%"{symbol.upper()}"%')
        if as_of:
            sql += " AND e.first_seen_at<=?" if self.fts else " AND first_seen_at<=?"
            args.append(_utc(as_of))
        sql += " ORDER BY e.published_at DESC LIMIT ?" if self.fts else " ORDER BY published_at DESC LIMIT ?"
        args.append(max(1, min(1000, int(limit))))
        return [self._row(row) for row in self.db.execute(sql, args)]

    def checkpoint(self, source: str) -> dict[str, Any] | None:
        row = self.db.execute("SELECT * FROM news_intel_checkpoint WHERE source=?", (source,)).fetchone()
        return dict(row) if row else None

    def save_checkpoint(self, source: str, *, cursor: str | None = None, etag: str | None = None, last_modified: str | None = None, now: datetime | str | None = None) -> None:
        with self.db:
            self.db.execute(
                """INSERT INTO news_intel_checkpoint(source,cursor,etag,last_modified,updated_at) VALUES(?,?,?,?,?)
                   ON CONFLICT(source) DO UPDATE SET cursor=excluded.cursor,etag=excluded.etag,last_modified=excluded.last_modified,updated_at=excluded.updated_at""",
                (source, cursor, etag, last_modified, _utc(now)),
            )

    @staticmethod
    def _row(row: sqlite3.Row) -> dict[str, Any]:
        out = dict(row)
        for key in ("symbols", "metadata", "raw_payload"):
            if key in out:
                try: out[key] = json.loads(out[key])
                except (TypeError, ValueError): pass
        return out


__all__ = ["NewsStore"]
