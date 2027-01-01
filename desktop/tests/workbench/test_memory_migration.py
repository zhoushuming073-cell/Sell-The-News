"""Legacy Agent table migration and compatibility guarantees."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "research" / "integrated"))
import memory
from common import Store

T0 = "2026-05-01T16:00:00+00:00"
T1 = "2026-05-02T16:00:00+00:00"


class MemoryMigration(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(self.tmp.name)
        self.addCleanup(self.store.db.close)
        self.store.db.executescript(
            """
            CREATE TABLE agent_snap(id INTEGER PRIMARY KEY,symbol TEXT,at TEXT,sig TEXT,body TEXT);
            CREATE TABLE agent_note(id INTEGER PRIMARY KEY,symbol TEXT,at TEXT,body TEXT);
            CREATE TABLE agent_report(snap INTEGER PRIMARY KEY,at TEXT,model TEXT,body TEXT);
            """
        )
        memory.setup(self.store)

    def test_migrates_all_legacy_rows_and_is_idempotent(self):
        with self.store.db:
            self.store.db.execute(
                "INSERT INTO agent_snap VALUES(1,'AAA',?,?,?)",
                (T0, "sig-1", json.dumps({"ratings": {"overall": 60}})),
            )
            self.store.db.execute(
                "INSERT INTO agent_note VALUES(1,'AAA',?,?)", (T0, "核对经营现金流")
            )
            self.store.db.execute(
                "INSERT INTO agent_report VALUES(1,?,?,?)",
                (T1, "local-model", json.dumps({"method": "selection-v1", "thesis": "基本面"})),
            )
        self.assertEqual(memory.migrate_legacy(self.store), 3)
        self.assertEqual(memory.migrate_legacy(self.store), 0)
        facts = memory.facts(self.store, entity_type="symbol", entity_key="AAA", as_of=T1)
        self.assertEqual({row["fact_type"] for row in facts}, {"agent_snapshot", "agent_note"})
        reports = memory.episodes(self.store, entity_key="AAA", as_of=T1, episode_type="agent_report", include_closed=True)
        self.assertEqual(len(reports), 1)
        self.assertEqual(reports[0]["body"]["snapshot_id"], 1)
        self.assertEqual(reports[0]["body"]["method"], "selection-v1")

    def test_future_legacy_rows_are_hidden_by_pit_context(self):
        with self.store.db:
            self.store.db.execute(
                "INSERT INTO agent_snap VALUES(2,'AAA',?,?,?)",
                (T1, "sig-2", json.dumps({"ratings": {"overall": 40}})),
            )
            self.store.db.execute("INSERT INTO agent_note VALUES(2,'AAA',?,?)", (T1, "future"))
        memory.migrate_legacy(self.store)
        context = memory.context(self.store, "AAA", T0)
        self.assertIsNone(context.snapshot)
        self.assertIsNone(context.note)

    def test_schema_bootstrap_is_repeatable(self):
        memory.setup(self.store)
        memory.setup(self.store)
        version = self.store.db.execute(
            "SELECT value FROM memory_schema_meta WHERE key='version'"
        ).fetchone()[0]
        self.assertEqual(version, "1")
        tables = {
            row[0]
            for row in self.store.db.execute(
                "SELECT name FROM sqlite_master WHERE name LIKE 'memory_%'"
            )
        }
        self.assertIn("memory_fact", tables)
        self.assertIn("memory_episode", tables)


if __name__ == "__main__":
    unittest.main()
