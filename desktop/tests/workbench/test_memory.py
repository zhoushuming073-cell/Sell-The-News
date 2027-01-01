"""Point-in-time memory storage and AgentContext invariants."""
import json
import sqlite3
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


class Memory(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(self.tmp.name)
        self.addCleanup(self.store.db.close)
        memory.setup(self.store)

    def test_fact_idempotent_and_revision(self):
        first = memory.add_fact(
            self.store, entity_type="symbol", entity_key="AAA", fact_type="revenue",
            value={"value": 10}, available_at=T0, valid_from=T0, source="sec",
        )
        self.assertEqual(first, memory.add_fact(
            self.store, entity_type="symbol", entity_key="AAA", fact_type="revenue",
            value={"value": 10}, available_at=T0, valid_from=T0, source="sec",
        ))
        second = memory.add_fact(
            self.store, entity_type="symbol", entity_key="AAA", fact_type="revenue",
            value={"value": 12}, available_at=T1, valid_from=T0, source="sec",
            revision_of=first,
        )
        self.assertNotEqual(first, second)
        self.assertEqual(memory.facts(self.store, entity_type="symbol", entity_key="AAA", as_of=T0)[0]["value"]["value"], 10)
        self.assertEqual(memory.facts(self.store, entity_type="symbol", entity_key="AAA", as_of=T2)[0]["value"]["value"], 12)

    def test_future_is_hidden_from_search_and_state(self):
        memory.add_fact(self.store, entity_type="symbol", entity_key="AAA", fact_type="thesis", value="old thesis", available_at=T0, source="agent")
        memory.add_fact(self.store, entity_type="symbol", entity_key="AAA", fact_type="thesis", value="future thesis", available_at=T2, source="agent")
        self.assertEqual(len(memory.search(self.store, "thesis", as_of=T1)), 1)
        self.assertEqual(memory.search(self.store, "future", as_of=T1), [])
        memory.add_state(self.store, entity_type="symbol", entity_key="AAA", state_type="regime", value={"risk": "on"}, as_of=T0, available_at=T0, source="model")
        memory.add_state(self.store, entity_type="symbol", entity_key="AAA", state_type="regime", value={"risk": "off"}, as_of=T2, available_at=T2, source="model")
        self.assertEqual(memory.states(self.store, entity_type="symbol", entity_key="AAA", as_of=T1)[0]["value"]["risk"], "on")

    def test_context_contains_legacy_tables(self):
        self.store.db.executescript("""
          CREATE TABLE agent_snap(id INTEGER PRIMARY KEY,symbol TEXT,at TEXT,sig TEXT,body TEXT);
          CREATE TABLE agent_note(id INTEGER PRIMARY KEY,symbol TEXT,at TEXT,body TEXT);
          CREATE TABLE agent_report(snap INTEGER PRIMARY KEY,at TEXT,model TEXT,body TEXT);
        """)
        with self.store.db:
            self.store.db.execute("INSERT INTO agent_snap VALUES(1,'AAA',?,?,?)", (T0, "sig", json.dumps({"ratings": {"overall": 50}})))
            self.store.db.execute("INSERT INTO agent_note VALUES(1,'AAA',?,?)", (T0, "check cash flow"))
            self.store.db.execute("INSERT INTO agent_report VALUES(1,?,?,?)", (T0, "model", json.dumps({"method": "selection-v1"})))
        c = memory.context(self.store, "AAA", T1)
        self.assertEqual(c.snapshot["ratings"]["overall"], 50)
        self.assertEqual(c.note["text"], "check cash flow")
        self.assertEqual(c.report["method"], "selection-v1")

    def test_episode_and_link_pit(self):
        eid = memory.add_episode(self.store, entity_key="AAA", episode_type="view", body={"x": 1}, available_at=T0, expires_at=T2)
        memory.update_episode_outcome(self.store, eid, {"hit": True})
        memory.add_link(self.store, src_type="symbol", src_key="AAA", relation="competitor", dst_type="symbol", dst_key="BBB", available_at=T0, source="manual")
        self.assertEqual(memory.episodes(self.store, entity_key="AAA", as_of=T1)[0]["outcome"], {"hit": True})
        self.assertEqual(memory.links(self.store, entity_key="AAA", as_of=T1)[0]["dst_key"], "BBB")


if __name__ == "__main__":
    unittest.main()
