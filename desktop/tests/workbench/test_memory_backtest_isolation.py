"""Historical replay must never observe future memory rows."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "research" / "integrated"))
import backtest_memory
import memory
from common import Store

T0 = "2026-01-01T00:00:00+00:00"
T1 = "2026-01-02T00:00:00+00:00"
T2 = "2026-01-03T00:00:00+00:00"


class BacktestIsolation(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(self.tmp.name)
        self.addCleanup(self.store.db.close)
        memory.setup(self.store)

    def test_requires_explicit_cutoff(self):
        with self.assertRaises(backtest_memory.ReplayIsolationError):
            backtest_memory.replay_context(self.store, "AAA", "")

    def test_future_facts_and_revisions_are_hidden(self):
        old = memory.add_fact(
            self.store, entity_type="symbol", entity_key="AAA", fact_type="signal",
            value={"score": 0.1}, valid_from=T0, available_at=T0, source="model",
        )
        memory.add_fact(
            self.store, entity_type="symbol", entity_key="AAA", fact_type="signal",
            value={"score": 0.9}, valid_from=T0, available_at=T2, source="model", revision_of=old,
        )
        replay = backtest_memory.ReplayMemory(self.store, T1)
        rows = replay.facts(entity_type="symbol", entity_key="AAA", fact_type="signal")
        self.assertEqual(rows[0]["value"]["score"], 0.1)
        self.assertEqual(rows[0]["available_at"], T0)

    def test_context_is_cut_at_simulation_time(self):
        memory.add_fact(
            self.store, entity_type="symbol", entity_key="AAA", fact_type="news_event",
            value={"headline": "old"}, available_at=T0, source="wire",
        )
        memory.add_fact(
            self.store, entity_type="symbol", entity_key="AAA", fact_type="news_event",
            value={"headline": "future"}, available_at=T2, source="wire",
        )
        ctx = backtest_memory.replay_context(self.store, "AAA", T1)
        self.assertEqual(ctx["as_of"], T1)
        self.assertEqual([r["value"]["headline"] for r in ctx["events"]], ["old"])
        with self.assertRaises(backtest_memory.ReplayIsolationError):
            backtest_memory._walk({"available_at": T2}, T1)


if __name__ == "__main__":
    unittest.main()
