"""Point-in-time confirmation gates have a separate denominator from raw probabilities."""

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "research"))
import macro_model as model

OPEN = "9999-12-31"


def item(cut, target, p, confirmed):
    return {
        "cut": cut,
        "cycle": {"target": target, "p": p, "confirmed": confirmed, "base": 0.1},
    }


class Confirmation(unittest.TestCase):
    def test_window_uses_seven_months_and_original_vintage_only(self):
        data = {
            "PCEC96": {
                "rows": [
                    ["2005-01-01", "2005-02-09", OPEN, 200.0],
                    ["2004-06-01", "2005-01-01", OPEN, 50.0],
                    ["2004-12-01", "2005-01-05", "2005-02-09", 150.0],
                    ["2004-12-01", "2005-02-10", OPEN, 777.0],
                    ["2004-11-01", "2005-01-01", "2005-02-08", 119.0],
                    ["2004-11-01", "2005-02-09", OPEN, None],
                    ["2004-07-01", "2005-01-01", OPEN, 99.0],
                    ["2004-05-01", "2005-01-01", OPEN, 2.0],
                ]
            },
            "PAYEMS": {
                "through": "2005-02-08",
                "rows": [["2004-12-01", "2005-01-01", OPEN, 12.0]],
            },
            "CE16OV": {
                "since": "2005-02-10",
                "rows": [["2004-12-01", "2005-01-01", OPEN, 12.0]],
            },
            "GS10": {"rows": [["2004-12-01", "2005-01-01", OPEN, 4.0]]},
        }
        panel = model.VintagePanel(data)
        points = panel.breadth_points("2005-02-09", "2004-12-01")
        self.assertEqual(set(points), set(model.BREADTH))
        self.assertEqual(
            points["PCEC96"],
            {
                "2004-06-01": (50.0, "2005-01-01"),
                "2004-07-01": (99.0, "2005-01-01"),
                "2004-12-01": (150.0, "2005-01-05"),
            },
        )
        self.assertFalse(points["PAYEMS"])
        self.assertFalse(points["CE16OV"])
        newer = panel.breadth_points("2005-02-10", "2004-12-01")
        self.assertEqual(newer["PCEC96"]["2004-12-01"], (777.0, "2005-02-10"))
        self.assertEqual(panel.matrix("2005-02-09")[1].shape[1], len(model.TRAIN))

    def test_first_target_including_abstentions_and_no_immature_outcomes(self):
        truth = {
            "2004-12-01": 1,
            "2005-01-01": 1,
            "2005-02-01": 1,
            "2005-03-01": 0,
            "2005-04-01": 0,
            "2005-05-01": 0,
        }
        rows = [
            item("2005-02-28", "2004-12-01", 0.96, True),
            item("2005-01-31", "2004-12-01", 0.85, False),
            item("2005-02-28", "2005-01-01", 0.50, True),
            item("2005-03-31", "2005-02-01", 0.21, True),
            item("2005-04-30", "2005-03-01", 0.53, True),
            item("2005-05-31", "2005-04-01", 0.95, False),
            item("2005-06-30", "2005-05-01", 0.01, True),
            item("2005-07-31", "2005-06-01", 0.98, True),
        ]
        result = model.evaluate_confirmation(rows, truth)
        self.assertEqual(
            result,
            {
                "n": 6,
                "confirmed": 4,
                "abstained": 2,
                "recessionN": 3,
                "hit": 1,
                "missed": 1,
                "skipped": 1,
                "falseAlarms": 1,
            },
        )
        self.assertEqual(model.evaluate_path(rows, truth, "cycle")["n"], result["n"])
        self.assertIsNone(model.evaluate_confirmation(rows, {}))
        self.assertIsNone(model.evaluate_confirmation([], truth))

    def test_callback_reestimates_cached_labels_uses_each_origin_and_excludes_partial_month(
        self,
    ):
        panel = model.VintagePanel(
            {
                "PAYEMS": {
                    "rows": [
                        ["2004-12-01", "2005-01-01", "2005-01-31", 10],
                        ["2004-12-01", "2005-02-01", OPEN, 40],
                    ]
                }
            }
        )
        current = {
            "period": "2004-12-01",
            "probability": 0.51,
            "base": 0.09,
            "available": ["PAYEMS"],
        }
        seen = []

        def confirm(date, activity, points):
            self.assertEqual(activity, current)
            value = points["PAYEMS"]["2004-12-01"][0]
            seen.append((date, value))
            return ("收缩占优", True) if value > 20 else ("待确认", False)

        truth = {"2004-12-01": 1}
        with patch.object(panel, "estimate", return_value=(current, None, {})):
            raw = model.walk(panel, "2005-03-20", truth)
            self.assertIsNone(raw["confirmation"])
            out = model.walk(
                panel, "2005-03-20", truth, raw["history"], confirm=confirm
            )
        self.assertEqual(seen, [("2005-01-31", 10), ("2005-02-28", 40)])
        self.assertEqual(
            [r["cycle"]["label"] for r in out["history"]], ["待确认", "收缩占优"]
        )
        self.assertEqual(out["confirmation"]["skipped"], 1)
        self.assertEqual(out["confirmation"]["confirmed"], 0)
        self.assertEqual(out["activity"], raw["activity"])
        self.assertNotIn("label", raw["history"][0]["cycle"])


if __name__ == "__main__":
    unittest.main()
