"""Offline fixtures for market breadth, vintage filters and robust exposures."""

import datetime as dt
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import duckdb
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "research"))
import macro_markets as mm


def dates(n):
    day = dt.date(2021, 1, 4)
    out = []
    while len(out) < n:
        if day.weekday() < 5:
            out.append(str(day))
        day += dt.timedelta(days=1)
    return out


def joint_sample():
    """Noisily replicate known conditional elasticities in native units."""
    days = dates(410)
    rng = np.random.default_rng(272)
    factors = rng.normal(size=(len(days), 5)) * np.array([1, 0.5, 0.8, 0.5, 1.5])
    truth = np.array([1.2, -0.3, -0.1, 0.4, 0.08])
    response = factors @ truth + rng.normal(size=len(days)) * 0.025
    response[-10] += 14

    def level(changes):
        return dict(zip(days, 100 * np.cumprod(1 + changes / 100)))

    prices = {"SPY": level(factors[:, 0]), "QQQ": level(response)}
    macro = {
        "DFII10": dict(zip(days, 0.3 + np.cumsum(factors[:, 1] / 10))),
        "BAMLH0A0HYM2": dict(zip(days, 3.1 + np.cumsum(factors[:, 2] / 10))),
        "DTWEXBGS": level(factors[:, 3]),
        "DCOILWTICO": level(factors[:, 4]),
    }
    return days, prices, macro, truth


class Estimates(unittest.TestCase):
    def test_ratio_uses_price_relatives_and_exact_sessions(self):
        x = {"a": 100, "b": 120}
        y = {"a": 100, "b": 110}
        self.assertAlmostEqual(
            mm.gain(mm.ratio(x, y), ["a", "b"], 1), 100 * (1.2 / 1.1 - 1)
        )
        self.assertIsNone(mm.gain(x, ["a", "missing", "b"], 1))
        self.assertIsNone(mm.gain(x, ["b"], 1))
        self.assertIsNone(mm._change("DCOILWTICO", {"a": 0, "b": 3}, "a", "b"))
        self.assertAlmostEqual(
            mm._change("DFII10", {"a": -0.2, "b": -0.1}, "a", "b"), 1
        )

    def test_vix_and_realized_volatility_share_the_endpoint(self):
        days = dates(26)
        prices = dict(zip(days, [100] * 25 + [200]))
        out = mm.volatility(prices, {days[-2]: 20}, days)
        self.assertEqual(out["date"], days[-2])
        self.assertEqual(out["difference"], 20)
        self.assertIsNone(mm.volatility(prices, {days[-8]: 21}, days))
        del prices[days[-6]]
        self.assertIsNone(mm.volatility(prices, {days[-1]: 21}, days)["difference"])

    def test_robust_fit_recovers_units_with_one_extreme_residual(self):
        days, series, macro, truth = joint_sample()
        out = mm.exposure("QQQ", series, macro, days, 252)
        self.assertEqual(out["samples"], 252)
        self.assertEqual(len(out["dates"]), 7)
        self.assertEqual(out["dates"][-2], days[-22])
        np.testing.assert_allclose([r["beta"] for r in out["rows"]], truth, atol=0.02)
        for row in out["rows"]:
            self.assertLess(row["low"], row["beta"])
            self.assertLess(row["beta"], row["high"])
            self.assertEqual(row["path"][-1], row["beta"])
        json.dumps(out, allow_nan=False)

    def test_spy_omits_self_and_missing_sessions_do_not_bridge(self):
        days, series, macro, _ = joint_sample()
        del macro["DTWEXBGS"][days[-6]]
        out = mm.exposure("SPY", series, macro, days, 126)
        self.assertEqual(out["samples"], 124)
        self.assertEqual(len(out["rows"]), 4)
        self.assertNotIn("SPY", [r["code"] for r in out["rows"]])

    def test_missing_stale_sparse_and_singular_windows_refuse_estimation(self):
        days, series, macro, _ = joint_sample()
        self.assertFalse(mm.exposure("ABC", series, macro, days, 63)["rows"])
        self.assertFalse(mm.exposure("QQQ", series, {}, days, 63)["rows"])
        same = dict(macro, DTWEXBGS=macro["DCOILWTICO"])
        self.assertFalse(mm.exposure("QQQ", series, same, days, 126)["rows"])
        stale = dict(macro, DFII10={d: 1 for d in days[:-14]})
        self.assertIn("滞后", mm.exposure("QQQ", series, stale, days, 126)["message"])
        for day in days[-40:-4]:
            del macro["DCOILWTICO"][day]
        sparse = mm.exposure("QQQ", series, macro, days, 126)
        self.assertFalse(sparse["rows"])
        self.assertLess(sparse["samples"], 126 * 0.8)

    def test_version_end_is_inclusive_no_post_cut_revisions(self):
        data = {
            "since": "2020-01-01",
            "through": "2021-01-07",
            "rows": [
                ["2021-01-01", "2021-01-04", "2021-01-05", 2.0],
                ["2021-01-01", "2021-01-06", "9999-12-31", 3.0],
                ["2021-01-02", "2021-01-05", "9999-12-31", None],
                ["2021-01-07", "2021-01-07", "9999-12-31", 4.0],
            ],
        }
        with patch.object(mm.macro_archive, "load", return_value=data):
            self.assertEqual(
                mm._macro_panel(None, "2021-01-05")[0]["DFII10"], {"2021-01-01": 2.0}
            )
            self.assertEqual(
                mm._macro_panel(None, "2021-01-06")[0]["DFII10"], {"2021-01-01": 3.0}
            )
            self.assertFalse(mm._macro_panel(None, "2021-01-08")[0]["DFII10"])


class ParquetInternals(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        path = Path(cls.temp.name)
        cls.days = dates(258)
        cls.engine = SimpleNamespace(ROOT=path, Problem=ValueError)
        bars, cal = str(path / "all.parquet"), str(path / "calendar.parquet")
        cls.payload = {"files": [bars], "calendar": [cal], "asof": cls.days[-2]}
        with duckdb.connect() as db:
            db.execute(
                "create table dates as select d::date trade_date,i from unnest(?) with ordinality t(d,i)",
                [cls.days],
            )
            db.execute("copy dates to ? (format parquet)", [cal])
            # At session 257 only SPY rises, RSP falls, QQQ is flat and GAP rises.
            # GAP lacks a date despite having as many rows as SPY.
            db.execute("""
              create table sample as
              select symbol,trade_date,px as open,px as high,px as low,px as close,vol as volume,
                     'sip' feed, 'all' adjustment, '2024-01-02T18:00:00+00:00' ingested_at
              from (
                select symbol,trade_date, case symbol when 'SPY' then 100+i when 'RSP' then 500-i
                     when 'GAP' then 350+i else 50 end as px,if(symbol='HALT',0,100) vol
                from dates cross join unnest(['SPY','RSP','QQQ','GAP','HALT']) t(symbol)
                where not(symbol='GAP' and i=245)
              )
            """)
            db.execute(
                "insert into sample select * from sample where symbol='GAP' and trade_date=?",
                [cls.days[243]],
            )
            db.execute("copy sample to ? (format parquet)", [bars])

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def test_distribution_denominators_no_halts_or_duplicate_days(self):
        out = mm.study(self.payload, self.engine)
        self.assertEqual(out["session"], self.days[-2])
        b = out["breadth"]
        self.assertEqual(
            [b["advance"], b["decline"], b["flat"], b["total"]], [2, 1, 1, 4]
        )
        self.assertEqual(b["upVolume"], 50)
        self.assertEqual([b["line"]["minCoverage"], b["line"]["maxCoverage"]], [3, 4])
        self.assertEqual(b["line"]["net"], 17)
        self.assertEqual(b["line"]["path"][-1], 17)
        self.assertEqual([b["yearly"], b["highs"], b["lows"]], [3, 1, 1])
        self.assertEqual([r["covered"] for r in b["averages"]], [3, 3, 3])
        self.assertEqual([r["above"] for r in b["averages"]], [1, 1, 1])
        self.assertEqual(len(out["sectors"]), 11)
        self.assertTrue(all(r["relative"] is None for r in out["sectors"]))
        self.assertEqual(out["fit"]["rows"], [])
        json.dumps(out, allow_nan=False)

    def test_pulse_skips_breadth_and_vintage_reads(self):
        with (
            patch.object(mm, "breadth", side_effect=AssertionError),
            patch.object(mm, "_macro_panel", side_effect=AssertionError),
        ):
            out = mm.study(dict(self.payload, only="pulse"), self.engine)
        self.assertEqual(out["session"], self.days[-2])
        self.assertAlmostEqual(out["ratio"]["level"], 243 / 357)
        self.assertAlmostEqual(
            out["ratio"]["month"], 100 * ((243 / 357) / (263 / 337) - 1)
        )
        self.assertNotIn("breadth", out)

    def test_proxies_share_anchor_and_preserve_missing_trading_dates(self):
        proxy_file = str(Path(self.temp.name) / "proxies.parquet")
        with duckdb.connect() as db:
            db.execute(
                """copy (
                select case symbol when 'SPY' then 'GLD' else 'IEF' end as symbol,
                * exclude (symbol) from read_parquet(?)
                where symbol in ('SPY','RSP') and (symbol!='RSP' or trade_date not in (?,?))
            ) to ? (format parquet)""",
                [self.payload["files"], self.days[-2], self.days[-10], proxy_file],
            )
        with (
            patch.object(mm, "breadth", side_effect=AssertionError),
            patch.object(mm, "_macro_panel", side_effect=AssertionError),
        ):
            out = mm.study(
                dict(
                    self.payload,
                    only="proxies",
                    files=[*self.payload["files"], proxy_file],
                ),
                self.engine,
            )
        self.assertEqual(out["session"], self.days[-2])
        self.assertFalse(out["stale"])
        self.assertIn("事后", out["method"])
        self.assertIsNotNone(out["ingested"])
        rows = {r["symbol"]: r for r in out["items"]}
        self.assertEqual(set(rows), {"GLD", "IEF", "UUP", "TLT", "SGOV"})
        gld = rows["GLD"]
        self.assertEqual(gld["level"], 357)
        self.assertEqual(len(gld["rows"]), 90)
        self.assertEqual(gld["rows"][0], [self.days[-91], 268])
        self.assertEqual(gld["rows"][-1], [self.days[-2], 357])
        for period, n in (("one", 1), ("month", 20), ("quarter", 63)):
            self.assertAlmostEqual(gld[period], 100 * (357 / (357 - n) - 1))
            self.assertIsNone(rows["IEF"][period])
        self.assertIsNone(rows["IEF"]["level"])
        self.assertEqual(rows["IEF"]["rows"][-9], [self.days[-10], None])
        self.assertEqual(rows["UUP"]["rows"], [])
        self.assertIsNone(rows["UUP"]["month"])
        json.dumps(out, allow_nan=False)

    def test_proxies_bad_or_missing_archive_returns_empty_items(self):
        missing = mm.study(dict(self.payload, files=[], only="proxies"), self.engine)
        self.assertEqual(missing["items"], [])
        self.assertTrue(missing["stale"])
        empty = mm.study(dict(self.payload, only="proxies"), self.engine)
        self.assertTrue(all(not i["rows"] for i in empty["items"]))

    def test_bad_inputs_and_unavailable_ranges(self):
        for update in [
            {"symbol": "QQQ;"},
            {"symbol": None},
            {"asof": False},
            {"window": 20},
            {"window": True},
            {"asof": "2099-01-01"},
            {"asof": "2020/01/01"},
        ]:
            with self.assertRaises(ValueError):
                mm.study(dict(self.payload, **update), self.engine)
        for update in [{"files": []}, {"asof": "2018-12-31"}]:
            self.assertIsNone(
                mm.study(dict(self.payload, **update), self.engine)["session"]
            )
        with patch.object(mm, "breadth", side_effect=AssertionError):
            self.assertIn("fit", mm.study(dict(self.payload, only="fit"), self.engine))


if __name__ == "__main__":
    unittest.main()
