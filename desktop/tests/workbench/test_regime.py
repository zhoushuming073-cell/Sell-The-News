"""Small local Parquet partitions and historical vintages. No external calls."""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import duckdb

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "research" / "integrated"))
import regime
from common import Store, encode, stamp

TIME = stamp("2025-03-10T08:07")
QUOTE = {
    "symbol": "SPY",
    "source": "fixture",
    "price": 101,
    "previousClose": 100,
    "observed": "2025-03-10T08:05",
    "available": TIME,
}


class RegimeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = Store(temp.name)
        self.addCleanup(self.store.db.close)

    def market(self):
        with duckdb.connect() as db:
            bucket = db.execute("SELECT md5_number_lower('SPY')%32").fetchone()[0]
            part = self.store.path / "year=2025" / f"bucket={bucket}" / "bars.parquet"
            part.parent.mkdir(parents=True)
            calendar = self.store.path / "calendar.parquet"
            db.execute(
                """COPY (SELECT unnest([DATE '2025-03-07',DATE '2025-03-10',
                       DATE '2025-07-03',DATE '2025-07-07']) trade_date) TO ?""",
                [str(calendar)],
            )
            # Friday EST, Monday EDT. Second premarket bar is still forming at 08:07.
            db.execute(
                """COPY (SELECT 'SPY' AS symbol,p AS open,p AS close,p AS high,p AS low,
                12 AS volume,3 AS trade_count,* FROM (VALUES
                (DATE '2025-03-07',TIMESTAMPTZ '2025-03-07 20:55:00+00','regular',385,390,100),
                (DATE '2025-03-10',TIMESTAMPTZ '2025-03-10 12:00:00+00','pre',240,330,101),
                (DATE '2025-03-10',TIMESTAMPTZ '2025-03-10 12:05:00+00','pre',245,330,88),
                (DATE '2025-07-03',TIMESTAMPTZ '2025-07-03 16:55:00+00','regular',205,210,90),
                (DATE '2025-07-07',TIMESTAMPTZ '2025-07-07 13:20:00+00','pre',320,330,91))
                t(trade_date,ts_utc,session,session_minute,session_length,p)) TO ?""",
                [str(part)],
            )
        return {"calendar": [str(calendar)], "minutes": [str(part)]}

    def test_calendar_dst_closed_bars_and_early_close(self):
        files = self.market()

        def view(t):
            return regime.inputs(self.store, "SPY", stamp(t), files)

        self.assertIsNone(view("2025-03-10T08:04")["factor"]["score"])
        row = view("2025-03-10T08:05")
        self.assertEqual(row["issues"], [])
        self.assertEqual(row["quotes"][0]["price"], 101)
        self.assertEqual(row["quotes"][0]["previousClose"], 100)
        self.assertEqual(row["factor"]["available"], "2025-03-10T12:05:00+00:00")
        self.assertEqual(row["factor"]["score"], 0.5)
        self.assertEqual(view("2025-03-10T08:10")["factor"]["score"], -1)
        self.assertEqual(view("2025-07-04T08:10")["session"], "休市")
        self.assertEqual(view("2025-07-07T09:29")["quotes"][0]["previousClose"], 90)
        self.assertIsNone(view("2025-07-07T09:30")["factor"]["score"])

    def test_external_adapter(self):
        for trading in (False, None):
            self.assertIsNone(
                regime.evaluate(TIME, [QUOTE], trading_day=trading)["factor"]["score"]
            )
        self.assertEqual(
            regime.evaluate(TIME, [QUOTE], trading_day=True)["factor"]["confidence"],
            0.2,
        )
        for t in ("08:06", "08:21", "09:30"):
            result = regime.evaluate("2025-03-10T" + t, [QUOTE], trading_day=True)
            self.assertIsNone(result["factor"]["score"])
        self.assertIsNone(
            regime.evaluate(TIME, [dict(QUOTE, symbol="MSFT")], trading_day=True)[
                "factor"
            ]["score"]
        )

    def test_atomic_save_and_replay(self):
        files = self.market()
        p = {"symbol": "SPY", "quotes": [dict(QUOTE, price=99)]}
        with patch.object(regime, "now", return_value=TIME):
            with self.assertRaises(ValueError):
                regime.save_quotes(self.store, [QUOTE, dict(QUOTE, price=float("nan"))])
            self.assertFalse(self.store.read("premarket", TIME))
            with self.assertRaises(ValueError):
                regime.run(self.store, dict(p, at=TIME), TIME, files)
            self.assertEqual(
                regime.run(self.store, p, TIME, files)["factor"]["score"], -0.5
            )
        self.assertEqual(
            regime.factor(self.store, "SPY", stamp("2025-03-10T08:06"), files)["score"],
            0.5,
        )
        self.assertEqual(regime.factor(self.store, "SPY", TIME, files)["score"], -0.5)

    def test_macro_vintage_context_and_staleness(self):
        self.assertIsNone(regime.factor(self.store, "SPY", TIME, None)["score"])
        for code, period, value, t in [
            ("VIXCLS", "2025-03-07", 30, "2025-03-08"),
            ("VIXCLS", "2025-03-07", 10, "2025-03-11"),
            ("DGS10", "2025-03-06", 4, "2025-03-07"),
            ("DGS10", "2025-03-07", 4.15, "2025-03-08"),
            ("PCEPI", "2024-01-01", 100, "2024-02-29"),
            ("PCEPI", "2025-01-01", 103, "2025-03-01"),
            ("UNRATE", "2025-01-01", 4, "2025-02-10"),
            ("UNRATE", "2025-02-01", 3.9, "2025-03-09"),
        ]:
            data = {"value": value}
            self.store.put(
                "macro",
                code,
                period,
                period,
                t,
                stamp(t),
                "fixture",
                encode(data),
                data,
            )
        snapshot = regime.inputs(self.store, "MSFT", TIME, {})
        self.assertEqual(
            snapshot["environment"], {"PCE 同比": "高于 2%", "失业率环比": "下降"}
        )
        self.assertEqual(snapshot["factor"]["score"], -1)
        self.assertEqual(snapshot["factor"]["confidence"], 0.4)
        self.assertEqual(
            regime.factor(self.store, "SPY", stamp("2025-03-11"), {})["score"], 0.25
        )
        self.assertIsNone(
            regime.factor(self.store, "SPY", stamp("2025-03-19"), {})["score"]
        )
        encode(snapshot)


if __name__ == "__main__":
    unittest.main()
