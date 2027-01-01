"""Invariants for incremental builds and identity resolution; entirely offline."""

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import duckdb

from channels import desk, index, snapshots


class SnapshotTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_prefix_changes_and_new_day(self):
        inputs = {
            "folder": "shared",
            "pipeline": "release",
            "clock": ["2025-12-31", "2026-01-02", "2026-01-05"],
            "raw_bars": {"2025-12-31": [1], "2026-01-02": [2]},
            "dated": {"2025-12-30": "A"},
            "corporate": {},
            "bars": {"2025-12-31": "old"},
        }
        prior = {
            "pipeline": "release",
            "source": "shared",
            "prefix": {k: v for k, v in inputs.items()},
        }
        prior["prefix"]["clock"] = inputs["clock"][:2]

        def when(market=True):
            return snapshots.delta(inputs, prior, market, "2025-12-31", "2026-01-02")

        self.assertEqual(when(), "2026-01-05")
        inputs["bars"] = {"2025-12-31": "new"}
        self.assertEqual(when(), "2026-01-05")
        self.assertEqual(when(False), "2025-12-31")
        inputs["raw_bars"] = {"2025-12-31": [1], "2026-01-02": [5]}
        self.assertEqual(when(), "2026-01-02")
        inputs["corporate"] = {"2026-01-01": "revised"}
        self.assertEqual(when(), "2026-01-01")
        inputs["pipeline"] = "release2"
        self.assertEqual(when(), "2025-12-31")

    def test_switch_after_asof_snapshot_only(self):
        folder = self.root / "security_master/snapshots"
        folder.mkdir(parents=True)
        with duckdb.connect() as sql:
            sql.execute("""create table f as select col0 symbol,col1 name,col2 exchange,col3 asset_id,
              col4 status,col5 is_etf_heuristic,col6 observed_at from (values
              ('AAA','Sample Common Stock','NASDAQ','old','inactive',false,'2026-01-05T12:00:00Z'),
              ('AAA','Sample Common Stock','NASDAQ','live','active',false,'2026-01-05T12:00:00Z'),
              ('AAA','Sample Common Stock','NASDAQ','live','active',false,'2026-01-06T12:00:00Z'),
              ('BBB','Foo Common Stock','NYSE','A','active',false,'2026-01-06T12:00:00Z'),
              ('BBB','Foo Common Stock','NYSE','B','active',false,'2026-01-06T12:00:00Z'),
              ('AAA','Other Common Stock','NASDAQ','new','active',false,'2026-01-07T12:00:00Z'))""")
            sql.execute(
                f"copy f to '{folder}/assets_20260105T120000Z.parquet' (format parquet)"
            )
            with mock.patch("channels.index.gzip.open", return_value=mock.MagicMock()):
                evidence, cuts = index.roster(sql, self.root, "2026-01-09")
        self.assertIsNone(index.active("AAA", "2026-01-05", evidence, cuts))
        self.assertEqual(index.active("AAA", "2026-01-06", evidence, cuts)[0], "live")
        self.assertEqual(index.active("AAA", "2026-01-07", evidence, cuts)[0], "live")
        self.assertEqual(index.active("AAA", "2026-01-07", evidence, cuts)[-1], "")
        self.assertEqual(index.active("AAA", "2026-01-08", evidence, cuts)[0], "new")
        self.assertEqual(
            index.active("AAA", "2026-01-08", evidence, cuts)[-1], "2026-01-08"
        )
        self.assertIsNone(index.active("BBB", "2026-01-07", evidence, cuts))

    def test_pre_roll_and_consecutive_windows(self):
        reference = {
            k: 1
            for k in (
                "prices_manifest",
                "revision",
                "weights",
                "featureVersion",
                "schema",
                "source",
                "market",
            )
        }
        reference["priceAdjustment"] = "all"
        days = [
            "2024-12-27",
            "2024-12-30",
            "2024-12-31",
            "2025-01-02",
            "2025-01-03",
            "2025-01-06",
            "2025-01-07",
            "2025-01-08",
        ]
        final = self.root / "full.sqlite"
        src = self.root / "part.sqlite"
        for path, span in [(final, days[:3]), (src, days[3:])]:
            db = sqlite3.connect(path)
            db.executescript(index.SCHEMA)
            db.executemany(
                "insert into metadata values(?,?)",
                [(k, json.dumps(v)) for k, v in reference.items()],
            )
            db.execute("insert into names values ('X','Sample')")
            for d in span:
                db.execute("insert into sessions values(?,1,0,0,1)", (d,))
                db.execute("insert into prices values('X',?,10,11,9,10,100)", (d,))
                db.execute(
                    """insert into signals(day,symbol,n_bars,v0,v18_pass,v18_signal,v18_first,
                  v19_signal,v19_first,asset_id,kind) values(?,'X',60,'up',1,?,?,?,?,'X','common')""",
                    (
                        d,
                        *([int(d in (days[0], days[3], days[7]))] * 2),
                        *([int(d in (days[0], days[4]))] * 2),
                    ),
                )
            if path == src:
                db.execute(
                    "insert into prices values('New','2024-12-30',30,31,29,30,1000)"
                )
            db.commit()
            db.close()
        db = sqlite3.connect(final, uri=True)
        self.addCleanup(db.close)
        snapshots.append(db, src, reference)
        self.assertEqual(
            db.execute("select count(*) from prices where symbol='New'").fetchone()[0],
            1,
        )
        self.assertEqual(snapshots.index_rounds(db, days[3]), 1)
        self.assertEqual(
            [
                r[0]
                for r in db.execute(
                    "select day from signals where v18_first=1 order by day"
                )
            ],
            [days[0], days[7]],
        )
        self.assertEqual(
            [
                r[0]
                for r in db.execute(
                    "select day from signals where v19_first=1 order by day"
                )
            ],
            [days[0], days[4]],
        )
        self.assertEqual(snapshots.index_rounds(db, days[0]), 0)
        self.assertEqual(len(desk.day_rows(db, days[-1])), 1)
