"""PIT industry relationship memory projection."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "research" / "integrated"))
import memory
import relations
from common import Store, now

T0 = "2026-01-01T00:00:00+00:00"
T1 = "2026-01-03T00:00:00+00:00"
T2 = "2026-01-05T00:00:00+00:00"


class IndustryMemory(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(self.tmp.name)
        self.addCleanup(self.store.db.close)
        memory.setup(self.store)

    def add(self, published=T1, end=""):
        relations.add(self.store, {
            "supplier": "AAA", "customer": "BBB", "source": "https://example.com/evidence",
            "evidence": "contract evidence", "status": "verified", "start": "2026-01-02",
            "end": end, "published": published,
        })

    def test_relation_is_projected_and_point_in_time_filtered(self):
        self.add()
        self.assertEqual(memory.links(self.store, entity_key="AAA", as_of=T0), [])
        rows = memory.links(self.store, entity_key="AAA", as_of=now())
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["relation"], "supplier_of")
        self.assertEqual(rows[0]["dst_key"], "BBB")
        self.assertEqual(relations.remembered_graph(self.store, now(), "AAA")[0]["dst_key"], "BBB")

    def test_valid_to_closes_relationship(self):
        memory.add_link(
            self.store, src_type="symbol", src_key="AAA", relation="supplier_of",
            dst_type="symbol", dst_key="BBB", available_at=T1,
            valid_from="2026-01-02", valid_to="2026-01-04", source="https://example.com",
        )
        self.assertEqual(len(memory.links(self.store, entity_key="AAA", as_of=T1)), 1)
        self.assertEqual(len(memory.links(self.store, entity_key="AAA", as_of=T2)), 0)


if __name__ == "__main__":
    unittest.main()
