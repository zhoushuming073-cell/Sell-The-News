"""PIT and revision-chain guarantees for Agent memory."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "research" / "integrated"))
import memory
from common import Store

T0 = "2026-01-01T00:00:00+00:00"
T1 = "2026-01-02T00:00:00+00:00"
T2 = "2026-01-03T00:00:00+00:00"
T3 = "2026-01-04T00:00:00+00:00"


class MemoryPIT(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(self.tmp.name)
        self.addCleanup(self.store.db.close)
        memory.setup(self.store)

    def test_revision_is_visible_only_after_available_at(self):
        original = memory.add_fact(
            self.store, entity_type="symbol", entity_key="AAA", fact_type="eps",
            value={"value": 1.0}, valid_from=T0, available_at=T0, source="sec",
        )
        revised = memory.add_fact(
            self.store, entity_type="symbol", entity_key="AAA", fact_type="eps",
            value={"value": 0.8}, valid_from=T0, available_at=T2, source="sec",
            revision_of=original,
        )
        self.assertNotEqual(original, revised)
        self.assertEqual(memory.facts(self.store, entity_type="symbol", entity_key="AAA", as_of=T1, fact_type="eps")[0]["value"]["value"], 1.0)
        self.assertEqual(memory.facts(self.store, entity_type="symbol", entity_key="AAA", as_of=T2, fact_type="eps")[0]["value"]["value"], 0.8)
        self.assertEqual(memory.search(self.store, "value", as_of=T1, entity_key="AAA", fact_type="eps")[0]["value"]["value"], 1.0)

    def test_valid_time_window_is_enforced(self):
        memory.add_fact(
            self.store, entity_type="symbol", entity_key="AAA", fact_type="guidance",
            value="active", valid_from=T0, valid_to=T2, available_at=T0, source="ir",
        )
        self.assertEqual(len(memory.facts(self.store, entity_type="symbol", entity_key="AAA", as_of=T1)), 1)
        self.assertEqual(memory.facts(self.store, entity_type="symbol", entity_key="AAA", as_of=T2), [])
        self.assertEqual(memory.search(self.store, "active", as_of=T3), [])

    def test_future_valid_fact_does_not_leak(self):
        memory.add_fact(
            self.store, entity_type="symbol", entity_key="AAA", fact_type="plan",
            value="future plan", valid_from=T3, available_at=T0, source="ir",
        )
        self.assertEqual(memory.facts(self.store, entity_type="symbol", entity_key="AAA", as_of=T2), [])
        self.assertEqual(memory.search(self.store, "future", as_of=T2), [])

    def test_failed_write_does_not_leave_partial_fact_or_fts(self):
        with self.assertRaises(ValueError):
            memory.add_fact(
                self.store, entity_type="symbol", entity_key="AAA", fact_type="bad",
                value={"x": float("nan")}, available_at=T0, source="test",
            )
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM memory_fact").fetchone()[0], 0)
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM memory_fts").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
