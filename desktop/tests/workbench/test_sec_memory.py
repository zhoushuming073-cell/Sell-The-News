"""SEC fundamental comparisons are persisted as immutable PIT memory facts."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "research" / "integrated"))
import agent_factors as af
from common import Store, encode

AT = "2026-05-01T16:00:00+00:00"
FUTURE = "2026-05-02T16:00:00+00:00"


class SecMemory(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.s = Store(self.tmp.name)
        self.addCleanup(self.s.db.close)

    def put(self, period, form, metrics, available=AT):
        data = {"form": form, "metrics": metrics}
        self.s.put("sec", "AAA", period + form, period, available, available, "SEC", encode(data), data)

    def test_fundamentals_persist_comparison(self):
        self.put("2026-03-31", "10-Q", {"revenue": 125, "income": 25, "operating": 30, "gross": 50, "liabilities": 40, "assets": 100})
        self.put("2025-03-31", "10-Q", {"revenue": 100, "income": 20, "operating": 20, "gross": 45, "liabilities": 35, "assets": 100})
        result = af.fundamentals(self.s, "AAA", AT)
        self.assertIsNotNone(result["score"])
        facts = af.fundamental_memory(self.s, "AAA", AT)
        self.assertEqual(len(facts), 1)
        self.assertEqual(facts[0]["value"]["period"], "2026-03-31")
        self.assertEqual(facts[0]["value"]["prior_metrics"]["revenue"], 100)
        self.assertEqual(facts[0]["source"], "SEC")
        self.assertEqual(result["memory_fact_id"], facts[0]["id"])

    def test_future_sec_fact_is_hidden(self):
        self.put("2026-03-31", "10-Q", {"revenue": 125, "income": 25, "operating": 30, "gross": 50, "liabilities": 40, "assets": 100}, FUTURE)
        self.put("2025-03-31", "10-Q", {"revenue": 100, "income": 20, "operating": 20, "gross": 45, "liabilities": 35, "assets": 100}, FUTURE)
        result = af.fundamentals(self.s, "AAA", AT)
        self.assertIsNone(result["score"])
        self.assertEqual(af.fundamental_memory(self.s, "AAA", AT), [])


if __name__ == "__main__":
    unittest.main()
