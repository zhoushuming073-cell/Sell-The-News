"""No network access. Test fixtures are isolated from the local research database."""

import datetime as dt
import sys
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "research"))
import economy as econ
import engine
import macro_events as events
import markets
import releases

END = "9999-12-31"


class DataTests(unittest.TestCase):
    def test_date_intervals_inclusive_and_withdrawn(self):
        idx = econ.indexed(
            [
                ["2024-01-01", "2024-04-25", "2024-05-29", 1.6],
                ["2024-01-01", "2024-05-30", "2024-06-26", 1.3],
                ["2024-01-01", "2024-06-27", END, None],
            ]
        )
        self.assertFalse(econ.snapshot(idx, "2024-04-24"))
        self.assertEqual(econ.snapshot(idx, "2024-05-29"), {"2024-01-01": 1.6})
        self.assertEqual(econ.snapshot(idx, "2024-05-30"), {"2024-01-01": 1.3})
        self.assertFalse(econ.snapshot(idx, "2024-06-27"))

    def test_no_future_vintage_in_chain(self):
        h = dict(
            start="2012-01-01",
            through="2025-01-01",
            fetched=1,
            rows=[
                ["2024-01-01", "2024-04-25", "2024-05-29", 1.6],
                ["2024-01-01", "2024-05-30", END, 1.3],
            ],
        )
        with (
            patch.object(
                econ,
                "load",
                return_value=dict(units="%", frequency="Quarterly", updated="now"),
            ),
            patch.object(econ, "history", return_value=h),
            patch.object(engine, "cached", return_value=(0, None)),
        ):
            v = econ.vintage(dict(series=econ.GDP, asof="2024-04-25"), engine)
        self.assertEqual(v["points"], [["2024-01-01", 1.6, [("2024-04-25", 1.6)]]])

    def test_unavailable_point_in_time_does_not_use_latest(self):
        with (
            patch.object(econ, "load", return_value={"rows": [["2024-01-01", 1.6]]}),
            patch.object(econ, "history", side_effect=engine.Problem()),
            patch.object(engine, "fetch", side_effect=ValueError()),
        ):
            with self.assertRaises(engine.Problem):
                econ.vintage(dict(series=econ.GDP, asof="2000-01-01"), engine)

    def test_gaps_are_not_changes(self):
        self.assertIsNone(
            econ.transform({"2024-01-01": 10, "2024-03-01": 15}, "2024-03-01", "change")
        )
        self.assertIsNone(
            econ.transform({"2024-01-01": 0, "2024-02-01": 15}, "2024-02-01", "pct")
        )

    def test_common_curve_day_and_missing_real_yield(self):
        def load(e, code, force):
            rows = [["2025-01-02", 4.1], ["2025-01-03", 4.2]]
            return dict(
                rows=rows[:1]
                if code == "DGS5"
                else rows[1:]
                if code == "DFII10"
                else rows
            )

        with patch.object(econ, "load", side_effect=load):
            v = econ.curve({}, engine)
        self.assertEqual(
            v["rows"], [["2025-01-02", 4.1, 4.1, 4.1, 4.1, 4.1, None, 4.1]]
        )


class EventTests(unittest.TestCase):
    def test_delayed_gdp(self):
        ics = """BEGIN:VEVENT
SUMMARY:GDP (Third Estimate), Industries, Corporate Profits, State GDP,
  4th Quarter and Year 2025
DTSTART:20260409T123000Z
END:VEVENT"""
        ev = releases.parse_ics(ics, "BEA", releases.BEA)[0]
        self.assertEqual(ev["target"], "2025-10-01")
        idx = econ.indexed(
            [
                ["2025-10-01", "2026-03-13", "2026-04-08", 0.7],
                ["2025-10-01", "2026-04-09", END, 0.5],
            ]
        )
        row = events.measure(ev, idx, {}, ev["at"], {})
        self.assertEqual((row["actual"], row["estimate"]), (0.5, 0.7))

    def test_consensus_match_currency_unit_and_time(self):
        ev = releases.event(50, dt.date(2025, 1, 10), "BLS", "")
        row = dict(
            title="Non-Farm Employment Change",
            country="USD",
            date="2025-01-10T08:30:00-05:00",
            forecast="100K",
        )
        self.assertEqual(
            events.collect([row], [ev], ev["at"] - 1)[events.identity(ev)]["value"], 100
        )
        for change in [
            dict(country="CAD"),
            dict(forecast="100%"),
            dict(date="2025-01-10T08:29:00-05:00"),
            dict(title="ADP"),
            dict(date="2025-01-10T08:30:00"),
        ]:
            self.assertFalse(events.collect([dict(row, **change)], [ev], ev["at"] - 1))
        self.assertFalse(events.collect([row], [ev], ev["at"]))

    def test_nonfarm_previous_revision_and_latest(self):
        ev = releases.event(50, dt.date(2025, 1, 10), "BLS", "")
        idx = econ.indexed(
            [
                ["2024-10-01", "2024-11-01", END, 800],
                ["2024-11-01", "2024-12-01", "2025-01-09", 1000],
                ["2024-11-01", "2025-01-10", END, 1020],
                ["2024-12-01", "2025-01-10", "2025-02-09", 1100],
                ["2024-12-01", "2025-02-10", END, 1130],
            ]
        )
        latest = econ.snapshot(idx, "2025-03-01")
        polls = {events.identity(ev): dict(at=ev["at"] - 1, value=90)}
        before = events.measure(ev, idx, latest, ev["at"] - 1, polls)
        self.assertIsNone(before["actual"])
        self.assertIsNone(before["latest"])
        row = events.measure(ev, idx, latest, ev["at"], polls)
        self.assertEqual(
            [row[k] for k in ["previous", "revised", "actual", "latest", "error"]],
            [200, 220, 80, 110, -10],
        )
        self.assertIsNone(events.measure(ev, idx, latest, ev["at"], {})["error"])

    def test_surprise_z_uses_only_earlier_comparable_sources(self):
        rows = [
            dict(
                group=50, poll={"source": "B" if i == 1 else "A"}, error=x, n=0, z=None
            )
            for i, x in enumerate([1, 1000, 2, 3, 4])
        ]
        events.scores(rows)
        self.assertIsNone(rows[3]["z"])
        self.assertEqual((rows[4]["n"], rows[4]["z"]), (3, 2))

    def test_same_month_different_event_days(self):
        items = [releases.event(53, dt.date(2026, 4, d), "BEA", "") for d in (9, 30)]
        self.assertEqual(
            len(releases.merge([items], dt.date(2026, 4, 1), dt.date(2026, 4, 30))), 2
        )


class MarketTests(unittest.TestCase):
    def test_holiday_and_boundaries(self):
        b = dict(
            days=["Mon", "Wed", "Thu"],
            data=dict(
                SPY={"Mon": 100, "Wed": 110, "Thu": 90}, GLD={"Mon": 100, "Thu": 120}
            ),
        )
        self.assertEqual(markets.reaction(b, "Tue"), {})
        v = markets.reaction(b, "Wed")
        self.assertIsNone(v["SPY"][0])
        self.assertAlmostEqual(v["SPY"][1], 10)
        self.assertAlmostEqual(v["SPY"][2], -10)
        self.assertIsNone(v["GLD"][1])
        self.assertIsNone(v["SPY"][3])

    def test_all_regimes(self):
        self.assertEqual(
            [
                markets.regime(g, i)
                for g, i in [(1, -1), (1, 1), (-1, 1), (-1, -1), (0, 1), (1, None)]
            ],
            ["Goldilocks", "Reflation", "Stagflation", "Deflation", "待确认", "待确认"],
        )

    def test_rolling_continuous_and_nonconstant(self):
        rows = [
            dict(
                date=f"2025-0{i}-01",
                changes={k: i for k in markets.FACTORS},
                ret=dict(SPY=-i, GLD=1),
            )
            for i in (1, 2, 3, 4, 5, 6, 8)
        ]
        markets.rolling(rows, 6)
        self.assertAlmostEqual(rows[5]["corr"]["INDPROSPY"], -1)
        self.assertNotIn("INDPROGLD", rows[5]["corr"])
        self.assertEqual(rows[6]["corr"], {})
        rows[1]["ret"]["SPY"] = None
        markets.rolling(rows, 6)
        self.assertEqual(rows[5]["corr"], {})

    def test_cutoff_and_forward_returns(self):
        b = dict(
            days=["2025-01-31", "2025-02-28", "2025-03-03"],
            data=dict(SPY={"2025-01-31": 100, "2025-02-28": 105}),
            meta=dict(start="2025-01-31", end="2025-03-03"),
        )
        h = dict(
            fetched=1,
            rows=[
                ["2024-12-01", "2025-01-01", "2025-01-30", 4.1],
                ["2024-12-01", "2025-01-31", END, 4.2],
            ],
        )
        with (
            patch.object(markets, "prices", return_value=b),
            patch.object(econ, "history", return_value=h),
            patch.object(econ, "today", return_value=dt.date(2025, 3, 5)),
        ):
            rows = markets.study({}, engine)["rows"]
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["values"]["UNRATE"], 4.1)
        self.assertAlmostEqual(rows[0]["forward"]["SPY"], 5)
        self.assertEqual(rows[1]["forward"], {})


class ProviderTests(unittest.TestCase):
    def test_fallback_and_no_retry_on_rate_limit(self):
        client = Mock()
        with (
            patch.object(engine, "tokens", return_value=["one", "two"]),
            patch.object(engine, "cached", return_value=(0, None)),
            patch.object(engine, "store") as store,
        ):
            client.get.side_effect = [Mock(status_code=x) for x in [403, 200, 429]]
            self.assertEqual(engine.finn(client, "news", {}).status_code, 200)
            store.assert_called_once_with("finn:route:news", 1)
            self.assertEqual(engine.finn(client, "news", {}).status_code, 429)
            self.assertEqual(client.get.call_count, 3)
