import unittest

from research.integrated.factor_quality import report


class FactorQualityTest(unittest.TestCase):
    def test_neutralizes_group_means_and_reports_ic(self):
        rows = [
            {"symbol": "A", "factor": 1.0, "forward_return": 0.01, "industry": "tech"},
            {"symbol": "B", "factor": 2.0, "forward_return": 0.02, "industry": "tech"},
            {"symbol": "C", "factor": 10.0, "forward_return": 0.03, "industry": "bank"},
            {"symbol": "D", "factor": 12.0, "forward_return": 0.04, "industry": "bank"},
        ]
        out = report(rows, min_group_size=2)
        self.assertEqual(out["sample"]["valid"], 4)
        self.assertEqual(out["sample"]["coverage"], 1.0)
        self.assertAlmostEqual(out["neutral_group_exposure"], 0.0, places=7)
        self.assertGreater(out["rank_ic"], 0.9)
        self.assertEqual(out["groups"]["tech"]["n"], 2)
        self.assertTrue(all(not row["fallback"] for row in out["rows"]))

    def test_invalid_rows_are_counted_and_small_group_falls_back(self):
        rows = [
            {"symbol": "A", "factor": 1, "forward_return": 0.1, "industry": "tech"},
            {"symbol": "B", "factor": None, "forward_return": 0.2, "industry": "tech"},
            {"symbol": "C", "factor": 2, "forward_return": 0.3, "industry": "bank"},
        ]
        out = report(rows, min_group_size=2)
        self.assertEqual(out["sample"]["total"], 3)
        self.assertEqual(out["sample"]["valid"], 2)
        self.assertLess(out["sample"]["coverage"], 0.8)
        self.assertTrue(any("覆盖率" in warning for warning in out["warnings"]))
        self.assertTrue(any(row["fallback"] for row in out["rows"]))

    def test_aliases_and_bad_group_size(self):
        out = report(
            [
                {"ticker": "A", "score": 0.1, "ret": 0.01, "sector": "x"},
                {"ticker": "B", "score": 0.2, "ret": 0.02, "sector": "x"},
                {"ticker": "C", "score": 0.3, "ret": 0.03, "sector": "x"},
            ],
            min_group_size=1,
        )
        self.assertEqual(out["rows"][0]["symbol"], "A")
        self.assertEqual(out["group"], "industry")
        with self.assertRaises(ValueError):
            report([], min_group_size=0)


if __name__ == "__main__":
    unittest.main()
