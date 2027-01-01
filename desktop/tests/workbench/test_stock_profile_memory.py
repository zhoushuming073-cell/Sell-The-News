"""PIT stock profile assembly and legacy Agent compatibility."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "research" / "integrated"))
import memory
import stock_profile
from common import Store

T0 = "2026-01-01T00:00:00+00:00"
T1 = "2026-01-02T00:00:00+00:00"
T2 = "2026-01-03T00:00:00+00:00"


class StockProfile(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(self.tmp.name)
        self.addCleanup(self.store.db.close)
        memory.setup(self.store)

    def test_profile_respects_cutoff_and_combines_components(self):
        memory.add_fact(self.store, entity_type="symbol", entity_key="AAA", fact_type="agent_snapshot", value={"ratings": {"overall": 55}}, available_at=T0, source="agent_snap")
        memory.add_fact(self.store, entity_type="symbol", entity_key="AAA", fact_type="sec_financial_trend", value={"direction": "up"}, available_at=T1, source="SEC")
        memory.add_fact(self.store, entity_type="symbol", entity_key="AAA", fact_type="news_summary", value={"score": 0.5}, available_at=T1, source="news")
        memory.add_fact(self.store, entity_type="symbol", entity_key="AAA", fact_type="news_summary", value={"score": -0.5}, available_at=T2, source="news")
        old = stock_profile.profile(self.store, "AAA", T1)
        self.assertEqual(old["snapshot"]["ratings"]["overall"], 55)
        self.assertEqual(old["financial_trend"]["value"]["direction"], "up")
        self.assertEqual(old["news_summary"]["value"]["score"], 0.5)
        self.assertEqual(stock_profile.profile(self.store, "AAA", T1)["as_of"], T1)

    def test_remember_is_idempotent_and_profile_visible(self):
        memory.add_fact(self.store, entity_type="symbol", entity_key="AAA", fact_type="agent_note", value={"text": "cash flow"}, available_at=T0, source="agent_note")
        first = stock_profile.remember(self.store, "AAA", T1)
        second = stock_profile.remember(self.store, "AAA", T1)
        self.assertEqual(first, second)
        rows = memory.facts(self.store, entity_type="symbol", entity_key="AAA", fact_type="stock_profile", as_of=T1)
        self.assertEqual(len(rows), 1)
        self.assertEqual(stock_profile.get_profile(self.store, "AAA", T1)["note"]["text"], "cash flow")

    def test_legacy_agent_tables_are_exposed(self):
        self.store.db.executescript("""
          CREATE TABLE agent_snap(id INTEGER PRIMARY KEY,symbol TEXT,at TEXT,sig TEXT,body TEXT);
          CREATE TABLE agent_note(id INTEGER PRIMARY KEY,symbol TEXT,at TEXT,body TEXT);
          CREATE TABLE agent_report(snap INTEGER PRIMARY KEY,at TEXT,model TEXT,body TEXT);
        """)
        with self.store.db:
            self.store.db.execute("INSERT INTO agent_snap VALUES(1,'AAA',?,?,?)", (T0, "sig", json.dumps({"ratings": {"overall": 40}})))
            self.store.db.execute("INSERT INTO agent_note VALUES(1,'AAA',?,?)", (T0, "watch margin"))
        out = stock_profile.profile(self.store, "AAA", T1)
        self.assertEqual(out["snapshot"]["ratings"]["overall"], 40)
        self.assertEqual(out["note"]["text"], "watch margin")


if __name__ == "__main__":
    unittest.main()
