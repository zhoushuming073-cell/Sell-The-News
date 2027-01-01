"""Golden day paths. Pure calculations, no user price files or LEAN required."""

import sys
from pathlib import Path
from types import SimpleNamespace as NS
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "lab"))
from day_protection import adjust, affordable, auction_limit, midpoint, rail_for
from execution_audit import bracket, fee_for, ExecutionAudit
from settings import Bar, validate
from timed_actions import read_timed_actions, DatedIncome, confirmed_spinoff
from quote_links import proven_rename, route, verify_links


class DayProtection(unittest.TestCase):
    def setUp(self):
        self.cfg = validate(dict(dayProtection=True, maxDays=10, path="conservative"))
        self.guard = dict(age=1, stop=95, take=105, mid=108)

    def test_rename_requires_verified_current_identity(self):
        params = ("STSS", "SKYA", "82003F309", "82003F309", "record", (None,) * 4)
        self.assertTrue(proven_rename(*params))
        self.assertFalse(proven_rename(*params[:-1], (0.1,)))
        self.assertFalse(
            proven_rename(*params[:2], "82003F308", "82003F308", *params[4:])
        )
        self.assertFalse(proven_rename(*params[:2], "82003F308", *params[3:]))
        feed = NS(links={}, bench=["SPY"])
        change = ("STSS", "rename", 0.0, "D", "SKYA", "82003F309", "record")
        quote = Bar(1.84, 1.84, 1.64, 1.77, 210168)
        bars = {"SKYA": quote}
        self.assertEqual(route(feed, "D", bars, [change]), [change])
        self.assertIs(bars["STSS"], quote)
        self.assertEqual(verify_links(feed.links, "D", bars, {"STSS"}, {}), {"STSS"})
        with self.assertRaisesRegex(ValueError, "同时持仓"):
            verify_links(feed.links, "D", bars, {"STSS", "SKYA"}, {})
        with self.assertRaisesRegex(ValueError, "另一发行人"):
            verify_links(feed.links, "F", bars, {"STSS"}, {"SKYA": ("F", "E", None)})
        separate = {"STSS": quote._replace(open=1.65), "SKYA": quote}
        self.assertEqual(route(feed, "F", separate, [])[0][1], "rename_conflict")
        self.assertNotIn("STSS", feed.links)
        self.assertEqual(
            route(feed, "D", separate, [change])[0][1], "unverified_rename"
        )
        self.assertNotIn("STSS", feed.links)
        pending = {"STSS": Bar(1.84, 1.84, 1.84, 1.84, 0), "SKYA": quote}
        self.assertEqual(route(feed, "D", pending, [change]), [change])
        self.assertIs(pending["STSS"], quote)
        pending = {"STSS": Bar(1.84, 1.84, 1.84, 1.84, 0)}
        self.assertEqual(route(feed, "E", pending, []), [])
        self.assertNotIn("STSS", pending)

    def test_strict_auction_tick(self):
        for mid, limit in [
            (110, 109.99),
            (110.004, 110),
            (1, 0.9999),
            (0.292, 0.2919),
            (0.29202, 0.292),
        ]:
            self.assertEqual(auction_limit(mid), limit)
            self.assertLess(limit, mid)

    def test_late_spin_excludes_only_demonstrably_post_record_holdings(self):
        import json

        fields = dict(
            source_symbol="P",
            ex_date="2022-08-22",
            record_date="2022-08-15",
            due_bill_redemption_date=None,
        )

        def window(d):
            return confirmed_spinoff(json.dumps(d), "P", "2022-08-22", "2022-08-15")

        self.assertEqual(window(fields), ("2022-08-15", "2022-08-22"))
        self.assertFalse(window(dict(fields, due_bill_on_date="2022-08-16")))
        self.assertFalse(window({}))
        fields["due_bill_redemption_date"] = "2022-08-23"
        self.assertEqual(window(fields), ("2022-08-15", "2022-08-23"))
        log = []
        x = NS(
            date="U",
            fills=[dict(symbol="P", qty=3, fill=12)],
            warnings=set(),
            history={},
            log=log.append,
        )
        dist = [("P", "spin_off", 0.0, "T", "S", "T")]
        ledger = DatedIncome()
        ledger.settle(x, [], {})
        x.date = "V"
        x.fills = []
        ledger.settle(x, dist, {})
        self.assertIn("不计派股", log[-1])
        with self.assertRaisesRegex(ValueError, "spin_off"):
            ledger.settle(x, [("P", "spin_off", 0.0, "T")], {})
        ledger.exposure["P"]["T"] = {}
        with self.assertRaisesRegex(ValueError, "spin_off"):
            ledger.settle(x, dist, {})

    def test_integer_lot_split_reconciles_cash_in_lieu(self):
        audit = ExecutionAudit(self.cfg)
        audit.positions["A"] = 190
        audit.marks["A"] = 100
        audit.actions("D", [("A", "split", 1 / 3)], [("A", "split", 3)])
        self.assertEqual(audit.positions["A"], 63)
        self.assertEqual(audit.marks["A"], 300)
        self.assertAlmostEqual(audit.cash, 100100)
        self.assertAlmostEqual(audit.stats["cashInLieu"], 100)
        with self.assertRaisesRegex(ValueError, "不足整股"):
            audit.actions("E", [("A", "split", 1 / 100)], [("A", "split", 100)])

    def test_retired_issuer_notice_requires_earlier_nonoverlap_at_every_exposure(self):
        ledger = DatedIncome()
        x = NS(
            date="2023-03-24",
            fills=[dict(symbol="HCP", qty=489, fill=28)],
            lots={"HCP": [dict(qty=489, basis=28, id=1, factor=1)]},
            warnings=set(),
            feed=NS(retirements={("HCP", "2019-11-06"): dict(new="PEAK")}, audit={}),
            tape=NS(identities={"HCP": ("2023-03-23", "2019-11-06", None)}),
            positions={},
            history={},
            log=lambda msg: None,
        )
        ledger.settle(x, [], {})
        x.date = "2023-03-27"
        x.tape.identities["HCP"] = ("2023-03-24", "2019-11-06", None)
        ledger.start(x)
        x.lots = {}
        x.fills = [dict(symbol="HCP", qty=-489, fill=29)]
        ledger.settle(x, [], {})
        x.fills = []
        x.date = "2025-12-17"
        action = [("HCP", "late_split", 0.0, "2016-11-01")]
        ledger.settle(x, action, {})
        record = x.feed.audit["priorIssuerCorrections"][0]["exposure"][0]
        self.assertEqual(record["tradedQty"], 489)
        self.assertEqual(record["tradedNotional"], 489 * 28)
        for key, replacement in [
            ("epoch", None),
            ("epoch", "2016-10-30"),
            ("epoch", "2020-08-10"),
            ("tradedNotional", 0),
            ("openingQty", 1),
            ("openingCost", 10),
            ("closingCost", 5),
            ("netQty", 488),
        ]:
            value = record[key]
            record[key] = replacement
            with self.assertRaisesRegex(ValueError, "late_split"):
                ledger.settle(x, action, {})
            record[key] = value
        ledger.exposure["HCP"]["2016-11-01"] = dict(
            record, day="2016-11-01", epoch=None
        )
        with self.assertRaisesRegex(ValueError, "late_split"):
            ledger.settle(x, action, {})

    def test_model_boundaries_and_adjusted_rails(self):
        req = dict(version="1.9", take_mid=True)
        row = dict(
            v0="up", v0_lo0=61, v0_hi0=81, v0_lo=100, v0_hi=120, v0_close_pos=0.2
        )
        rail = rail_for(req, row, 0)
        self.assertEqual(midpoint(rail, 1), 111)
        adjust(rail, "dividend", 1)
        adjust(rail, "split", 0.5)
        self.assertEqual(midpoint(rail, 1), 55)
        for bad in [dict(v0="absent"), dict(v0_close_pos=0.5)]:
            self.assertIsNone(rail_for(req, dict(row, **bad), 0))
        req["version"] = "1.8"
        row.update(v18_pass=True, v18_mid=105, v18_side="up", v18_slope=0.0)
        rail = rail_for(req, row, 0)
        adjust(rail, "dividend", 1)
        adjust(rail, "split", 0.5)
        self.assertEqual(midpoint(rail, 3), 52)
        row["v18_side"] = "down"
        self.assertIsNone(rail_for(req, row, 0))

    def test_fee_caps_and_budget(self):
        c = dict(self.cfg, feeFixed=1, feeShare=0.05, feeBps=5, feeMin=2, feeCap=1.0)
        self.assertAlmostEqual(fee_for(c, 1, 10), 0.1)
        self.assertAlmostEqual(fee_for(c, -100, 100), 11.0)
        model = NS(cost=lambda q, p: fee_for(c, q, p))
        self.assertEqual(affordable(10010.0, 100, model, False)[0], 99)
        quantity, total = affordable(10010.0, 100, model, True)
        self.assertLessEqual(total, 10010.0)
        self.assertGreater(quantity, 99.0)
        self.assertLess(quantity, 100.0)

    def test_conflict_stop_or_gain_and_gap_priority(self):
        bar = Bar(100, 108, 88, 102, 100)
        optimistic = dict(self.cfg, path="optimistic")
        self.assertEqual(bracket(self.cfg, self.guard, bar), ("stop:ambiguous", 95, 0))
        self.assertEqual(
            bracket(optimistic, self.guard, bar), ("take:ambiguous", 105, 105)
        )
        guard = dict(self.guard, age=2)
        self.assertEqual(
            bracket(self.cfg, guard, bar._replace(open=106)), ("take:gap", 106, 105)
        )
        self.assertEqual(
            bracket(optimistic, guard, bar._replace(open=90)), ("stop:gap", 90, 0)
        )

    def test_no_same_auction_exit_and_deadline(self):
        bar = Bar(105, 105, 101, 101, 10)
        self.assertIsNone(bracket(self.cfg, self.guard, bar))
        self.assertEqual(
            bracket(self.cfg, dict(self.guard, age=2), bar), ("take:gap", 105, 105)
        )
        self.assertEqual(
            bracket(dict(self.cfg, maxDays=1), self.guard, bar),
            ("timeout:close", 101, 0),
        )
        self.assertIsNone(
            bracket(self.cfg, dict(self.guard, age=9), bar._replace(open=102, high=104))
        )
        self.assertEqual(
            bracket(
                self.cfg, dict(self.guard, age=10), bar._replace(open=102, high=104)
            ),
            ("timeout:close", 101, 0),
        )
        self.assertEqual(
            bracket(self.cfg, dict(self.guard, age=11), bar), ("timeout:gap", 105, 0)
        )

    def test_midpoint_is_a_limit_not_a_market_order(self):
        guard = dict(self.guard, take=103.0001, mid=103.0001)
        self.assertIsNone(bracket(self.cfg, guard, Bar(100, 103.009, 96, 99, 10)))
        self.assertEqual(
            bracket(self.cfg, guard, Bar(100, 103.01, 96, 99, 10)),
            ("mid:range", 103.01, 103.01),
        )
        self.assertEqual(
            bracket(self.cfg, guard, Bar(105, 110, 104, 108, 10)),
            ("mid:range", 104, 103.01),
        )

    def test_missing_guard_and_fresh_rebalance(self):
        audit = ExecutionAudit(self.cfg)
        with self.assertRaisesRegex(ValueError, "触价条件"):
            audit.verify_guard("D", "X", self.guard, Bar(100, 106, 100, 101, 10), False)
        rule = dict(self.guard, age=2, fresh=True)
        audit.verify_guard("D", "X", rule, Bar(105, 105, 100, 101, 10), False)
        self.assertEqual(audit.stats["checkedBracketDays"], 1)

    def test_reconciler_rejects_auction_touch_and_wrong_time(self):
        audit = ExecutionAudit(self.cfg)
        fill = dict(
            kind="channel",
            symbol="X",
            phase="open",
            signal="T",
            date="D",
            qty=100,
            fill=105,
            fee=0,
            factors=dict(nextMiddle=105, openingLimit=104.99),
        )
        bars = {"X": Bar(105, 106, 100, 102, 10)}
        splits, divs = audit.actions("D", [], [])
        with self.assertRaisesRegex(ValueError, "开盘触中"):
            audit.fill(fill, bars, "D", "T", splits, divs)
        with self.assertRaisesRegex(ValueError, "次日"):
            audit.fill(fill, bars, "D", "U", splits, divs)

    def test_same_day_exit_open_exposure_and_cash_account(self):
        audit = ExecutionAudit(self.cfg)
        bars = {"X": Bar(100, 108, 98, 101, 10)}
        buy = dict(
            kind="open",
            symbol="X",
            phase="open",
            signal="T",
            date="D",
            qty=100,
            fill=100,
            fee=0,
        )
        sell = dict(
            kind="guard",
            symbol="X",
            phase="range",
            date="D",
            qty=-100,
            fill=105,
            factors=self.guard,
            detail="take:range",
            fee=0,
        )
        x = NS(
            days=[dict(date="T")],
            date="D",
            positions={},
            fills=[buy, sell],
            cash=100500,
            receivable=0,
            nav=lambda: 100500,
        )
        row = audit.observe(x, bars, [])
        self.assertAlmostEqual(row["openInvested"], 0.1)
        self.assertFalse(audit.positions)
        self.assertEqual(audit.stats["checkedPrices"], 2)
        with self.assertRaisesRegex(ValueError, "独立对账"):
            x.cash -= 2
            ExecutionAudit(self.cfg).observe(x, bars, [])

    def test_halt_and_delisting_are_not_fictitious_closes(self):
        audit = ExecutionAudit(self.cfg)
        audit.positions = {"X": 10}
        audit.cash -= 1000
        audit.marks = {"X": 100}
        x = NS(
            days=[dict(date="T")],
            date="D",
            positions={"X": dict(qty=10, value=1000)},
            fills=[],
            cash=99000,
            receivable=0,
            nav=lambda: 100000,
            warnings=set(),
        )
        self.assertEqual(
            audit.observe(x, {"X": Bar(0, 0, 0, 0, 0)}, [])["staleValue"], 1000
        )
        self.assertEqual(audit.stats["staleSymbols"], ["X"])
        audit.finish(x)
        self.assertTrue(any("归零" in w for w in x.warnings))
        with self.assertRaisesRegex(ValueError, "持仓跨越"):
            audit.observe(x, {}, [("X", "worthless_removal", 0)])

    def test_split_and_cash_dividend(self):
        audit = ExecutionAudit(self.cfg)
        audit.positions = {"X": 100}
        audit.marks = {"X": 20}
        audit.actions(
            "D",
            [("X", "split", 0.1), ("X", "dividend", 1.903516)],
            [("X", "dividend", 1.90), ("X", "split", 10)],
        )
        self.assertEqual(audit.positions["X"], 10)
        self.assertEqual(audit.marks["X"], 200)
        self.assertEqual(audit.cash, 100190)
        self.assertAlmostEqual(audit.stats["dividendDelta"], -0.3516)
        with self.assertRaisesRegex(ValueError, "股息"):
            audit.actions("D", [("X", "dividend", 1.0)], [])

    def test_late_split_and_stock_dividend_deduplication(self):
        from collections import defaultdict
        import tempfile
        import _duckdb

        with tempfile.TemporaryDirectory() as root, _duckdb.connect() as sql:
            f = str(Path(root) / "actions.parquet")
            sql.execute("""CREATE TABLE acts(ex_date VARCHAR,effective_date VARCHAR,process_date VARCHAR,
                symbol VARCHAR,action_type VARCHAR,rate DOUBLE,new_rate DOUBLE,old_rate DOUBLE,
                payable_date VARCHAR,action_id VARCHAR,ingested_at VARCHAR)""")
            sql.executemany(
                """INSERT INTO acts VALUES ('2026-11-30',NULL,?,?,?,?,?,?,NULL,?,NULL)""",
                [
                    ("2026-11-30", "DIT", "stock_dividend", 1.5, None, None, "1"),
                    ("2026-11-30", "DIT", "forward_split", None, 1.5, 1.0, "2"),
                    ("2026-12-01", "CRIS", "reverse_split", None, 1.0, 12.0, "3"),
                    ("2026-12-01", "X", "cash_dividend", 0.3, None, None, "4"),
                    ("2026-12-01", "X", "cash_dividend", 0.3, None, None, "5"),
                ],
            )
            sql.execute("COPY acts TO ? (FORMAT PARQUET)", [f])

            def load(days):
                feed = NS(
                    db=sql,
                    cfg={"market": True},
                    calendar=days,
                    files={"actions": [f]},
                    actions=defaultdict(list),
                    audit={},
                    bench=["SPY"],
                    warnings=set(),
                )
                read_timed_actions(feed)
                return feed

            days = ["2026-11-27", "2026-11-30", "2026-12-01"]
            early = load(days[:-1])
            whole = load(days)
            self.assertEqual(early.actions[days[1]], [("DIT", "split", 1.5)])
            self.assertEqual(early.actions[days[1]], whole.actions[days[1]])
            self.assertEqual(whole.audit["duplicateActions"], 2)
            self.assertCountEqual(
                whole.actions[days[-1]],
                [
                    ("CRIS", "late_split", 0.0, days[1]),
                    ("X", "late_dividend", 0.3, None, days[1]),
                ],
            )
            ledger = DatedIncome()
            ledger.last_held["CRIS"] = days[1]
            with self.assertRaisesRegex(ValueError, "late_split"):
                ledger.settle(
                    NS(date=days[-1], fills=[], history={}), whole.actions[days[-1]], {}
                )

    def test_rename_requires_known_effective_date_and_same_security(self):
        from collections import defaultdict
        import tempfile
        import _duckdb

        days = ["2026-05-27", "2026-05-28", "2026-05-29"]
        with tempfile.TemporaryDirectory() as root, _duckdb.connect() as db:
            f = str(Path(root) / "events.parquet")
            db.execute("""CREATE TABLE acts(ex_date VARCHAR,effective_date VARCHAR,process_date VARCHAR,
                symbol VARCHAR,action_type VARCHAR,rate DOUBLE,new_rate DOUBLE,old_rate DOUBLE,
                payable_date VARCHAR,action_id VARCHAR,related_symbol VARCHAR,cusip VARCHAR,related_cusip VARCHAR)""")
            db.executemany(
                """INSERT INTO acts VALUES
                (NULL,?, ?, ?, 'name_change', NULL,NULL,NULL,NULL,?,?,'82003F309',?)""",
                [
                    (days[1], days[0], "BEFORE", "published", "NEXT", "82003F309"),
                    (days[0], days[1], "LATE", "delayed", "NEW", "82003F309"),
                    (days[1], days[1], "SAME", "changed", "SAME", "82003F308"),
                    (days[1], days[1], "BAD", "unverified", "OTHER", None),
                ],
            )
            db.execute("COPY acts TO ? (FORMAT PARQUET)", [f])
            feed = NS(
                db=db,
                files={"actions": [f]},
                cfg={"market": True},
                calendar=days,
                audit={},
                actions=defaultdict(list),
                bench=["SPY"],
                warnings=set(),
            )
            read_timed_actions(feed)
            self.assertFalse(feed.actions[days[0]])
            codes = {e[0]: e[1] for e in feed.actions[days[1]]}
            self.assertEqual(
                codes,
                dict(
                    BEFORE="rename",
                    LATE="name_change",
                    SAME="name_change",
                    BAD="name_change",
                ),
            )
            held = DatedIncome()
            held.last_held["LATE"] = days[0]
            with self.assertRaisesRegex(ValueError, "name_change"):
                held.settle(
                    NS(date=days[1], fills=[], history={}),
                    [row for row in feed.actions[days[1]] if row[0] == "LATE"],
                    {},
                )


if __name__ == "__main__":
    unittest.main()
