"""Offline checks for the stateless signals API."""

import datetime as dt
import json
import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "research" / "integrated"))
from signals import evaluate

AT = "2025-03-10T20:00:00Z"
BAR = {
    "date": "2025-03-10",
    "open": 99,
    "close": 100,
    "high": 103,
    "low": 97,
    "volume": 100,
    "available": AT,
}
FACTORS = {
    k: {"available": AT, "confidence": 1, "score": v}
    for k, v in (("news", 1), ("valuation", -1), ("industry", 0), ("macro", 0))
}
LABEL = {
    "date": BAR["date"],
    "available": AT,
    "asOf": "2025-03-10T13:29:59Z",
    "scores": {"news": 1, "valuation": -1},
    "actual": 1,
}


class Signals(unittest.TestCase):
    def test_equal_prior_and_mixed_evidence(self):
        r = evaluate(AT, [BAR], FACTORS, [])
        self.assertEqual((r["buy"], r["sell"]), (25, 25))
        self.assertEqual(r["weights"], dict.fromkeys(FACTORS, 0.25))
        self.assertEqual((r["support"], r["resistance"]), (97, 103))
        self.assertIsNone(r["atr14"])

    def test_partial_coverage_and_neutral(self):
        partial = {"news": dict(FACTORS["news"], confidence=0.4)}
        r = evaluate(AT, [BAR], partial, [])
        self.assertEqual(r["weights"]["news"], 1)
        self.assertAlmostEqual(r["coverage"], 0.1)
        self.assertEqual((r["buy"], r["sell"]), (10, 0))
        neutral = evaluate(AT, [BAR], {"industry": FACTORS["industry"]}, [])
        self.assertEqual((neutral["buy"], neutral["sell"]), (0, 0))

    def test_no_evidence(self):
        for changes in (
            {"score": None},
            {"score": True},
            {"score": float("nan")},
            {"confidence": -1},
            {"confidence": 1.1},
            {"confidence": 0},
            {"available": "2025-03-10T16:01:00-04:00"},
            {"available": None},
        ):
            f = dict(FACTORS["news"], **changes)
            r = evaluate(AT, [BAR], {"news": f}, [])
            self.assertIsNone(r["buy"])
            self.assertEqual(sum(r["weights"].values()), 0)
            self.assertEqual(r["support"], 97)
            self.assertTrue(r["warnings"])
            json.dumps(r, allow_nan=False)

    def test_invalid_or_unseen_price(self):
        for bars in (
            [],
            [dict(BAR, low=101)],
            [dict(BAR, volume=-1)],
            [dict(BAR, available="2025-03-10T20:00:01Z")],
            [dict(BAR, available="2025-03-10T19:59:59Z")],
        ):
            r = evaluate(AT, bars, FACTORS, [])
            self.assertIsNone(r["buy"])
            self.assertIsNone(r["resistance"])
        self.assertIsNone(evaluate(AT[:-1], [BAR], FACTORS, [])["sell"])

    def test_et_age_and_price_revisions(self):
        valid = evaluate("2025-03-16T03:59Z", [BAR], FACTORS, [])
        self.assertEqual(valid["buy"], 25)
        delayed = dict(BAR, available="2025-03-16T04:00Z")
        self.assertIsNone(evaluate(delayed["available"], [delayed], FACTORS, [])["buy"])
        revised = dict(BAR, high=106, available="2025-03-10T20:01Z")
        self.assertEqual(evaluate(AT, [revised, BAR], FACTORS, [])["pivot"], 100)
        self.assertEqual(
            evaluate(revised["available"], [revised, BAR], FACTORS, [])["pivot"], 101
        )

    def test_discounted_loss_and_deduplication(self):
        later = dict(LABEL, asOf="2025-03-10T13:29:59.5Z", scores={"news": -1})
        r = evaluate(AT, [BAR], FACTORS, [later, LABEL, LABEL])
        self.assertEqual(r["settled"], 1)
        w = r["weights"]
        self.assertAlmostEqual(sum(w.values()), 1)
        self.assertAlmostEqual(w["news"] / w["valuation"], math.exp(0.25))
        self.assertEqual(w["industry"], w["macro"])
        old = dict(
            LABEL,
            date="2025-02-07",
            asOf="2025-02-07T14:29Z",
            available="2025-02-07T21:00Z",
        )
        aged = evaluate(AT, [BAR], FACTORS, [old])["weights"]
        self.assertAlmostEqual(
            aged["news"] / aged["valuation"], math.exp(0.25 * 2 ** (-31 / 30))
        )
        self.assertGreater(r["buy"], r["sell"])

    def test_reject_lookahead_and_ambiguous_labels(self):
        for history in (
            [dict(LABEL, asOf="2025-03-10T13:30Z")],
            [dict(LABEL, available="2025-03-10T19:55Z")],
            [dict(LABEL, available="2025-03-10T20:01Z")],
            [dict(LABEL, actual=-1), LABEL],
            [dict(LABEL, scores={"macro": -2})],
        ):
            r = evaluate(AT, [BAR], FACTORS, history)
            self.assertEqual(r["settled"], 0)
            self.assertEqual(r["buy"], 25)

    def test_atr_includes_gaps_and_excludes_duplicates(self):
        rows = []
        for i in range(21):
            day = dt.date(2025, 3, 10) - dt.timedelta(days=i)
            if day.weekday() < 5:
                price = 100 if not rows else 90
                rows.append(
                    dict(
                        BAR,
                        date=str(day),
                        open=price,
                        high=price,
                        low=price,
                        close=price,
                    )
                )
        r = evaluate(AT, [*reversed(rows), rows[0]], FACTORS, [])
        self.assertAlmostEqual(r["atr14"], 10 / 14)
        self.assertAlmostEqual(r["support"], 100 - 5 / 14)
        self.assertAlmostEqual(r["resistance"], 100 + 5 / 14)
        self.assertIsNone(evaluate(AT, rows[:1], FACTORS, [])["support"])
