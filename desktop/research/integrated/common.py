"""Append-only research data, independent of lab.sqlite and market partitions."""

import datetime as dt
import hashlib
import json
import re
import sqlite3
from pathlib import Path
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")


def now():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def stamp(value):
    t = dt.datetime.fromisoformat(value)
    if t.tzinfo is None:
        t = t.replace(tzinfo=NY)
    return t.astimezone(dt.timezone.utc).isoformat(timespec="seconds")


def cutoff(value):
    if not value:
        return now()
    return min(now(), stamp(value + "T16:00" if len(value) == 10 else value))


def next_day(day):
    return stamp(str(dt.date.fromisoformat(day) + dt.timedelta(days=1)))


def ticker(s):
    name = s.strip().upper()
    if not re.fullmatch(r"[A-Z][A-Z0-9.-]{0,14}", name):
        raise ValueError("请输入有效美股代码")
    return name


def encode(v):
    return json.dumps(
        v, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":")
    )


def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()


class Store:
    def __init__(self, path):
        self.path = Path(path)
        self.path.mkdir(exist_ok=True, parents=True)
        self.db = sqlite3.connect(self.path / "research.sqlite", timeout=15)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
        PRAGMA journal_mode=WAL;
        PRAGMA foreign_keys=ON;
        CREATE TABLE IF NOT EXISTS raw(sha TEXT PRIMARY KEY,body TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS records(
          id INTEGER PRIMARY KEY,kind TEXT NOT NULL, symbol TEXT NOT NULL, ref TEXT NOT NULL,
          period TEXT NOT NULL, published TEXT, available TEXT NOT NULL, fetched TEXT NOT NULL,
          source TEXT NOT NULL, sha TEXT REFERENCES raw(sha), payload TEXT NOT NULL,
          UNIQUE(kind,symbol,ref,sha,payload));
        CREATE INDEX IF NOT EXISTS timeline ON records(kind,symbol,available,ref);
        """)

    def put(self, kind, symbol, ref, period, published, available, source, body, data):
        key = digest(body)
        self.db.execute("INSERT OR IGNORE INTO raw VALUES (?,?)", (key, body))
        self.db.execute(
            """INSERT OR IGNORE INTO records
         (kind,symbol,ref,period,published,available,fetched,source,sha,payload)
         VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (
                kind,
                symbol,
                ref,
                period,
                published,
                available,
                now(),
                source,
                key,
                encode(data),
            ),
        )

    def read(self, kind, at, symbol=None):
        args = [kind, at]
        where = "kind=? AND available<=?"
        if symbol:
            where += " AND symbol=?"
            args.append(symbol)
        rows = self.db.execute(
            f"""SELECT * FROM (
         SELECT *,row_number() OVER (PARTITION BY symbol,ref ORDER BY available DESC,id DESC) rn
         FROM records WHERE {where}) WHERE rn=1 ORDER BY available DESC,id DESC""",
            args,
        )
        return [
            dict(
                **{k: r[k] for k in r.keys() if k not in ("payload", "rn")},
                data=json.loads(r["payload"]),
            )
            for r in rows
        ]

    def original(self, row_id, at):
        row = self.db.execute(
            "SELECT raw.* FROM records JOIN raw USING(sha) WHERE id=? AND kind IN ('ai','sec') AND available<=?",
            (row_id, at),
        ).fetchone()
        if not row or digest(row["body"]) != row["sha"]:
            raise ValueError("找不到此时点的原文或内容校验未通过")
        return row["body"]
