"""Isolated SQLite and Parquet fixtures. No live collector, model or network."""

import datetime as dt
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import duckdb

ROOT = Path(__file__).resolve().parents[2] / "research"
sys.path[:0] = [str(ROOT / "integrated"), str(ROOT)]
import catalyst_lab as c
import service  # noqa: F401  # Bootstrap the same package search path as the isolated desktop worker.
from common import Store, encode

DAYS = [str(d) for j in range(275) if (d := dt.date(2024, 1, 2) + dt.timedelta(days=j)).weekday() < 5]


def when(i, clock="16:00"):
    return c._local(DAYS[i], clock)


class Lab(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        base = Path(cls.tmp.name)
        cls.files = {"calendar": [str(base / "cal.parquet")], "split": [str(base / "bars.parquet")]}
        with duckdb.connect() as db:
            db.execute("CREATE TABLE sessions(trade_date DATE, close_time VARCHAR)")
            db.execute("""CREATE TABLE bars(symbol VARCHAR, trade_date DATE, open DOUBLE, high DOUBLE,
                       low DOUBLE, close DOUBLE, volume DOUBLE, ingested_at VARCHAR)""")
            data, sessions = [], []
            for i, day in enumerate(DAYS):
                sessions.append((day, day + (" 13:00:00" if i == 40 else " 16:00:00")))
                for sym in ("AAA", "SPY"):
                    if sym == "SPY" and i == 45:
                        continue
                    price = (100 + i if i != 100 else 170) if sym == "AAA" else 200 + i * 0.2
                    data.append(
                        (
                            sym,
                            day,
                            price,
                            price + 1,
                            price - 1,
                            price,
                            350 if i == 100 else 100,
                            when(i, "12:50"),
                        )
                    )
            # A later restatement must not displace the initial bar at an earlier cutoff.
            data.append(("AAA", DAYS[100], 777, 778, 776, 777, 300, when(170, "17:00:00.000001")))
            db.executemany("INSERT INTO sessions VALUES (?,?)", sessions)
            db.executemany("INSERT INTO bars VALUES (?,?,?,?,?,?,?,?)", data)
            db.execute("COPY sessions TO ? (FORMAT PARQUET)", cls.files["calendar"])
            db.execute("COPY bars TO ? (FORMAT PARQUET)", cls.files["split"])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(Path(tmp.name) / "integrated")
        self.addCleanup(self.store.db.close)
        self.engine = SimpleNamespace(ROOT=Path(tmp.name))
        self.db = sqlite3.connect(Path(tmp.name) / "research.sqlite")
        self.addCleanup(self.db.close)
        self.db.executescript("""
          CREATE TABLE wire(id INTEGER PRIMARY KEY, story TEXT, provider TEXT, published TEXT, seen TEXT, stored TEXT);
          CREATE TABLE wire_event(wid INTEGER PRIMARY KEY, processed TEXT, payload TEXT);
        """)

    def event(self, i, title=None, clock="09:00", processed=None, kind="财报", **kw):
        at = when(i, clock)
        with self.db:
            wid = self.db.execute(
                "INSERT INTO wire VALUES(NULL,?,'fixture',?,?,?)", (f"s{i}-{title}", at, at, at)
            ).lastrowid
            payload = {
                "event_id": str(wid),
                "time": at,
                "headline": title or f"results {i}",
                "event_type": kind,
                "affected_entities": ["AAA"],
                "direction": 1,
                "verifiedSpan": True,
                "evidence": "announced results",
                "url": f"https://example.org/{wid}",
            }
            payload.update(kw)
            self.db.execute("INSERT INTO wire_event VALUES(?,?,?)", (wid, processed or at, encode(payload)))

    def record(self, kind, ref, period, at, x):
        with self.store.db:
            self.store.put(kind, "AAA", ref, period, None, at, "SEC", encode(x), x)
            self.store.db.execute("UPDATE records SET fetched=? WHERE ref=?", (at, ref))

    def report(self, i, clock="17:00", **kwargs):
        x = c.build(self.store, self.engine, "aaa", when(i, clock), self.files, **kwargs)
        encode(x)
        return x

    def test_adjusted_close_and_revisions(self):
        self.assertEqual(self.report(40, "12:59")["day"], DAYS[39])
        self.assertEqual(self.report(40, "13:00")["day"], DAYS[40])
        self.assertEqual(self.report(100, "15:59")["day"], DAYS[99])
        self.event(100)
        self.assertLess(self.report(170)["features"]["reaction1"], 0)
        self.assertGreater(self.report(170, "17:00:00.000001")["features"]["reaction1"], 0)

    def test_after_hours_and_matched_spy(self):
        self.event(40, clock="13:00")
        self.event(110)
        x = self.report(170)
        self.assertEqual(x["study"]["1"]["n"], 1)
        self.assertAlmostEqual(x["study"]["1"]["meanReturn"], 141 / 140 - 1)
        self.assertEqual(x["study"]["5"]["n"], 1)
        self.assertEqual(x["study"]["5"]["excessN"], 0)
        self.assertIsNone(x["study"]["5"]["meanExcess"])
        self.assertTrue(x["study"]["60"]["insufficient"])
        self.assertIn("样本不足", encode(x))

    def test_distinct_nonoverlapping_horizons(self):
        for i in (20, 22, 40, 44, 50, 90, 101):
            self.event(i)
        self.event(75, kind="监管")
        self.event(101, "second story")
        x = self.report(105)
        self.assertEqual([x["study"][str(n)]["n"] for n in c.WINDOWS], [6, 4, 4, 2, 1])
        self.assertFalse(x["study"]["1"]["insufficient"])
        self.assertEqual(set(x["focus"]["windows"]), {"1", "5"})

    def test_processed_revision_and_schedule(self):
        self.event(99, processed=when(100, "17:00:00.000001"))
        self.event(98, revision=when(150))
        self.event(100, "SNDK Schedules Earnings Call")
        x = self.report(100, model={"available": when(100, "17:00:00.01"), "score": 80})
        self.assertIsNone(x["focus"])
        self.assertIsNone(x["model"])
        self.assertEqual(x["features"]["news7d"], 1)
        self.assertEqual(x["features"]["positive7d"], 0)
        self.assertEqual(self.report(101)["focus"]["title"], "results 99")
        self.assertIsNone(self.report(101)["features"]["sellTheNews"])

    def test_verified_vote_and_de_duplication(self):
        self.event(97)
        self.event(100, "Revenue beats estimates")
        self.event(100, "Revenue beats estimates", url="https://mirror.org/dup")
        self.event(100, "Other source", event_id="2")
        self.event(100, "Mirrored again", url="https://example.org/2")
        x = self.report(104)
        f = x["features"]
        self.assertEqual(len(x["events"]), 2)
        self.assertEqual(f["sellTheNews"], 1)
        self.assertAlmostEqual(f["giveback"], 29 / 5, places=4)
        self.assertEqual(x["focus"]["windows"]["5"]["available"], when(104))
        self.assertEqual(x["focus"]["measuredAt"], when(104))
        self.assertAlmostEqual(f["persistence"], 204 / 170 - 220.8 / 220)
        self.assertIsNotNone(f["crowding"])
        self.assertEqual(f["novelty"], 1)
        self.assertIn(DAYS[100], [m["day"] for m in x["anomalies"]])
        self.assertEqual(len(next(m for m in x["anomalies"] if m["day"] == DAYS[100])["candidates"]), 1)

    def test_multi_entity_not_attributed(self):
        self.event(100, affected_entities=["AAA", "BBB"], perEntity={"BBB": {"direction": 1}})
        x = self.report(100)
        self.assertIsNone(x["features"]["sellTheNews"])
        self.assertEqual(x["features"]["positive7d"], 0)

    def test_filing_retro_and_consensus_boundary(self):
        self.record(
            "sec", "1", DAYS[65], when(145), {"form": "10-Q", "filed": DAYS[100], "metrics": {"revenue": 110}}
        )
        self.record(
            "estimates",
            "prior",
            DAYS[65],
            when(64),
            [{"period": DAYS[65], "horizon": "fiscal quarter", "revenue": 100}],
        )
        self.record(
            "estimates",
            "later",
            DAYS[65],
            when(66),
            [{"period": DAYS[65], "horizon": "fiscal quarter", "revenue": 105}],
        )
        self.assertEqual(self.report(144)["secStudy"]["1"]["n"], 0)
        x = self.report(145)
        self.assertAlmostEqual(x["secStudy"]["1"]["meanReturn"], 201 / 170 - 1)
        self.assertAlmostEqual(x["features"]["surprise"], 0.1)
        self.assertIsNone(x["focus"])
        self.assertIsNone(x["features"]["sellTheNews"])

    def test_no_prices_or_schema_writes(self):
        before = list(self.store.db.execute("SELECT name FROM sqlite_master"))
        self.event(100)
        x = c.build(self.store, self.engine, "AAA", when(100), {})
        self.assertEqual(x["features"]["news24h"], 1)
        self.assertIsNone(x["features"]["ret1"])
        self.assertEqual(list(self.store.db.execute("SELECT name FROM sqlite_master")), before)

    def test_locked_predictions_pending_until_settlement(self):
        db = self.store.db
        db.executescript("""
            CREATE TABLE agent_call(symbol,horizon,entry,issued,body);
            CREATE TABLE agent_outcome(symbol,horizon,entry,exit,settled,body);
        """)
        with db:
            db.execute(
                "INSERT INTO agent_call VALUES('AAA','short',?,?,?)", (DAYS[90], when(89), '{"value":60}')
            )
            db.execute(
                "INSERT INTO agent_outcome VALUES('AAA','short',?,?,?,?)",
                (DAYS[90], DAYS[94], when(98), encode({"actual": -0.1, "spy": 0.01, "available": when(96)})),
            )
        self.assertFalse(self.report(88)["reviews"])
        self.assertEqual(self.report(97)["reviews"][0]["after"], "待结算")
        self.assertIn("方向相反", self.report(98)["reviews"][0]["detail"])

    def test_append_only_actual_clock(self):
        m = {
            "available": when(100, "16:05"),
            "score": 70,
            "direction": 1,
            "confidence": 0.8,
            "model": "fixture",
        }
        f = {"reaction1": 0.02, "macro_exposure": None, "expectation_gap": 0.01}
        with patch.object(c, "_now", return_value=when(100, "16:05:00.000004")):
            entry = c.archive(self.store, "AAA", when(90), f, m)
        self.assertEqual(c.archive(self.store, "AAA", when(90), f, m), entry)
        self.assertIsNone(c.features_at(self.store, "AAA", when(100, "16:05:00.000003")))
        self.assertEqual(c.features_at(self.store, "AAA", entry["available"]), entry)
        self.assertIsNone(c.features_at(self.store, "BBB", when(110)))
        with patch.object(c, "_now", return_value=when(101)):
            newer = c.archive(self.store, "AAA", when(100), {"ret1": 0.1})
        self.assertEqual(c.history(self.store, "AAA", when(102)), [newer, entry])
        self.assertEqual(c.history(self.store, "AAA", when(101), 1), [newer])
        self.assertEqual(self.report(100, "16:05:00.000004")["model"]["score"], 70)
        self.assertIsNone(self.report(100, "16:05:00.000003")["model"])

    def test_official_acceptance_and_mutable_news(self):
        self.db.execute("ALTER TABLE wire ADD COLUMN raw TEXT")
        self.db.execute(
            "INSERT INTO wire VALUES(1,'SEC1','SEC',NULL,?,?,?)",
            (when(60), when(60), encode({"accepted": when(59, "10:00")})),
        )
        self.db.execute(
            "INSERT INTO wire_event VALUES(1,?,?)",
            (
                when(60),
                encode(
                    {
                        "headline": "official 8-K",
                        "event_type": "公司治理",
                        "affected_entities": ["AAA"],
                        "time": when(59, "10:00"),
                        "accession": "SEC1",
                    }
                ),
            ),
        )
        self.db.commit()
        self.store.db.execute("""CREATE TABLE news_intel_event(event_id,headline,source,canonical_url,
            published_at,first_seen_at,updated_at,metadata,symbols)""")
        self.store.db.execute(
            """INSERT INTO news_intel_event VALUES('1','revised','RSS',NULL,?,?,?,'{}','["AAA"]')""",
            (when(59), when(60), when(61)),
        )
        self.assertEqual(len(self.report(59)["events"]), 0)
        self.assertEqual(len(self.report(60)["events"]), 1)
        self.assertEqual(len(self.report(61)["events"]), 2)

    def test_evidence_cutoff_for_study(self):
        self.event(70)
        self.event(72)
        x = self.report(180)
        self.assertEqual(x["study"]["1"]["n"], 1)
        self.assertEqual(x["study"]["5"]["n"], 0)

    def test_desk_exports_latest_prior_ny_receipt(self):
        import desk

        snapshots = [
            ("2024-06-17T12:00:00Z", 1),
            ("2024-06-18T00:30:00Z", 2),
            ("2024-06-18T14:30:00Z", 3),
            ("2024-06-20T15:00:00Z", 4),
        ]
        for seen, v in snapshots:
            with patch.object(c, "_now", return_value=c._utc(seen)):
                c.archive(self.store, "AAA", seen, {"news7d": v, "empty": None})
        days = ["2024-06-17", "2024-06-18", "2024-06-20", "2024-06-21"]
        x = desk.export(self.store, "AAA", days, "2024-06-21T20:30:00Z")
        self.assertEqual((x["start"], x["end"]), ("2024-06-18", "2024-06-20"))
        self.assertEqual(x["cuts"]["2024-06-18"]["features"], {"news7d": 2})
        self.assertEqual(x["cuts"]["2024-06-20"]["features"], {"news7d": 3})
        with self.assertRaises(ValueError):
            desk.export(self.store, "AAA", days, "2024-06-18T20:30:00Z")

    def test_invalid_archive(self):
        with patch.object(c, "_now", return_value=when(100)):
            for f in ({"bad": float("nan")}, {"bad": True}, {"bad": "later"}, {"x": {}}):
                with self.assertRaises(ValueError):
                    c.archive(self.store, "AAA", when(99), f)
            with self.assertRaises(ValueError):
                c.archive(self.store, "AAA", when(99), {"x": 1}, {"available": when(101)})
            with self.assertRaises(ValueError):
                c.archive(self.store, "AAA", when(101), {"x": 1})
            with self.assertRaises(ValueError):
                c.features_at(self.store, "AAA", "2024-01-02")


if __name__ == "__main__":
    unittest.main()
