"""Point-in-time corporate actions, exercised against a synthetic raw-only feed."""

import tempfile
import unittest
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

import duckdb
import numpy as np

from channels import point
from channels.adjustments import EventMap, events

DAYS = [
    "2023-12-29",
    "2024-01-02",
    "2024-01-03",
    "2024-01-04",
    "2024-01-05",
    "2024-01-08",
    "2024-01-09",
]


class AdjustmentsTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)

    def seed(self, actions, *, absent=(), bad=(), repeated=()):
        def dest(relative):
            p = self.folder / relative
            p.parent.mkdir(parents=True, exist_ok=True)
            return str(p)

        with closing(duckdb.connect(config={"threads": 1})) as sql:
            sql.execute("create table clock(trade_date varchar)")
            sql.executemany(
                "insert into clock values(?)", [(d,) for d in ["2023-12-28", *DAYS]]
            )
            sql.execute(
                "copy clock to ? (format parquet)",
                [dest("calendar/us_trading_calendar.parquet")],
            )
            sql.execute("""create table actions(
                symbol varchar, action_type varchar, action_id varchar, ex_date varchar, process_date varchar,
                rate double, old_rate double, new_rate double, special boolean)""")
            sql.executemany("insert into actions values(?,?,?,?,?,?,?,?,?)", actions)
            sql.execute(
                "copy actions to ? (format parquet)",
                [dest("corporate_actions/corporate_actions.parquet")],
            )
            sql.execute("""create table bars(symbol varchar, trade_date date, low double,
                close double, high double, volume bigint, adjustment varchar)""")
            for year in ("2023", "2024"):
                bars = []
                for s in {a[0] for a in actions} | {"UNRELATED"}:
                    if year == "2023":
                        bars.append((s, "2023-12-28", 89, 90, 91, 2000, "raw"))
                    for i, d in enumerate(DAYS):
                        if not d.startswith(year) or (s, d) in absent:
                            continue
                        px = 100 + 10 * i
                        bar = (
                            s,
                            d,
                            px - 1,
                            px,
                            px + 1,
                            0 if (s, d) in bad else 2000,
                            "raw",
                        )
                        bars.append(bar)
                        if (s, d) in repeated:
                            bars.append(bar)
                sql.executemany("insert into bars values(?,?,?,?,?,?,?)", bars)
                sql.execute(
                    "copy bars to ? (format parquet)",
                    [dest(f"daily_bars_raw/year={year}/data_0.parquet")],
                )
                sql.execute("delete from bars")

    def test_previous_close_across_year_and_late_amount_is_incremental(self):
        self.seed(
            [
                ("S", "cash_dividend", "a", DAYS[1], DAYS[0], 1, None, None, False),
                ("S", "cash_dividend", "b", DAYS[1], DAYS[3], 2, None, None, True),
                (
                    "S",
                    "cash_dividend",
                    "c",
                    DAYS[2],
                    "2024-01-06",
                    11,
                    None,
                    None,
                    False,
                ),
                ("X", "cash_dividend", "x", DAYS[0], DAYS[1], 3, None, None, True),
                ("F", "cash_dividend", "f", DAYS[6], DAYS[1], 1, None, None, False),
            ]
        )
        prefix = events(self.folder, DAYS[1:3])
        self.assertEqual(prefix, {"S": {DAYS[1]: (0.99, 1.0)}})
        self.assertFalse(prefix.late)
        self.assertFalse(prefix.blocked)
        result = events(self.folder, DAYS[1:6])
        self.assertEqual(prefix, result)
        self.assertNotIn("X", result.late)
        self.assertNotIn("F", result)
        self.assertAlmostEqual(result.late["S"][DAYS[3]][DAYS[1]][0], 97 / 99)
        self.assertAlmostEqual(
            result["S"][DAYS[1]][0] * result.late["S"][DAYS[3]][DAYS[1]][0], 0.97
        )
        self.assertEqual(result.late["S"][DAYS[5]][DAYS[2]], (0.9, 1.0))

    def test_forward_reverse_stock_dividend_and_redundant_description(self):
        self.seed(
            [
                ("A", "forward_split", "a", DAYS[1], DAYS[1], None, 1, 4, None),
                ("A", "stock_dividend", "b", DAYS[1], DAYS[2], 4, None, None, None),
                ("B", "reverse_split", "c", DAYS[2], DAYS[2], None, 20, 1, None),
                ("C", "stock_dividend", "d", DAYS[3], DAYS[3], 1.05, None, None, None),
                ("D", "forward_split", "e", DAYS[4], DAYS[4], None, 5, 6, None),
                ("D", "stock_dividend", "f", DAYS[4], DAYS[4], 1.2, None, None, None),
            ]
        )
        result = events(self.folder, DAYS)
        self.assertEqual(result["A"][DAYS[1]], (0.25, 4))
        self.assertNotIn("A", result.late)
        self.assertEqual(result["B"][DAYS[2]], (20, 0.05))
        self.assertEqual(result["C"][DAYS[3]], (1 / 1.05, 1.05))
        self.assertEqual(result["D"][DAYS[4]], (1 / 1.2, 1.2))
        self.assertFalse(result.blocked)

    def test_later_record_never_changes_previously_visible_data(self):
        self.seed(
            [
                ("A", "reverse_split", "a", DAYS[2], DAYS[2], None, 20, 1, None),
                ("A", "cash_dividend", "b", DAYS[2], DAYS[4], 3, None, None, True),
                ("B", "stock_dividend", "c", DAYS[1], DAYS[1], 1.1, None, None, None),
                ("B", "forward_split", "d", DAYS[1], DAYS[5], None, 1, 2, None),
                (
                    "C",
                    "rights_distribution",
                    "e",
                    DAYS[1],
                    DAYS[3],
                    0.1,
                    None,
                    None,
                    None,
                ),
                ("D", "spin_off", "f", DAYS[4], DAYS[4], None, 1, 1, None),
            ]
        )
        prefix = events(self.folder, DAYS[:3])
        self.assertFalse(prefix.blocked)
        final = events(self.folder, DAYS)
        self.assertEqual(prefix, final)
        self.assertEqual(final["A"][DAYS[2]], (20, 0.05))
        self.assertEqual(
            {s: list(v) for s, v in final.blocked.items()},
            {
                "A": [DAYS[4]],
                "B": [DAYS[5]],
                "C": [DAYS[3]],
                "D": [DAYS[4]],
            },
        )

    def test_invalid_quote_or_ambiguous_action_blocks_without_imputation(self):
        self.seed(
            [
                (
                    "MISSING",
                    "cash_dividend",
                    "a",
                    DAYS[2],
                    DAYS[2],
                    3,
                    None,
                    None,
                    False,
                ),
                ("BAD", "cash_dividend", "b", DAYS[3], DAYS[3], 3, None, None, False),
                ("DUP", "cash_dividend", "c", DAYS[4], DAYS[4], 2, None, None, False),
                ("BIG", "cash_dividend", "d", DAYS[1], DAYS[1], 100, None, None, True),
                ("ZERO", "reverse_split", "e", DAYS[1], DAYS[1], None, 0, 1, None),
                ("AMT", "cash_dividend", "f", DAYS[1], DAYS[1], 2, None, None, True),
                ("AMT", "cash_dividend", "g", DAYS[1], DAYS[1], 2, None, None, True),
                ("LATE", "cash_dividend", "h", DAYS[1], None, 1, None, None, True),
            ],
            absent={("MISSING", DAYS[1])},
            bad={("BAD", DAYS[2])},
            repeated={("DUP", DAYS[3])},
        )
        result = events(self.folder, DAYS)
        self.assertFalse(result)
        self.assertFalse(result.late)
        self.assertEqual(
            set(result.blocked), {"MISSING", "BAD", "DUP", "BIG", "ZERO", "AMT"}
        )
        with self.assertRaisesRegex(ValueError, "交易日"):
            events(self.folder, [DAYS[0], DAYS[2]])

    def test_delayed_split_with_ambiguous_break_resets_only_when_known(self):
        self.seed([("B", "reverse_split", "c", DAYS[2], DAYS[3], None, 20, 1, None)])
        early = events(self.folder, DAYS[:3])
        self.assertFalse(early.blocked)
        final = events(self.folder, DAYS)
        self.assertFalse(final)
        self.assertFalse(final.late)
        self.assertEqual(list(final.blocked["B"]), [DAYS[3]])

    def test_empty_input(self):
        self.assertFalse(events(self.folder, []))

    def test_late_effects_before_the_price_window_keep_only_new_blocks(self):
        self.seed(
            [
                (
                    "RIGHT",
                    "rights_distribution",
                    "a",
                    DAYS[0],
                    DAYS[5],
                    1,
                    None,
                    None,
                    None,
                ),
                ("SPIN", "spin_off", "b", DAYS[1], DAYS[4], None, 1, 1, None),
                ("CASH", "cash_dividend", "c", DAYS[0], DAYS[5], 2, None, None, False),
                (
                    "WEEKEND",
                    "rights_distribution",
                    "d",
                    DAYS[0],
                    "2024-01-06",
                    1,
                    None,
                    None,
                    None,
                ),
                ("EARLY", "spin_off", "e", DAYS[0], DAYS[1], None, 1, 1, None),
                (
                    "FUTURE",
                    "rights_distribution",
                    "f",
                    DAYS[0],
                    DAYS[6],
                    1,
                    None,
                    None,
                    None,
                ),
                ("OLD", "cash_dividend", "g", DAYS[0], DAYS[5], 91, None, None, False),
            ]
        )
        full = events(self.folder, DAYS[:6])
        short = events(self.folder, DAYS[3:6])
        self.assertEqual(set(short.blocked), {"RIGHT", "SPIN", "WEEKEND", "OLD"})
        self.assertEqual(list(short.blocked["WEEKEND"]), [DAYS[5]])
        for s, v in short.blocked.items():
            self.assertEqual(v, full.blocked[s])
        self.assertNotIn("CASH", full.blocked)
        self.assertIn("CASH", full.late)
        self.assertFalse(short.late)
        self.assertFalse(short)
        self.assertEqual(
            set(events(self.folder, [DAYS[5]]).blocked), {"RIGHT", "WEEKEND", "OLD"}
        )

    def test_restore_previous_legs_of_a_late_group_at_exactly_the_arrival(self):
        self.seed(
            [
                ("COMBO", "forward_split", "a", DAYS[0], DAYS[0], None, 1, 2, None),
                ("COMBO", "cash_dividend", "b", DAYS[0], DAYS[5], 1, None, None, False),
                ("SUM", "cash_dividend", "c", DAYS[0], DAYS[1], 60, None, None, False),
                ("SUM", "cash_dividend", "d", DAYS[0], DAYS[5], 40, None, None, True),
                ("ONE", "forward_split", "e", DAYS[0], DAYS[0], None, 1, 2, None),
                ("ONE", "stock_dividend", "f", DAYS[0], DAYS[5], 2, None, None, None),
                (
                    "BAD",
                    "rights_distribution",
                    "g",
                    DAYS[0],
                    DAYS[1],
                    1,
                    None,
                    None,
                    None,
                ),
                ("BAD", "cash_dividend", "h", DAYS[0], DAYS[5], 1, None, None, True),
            ]
        )
        self.assertFalse(events(self.folder, DAYS[3:5]).blocked)
        short = events(self.folder, DAYS[3:6])
        full = events(self.folder, DAYS)
        self.assertEqual(set(short.blocked), {"COMBO", "SUM"})
        self.assertEqual(short.blocked["COMBO"], full.blocked["COMBO"])
        self.assertEqual(short.blocked["SUM"], full.blocked["SUM"])
        self.assertNotIn("ONE", short.late)
        self.assertFalse(short)

    def test_rolling_beta_chart_and_history_share_the_same_information_cut(self):
        days = [(date(2025, 1, 1) + timedelta(days=i)).isoformat() for i in range(270)]
        i = np.arange(len(days))
        raw = 150 + np.sin(i * 0.31) + 0.2 * i
        raw[95:] /= 4
        raw[130:] -= 2
        benchmark = 400 + np.sin(i * 0.32) + 0.1 * i
        factors = EventMap()
        factors["A"] = {days[95]: (0.25, 4.0)}
        factors["SPY"] = {days[105]: (0.998, 1.0)}
        late = (raw[129] - 2) / raw[129]
        factors.late["A"] = {days[145]: {days[130]: (late, 1.0)}}
        factors.blocked["B"] = {days[140]: "分拆对价不明"}

        def panel(values):
            bars = np.column_stack(
                [values, values + 0.01, values - 0.01, values, 1000 + i]
            )
            return bars, i + 1

        views = {"A": panel(raw), "B": panel(raw), "SPY": panel(benchmark)}
        rolling = point.Rolling(days, views, factors)
        for t in (126, 129, 130, 144, 145, 146, 220, 221, 255, 266):
            rolling.advance(t)
            start = t - 126
            prices = raw.copy()
            prices[:95] *= 0.25
            spy = benchmark.copy()
            spy[:105] *= 0.998
            if t >= 145:
                prices[:130] *= late
            np.testing.assert_allclose(
                rolling.changed["A"][: t + 1, 3], prices[: t + 1]
            )
            self.assertEqual(rolling.changed["A"][94, 4], 4 * 1094)
            self.assertEqual(rolling.changed["A"][95, 4], 1095)
            r = np.diff(prices[start : t + 1]) / prices[start:t]
            m = np.diff(spy[start : t + 1]) / spy[start:t]
            expected = np.cov(r, m)[0, 1] / np.var(m, ddof=1)
            self.assertAlmostEqual(rolling.prices["A"][2][t], expected, places=11)
            self.assertEqual(bool(np.isnan(rolling.prices["B"][2][t])), 140 <= t < 266)
            visible = [
                (known, ex, p, v)
                for s, known, ex, p, v in rolling.rows
                if s == "A" and known <= days[t]
            ]
            bars = [
                {
                    "date": days[j],
                    "open": o,
                    "high": h,
                    "low": l,
                    "close": c,
                    "volume": v,
                }
                for j, (o, h, l, c, v) in enumerate(views["A"][0][: t + 1])
            ]
            projected = point.basis(bars, visible)
            np.testing.assert_allclose([b["close"] for b in projected], prices[: t + 1])
            np.testing.assert_array_equal(views["A"][0][:, 3], raw)


if __name__ == "__main__":
    unittest.main()
