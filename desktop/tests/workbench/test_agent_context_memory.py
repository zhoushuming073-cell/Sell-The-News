"""Stable AgentContext aggregation and point-in-time isolation."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "research" / "integrated"))
import agent_context
import memory
from common import Store

T0 = "2026-01-01T00:00:00+00:00"
T1 = "2026-01-02T00:00:00+00:00"
T2 = "2026-01-03T00:00:00+00:00"


class AgentContextMemory(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(self.tmp.name)
        self.addCleanup(self.store.db.close)
        memory.setup(self.store)

    def test_schema_aggregates_components(self):
        memory.add_fact(self.store, entity_type="symbol", entity_key="AAA", fact_type="sec_fundamentals", value={"growth": 0.2}, available_at=T0, source="SEC")
        memory.add_fact(self.store, entity_type="symbol", entity_key="AAA", fact_type="sec_financial_trend", value={"direction": "positive"}, available_at=T0, source="SEC")
        memory.add_fact(self.store, entity_type="symbol", entity_key="AAA", fact_type="news_event", value={"headline": "release", "score": 1}, available_at=T0, source="wire")
        memory.add_state(self.store, entity_type="macro", entity_key="macro:US", state_type="regime", value={"risk": "on"}, as_of=T0, available_at=T0, source="regime")
        memory.add_link(self.store, src_type="symbol", src_key="AAA", relation="supplier_of", dst_type="symbol", dst_key="BBB", available_at=T0, source="manual")
        memory.add_episode(self.store, entity_key="AAA", episode_type="opinion", body={"thesis": "buy", "verify": "watch cash flow"}, available_at=T0)
        c = agent_context.build_context(self.store, "AAA", T1)
        self.assertEqual(c["schema_version"], "agent-context-v1")
        self.assertEqual(c["fundamentals"][0]["value"]["growth"], 0.2)
        self.assertEqual(c["macro"]["states"][0]["value"]["risk"], "on")
        self.assertEqual(c["industry"]["links"][0]["dst_key"], "BBB")
        self.assertEqual(c["events"][0]["value"]["headline"], "release")
        self.assertTrue(c["opinions"])

    def test_future_components_hidden(self):
        memory.add_fact(self.store, entity_type="symbol", entity_key="AAA", fact_type="news_event", value={"headline": "future"}, available_at=T2, source="wire")
        memory.add_state(self.store, entity_type="macro", entity_key="macro:US", state_type="regime", value={"risk": "off"}, as_of=T2, available_at=T2, source="regime")
        c = agent_context.build_context(self.store, "AAA", T1)
        self.assertEqual(c["events"], [])
        self.assertEqual(c["macro"]["states"], [])
        self.assertIn("等待新的全文报道独立印证事件方向", c["pending_questions"])


if __name__ == "__main__":
    unittest.main()
