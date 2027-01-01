"""PIT news event memory adapter tests."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "research" / "integrated"))
import memory
import news_memory
from common import Store, encode

T0 = "2026-05-01T16:00:00+00:00"
T1 = "2026-05-02T16:00:00+00:00"
T2 = "2026-05-03T16:00:00+00:00"


class NewsMemory(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(self.tmp.name)
        self.addCleanup(self.store.db.close)
        memory.setup(self.store)

    def row(self, headline, available=T0):
        return {
            "headline": headline,
            "source": "wire",
            "published": T0,
            "available": available,
            "score": 0.8,
            "confidence": 0.9,
        }

    def test_events_are_idempotent_and_queryable(self):
        ids = news_memory.remember_events(self.store, "AAA", [self.row("Launch")], as_of=T0)
        self.assertEqual(len(ids), 1)
        self.assertEqual(news_memory.remember_events(self.store, "AAA", [self.row("Launch")], as_of=T0), ids)
        rows = news_memory.events(self.store, "AAA", T1)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["value"]["headline"], "Launch")

    def test_future_event_is_hidden(self):
        news_memory.remember_events(self.store, "AAA", [self.row("Later", T2)], as_of=T2)
        self.assertEqual(news_memory.events(self.store, "AAA", T1), [])
        self.assertEqual(len(news_memory.events(self.store, "AAA", T2)), 1)

    def test_factor_mirrors_summary_without_changing_shape(self):
        data = self.row("Earnings")
        self.store.put("news", "AAA", "r1", T0[:10], T0, T0, "wire", encode(data), data)
        aggregate = news_memory.factor(self.store, "AAA", T1)
        self.assertIn("events", aggregate)
        self.assertEqual(len(news_memory.events(self.store, "AAA", T1)), 1)
        summaries = news_memory.summaries(self.store, "AAA", T1)
        self.assertEqual(len(summaries), 1)
        self.assertEqual(summaries[0]["value"]["event_refs"][0], news_memory.event_ref(data))


if __name__ == "__main__":
    unittest.main()
