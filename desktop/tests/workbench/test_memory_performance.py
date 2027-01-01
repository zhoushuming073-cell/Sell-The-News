"""Lightweight performance and index regressions for Agent memory."""
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "research" / "integrated"))
import memory
from common import Store

T0 = "2026-01-01T00:00:00+00:00"


class MemoryPerformance(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(self.tmp.name)
        self.addCleanup(self.store.db.close)
        memory.setup(self.store)

    def test_batch_write_is_atomic_and_idempotent(self):
        rows = [
            {
                "entity_type": "symbol",
                "entity_key": "AAA",
                "fact_type": "metric",
                "value": {"n": i},
                "available_at": T0,
                "source": "fixture",
            }
            for i in range(300)
        ]
        started = time.perf_counter()
        ids = memory.add_facts(self.store, rows)
        elapsed = time.perf_counter() - started
        self.assertEqual(len(ids), 300)
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM memory_fact").fetchone()[0], 300)
        # This is a broad guard against accidental O(seconds) regressions while
        # remaining tolerant on slower CI machines.
        self.assertLess(elapsed, 5.0)
        self.assertEqual(memory.add_facts(self.store, rows), ids)
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM memory_fact").fetchone()[0], 300)

    def test_query_indexes_exist(self):
        names = {
            row[1]
            for row in self.store.db.execute("PRAGMA index_list(memory_fact)").fetchall()
        }
        self.assertIn("memory_fact_query", names)
        plan = self.store.db.execute(
            "EXPLAIN QUERY PLAN SELECT id FROM memory_fact WHERE entity_type=? AND entity_key=? AND fact_type=? AND available_at<=?",
            ("symbol", "AAA", "metric", T0),
        ).fetchall()
        self.assertTrue(any("memory_fact" in str(row[3]) for row in plan))


if __name__ == "__main__":
    unittest.main()
