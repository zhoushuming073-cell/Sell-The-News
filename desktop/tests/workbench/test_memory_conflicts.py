"""Conflict grouping keeps both PIT evidence sides and explains confidence."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "research" / "integrated"))
import memory
import memory_conflicts
from common import Store

T0 = "2026-01-01T00:00:00+00:00"
T1 = "2026-01-02T00:00:00+00:00"
T2 = "2026-01-03T00:00:00+00:00"


class Conflicts(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(self.tmp.name)
        self.addCleanup(self.store.db.close)
        memory.setup(self.store)

    def test_opposing_sources_are_preserved_and_lower_confidence(self):
        memory.add_fact(self.store, entity_type="symbol", entity_key="AAA", fact_type="thesis", value={"score": 0.8, "text": "up"}, available_at=T0, source="model-a", confidence=0.9)
        memory.add_fact(self.store, entity_type="symbol", entity_key="AAA", fact_type="thesis", value={"score": -0.7, "text": "down"}, available_at=T0, source="model-b", confidence=0.8)
        rows = memory_conflicts.conflicts(self.store, entity_type="symbol", entity_key="AAA", fact_type="thesis", as_of=T1)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["status"], "conflict")
        self.assertEqual(row["source_count"], 2)
        self.assertLess(row["confidence"], 0.9)
        self.assertIn("相反证据", row["recommendation"])

    def test_consensus_and_future_isolation(self):
        memory.add_fact(self.store, entity_type="symbol", entity_key="AAA", fact_type="risk", value={"direction": "negative"}, available_at=T0, source="sec", confidence=0.9)
        memory.add_fact(self.store, entity_type="symbol", entity_key="AAA", fact_type="risk", value={"direction": "negative"}, available_at=T0, source="ir", confidence=0.8)
        memory.add_fact(self.store, entity_type="symbol", entity_key="AAA", fact_type="risk", value={"direction": "positive"}, available_at=T2, source="future", confidence=1.0)
        rows = memory_conflicts.resolve(self.store, entity_type="symbol", entity_key="AAA", fact_type="risk", as_of=T1)
        self.assertEqual(rows[0]["status"], "consensus")
        self.assertEqual(rows[0]["direction"], "negative")
        self.assertEqual(rows[0]["source_count"], 2)
        self.assertEqual(memory_conflicts.conflicts(self.store, entity_type="symbol", entity_key="AAA", fact_type="risk", as_of=T1), [])

    def test_explain_returns_evidence_and_missing(self):
        self.assertEqual(memory_conflicts.explain(self.store, entity_type="symbol", entity_key="AAA", fact_type="none")["status"], "missing")
        memory.add_fact(self.store, entity_type="symbol", entity_key="AAA", fact_type="risk", value="看涨", available_at=T0, source="manual")
        result = memory_conflicts.explain(self.store, entity_type="symbol", entity_key="AAA", fact_type="risk", as_of=T1)
        self.assertEqual(result["direction"], "positive")
        self.assertEqual(result["evidence"][0]["source"], "manual")


if __name__ == "__main__":
    unittest.main()
