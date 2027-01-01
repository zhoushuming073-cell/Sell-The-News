import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "lab"))
import _duckdb as duckdb

from feed import Feed


class FeedActions(unittest.TestCase):
    def test_anonymous_actions_are_not_collapsed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            partition = root / "year=2025"
            partition.mkdir()
            raw = partition / "data_0.parquet"
            actions = root / "actions.parquet"
            calendar = root / "calendar.parquet"
            with duckdb.connect() as db:
                db.execute(
                    """COPY (SELECT symbol, d::DATE trade_date,
                    10.0 AS open, 11.0 AS high, 9.0 AS low, 10.0 AS "close", 100::BIGINT AS volume,
                    'raw' adjustment, 'test' feed, t::TIMESTAMPTZ ingested_at
                    FROM (VALUES ('AAA','2025-01-02','2025-01-02 20:00:00+00'),
                                 ('BBB','2025-01-02','2025-01-02 20:00:00+00'),
                                 ('AAA','2025-01-03','2025-01-03 20:00:00+00'),
                                 ('BBB','2025-01-03','2025-01-03 20:00:00+00'))
                    x(symbol,d,t)) TO ? (FORMAT PARQUET)""",
                    [str(raw)],
                )
                db.execute(
                    """COPY (SELECT d::DATE trade_date FROM
                    (VALUES ('2025-01-02'), ('2025-01-03')) x(d))
                    TO ? (FORMAT PARQUET)""",
                    [str(calendar)],
                )
                db.execute(
                    """COPY (SELECT symbol, NULL::BIGINT action_id,
                    'forward_split' action_type, d::DATE ex_date,
                    NULL::DATE effective_date, NULL::DATE process_date,
                    1.0::DOUBLE old_rate, 2.0::DOUBLE new_rate, NULL::DOUBLE rate,
                    NULL::DATE payable_date,
                    TIMESTAMPTZ '2025-01-01 20:00:00+00' ingested_at
                    FROM (VALUES ('AAA','2025-01-03'), ('BBB','2025-01-03')) x(symbol,d))
                    TO ? (FORMAT PARQUET)""",
                    [str(actions)],
                )
            feed = Feed(
                {"raw": [str(raw)], "actions": [str(actions)], "calendar": [str(calendar)]},
                {
                    "capital": 100000,
                    "symbols": ["AAA", "BBB"],
                    "benchmark": "AAA",
                    "market": False,
                    "mode": "raw",
                    "start": "2025-01-02",
                    "end": "2025-01-03",
                },
            )
            rows = list(feed)
            self.assertEqual(
                {(symbol, kind) for symbol, kind, _ in rows[1][2]},
                {("AAA", "split"), ("BBB", "split")},
            )
            self.assertEqual(feed.audit["actions"], 2)
            self.assertEqual(feed.audit["stockPoolSize"], 2)
            self.assertTrue(feed.audit["stockPoolDigest"])


if __name__ == "__main__":
    unittest.main()
