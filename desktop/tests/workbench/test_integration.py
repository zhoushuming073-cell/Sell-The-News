"""Portable desktop contract, snapshot replay and simulated provider inputs."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import duckdb

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "research" / "integrated"))
import expectations
import market_inputs
import news
import research_api
import service
from common import Store, encode, stamp


class Contract(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(self.tmp.name)
        self.addCleanup(self.store.db.close)
        self.snapshot = json.loads((ROOT / "examples/research-v1.json").read_text())
        self.at = stamp(self.snapshot["at"])

    def test_four_inputs(self):
        report = research_api.evaluate(self.snapshot)
        self.assertAlmostEqual(report["company"]["model"]["implied"], 0)
        self.assertGreater(report["result"]["buy"], 0)
        self.assertGreater(report["result"]["sell"], 0)
        self.assertEqual(report["result"]["support"], 78)
        self.assertTrue(all(v > 0 for v in report["result"]["weights"].values()))
        self.assertEqual(report["result"]["settled"], 1)
        encode(report)

    def test_cutoff(self):
        for r in self.snapshot["company"].values():
            r["available"] = "2025-08-08T14:00Z"
        self.snapshot["events"]["AAA"][0]["published"] = "2025-08-08T14:00Z"
        self.snapshot["history"][0]["available"] = "2025-08-08T14:00Z"
        report = research_api.evaluate(self.snapshot)
        self.assertIsNone(report["company"]["model"])
        self.assertIsNone(report["news"]["score"])
        self.assertEqual(report["result"]["settled"], 0)
        self.assertEqual(report["result"]["weights"]["valuation"], 0)

    def test_news_versions_and_replay(self):
        row = self.snapshot["events"]["AAA"][0]
        with patch.object(news, "now", return_value=self.at):
            p = {
                "op": "news",
                "symbol": "AAA",
                "action": "import",
                "events": [row, row],
            }
            self.assertEqual(len(service.run(self.store, p, {})["events"]), 1)
            with self.assertRaises(ValueError):
                service.run(self.store, dict(p, at=self.at), {})
            with self.assertRaises(ValueError):
                service.run(
                    self.store,
                    dict(
                        p, events=[dict(row, headline="rollback"), dict(row, score=3)]
                    ),
                    {},
                )
        self.assertFalse(
            news.factor(self.store, "AAA", stamp("2025-08-08T08:34"))["events"]
        )
        self.assertEqual(len(news.factor(self.store, "AAA", self.at)["events"]), 1)

    def test_estimates(self):
        rows = expectations.parse(
            {
                "symbol": "AAA",
                "estimates": [
                    {
                        "date": "2025-12-31",
                        "horizon": "fiscal year",
                        "eps_estimate_average": "-1",
                        "eps_estimate_average_30_days_ago": "-2",
                        "revenue_estimate_average": "2000",
                    }
                ],
            },
            "AAA",
            self.at,
        )
        self.assertEqual(rows[0]["change30"], 1)
        with patch.object(expectations, "fetch", return_value=rows):
            service.run(
                self.store, {"op": "estimates", "symbol": "AAA", "action": "sync"}, {}
            )
        self.assertEqual(
            service.run(
                self.store,
                {"op": "estimates", "symbol": "AAA", "at": "2025-08-08T08:34"},
                {},
            ),
            [],
        )
        self.assertEqual(
            service.run(
                self.store, {"op": "estimates", "symbol": "AAA", "at": self.at}, {}
            ),
            rows,
        )

    def test_local_market_and_archive(self):
        raw, actions, calendar = [
            str(Path(self.tmp.name) / (k + ".parquet"))
            for k in ("raw", "actions", "calendar")
        ]
        files = {"raw": [raw], "actions": [actions], "calendar": [calendar]}
        with duckdb.connect() as db:
            db.execute(
                """COPY (SELECT 'AAA' AS symbol,d::DATE trade_date,79 AS open,82 AS high,78 AS low,c AS close,100 AS volume,t::TIMESTAMPTZ ingested_at FROM (VALUES
            ('2025-08-06',80,'2025-08-06 20:01:00+00'),
            ('2025-08-07',80,'2025-08-07 20:01:00+00'),
            ('2025-08-07',81,'2025-08-08 14:01:00+00'),
            ('2025-08-08',81,'2025-08-08 20:01:00+00')) x(d,c,t)) TO ? (FORMAT PARQUET)""",
                [raw],
            )
            db.execute(
                """COPY (SELECT 'AAA' AS symbol,1 action_id,'forward_split' action_type,
              DATE '2025-08-07' ex_date,NULL::DATE effective_date,NULL::DATE process_date,
              1 old_rate,2 new_rate,TIMESTAMPTZ '2025-08-05 13:00:00+00' ingested_at) TO ? (FORMAT PARQUET)""",
                [actions],
            )
            db.execute(
                "COPY (SELECT DISTINCT trade_date FROM read_parquet($1)) TO $2 (FORMAT PARQUET)",
                [raw, calendar],
            )
        rows, _ = market_inputs.bars(files, "AAA", self.at)
        self.assertEqual([r["close"] for r in rows], [40, 80])
        self.assertEqual(market_inputs.quote(files, "AAA", self.at)["price"], 80)
        with (
            patch("daily.now", return_value=self.at),
            patch("service.cutoff", return_value=self.at),
            patch("news.now", return_value=self.at),
        ):
            service.run(
                self.store,
                {
                    "op": "news",
                    "action": "import",
                    "symbol": "AAA",
                    "events": self.snapshot["events"]["AAA"],
                },
                {},
            )
            req = {"op": "daily", "symbol": "AAA", "action": "archive"}
            out = service.run(self.store, req, files)
            self.assertTrue(out["archived"])
            self.assertEqual(out["result"]["buy"], out["locked"]["buy"])
            self.assertEqual(out["history"], 0)
            with self.assertRaisesRegex(ValueError, "锁定"):
                service.run(self.store, req, files)
        result = service.run(
            self.store,
            {"op": "daily", "symbol": "AAA", "at": "2025-08-08T16:05"},
            files,
        )
        self.assertEqual(result["result"]["settled"], 1)

    def test_empty_workbench(self):
        for op in ("valuation", "estimates", "regime", "industry", "news", "daily"):
            encode(service.run(self.store, {"op": op, "symbol": "AAA"}, None))
