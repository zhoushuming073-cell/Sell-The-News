import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "research" / "integrated"))
import agent_factors as af
import shadow
from common import Store, encode

AT = "2026-05-01T16:00:00+00:00"


class Shadow(unittest.TestCase):
    def setUp(self):
        t = self.enterContext(tempfile.TemporaryDirectory())
        self.s = Store(t)
        self.addCleanup(self.s.db.close)
        self.row = {
            "symbol": "AAA",
            "price": 10,
            "flags": [],
            "baseline": {},
            "factors": {k: af.describe(0.5, 1, AT, k) for k in reversed(af.NAMES)},
        }

    def test_named_order(self):
        x = shadow.evaluate(self.s, self.row, {}, AT)
        self.assertNotIn("news", x["bands"]["swing"]["parts"])
        self.assertEqual(x["bands"]["impact"]["parts"]["fund"], 1.25)
        self.assertEqual(x["bands"]["quality"]["parts"]["fund"], 10)

    def test_one_event_marginal(self):
        v = {
            "time": AT,
            "impact_horizon": 24,
            "verifiedSpan": True,
            "stage": "结果",
            "evidence": "signed",
            "event_type": "商业合同",
            "materiality": 1,
            "confidence": 1,
            "relevance": 1,
            "direction": -1,
            "risk_flags": [],
            "event_id": "story",
            "reports": 9,
        }
        x = shadow.evaluate(self.s, self.row, {"story": v}, AT)
        self.assertEqual(x["events"][0]["marginal"], -12.5)

    def test_no_negative_pe_or_future_leak(self):
        for date, income in [(AT, -100), ("2026-06-01T12:00:00+00:00", 200)]:
            info = {
                "form": "10-K",
                "metrics": {
                    "shares": 1000,
                    "income": income,
                    "revenue": 500,
                    "operating": -10,
                    "capex": 5,
                },
            }
            self.s.put(
                "sec",
                "AAA",
                "annual",
                "2025-12-31",
                date,
                date,
                "issuer",
                encode(info),
                info,
            )
        m, risks, _ = shadow.finance(self.s, "AAA", AT, 10)
        self.assertNotIn("PE 近似", m)
        self.assertIn("年报亏损", risks)
        self.assertEqual(m["自由现金流"], -15)

    def test_unknown_amounts(self):
        event = {
            "verifiedSpan": True,
            "stage": "公告",
            "event_type": "商业合同",
            "evidence": "contract worth $3 million",
        }
        self.assertEqual(shadow.magnitude(event, {"营收": 6000000})["relative"], 0.5)
        self.assertIsNone(
            shadow.magnitude(dict(event, stage="初步"), {"营收": 6000000})
        )
        self.assertIsNone(shadow.magnitude(event, {"营收": 0}))
