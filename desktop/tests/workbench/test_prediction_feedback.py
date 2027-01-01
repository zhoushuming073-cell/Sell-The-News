import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "research" / "integrated"))
import agent_review
import memory
import prediction_feedback
from common import Store


class PredictionFeedback(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(self.tmp.name)
        self.addCleanup(self.store.db.close)
        memory.setup(self.store)
        self.store.db.execute(
            "CREATE TABLE agent_snap(id INTEGER PRIMARY KEY, symbol TEXT, at TEXT, sig TEXT, body TEXT)"
        )
        agent_review.setup(self.store)
        with self.store.db:
            self.store.db.execute("INSERT INTO agent_snap VALUES(?,?,?,?,?)", (1, "AAA", "2026-01-01T00:00:00+00:00", "sig", "{}"))
            self.store.db.execute("INSERT INTO agent_call VALUES(?,?,?,?,?,?)", ("AAA", "short", "2026-01-02", "2026-01-01T00:00:00+00:00", 1, json.dumps({"value": 70, "base": 65, "signals": {}})))
            self.store.db.execute("INSERT INTO agent_outcome VALUES(?,?,?,?,?,?)", ("AAA", "short", "2026-01-02", "2026-01-09", "2026-01-10T00:00:00+00:00", json.dumps({"actual": 0.05, "spy": 0.01})))

    def test_feedback_is_idempotent_and_scores_brier(self):
        first = prediction_feedback.remember_feedback(self.store, symbol="AAA", as_of="2026-01-11T00:00:00+00:00")
        second = prediction_feedback.remember_feedback(self.store, symbol="AAA", as_of="2026-01-11T00:00:00+00:00")
        self.assertEqual(len(first), 1)
        self.assertEqual(first[0]["memory_fact_id"], second[0]["memory_fact_id"])
        self.assertEqual(first[0]["target"], 1)
        self.assertLess(first[0]["brier"], 0.5)

    def test_future_settlement_is_hidden(self):
        self.assertEqual(prediction_feedback.feedback(self.store, symbol="AAA", as_of="2026-01-09T00:00:00+00:00"), [])
        prediction_feedback.remember_feedback(self.store, symbol="AAA", as_of="2026-01-11T00:00:00+00:00")
        self.assertEqual(len(prediction_feedback.feedback(self.store, symbol="AAA", as_of="2026-01-11T00:00:00+00:00")), 1)

    def test_summary_calibration(self):
        prediction_feedback.remember_feedback(self.store, symbol="AAA", as_of="2026-01-11T00:00:00+00:00")
        report = prediction_feedback.summary(self.store, symbol="AAA", horizon="short", as_of="2026-01-11T00:00:00+00:00")
        self.assertEqual(report["count"], 1)
        self.assertEqual(report["hit_rate"], 1.0)
        self.assertTrue(report["calibration"])


if __name__ == "__main__":
    unittest.main()
