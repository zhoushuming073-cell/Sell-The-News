import sys
import unittest
from math import fsum, sqrt
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "lab"))
from metrics import _attribution, _stress, summary


class _Engine:
    cfg = {"capital": 100.0, "benchmark": "SPY"}
    trades = []
    notional = 0.0
    fees = 0.0
    slippage = 0.0
    conflicts = 0

    def __init__(self, equity):
        self.positions = {"A": {"price": 12.0}}
        self.lots = {"A": [{"qty": 10.0, "basis": 10.0, "income": 1.0}]}
        self.days = [
            {
                "date": f"2024-01-{i + 1:02d}",
                "equity": value,
                "bench": {"SPY": benchmark},
                "holdings": [],
                "cash": value,
            }
            for i, (value, benchmark) in enumerate(equity)
        ]


class Metrics(unittest.TestCase):
    def test_institutional_risk_fields(self):
        engine = _Engine([(100, 100), (102, 101), (98, 99), (99, 100), (103, 102)])
        engine.notional = 10_000
        engine.fees = 2
        engine.slippage = 3
        result = summary(engine)
        self.assertEqual(result["maxDrawdownDays"], 2)
        self.assertGreater(result["var95"], 0)
        self.assertGreater(result["cvar95"], 0)
        self.assertIsNotNone(result["trackingError"])
        self.assertIsNotNone(result["information"])
        self.assertEqual(result["positiveDays"], 3)
        self.assertEqual(result["negativeDays"], 1)
        self.assertEqual(result["costBps"], 5)
        self.assertEqual(result["observations"], 5)
        self.assertLess(result["sharpeCi95Low"], result["sharpeCi95High"])
        self.assertGreaterEqual(result["sharpePValue"], 0)
        self.assertLessEqual(result["sharpePValue"], 1)
        self.assertEqual(result["openPositions"], 1)
        self.assertEqual(result["openPnl"], 21.0)
        daily = [100 / 100 - 1, 102 / 100 - 1, 98 / 102 - 1, 99 / 98 - 1, 103 / 99 - 1]
        downside_daily = sqrt(fsum(min(0, x) ** 2 for x in daily) / len(daily))
        expected = (fsum(daily) / len(daily) * 252) / (downside_daily * sqrt(252))
        self.assertAlmostEqual(result["sortino"], expected)

    def test_empty_report_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "没有有效交易日"):
            summary(_Engine([]))

    def test_stress_is_deterministic_and_cost_aware(self):
        engine = _Engine([(100, 100), (102, 101), (98, 99), (99, 100), (103, 102)])
        engine.notional = 10_000
        rows = _stress([0.01, -0.02, 0.03, -0.01, 0.02], 103, engine)
        self.assertEqual([row["name"] for row in rows], ["单日 -2σ", "历史最差日", "连续5日最差", "成本冲击 +10bp"])
        self.assertLess(rows[-1]["impact"], 0)
        self.assertAlmostEqual(rows[-1]["impact"], -10)

    def test_symbol_attribution_keeps_costs_and_contribution(self):
        trades = [
            {"symbol": "AAA", "gross": 12, "net": 10, "fee": 1, "slip": 1},
            {"symbol": "AAA", "gross": -4, "net": -5, "fee": 0.5, "slip": 0.5},
            {"symbol": "BBB", "gross": 2, "net": 1.5, "fee": 0.5, "slip": 0},
        ]
        rows = _attribution(trades, 100)
        self.assertEqual([row["symbol"] for row in rows], ["AAA", "BBB"])
        self.assertEqual(rows[0]["trades"], 2)
        self.assertAlmostEqual(rows[0]["net"], 5)
        self.assertAlmostEqual(rows[0]["contribution"], 0.05)
        self.assertAlmostEqual(rows[0]["winRate"], 0.5)


if __name__ == "__main__":
    unittest.main()
