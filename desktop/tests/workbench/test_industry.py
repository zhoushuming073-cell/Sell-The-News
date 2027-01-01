"""Synthetic point-in-time fixtures. No network, model or market directory needed."""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "research" / "integrated"))

import industry
from common import Store, encode, stamp

AT = stamp("2025-08-08T11:00")
BEFORE = stamp("2025-08-08T10:00")
AFTER = stamp("2025-08-08T12:00")


def report(name, period="2025-06-30", when=BEFORE, form="10-Q", **metrics):
    return {
        "symbol": name,
        "period": period,
        "available": when,
        "ref": period + form,
        "source": "https://example.org/sec",
        "data": {"form": form, "metrics": metrics},
    }


def edge(a, b, status="verified", when=BEFORE, start="2025-01-01", end=""):
    return {
        "source": "https://example.org/link",
        "available": when,
        "data": {
            "supplier": a,
            "customer": b,
            "status": status,
            "evidence": "fixture",
            "start": start,
            "end": end,
        },
    }


def event(score, when=AT):
    return {
        "headline": "fixture",
        "source": "https://example.org/news",
        "published": when,
        "available": when,
        "score": score,
        "confidence": 1,
    }


class Industry(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(tmp.name)
        self.addCleanup(self.store.db.close)

    def test_alignment_ranks_and_known_information(self):
        filings = [
            report("A", revenue=100, gross=35, income=15, assets=100, liabilities=50),
            report("A", "2024-06-30", revenue=50),
            report("A", when=AFTER, revenue=1),
            report(
                "B",
                "2025-07-01",
                revenue=10,
                gross=4,
                income=1,
                assets=20,
                liabilities=15,
            ),
            report("B", "2024-07-01", revenue=10),
            report("B", "2025-06-30", form="10-K", revenue=1000),
            report("C", "2025-03-31", revenue=300),
            report("D", revenue=0, income=3, assets=0, liabilities=20),
        ]
        data = industry.evaluate("A", AT, ["A", "B", "b", "C", "D"], filings, [], {})
        self.assertEqual(data["peers"], ["B", "C", "D"])
        self.assertEqual(data["summary"]["margin"], {"rank": 2, "n": 1, "median": 0.4})
        self.assertEqual(data["summary"]["debt"]["rank"], 1)
        self.assertEqual(data["summary"]["growth"]["median"], 0)
        self.assertEqual(data["summary"]["revenue"]["median"], 5)
        self.assertEqual(data["rows"][2]["metrics"], {})
        self.assertEqual(data["rows"][3]["metrics"], {"revenue": 0})
        self.assertEqual(data["peer"]["score"], 0.5)
        self.assertEqual(data["peer"]["confidence"], 1 / 3)
        self.assertEqual(data["factor"]["available"], BEFORE)
        self.assertEqual(data["factor"]["confidence"], 1 / 6)
        encode(data)

    def test_directed_paths_and_news(self):
        edges = [
            edge("S", "A"),
            edge("A", "C"),
            edge("X", "S"),
            edge("C", "Y"),
            edge("D", "C"),
            edge("T", "S"),
            edge("T", "A"),
            edge("X", "T"),
            edge("Z", "X"),
            edge("A", "S"),
            edge("U", "A", "pending"),
            edge("V", "A", "inferred"),
            edge("W", "A", when=AFTER),
            edge("B", "A", end="2025-08-08"),
            edge("F", "A", start="2025-08-09"),
        ]
        news = {"S": [event(-1)], "Y": [event(1)], "T": [event(1, AFTER)]}
        data = industry.evaluate("A", AT, [], [], edges, news)
        routes = {r["path"][0]: r for r in data["paths"]}
        self.assertEqual(len(routes), len(data["paths"]))
        self.assertEqual(set(routes), set("SCTXY"))
        self.assertEqual(routes["S"]["side"], "up")
        self.assertEqual(routes["Y"]["side"], "down")
        self.assertEqual(routes["Y"]["path"], ["Y", "C", "A"])
        self.assertEqual(routes["Y"]["impact"], 0.25)
        self.assertEqual(routes["S"]["impact"], -0.5)
        self.assertEqual(routes["T"]["events"], [])
        self.assertEqual(len(routes["X"]["evidence"]), 2)
        self.assertEqual(data["chain"]["score"], -0.125)
        self.assertEqual(data["chain"]["confidence"], 0.2)
        self.assertEqual(data["factor"]["available"], AT)

    def test_missing_stale_and_replaced(self):
        edges = [edge("B", "A"), edge("B", "A", "pending", when=AT)]
        rows = [report(name, "2024-06-30", revenue=100, gross=50) for name in "AB"]
        panel = industry.evaluate("A", AT, ["B"], rows, edges, {"B": [event(-1)]})
        self.assertEqual(panel["paths"], [])
        self.assertIn("过旧", panel["rows"][0]["issue"])
        self.assertIsNone(panel["factor"]["score"])
        self.assertIsNone(panel["factor"]["available"])
        self.assertEqual(panel["factor"]["confidence"], 0)

    def test_pool_preview_save_restore_and_replay(self):
        for name, gross in [("A", 44), ("B", 33)]:
            r = report(name, revenue=100, gross=gross)
            self.store.put(
                "sec",
                name,
                r["ref"],
                r["period"],
                BEFORE,
                BEFORE,
                r["source"],
                encode(r),
                r["data"],
            )
        p = {"symbol": "A", "peers": "a,b，B", "action": "preview"}
        self.assertEqual(industry.run(self.store, p, BEFORE)["factor"]["score"], 1)
        self.assertIsNone(industry.factor(self.store, "A", BEFORE)["score"])
        self.assertEqual(self.store.read("peer_pool", AFTER), [])
        for when, peers in [(BEFORE, "B"), (AT, ""), (AFTER, "B")]:
            with patch.object(industry, "now", return_value=when):
                industry.run(self.store, dict(p, action="save", peers=peers), when)
        self.assertEqual(industry.factor(self.store, "A", BEFORE)["score"], 1)
        self.assertIsNone(industry.factor(self.store, "A", AT)["score"])
        self.assertEqual(industry.factor(self.store, "A", AFTER)["available"], AFTER)
        with self.assertRaisesRegex(ValueError, "回放"):
            industry.run(self.store, dict(p, action="save", at=AT), AT)
        with self.assertRaisesRegex(ValueError, "24"):
            industry.run(
                self.store, dict(p, peers=" ".join("X" + str(i) for i in range(25))), AT
            )

    def test_database_chain(self):
        r = edge("X", "A")
        self.store.put(
            "edge",
            "X",
            "A",
            "2025-01-01",
            BEFORE,
            BEFORE,
            r["source"],
            encode(r),
            r["data"],
        )
        n = event(-1)
        self.store.put("news", "X", "id", AT, AT, AT, n["source"], encode(n), n)
        self.assertIsNone(industry.factor(self.store, "A", BEFORE)["score"])
        self.assertEqual(industry.factor(self.store, "A", AT)["score"], -0.5)
        self.assertIsNone(
            industry.factor(self.store, "A", stamp("2025-08-12"))["score"]
        )
