import asyncio
import sqlite3
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

from research.news_intel import (
    AsyncNewsRuntime,
    EventPublisher,
    HealthMonitor,
    NewsEvent,
    NewsIntelPipeline,
    NewsStore,
    SourceAdapter,
)


class _Adapter(SourceAdapter):
    name = "fixture"

    def can_handle(self, url):
        return True

    def fetch(self, symbol=None, *, since=None, now=None):
        at = now or datetime.now(UTC)
        yield NewsEvent(
            "AAPL beats estimates",
            self.name,
            at - timedelta(minutes=2),
            at,
            source_url="https://fixture.test/story?utm_source=x",
            summary="strong growth",
            symbols=(symbol,) if symbol else (),
        )


class PipelineStorageTests(unittest.TestCase):
    def test_upsert_search_checkpoint_and_first_seen(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = NewsStore(Path(tmp) / "news.sqlite")
            try:
                at = datetime(2026, 1, 1, tzinfo=UTC)
                event = NewsEvent("AAPL results beat", "fixture", at, at, source_url="https://x.test/a?utm_campaign=z", summary="record growth", symbols=("AAPL",))
                self.assertEqual(len(store.upsert([event], now=at)), 1)
                self.assertEqual(len(store.upsert([event], now=at + timedelta(hours=1))), 1)
                self.assertEqual(len(store.search("record growth", symbol="AAPL")), 1)
                store.save_checkpoint("fixture", cursor="next", etag="abc", now=at)
                self.assertEqual(store.checkpoint("fixture")["cursor"], "next")
            finally:
                store.close()

    def test_pipeline_publishes_and_health(self):
        with tempfile.TemporaryDirectory() as tmp:
            publisher, health = EventPublisher(), HealthMonitor()
            seen = []
            publisher.subscribe(seen.append)
            pipeline = NewsIntelPipeline(AsyncNewsRuntime([_Adapter()]), NewsStore(Path(tmp) / "news.sqlite"), publisher=publisher, health=health)
            try:
                result = pipeline.collect_sync("AAPL", now=datetime(2026, 1, 1, tzinfo=UTC))
                self.assertEqual(len(result["events"]), 1)
                self.assertEqual(len(seen), 1)
                self.assertEqual(result["health"]["sources"]["fixture"]["successes"], 1)
            finally:
                pipeline.store.close()

    def test_fts_fallback_connection_is_valid(self):
        connection = sqlite3.connect(":memory:")
        store = NewsStore(connection)
        try:
            self.assertIsInstance(store.search("missing"), list)
        finally:
            connection.close()


if __name__ == "__main__":
    unittest.main()
