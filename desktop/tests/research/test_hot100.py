"""Offline coverage for the PerpScreen heat-list parser and cache fallback."""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "research"))
import engine as e


def fixture():
    rows = []
    for rank in range(1, 11):
        rows.append(
            f"<tr><td>{rank}</td><td><strong><a href='/en/us/stock/a{rank}/'>A{rank}</a></strong> "
            f"<span class='us-sub'>Company {rank}</span></td><td class='n'>$12.34</td>"
            f"<td class='n up'>+1.25%</td><td class='n dn'>-2.50%</td>"
            f"<td class='n up'>+3.75%</td><td class='n'>$1.20B</td></tr>"
        )
    return (
        "<p>Data as of <time datetime='2026-12-31T02:26:59Z'>2026-12-31 02:26:59 UTC</time></p>"
        "<table><thead><tr><th>#</th></tr></thead><tbody>"
        + "".join(rows)
        + "</tbody></table>"
    )


class Hot100Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = e.ROOT
        e.ROOT = Path(self.tmp.name)

    def tearDown(self):
        e.ROOT = self.old
        self.tmp.cleanup()

    def test_parser_reads_rows_and_units(self):
        result = e.parse_hot100_html(fixture())
        self.assertEqual(len(result["items"]), 10)
        self.assertEqual(result["items"][0]["symbol"], "A1")
        self.assertEqual(result["items"][0]["company"], "Company 1")
        self.assertEqual(result["items"][0]["dollarVolume"], 1_200_000_000)
        self.assertEqual(result["asOf"], "2026-12-31 02:26:59 UTC")

    def test_stale_cache_is_returned_when_source_fails(self):
        saved = dict(
            source=e.HOT100_URL,
            fetched=123,
            asOf="2026-12-31",
            items=e.parse_hot100_html(fixture())["items"],
        )
        e.store("hot100:perpscreen", saved)
        with patch("requests.Session", side_effect=OSError("offline")):
            result = e.hot100({"refresh": True})
        self.assertTrue(result["stale"])
        self.assertTrue(result["cached"])
        self.assertEqual(result["fetched"], 123)
        self.assertEqual(len(result["items"]), 10)


if __name__ == "__main__":
    unittest.main()
