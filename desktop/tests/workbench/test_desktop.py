"""Desktop adapter regressions. No real keys, live network or user writes."""

import sys, json, unittest, tempfile, sqlite3
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "research" / "integrated"))
import desktop_inputs as m, service, news
from common import Store, now


class Desktop(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.s = Store(temp.name)
        self.addCleanup(self.s.db.close)

    def test_no_quarter_from_annual(self):
        row = dict(
            form="10-K",
            date="2025-12-31",
            filed="2026-01-01",
            values={"营业收入": 55},
            valuation={"shares": 12},
            id="A",
            url="https://example.com",
        )
        m.filings(self.s, dict(symbol="AAA", rows=[row], quarters=[row]), 1770000000)
        f = self.s.read("sec", m.when(1770000000), "AAA")
        self.assertEqual(len(f), 1)
        self.assertEqual(f[0]["data"]["metrics"]["shares"], 12)
        self.assertFalse(self.s.read("sec", m.when(1769999999)))

    def test_no_title_or_unknown_direction(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.executescript(
            "create table news(id,published,body);create table briefs(fingerprint,story,body);"
        )
        t = m.when(1768000000)
        for i, (full, direction, key) in enumerate(
            [
                (0, "利好", "ok"),
                (1, "证据不足", "ok"),
                (1, "多空交织", "ok"),
                (1, "利空", "stale"),
                (1, "利空", "ok"),
            ]
        ):
            n = dict(
                id=str(i),
                title="story" + str(i),
                source="test",
                symbols=["AAA"],
                published=t,
            )
            b = dict(
                full=full, at=1768000001, impact={"AAA": dict(direction=direction)}
            )
            db.execute("insert into news values (?,?,?)", (i, t, json.dumps(n)))
            db.execute("insert into briefs values(?,?,?)", (key, i, json.dumps(b)))
        engine = SimpleNamespace(brief_key=lambda *_: "ok")
        m.articles(self.s, db, engine, m.when(1768000002))
        self.assertFalse(news.factor(self.s, "AAA", t)["events"])
        f = news.factor(self.s, "AAA", m.when(1768000002))
        self.assertEqual(len(f["events"]), 1)
        self.assertEqual(f["score"], -1)

    def test_replay_never_syncs_or_writes(self):
        with patch.object(m, "sync", side_effect=AssertionError):
            for op in (
                "supply",
                "valuation",
                "industry",
                "estimates",
                "news",
                "regime",
                "daily",
            ):
                req = dict(op=op, symbol="NVDA", at="2024-01-01")
                service.desktop(self.s, req, {}, None)
                with self.assertRaises(ValueError):
                    service.desktop(self.s, dict(req, action="save"), {}, None)
        self.assertEqual(self.s.db.total_changes, 0)

    def test_preserve_revision_reversal(self):
        for i, val in enumerate([1, 1, 2, 1]):
            m.record(
                self.s,
                "macro",
                "DGS10",
                "period",
                "2025-01-01",
                None,
                m.when(1768000000 + i),
                "FRED",
                dict(value=val),
            )
        self.assertEqual(len(self.s.db.execute("select * from records").fetchall()), 3)
        self.assertEqual(
            self.s.read("macro", m.when(1768000002))[0]["data"]["value"], 2
        )
        self.assertEqual(
            self.s.read("macro", m.when(1768000003))[0]["data"]["value"], 1
        )

    def test_credential_route(self):
        class Problem(Exception):
            pass

        e = SimpleNamespace(
            finn=lambda *a: SimpleNamespace(status_code=403), Problem=Problem
        )
        with patch.object(m, "sync"), self.assertRaisesRegex(ValueError, "目标价权限"):
            service.desktop(
                self.s, dict(symbol="AAA", op="valuation", action="sync"), {}, e
            )
        self.assertFalse(self.s.read("valuation_target", now()))
