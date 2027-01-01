"""Relevance, filters and PIT deduplication for memory search."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "research" / "integrated"))
import memory
from common import Store

T0 = "2026-01-01T00:00:00+00:00"
T1 = "2026-01-02T00:00:00+00:00"


class MemoryRetrieval(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(self.tmp.name)
        self.addCleanup(self.store.db.close)
        memory.setup(self.store)

    def test_structured_filters_and_relevance(self):
        memory.add_fact(self.store, entity_type="symbol", entity_key="AAA", fact_type="thesis", value="cash flow improves and margin expands", available_at=T0, source="research")
        memory.add_fact(self.store, entity_type="symbol", entity_key="AAA", fact_type="thesis", value="cash flow", available_at=T0, source="research")
        memory.add_fact(self.store, entity_type="symbol", entity_key="AAA", fact_type="risk", value="rates remain high", available_at=T0, source="research")
        memory.add_fact(self.store, entity_type="macro", entity_key="US", fact_type="thesis", value="cash flow improves in aggregate", available_at=T0, source="macro")
        rows = memory.search(self.store, "cash flow", as_of=T1, entity_type="symbol", entity_key="AAA", fact_type="thesis")
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["entity_key"], "AAA")
        self.assertEqual(rows[0]["fact_type"], "thesis")
        self.assertEqual(rows[0]["value"], "cash flow")

    def test_latest_revision_is_returned_once(self):
        old = memory.add_fact(self.store, entity_type="symbol", entity_key="AAA", fact_type="guidance", value="old cash flow plan", available_at=T0, source="ir", valid_from=T0)
        memory.add_fact(self.store, entity_type="symbol", entity_key="AAA", fact_type="guidance", value="new cash flow plan", available_at=T1, source="ir", valid_from=T0, revision_of=old)
        rows = memory.search(self.store, "cash flow", as_of=T1, entity_key="AAA")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["value"], "new cash flow plan")

    def test_empty_or_operator_text_is_safe(self):
        self.assertEqual(memory.search(self.store, "   "), [])
        self.assertEqual(memory.search(self.store, "OR NEAR"), [])


if __name__ == "__main__":
    unittest.main()
