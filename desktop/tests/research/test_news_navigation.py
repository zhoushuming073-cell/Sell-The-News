"""Offline regression tests for stock links, disclosure provenance and reader imports."""

import sys
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "research"))
import engine as e
import research_notes as notes


class NewsNavigation(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory())) / "Research"
        root.mkdir()
        (root.parent / "settings.json").write_text('{"watch":["V","NVDA","CAT"]}')
        self.enterContext(patch.object(e, "ROOT", root))
        self.enterContext(patch.object(e.pages, "opened_pages", return_value={}))
        self.row = dict(
            id=1,
            headline="Company announces new supplier agreement",
            related="V,NVDA",
            source="Wire",
            url="https://example.org/article",
            datetime=int(time.time()) - 60,
        )

    def test_stock_link_matches_only_associated_symbols_before_limit(self):
        newer = [
            dict(
                self.row,
                id=i,
                headline=f"Revenue update {i}",
                related="NVDA",
                url=f"https://example.org/{i}",
                datetime=self.row["datetime"] + 30,
            )
            for i in range(2, 124)
        ]
        e.ingest("Finnhub", [self.row, *newer])
        self.assertEqual(len(e.feed({"query": "V"})["items"]), 120)
        matches = e.feed({"exactSymbol": " v "})["items"]
        self.assertEqual([r["id"] for r in matches], ["Finnhub:1"])
        self.assertEqual(matches[0]["targets"], ["NVDA", "V"])
        self.assertFalse(e.feed({"exactSymbol": "V", "via": "SEC"})["items"])
        self.assertFalse(e.feed({"exactSymbol": "V", "query": "Revenue"})["items"])
        with self.assertRaises(e.Problem):
            e.feed({"exactSymbol": "V NVDA"})

    def test_direction_is_scoped_to_selected_company_only(self):
        e.ingest("Finnhub", [self.row])
        item = e.feed({"exactSymbol": "V"})["items"][0]
        brief = dict(
            full=True,
            title="公司宣布新的供货协议",
            impact={"NVDA": {"direction": "利好"}, "V": {"direction": "利空"}},
        )
        e.save_article(item, item["targets"], brief)
        self.assertTrue(e.feed({"direction": "利好"})["items"])
        self.assertTrue(e.feed({"exactSymbol": "NVDA", "direction": "利好"})["items"])
        self.assertFalse(e.feed({"exactSymbol": "V", "direction": "利好"})["items"])
        self.assertTrue(e.feed({"exactSymbol": "V", "direction": "利空"})["items"])

    def test_context_keeps_provider_title_for_reader_and_original_dates(self):
        e.ingest("SEC", [dict(self.row, form="8-K", _dateOnly="2026-01-03")])
        item = e.feed({"exactSymbol": "V"})["items"][0]
        translated = "公司签署供应协议"
        e.save_article(
            item, item["targets"], dict(full=True, title=translated, impact={})
        )
        row = e.company_context({"symbol": "V"})["news"][0]
        self.assertEqual(row["title"], self.row["headline"])
        self.assertEqual(row["displayTitle"], translated)
        self.assertEqual(row["dateOnly"], "2026-01-03")
        self.assertEqual(row["filing"], "8-K")
        body = "The company announced a new supplier agreement for this quarter. " * 10
        with patch.object(e.pages, "import_page", return_value={"text": body}):
            args = dict(mode="paste", id=row["id"], title=row["title"], body=body)
            self.assertEqual(e.articles.reader(args, e)["text"], body)
            with self.assertRaises(e.Problem):
                e.articles.reader(dict(args, title=translated), e)
        e.save_article(item, item["targets"], dict(full=False, title="", impact={}))
        self.assertEqual(
            e.company_context({"symbol": "V"})["news"][0]["displayTitle"],
            self.row["headline"],
        )

    def test_archived_notes_follow_reporting_period_not_generation_time(self):
        for i, period in enumerate(("2026-09-30", "2026-06-30"), 1):
            e.store(notes.KEY + "V:" + str(i), dict(period=period, at=i))
        archive = e.company_context({"symbol": "V"})["memory"]
        self.assertEqual([r["period"] for r in archive], ["2026-09-30", "2026-06-30"])
