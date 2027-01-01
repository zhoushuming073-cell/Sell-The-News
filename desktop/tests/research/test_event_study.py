import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "research" / "integrated"))
import event_study


class EventStudy(unittest.TestCase):
    def test_point_in_time_window_and_abnormal_return(self):
        bars = [
            {"date": "2025-08-01", "close": 100, "available": "2025-08-01T20:00:00+00:00"},
            {"date": "2025-08-04", "close": 105, "available": "2025-08-04T20:00:00+00:00"},
            {"date": "2025-08-05", "close": 110, "available": "2025-08-05T20:00:00+00:00"},
        ]
        benchmark = [
            {"date": "2025-08-01", "close": 100},
            {"date": "2025-08-04", "close": 102},
            {"date": "2025-08-05", "close": 103},
        ]
        out = event_study.study(
            [{
                "published": "2025-08-04T08:00:00-04:00",
                "available": "2025-08-04T08:01:00-04:00",
                "headline": "results",
                "actual": 1.2,
                "estimate": 1.0,
            }],
            bars,
            benchmark,
            at="2025-08-06T12:00:00-04:00",
            windows=(1,),
        )
        self.assertEqual(out["summary"]["events"], 1)
        self.assertAlmostEqual(out["events"][0]["windows"]["1"]["return"], 0.05)
        self.assertAlmostEqual(out["events"][0]["windows"]["1"]["abnormal"], 0.03)
        self.assertAlmostEqual(out["events"][0]["surprise"], 0.2)

    def test_future_event_is_excluded_and_bad_date_warns(self):
        bars = [{"date": "2025-08-01", "close": 100}]
        out = event_study.study(
            [
                {"published": "2025-08-03T08:00:00+00:00", "headline": "future"},
                {"published": "bad", "headline": "bad"},
            ],
            bars,
            at="2025-08-02T12:00:00+00:00",
        )
        self.assertEqual(out["summary"]["events"], 0)
        self.assertEqual(out["warnings"], [])


if __name__ == "__main__":
    unittest.main()
