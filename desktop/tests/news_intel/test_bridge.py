import tempfile
import unittest
from pathlib import Path

from research.integrated.common import Store
from research.integrated.news_intel import _adapters, run


class NewsIntelBridgeTests(unittest.TestCase):
    def test_public_source_factory_and_status(self):
        adapters = _adapters([{"type": "rss", "url": "https://example.test/feed.xml"}, {"type": "dynamic", "url": "https://example.test/news"}])
        self.assertEqual([x.name for x in adapters], ["rss", "dynamic"])
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp))
            value = run(store, {"action": "status", "limit": 10}, "2026-01-01T00:00:00Z")
            self.assertTrue(value["fts"])
            self.assertEqual(value["recent"], [])
            store.db.close()

    def test_rejects_non_https_and_historical_collection(self):
        with self.assertRaises(ValueError):
            _adapters([{"type": "rss", "url": "http://example.test/feed.xml"}])
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp))
            with self.assertRaises(ValueError):
                run(store, {"action": "collect", "at": "2026-01-01", "sources": []}, "2026-01-01T00:00:00Z")
            store.db.close()


if __name__ == "__main__":
    unittest.main()
