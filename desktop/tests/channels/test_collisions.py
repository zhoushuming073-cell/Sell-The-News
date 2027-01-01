"""Ticker collision tests. Use disposable inputs and no trading scores."""

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import duckdb

from channels.collisions import isolate

DAYS = (
    "2023-12-26",
    "2023-12-27",
    "2023-12-28",
    "2023-12-29",
    "2024-01-02",
    "2024-01-03",
    "2024-01-04",
    "2024-01-05",
    "2024-01-08",
    "2024-01-09",
    "2024-01-10",
)
SCHEMA = """
CREATE TABLE sessions(day TEXT PRIMARY KEY,scanned INTEGER,missing INTEGER,unmatched INTEGER,raw_count INTEGER);
CREATE TABLE signals(day TEXT,symbol TEXT,asset_id TEXT,known TEXT,n_bars INTEGER,PRIMARY KEY(day,symbol)) WITHOUT ROWID;
CREATE TABLE prices(symbol TEXT PRIMARY KEY,close REAL);
INSERT INTO prices VALUES('ANCHOR',100);
"""


def quote(n):
    return 10 + n, 12 + n, 9 + n, 11 + n, 100 + n


def ignore(*args):
    pass


class CollisionsTest(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.folder = Path(root.name)

    def write(self, symbols, mode="all"):
        with closing(duckdb.connect(config={"threads": 1})) as db:
            db.execute("create table sessions(trade_date varchar)")
            db.executemany("insert into sessions values(?)", [(d,) for d in DAYS])
            cal = self.folder / "calendar/us_trading_calendar.parquet"
            cal.parent.mkdir()
            db.execute("copy sessions to ? (format parquet)", [str(cal)])
            db.execute("""create table bars(
              trade_date date,symbol varchar, open double, high double, low double,
              close double, volume bigint, adjustment varchar)""")
            for year in ("2023", "2024"):
                out = self.folder / f"daily_bars_{mode}/year={year}/data_0.parquet"
                out.parent.mkdir(parents=True)
                rows = []
                for n, d in enumerate(DAYS):
                    if not d.startswith(year):
                        continue
                    for s, builder in symbols.items():
                        value = builder(n)
                        if value is not None:
                            rows.append((d, s, *value, mode))
                db.executemany("insert into bars values(?,?,?,?,?,?,?,?)", rows)
                db.execute("copy bars to ? (format parquet)", [str(out)])
                db.execute("delete from bars")

    def database(self, names, days=DAYS):
        conn = sqlite3.connect(":memory:")
        self.addCleanup(conn.close)
        conn.executescript(SCHEMA)
        for d in days:
            n = len(names)
            conn.execute(
                "INSERT INTO sessions VALUES(?,?,?,?,?)",
                (d, n, sum(v < 60 for v in names.values()), 2, n + 2),
            )
            conn.executemany(
                "INSERT INTO signals VALUES(?,?,?,?,?)",
                [
                    (d, s, s + "@origin", "2023-10-31", size)
                    for s, size in names.items()
                ],
            )
        conn.commit()
        return conn

    def test_one_day_cross_year_no_future_needed(self):
        self.write(
            {
                "A": quote,
                "B": lambda i: quote(i) if i <= 4 else quote(i + 10),
                "C": quote,
                "SPARE": quote,
                "D": lambda n: quote(n + 20),
            }
        )
        d = DAYS[4]
        db = self.database({"A": 60, "B": 59, "C": 60, "D": 60}, DAYS[4:])
        ticks = []
        stats = isolate(self.folder, db, d, d, lambda *args: ticks.append(args))
        self.assertEqual(
            stats,
            {"removed": 3, "groups": 1, "symbols": 3, "days": 1, "insufficient": 1},
        )
        self.assertEqual(ticks[-1][1:], (1, 1))
        self.assertEqual(
            db.execute("SELECT * FROM sessions WHERE day=?", (d,)).fetchone(),
            (d, 1, 0, 5, 6),
        )
        self.assertEqual(
            db.execute("SELECT symbol FROM signals WHERE day=?", (d,)).fetchall(),
            [("D",)],
        )
        peers, start, raw, known, asset = db.execute(
            "SELECT peers,window_start,ohlcv,known,asset_id FROM collisions WHERE symbol='A'"
        ).fetchone()
        self.assertEqual(json.loads(peers), ["B", "C"])
        self.assertEqual(start, DAYS[0])
        self.assertEqual(known, "2023-10-31")
        self.assertEqual(asset, "A@origin")
        self.assertEqual(json.loads(raw), [[DAYS[i], *quote(i)] for i in range(5)])
        self.assertEqual(
            db.execute("SELECT * FROM prices").fetchall(), [("ANCHOR", 100)]
        )
        self.assertEqual(isolate(self.folder, db, d, d, ignore)["removed"], 0)
        self.assertEqual(db.execute("SELECT count(*) FROM collisions").fetchone()[0], 3)
        self.assertEqual(
            db.execute("SELECT count(*) FROM signals WHERE day>?", (d,)).fetchone()[0],
            4 * (len(DAYS) - 5),
        )

    def test_inactive_alias_sparse_flat_or_partial_matches_are_not_admitted_as_pairs(
        self,
    ):
        self.write(
            {
                "A": quote,
                "ALIAS": quote,  # Only present in the vendor file.
                "SPLIT": lambda n: tuple(x * 2 for x in quote(n)),
                "VOLUME": lambda n: (*quote(n)[:-1], 1),
                "GAP": lambda n: None if n in (3, 7) else quote(n),
                "STALE1": lambda n: quote(40),
                "STALE2": lambda n: quote(40),
                "ILLQ1": lambda n: (1, 1, 1, 1, n + 1),
                "ILLQ2": lambda n: (1, 1, 1, 1, n + 1),
                "EVEN": lambda n: quote(n) if n % 2 == 0 else quote(n + 40),
                "ODD": lambda n: quote(n) if n % 2 else quote(n + 80),
            }
        )
        names = [
            "A",
            "SPLIT",
            "VOLUME",
            "GAP",
            "STALE1",
            "STALE2",
            "ILLQ1",
            "ILLQ2",
            "EVEN",
            "ODD",
        ]
        db = self.database(dict.fromkeys(names, 60))
        self.assertEqual(
            isolate(self.folder, db, DAYS[0], DAYS[-1], ignore)["removed"], 0
        )
        self.assertEqual(
            db.execute("SELECT count(*) FROM signals").fetchone()[0],
            len(names) * len(DAYS),
        )

    def test_year_partition_and_incremental_updates_match_and_use_exact_range(self):
        self.write({"A": quote, "B": quote})
        whole, daily = (self.database({"A": 60, "B": 60}) for _ in range(2))
        with patch("channels.collisions.CHUNK", 2):
            stats = isolate(self.folder, whole, DAYS[0], DAYS[-1], ignore)
        self.assertEqual(stats["days"], len(DAYS) - 4)
        self.assertEqual(
            whole.execute("SELECT min(day) FROM collisions").fetchone()[0], DAYS[4]
        )
        for d in DAYS[4:]:
            self.assertEqual(isolate(self.folder, daily, d, d, ignore)["removed"], 2)
        for name in ("signals", "sessions", "collisions"):
            sql = f"SELECT * FROM {name} ORDER BY 1,2"
            self.assertEqual(
                whole.execute(sql).fetchall(), daily.execute(sql).fetchall()
            )

    def test_raw_market_does_not_depend_on_adjusted_files(self):
        self.write({"A": quote, "B": quote}, mode="raw")
        db = self.database({"A": 60, "B": 60})
        self.assertEqual(
            isolate(self.folder, db, DAYS[4], DAYS[4], ignore, raw=True)["removed"], 2
        )

    def test_cancel_or_corrupt_counts_roll_back_only_the_local_work(self):
        self.write({"A": quote, "B": quote})
        db = self.database({"A": 60, "B": 59})
        db.execute("INSERT INTO prices VALUES('KEEP', 1)")

        def cancel(label, done, total):
            if done:
                raise RuntimeError(label)

        with self.assertRaises(RuntimeError):
            isolate(self.folder, db, DAYS[0], DAYS[-1], cancel)
        self.assertTrue(db.in_transaction)
        self.assertEqual(db.execute("SELECT count(*) FROM prices").fetchone()[0], 2)
        self.assertEqual(
            db.execute("SELECT count(*) FROM signals").fetchone()[0], 2 * len(DAYS)
        )
        db.execute("UPDATE sessions SET missing=0 WHERE day=?", (DAYS[6],))
        with self.assertRaisesRegex(ValueError, DAYS[6]):
            isolate(self.folder, db, DAYS[0], DAYS[-1], ignore)
        self.assertEqual(
            db.execute("SELECT count(*) FROM signals").fetchone()[0], 2 * len(DAYS)
        )


if __name__ == "__main__":
    unittest.main()
