import datetime as dt
import gzip
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "research" / "integrated"))
import evidence_desk as desk
from common import Store, encode, stamp

AT = "2026-05-12T18:00:00+00:00"
LATER = "2026-08-18T18:00:00+00:00"
URL = "https://www.sec.gov/example"
ACC = "0000000123-26-000001"


def section(result, label):
    return next(s["items"] for s in result["sections"] if label in s["title"])


class EvidenceDesk(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.s = Store(self.path / "Integrated")
        self.addCleanup(self.s.db.close)
        self.engine = SimpleNamespace(ROOT=self.path, db=lambda: self.fail("use read-only connection"))
        self.db = sqlite3.connect(self.path / "research.sqlite")
        self.addCleanup(self.db.close)
        self.db.executescript("""
        CREATE TABLE cache(id TEXT PRIMARY KEY, ts INTEGER, body TEXT);
        CREATE TABLE wire(id INTEGER PRIMARY KEY, provider TEXT, published TEXT, seen TEXT, stored TEXT, raw TEXT);
        """)

    def put(self, kind, ref, period, payload, at=AT, symbol="AAA", url=URL):
        with self.s.db:
            self.s.put(kind, symbol, ref, period, None, at, url, encode([payload, at]), payload)

    def cache(self, key, data, at=AT):
        with self.db:
            self.db.execute(
                "REPLACE INTO cache VALUES (?,?,?)",
                (key, int(dt.datetime.fromisoformat(at).timestamp()), encode(data)),
            )

    def sec(self, period="2026-03-31", revenue=110, at=AT, form="10-Q", **extra):
        filed = str(dt.date.fromisoformat(period) + dt.timedelta(days=35))
        self.put(
            "sec",
            period + form,
            period,
            {
                "form": form,
                "filed": filed,
                "fiscal": "FY2026 Q1",
                "metrics": dict(revenue=revenue, **extra),
            },
            at,
        )

    def build(self, at=AT):
        result = desk.build(self.s, self.engine, "aaa", at)
        encode(result)
        return result

    def test_read_only_empty_and_future_data(self):
        self.sec(at=LATER)
        self.cache("earnings:v1:AAA", {"name": "FUTURE", "symbol": "AAA"}, LATER)
        self.put("macro", "m", "2026-05-13", {"value": 44}, symbol="DGS10")
        self.s.db.execute("PRAGMA query_only=1")
        result = self.build()
        self.assertFalse(any(s["items"] for s in result["sections"]))
        self.assertTrue(result["questions"])
        self.assertTrue(all(x is None for x in result["features"].values()))
        self.assertNotIn("FUTURE", encode(result))

    def test_annual_is_never_quarter_and_missing_quarter_is_flagged(self):
        self.sec("2025-12-31", 500, form="10-K")
        self.sec("2025-09-30", 80)
        self.sec()
        result = self.build()
        self.assertNotIn("环比", encode(section(result, "档案")))
        self.assertIn("前一单季", encode(result["questions"]))

    def test_qoq_yoy_and_negative_base_conflict(self):
        self.sec("2025-12-31", 100, income=-4, operating=20, gross=50)
        self.sec("2025-03-31", 80)
        self.sec(income=6, operating=-1, gross=48)
        result = self.build()
        text = encode(section(result, "档案"))
        self.assertIn("+10.00%", text)
        self.assertIn("+37.50%", text)
        self.assertIn("变动 $10.00", text)
        self.assertEqual(len(section(result, "矛盾")), 2)
        self.assertIn("反证条件", result["hypotheses"][0]["detail"])

    def test_consensus_vintages_strict_cutoff_and_basis(self):
        self.sec(eps=1.5)
        self.cache(
            "earnings:v1:AAA",
            {
                "symbol": "AAA",
                "events": [
                    {
                        "period": "2026-03-31",
                        "date": "2026-05-01",
                        "source": "Finnhub",
                        "epsEstimate": 12345,
                    }
                ],
            },
        )
        row = {
            "period": "2026-03-31",
            "horizon": "fiscal quarter",
            "currency": "USD",
            "revenueBasis": "GAAP",
            "epsBasis": "adjusted",
            "eps": 2,
            "revenue": 100,
        }
        for day, changes in (
            ("2026-04-26", {}),
            ("2026-04-27", {"horizon": "fiscal year"}),
            ("2026-04-29", {"available": LATER}),
            ("2026-05-01", {"revenue": 1}),
            ("2026-05-03", {"revenue": 3}),
        ):
            self.put("estimates", "consensus", day, [{**row, **changes}], stamp(day))
        result = self.build()
        self.assertAlmostEqual(result["features"]["expectation_gap"], 0.10)
        self.assertIn("暂停比较", encode(section(result, "一致预期")))
        self.assertNotIn("12345", encode(result))
        self.put(
            "estimates", "consensus", "2026-04-30", [dict(row, currency="CAD")], stamp("2026-04-30")
        )
        self.assertIsNone(self.build()["features"]["expectation_gap"])

    def test_proxy_release_does_not_justify_postperiod_estimates(self):
        self.sec()
        self.cache(
            "earnings:v1:AAA",
            {
                "symbol": "AAA",
                "events": [
                    {
                        "period": "2026-03-31",
                        "date": "2026-05-01",
                        "source": "SEC 8-K 2.02 代理",
                        "revenueEstimate": 99,
                    }
                ],
            },
        )
        self.put(
            "estimates",
            "consensus",
            "2026-04-01",
            [
                {
                    "period": "2026-03-31",
                    "revenue": 100,
                    "horizon": "fiscal quarter",
                    "currency": "USD",
                    "basis": "GAAP",
                }
            ],
            stamp("2026-04-01"),
        )
        self.assertIsNone(self.build()["features"]["expectation_gap"])

    def test_guidance_ranges_revision_and_missing_target(self):
        self.sec(revenue=110e6)
        for day, text in [
            ("2026-01-01", "For Q1 FY2026, we expect revenue between $95 and $105 million."),
            ("2026-02-01", "For Q1 FY2026, we expect revenue of $110 million, plus or minus 3%."),
            ("2026-02-02", "Revenue is expected to be $230 million."),
            ("2026-02-03", "We expect to recognize deferred revenue of $400 million."),
        ]:
            self.put(
                "desk_text", day, day, {"date": day, "form": "EX-99.1", "url": URL, "guidance": [text]}
            )
        result = self.build()
        rows = section(result, "指引")
        self.assertEqual(len(rows), 3)
        self.assertIn("达到指引", rows[0]["title"])
        self.assertIn("高于指引", rows[1]["title"])
        self.assertNotIn("after", rows[2])
        self.assertAlmostEqual(result["features"]["guidance_change"], 0.1)

    def test_edgar_cached_submission_and_no_peek_before_ingestion(self):
        folder = self.path / "edgar/_tcache/www.sec.gov"
        folder.mkdir(parents=True)
        raw = folder / ("Archives-edgar-data-123-" + ACC + ".txt-12345678")
        raw.write_bytes(
            gzip.compress(b"""<DOCUMENT><TYPE>EX-99.1
        <TEXT><html><body>Outlook for the first quarter of fiscal 2026:
        Revenue is expected to be $100 million, plus or minus 2%.</body></html></TEXT></DOCUMENT>""")
        )
        Path(str(raw) + ".meta").write_text(
            encode(
                {
                    "fetched": int(dt.datetime.fromisoformat(LATER).timestamp()),
                    "headers": {"content-encoding": "gzip"},
                }
            )
        )
        self.cache(
            "earnings:v1:AAA",
            {"symbol": "AAA", "docs": [{"id": ACC, "date": "2026-02-01", "url": URL, "form": "8-K"}]},
        )
        self.sec(revenue=90e6)
        self.assertEqual(desk.sync(self.s, self.engine, "AAA", AT)["documents"], 0)
        self.assertEqual(desk.sync(self.s, self.engine, "AAA", LATER)["documents"], 1)
        self.assertFalse(section(self.build(), "指引"))
        self.assertIn("低于指引", encode(section(self.build(LATER), "指引")))

    def test_ir_requires_symbol_and_seen_time(self):
        for i, (provider, stored) in enumerate([("IR-AAA", AT), ("IR-BBB", AT), ("IR-AAA", LATER)]):
            with self.db:
                self.db.execute(
                    "INSERT INTO wire VALUES (?,?,?,?,?,?)",
                    (
                        i,
                        provider,
                        stamp("2026-01-02"),
                        stored,
                        stored,
                        encode(
                            {
                                "url": URL,
                                "summary": f"For Q1 FY2026, we expect revenue of ${100 + i} million.",
                            }
                        ),
                    ),
                )
        self.assertEqual(len(section(self.build(), "指引")), 1)
        self.assertEqual(len(section(self.build(LATER), "指引")), 2)

    def test_language_diff_restricts_to_same_form(self):
        self.sec(gross=66)
        self.sec("2025-03-31", 100, gross=40)
        for day, form, text in [
            ("2025-11-01", "10-Q", "Supply risks may delay shipments."),
            ("2026-02-01", "10-K", "Supply comparison invalid."),
            ("2026-05-01", "10-Q", "Supply constraints could raise costs."),
        ]:
            self.put("desk_text", day, day, {"date": day, "form": form, "url": URL, "risks": [text]})
        item = section(self.build(), "措辞")[0]
        self.assertIn("delay", item["before"])
        self.assertIn("raise", item["after"])
        self.assertIn("反证线索", item["detail"])
        self.assertEqual(item["beforeUrl"], URL)
        self.assertEqual(item["actualUrl"], URL)

    def test_verified_only_paths_and_active_intervals(self):
        for name, status, end in [
            ("BBB", "verified", ""),
            ("CCC", "pending", ""),
            ("DDD", "verified", "2026-01-01"),
        ]:
            self.put(
                "edge",
                name,
                "2025-01-01",
                {
                    "supplier": "AAA",
                    "customer": name,
                    "evidence": name,
                    "status": status,
                    "start": "2025-01-01",
                    "end": end,
                },
            )
        items = section(self.build(), "供应链")
        self.assertEqual(len(items), 1)
        self.assertIn("BBB", items[0]["title"])
        self.assertIn("待验证", items[0]["detail"])
        self.assertEqual(self.build()["features"]["supply_chain_impact"], 1)

    def test_supplier_matches_named_issuer_only_after_reference_data_is_seen(self):
        doc = {
            "date": "2026-02-01",
            "form": "10-K",
            "url": "https://www.sec.gov/Archives/edgar/data/123/doc.htm",
            "procurement": [
                "We purchase memory from Memory Example, Inc., and others.",
                "We may purchase memory from Another Example, Inc.",
                "We purchase memory from Ambiguous Company Name, Inc.",
            ],
        }
        self.put("desk_text", ACC, doc["date"], doc)
        self.cache(
            "wire:tickers",
            {
                "AAA": {"title": "First Corp", "cik_str": 123},
                "BBB": {"title": "Memory Example Inc.", "cik_str": 124},
                "BBBF": {"title": "Memory Example Inc.", "cik_str": 124},
                "CCC": {"title": "Another Example Inc.", "cik_str": 125},
                "DDD": {"title": "Ambiguous Company Name Inc.", "cik_str": 126},
                "EEE": {"title": "Ambiguous Company Name Inc.", "cik_str": 127},
            },
        )
        self.cache("watch:DDD", {"symbol": "DDD"})
        self.cache("watch:BBB", {"symbol": "BBB"}, LATER)
        desk.sync(self.s, self.engine, "AAA", AT)
        self.assertIsNone(self.build()["features"]["supply_chain_impact"])
        desk.sync(self.s, self.engine, "AAA", LATER)
        result = self.build(LATER)
        self.assertEqual(result["features"]["supply_chain_impact"], 1)
        self.assertIn("BBB", section(result, "供应链")[0]["title"])
        self.assertIsNone(self.build()["features"]["supply_chain_impact"])
        self.assertEqual(desk.build(self.s, None, "BBB", LATER)["features"]["supply_chain_impact"], 1)

    def test_memory_revision_has_no_future_leak(self):
        self.s.db.execute(
            "CREATE TABLE agent_note(id INTEGER PRIMARY KEY,symbol TEXT,at TEXT,body TEXT)"
        )
        with self.s.db:
            self.s.db.executemany(
                "INSERT INTO agent_note VALUES (?,?,?,?)",
                [(1, "AAA", AT, "研究笔记初版"), (2, "AAA", LATER, "研究笔记修订版")],
            )
        self.assertEqual(section(self.build(), "版本")[0]["detail"], "研究笔记初版")
        self.assertEqual(section(self.build(LATER), "版本")[0]["detail"], "研究笔记修订版")

    def test_version_archive_idempotent_and_later_falsification(self):
        self.sec("2025-03-31", 90)
        self.sec("2025-06-30", 138)
        self.sec()
        self.cache("earnings:v1:AAA", {"name": "Earlier name", "symbol": "AAA"})
        desk.sync(self.s, self.engine, "AAA", AT)
        desk.sync(self.s, self.engine, "AAA", AT)
        self.assertEqual(len(section(self.build(), "版本")), 1)
        self.cache("earnings:v1:AAA", {"name": "Later name", "symbol": "AAA"}, LATER)
        self.sec("2026-06-30", 100, LATER)
        desk.sync(self.s, self.engine, "AAA", LATER)
        self.assertIn("已被反证", encode(section(self.build(LATER), "版本")))
        self.assertNotIn("已被反证", encode(section(self.build(), "版本")))
        self.assertIn("Earlier name", encode(self.build()))

    def test_macro_aligns_same_dates_and_ignores_future(self):
        import agent_factors

        start = dt.date(2026, 4, 1)
        price, rate = 100, 4
        bars, values = [], []
        for i in range(42):
            day = str(start + dt.timedelta(days=i))
            diff = 0.25 if i % 2 else -0.25
            rate += diff
            price *= 1 + diff * 0.02
            bars.append((day, price, 1, AT if i != 41 else LATER, price))
            values.append([day, rate])
        self.cache("fred:DGS10", {"rows": values})
        with patch.object(agent_factors, "prices", return_value={"AAA": bars}):
            desk.sync(self.s, self.engine, "AAA", AT, files={"split": ["unused"]})
        result = self.build()
        self.assertAlmostEqual(result["features"]["macro_exposure"], 0.02)
        self.assertIn("40 组", encode(section(result, "宏观")))
        self.assertIsNone(self.build(LATER)["features"]["macro_exposure"])


if __name__ == "__main__":
    unittest.main()
