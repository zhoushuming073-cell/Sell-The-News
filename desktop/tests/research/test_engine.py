"""Offline tests. Run in the dedicated research runtime without real credentials."""

import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as Fact
from datetime import date

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "research"))
import engine as e


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = e.ROOT
        e.ROOT = Path(self.tmp.name)

    def tearDown(self):
        e.ROOT = self.old
        self.tmp.cleanup()

    def test_annual_units_and_revision(self):
        def fact(tag, n, year=2025, unit="USD", month=1):
            return Fact(
                concept=tag,
                form_type="10-K",
                numeric_value=n,
                unit=unit,
                period_start=date(2024, month, 1),
                period_end=date(2024, 12, 31),
                filing_date=date(year, 1, 15),
            )

        rows = e.statements(
            [
                fact("Revenues", 215938000000, 2026),
                fact("Revenues", 9),
                fact("Revenues", 7, 2026, month=10),
                fact("NetIncomeLoss", 0),
                fact("EarningsPerShareDiluted", 4.9, unit="USD per share"),
            ]
        )
        text = e.report_text(dict(symbol="TEST", name="Test", rows=rows))
        self.assertIn("2159.38 亿美元", text)
        self.assertIn("4.9 美元/股", text)
        self.assertIn("净利率 0%", text)
        self.assertNotIn("现金流", text)

    def test_news_upsert_and_search(self):
        first = dict(
            id=42,
            headline="Test news",
            symbols=["AA", "BB"],
            created_at="2026-01-01T13:00:00Z",
        )
        second = dict(first, headline="Updated", updated_at="2026-01-01T14:00:00Z")
        self.assertEqual(e.ingest("Alpaca", [first, second, first]), 2)
        self.assertEqual(e.feed(dict(query="BB"))["items"][0]["title"], "Updated")
        e.ingest(
            "Finnhub",
            [dict(id=8, headline="Updated!", datetime=1798515000, related="AA,BB")],
        )
        self.assertEqual(len(e.feed({})["items"]), 1)
        self.assertEqual(
            e.feed({"via": "Finnhub"})["items"][0]["symbols"], ["AA", "BB"]
        )
        self.assertEqual(e.graph({"symbol": "AA"})["downstream"], [])

    def test_graph_paths_and_evidence(self):
        edge = dict(
            symbol="AA", action="add", kind="供货", src="AA", dst="BB", evidence="test"
        )
        with self.assertRaises(e.Problem):
            e.graph(dict(edge, evidence=""))
        e.graph(edge)
        e.graph(dict(edge, src="BB", dst="CC"))
        e.graph(dict(edge, dst="DD", kind="竞争"))
        self.assertEqual(
            e.graph(dict(symbol="AA", target="CC"))["path"], ["AA", "BB", "CC"]
        )
        self.assertEqual(e.graph(dict(symbol="CC"))["upstream"], ["AA", "BB"])
        self.assertEqual(e.graph(dict(edge, action="remove"))["downstream"], [])
        self.assertEqual(len(e.graph(dict(symbol="AA"))["edges"]), 2)

    def test_retired_graph_examples_cannot_write_to_a_real_graph(self):
        before = e.graph({"symbol": "TSM"})["edges"]
        with self.assertRaises(e.Problem):
            e.graph({"symbol": "TSM", "action": "examples"})
        self.assertEqual(e.graph({"symbol": "TSM"})["edges"], before)

    def test_provider_date_and_benzinga_fields(self):
        e.ingest(
            "Benzinga",
            [
                dict(
                    id=1,
                    title="ABC",
                    created="Mon, 20 Jan 2025 07:00:00 -0500",
                    stocks=[dict(name="ABC")],
                )
            ],
        )
        n = e.feed({})["items"][0]
        self.assertEqual(n["published"], "2025-01-20T12:00:00+00:00")
        self.assertEqual(n["symbols"], ["ABC"])

    def test_naive_provider_timestamp_is_stable_utc(self):
        self.assertEqual(
            e.stamp("2026-01-01T13:00:00"), "2026-01-01T13:00:00+00:00"
        )

    def test_cache(self):
        e.fetch("test", False, lambda: dict(value=5))
        self.assertTrue(e.fetch("test", False, lambda: 1 / 0)["cached"])
        self.assertTrue(e.fetch("test", True, lambda: 1 / 0)["stale"])

    def test_bad_input(self):
        with self.assertRaises(e.Problem):
            e.ticker("aapl; select")
        with self.assertRaises(e.Problem):
            e.ticker(None)
        with self.assertRaises(e.Problem):
            e.graph({})
        with self.assertRaises(e.Problem):
            e.rank(dict(pool="SPY", horizon=5))
        with self.assertRaises(e.Problem):
            e.rank(
                dict(
                    pool="AAPL,MSFT,NVDA,SPY,QQQ",
                    horizon=1,
                    until="not-a-date",
                    files="prices.parquet",
                )
            )
