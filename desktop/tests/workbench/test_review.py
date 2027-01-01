"""Private fixture ledgers only. The live store never receives past forecasts."""

import datetime as dt
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "research" / "integrated"))
import agent
import agent_factors as af
import agent_review as ar
from common import Store, stamp


def day(n):
    return (dt.date(2025, 1, 1) + dt.timedelta(days=n)).isoformat()


def signals(positive=True):
    f = {k: af.missing("unavailable") for k in af.NAMES}
    f["news"] = af.describe(1 if positive else -1, 1, stamp(day(0)), "A")
    f["fund"] = af.describe(-1 if positive else 1, 1, stamp(day(0)), "B")
    f["market"] = af.describe(0.2, 1, stamp(day(0)), "C")
    return f


class Review(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.s = Store(t.name)
        self.addCleanup(self.s.db.close)
        agent.setup(self.s)
        self.days = [
            day(i) for i in range(1, 190) if dt.date.fromisoformat(day(i)).weekday() < 5
        ]
        self.e = SimpleNamespace(
            watchlist=lambda: ["AAA", "BBB"], automatic=lambda: True
        )
        self.bars = {
            sym: [
                (d, 110 if sym == "AAA" else 102, 123, stamp(d + "T16:10"), 100)
                for d in self.days
            ]
            for sym in ["AAA", "SPY"]
        }
        self.at = stamp(self.days[-1] + "T17:00")

    def lock(self, i=0, sym="AAA", positive=True, clock="09:00"):
        entry = self.days[i]
        issued = stamp(entry + "T" + clock)
        f = signals(positive)
        w = ar.profile(self.s, sym, issued, True)
        r = af.rating(f, issued, w)
        x = {
            "symbol": sym,
            "at": issued,
            "price": 100,
            "day": self.days[i - 1] if i else day(0),
            "factors": f,
            "events": [],
            "missing": ["valuation", "macro", "industry"],
            "flags": [],
            "ratings": r,
            "baseline": af.rating(f, issued),
            "weights": w,
        }
        with self.s.db:
            agent.save(self.s, x)
            ar.lock(self.s, agent.stock(self.s, sym), entry, issued)
        return x

    def settle(self, at=None):
        with self.s.db:
            ar.settle(self.s, self.bars, self.days, at or self.at)

    def rows(self, h="short", at=None):
        return ar.ledger(self.s, "AAA", h, at or self.at)

    def test_us_calendar_and_dst(self):
        days = ["2026-03-06", "2026-03-09", "2026-03-10"]
        self.assertEqual(ar.next_open(days, "2026-03-06T14:29:59+00:00"), days[0])
        self.assertEqual(ar.next_open(days, "2026-03-06T14:30:00+00:00"), days[1])
        self.assertEqual(ar.next_open(days, "2026-03-09T13:30:00+00:00"), days[2])
        self.assertIsNone(ar.next_open(days, stamp("2026-03-11")))
        self.assertIsNone(ar.maturity(days, days[0], "short"))
        self.assertIsNone(ar.maturity(self.days, "2025-01-04", "short"))

    def test_no_late_or_replaced_calls(self):
        self.lock(sym="BBB", clock="09:30")
        self.assertFalse(ar.ledger(self.s, "BBB", "short", self.at))
        first = self.lock()
        self.lock(positive=False, clock="09:10")
        self.assertEqual(len(self.rows()), 1)
        self.assertEqual(self.rows()[0]["value"], first["ratings"]["short"]["value"])
        self.assertEqual(self.rows()[0]["signals"]["news"], 1)
        self.assertFalse(self.rows(at=stamp(self.days[0] + "T08:59")))

    def test_exact_horizon_and_availability(self):
        self.lock()
        end = self.days[4]
        self.settle(stamp(end + "T16:05"))
        self.assertIsNone(self.rows()[0]["outcome"])
        self.settle(stamp(end + "T16:11"))
        row = self.rows()[0]
        self.assertEqual(row["end"], end)
        self.assertAlmostEqual(row["outcome"]["actual"], 0.1)
        self.assertAlmostEqual(row["outcome"]["spy"], 0.02)
        self.assertIsNone(self.rows(at=stamp(end + "T16:10"))[0]["outcome"])
        self.assertIsNone(self.rows("medium")[0]["outcome"])
        self.settle()
        self.assertEqual(self.rows("medium")[0]["end"], self.days[20])
        self.assertEqual(self.rows("long")[0]["end"], self.days[125])

    def test_require_endpoint_and_benchmark_and_never_restate(self):
        self.lock()
        row = self.bars["SPY"].pop(4)
        self.settle()
        self.assertIsNone(self.rows()[0]["outcome"])
        self.bars["SPY"].insert(4, row)
        self.settle()
        captured = self.rows()
        self.bars["AAA"][4] = (self.days[4], 25, 100, self.at, 50)
        self.settle()
        self.assertEqual(self.rows(), captured)

    def test_five_overlapping_predictions_are_only_one_vote(self):
        for i in range(5):
            self.lock(i)
        self.settle()
        fit = ar.train(self.rows(), "short")
        self.assertEqual(fit["windows"], 1)
        self.assertEqual(fit["weights"], af.WEIGHTS["short"])

    def test_walk_forward_individual_stock_and_period(self):
        for i in range(0, 25, 5):
            cut = self.lock(i)
            self.assertEqual(cut["weights"]["short"], af.WEIGHTS["short"])
            self.settle(stamp(self.days[i + 4] + "T17:00"))
        before = ar.profile(self.s, "AAA", stamp(self.days[24] + "T16:59"), True)
        self.assertEqual(before, af.WEIGHTS)
        next_cut = self.lock(25)
        w = next_cut["weights"]
        self.assertGreater(w["short"][0], 30)
        self.assertLess(w["short"][1], 10)
        self.assertEqual(w["short"][2], 5)
        self.assertEqual(w["medium"], af.WEIGHTS["medium"])
        self.assertNotEqual(
            next_cut["ratings"]["short"]["value"],
            next_cut["baseline"]["short"]["value"],
        )
        self.assertEqual(ar.profile(self.s, "BBB", self.at, True), af.WEIGHTS)
        self.assertEqual(ar.profile(self.s, "AAA", self.at, False), af.WEIGHTS)
        self.assertEqual(ar.metrics(self.rows(), "short")["paired"], 0)
        self.settle()
        summary = ar.metrics(self.rows(), "short")
        self.assertEqual(summary["paired"], 1)
        self.assertLess(summary["dynamicLoss"], summary["baseLoss"])
        self.assertEqual(summary["issued"]["hit"], 1)
        self.assertEqual(self.rows()[0]["weights"], af.WEIGHTS["short"])

    def test_missing_factors_and_bounds(self):
        rows = [
            {
                "entry": day(i),
                "end": day(i),
                "signals": {"market": 1, "fund": -1, **({"news": 1} if i < 2 else {})},
                "outcome": {"actual": 0.3},
            }
            for i in range(100)
        ]
        for h in ar.DAYS:
            fit = ar.train(rows, h)
            self.assertEqual(len(fit["used"]), 60)
            self.assertAlmostEqual(sum(fit["weights"]), 100)
            self.assertEqual(fit["weights"][0], af.WEIGHTS[h][0])
            for a, b in zip(af.WEIGHTS[h], fit["weights"]):
                self.assertLessEqual(abs(a - b), 0.25 * a + 0.0001)

    def test_non_directional_is_not_a_hit(self):
        rows = [
            {"value": 50, "base": 52, "adaptive": False, "outcome": {"actual": 0.1}},
            {"value": 80, "base": 54, "adaptive": False, "outcome": {"actual": 0}},
        ]
        m = ar.metrics(rows, "short")
        self.assertIsNone(m["issued"]["hit"])
        self.assertEqual(m["fixed"]["n"], 1)
        self.assertIsNone(m["dynamicLoss"])

    def test_desktop_review_boundary(self):
        self.lock()
        opts = {"action": "review", "symbol": "AAA", "horizon": "short"}
        with self.assertRaises(ValueError):
            agent.run(self.s, self.e, dict(opts, symbol="CCC"), {})
        with self.assertRaises(ValueError):
            agent.run(self.s, self.e, dict(opts, horizon="oops"), {})
        with self.s.db:
            agent.put(self.s, "calendar", self.days)
        agent.run(
            self.s, self.e, {"action": "setting", "name": "learnOn", "value": False}, {}
        )
        data = agent.run(self.s, self.e, opts, {})
        self.assertFalse(data["enabled"])
        self.assertEqual(data["records"][0]["end"], self.days[4])
        self.assertEqual(data["summary"]["settled"], 0)
