"""Exercise the same routing and two-database boundary used by the Tauri worker."""

import contextlib
import datetime as dt
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "research" / "integrated"))
import service
import memory
import wire
from common import Store
from news_intel import NewsEvent, NewsStore

T0 = "2025-03-10T00:00:00+00:00"
T1 = "2025-03-11T00:00:00+00:00"
T2 = "2025-03-12T00:00:00+00:00"


class Intelligence(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.store = Store(self.root / "Integrated")
        self.addCleanup(self.store.db.close)
        memory.setup(self.store)
        self.engine = SimpleNamespace(
            db=lambda: sqlite3.connect(self.root / "research.sqlite"),
            watchlist=lambda: ["AAA", "BBB"], ROOT=self.root,
        )
        with contextlib.closing(self.engine.db()) as db:
            wire.setup(db)

    def call(self, action="timeline", **kwargs):
        op = "agent" if action == "recall" else "news_intel"
        return service.desktop(self.store, dict(op=op, action=action, **kwargs), {}, self.engine)

    def put(self, name, at, provider, symbols, title, **data):
        with contextlib.closing(self.engine.db()) as db, db:
            raw = json.dumps({"source":provider,"summary":"Only in story body"})
            key = db.execute(
                "INSERT INTO wire(story,rev,provider,published,seen,stored,raw) VALUES(?,?,?,?,?,?,?)",
                (name, at, provider, T0, at, at, raw),
            ).lastrowid
            event = dict(event_id=name, headline=title, affected_entities=symbols, **data)
            db.execute("INSERT INTO wire_event VALUES(?,?,?)",(key, json.dumps(event), at))

    def test_desktop_worker_without_library_or_market_symbol(self):
        for action, key in [("timeline", "items"), ("status", "recent"), ("search", "items")]:
            result = subprocess.run(
                [sys.executable, "-IBu", str(ROOT / "research/integrated/service.py"), "integrated"],
                input=json.dumps({"op":"news_intel", "action":action}), capture_output=True, text=True,
                env={**os.environ, "HOME":str(self.root)}, cwd=self.root, check=True, timeout=10,
            )
            self.assertEqual(json.loads(result.stdout)["value"][key], [])

    def test_group_first_observed_and_direction(self):
        self.put("a", T0, "X", ["AAA","BBB"], "Low")
        self.put("b", T1, "Z", ["AAA"], "Mid")
        self.put("a", T2, "Y", ["AAA","BBB"], "Highest", materiality=.9, direction=1,
                 perEntity={"AAA":{"direction":-1,"verifiedSpan":True}})
        rows = self.call()["items"]
        self.assertEqual([r["title"] for r in rows], ["Mid","Highest"])
        self.assertEqual(rows[1]["firstSeen"], T0)
        self.assertEqual(rows[1]["versions"], 2)
        self.assertIsNone(rows[1]["direction"])
        self.assertIsNone(self.call(symbol="BBB")["items"][0]["direction"])
        self.assertEqual(self.call(symbol="AAA")["items"][1]["direction"], "利空")
        self.assertEqual(len(self.call(major=True)["items"]), 1)
        for f in ({"major":True}, {"query":"Highest"}, {"query":"Low"}):
            match = self.call(**f)["items"][0]
            self.assertEqual((match["firstSeen"], match["versions"]), (T0, 2))
            self.assertEqual(match["title"], f.get("query", "Highest"))
            self.assertEqual(set(match["via"]), {"X","Y"})
        self.assertTrue(self.call(limit=1)["more"])

    def test_union_and_literal_search(self):
        self.put("a", T0, "wire", ["AAA"], "Alpha", url="https://example.org/a")
        store = NewsStore(self.store.db)
        store.upsert([
            NewsEvent("Alpha", "IR", T0, T1, source_url="https://example.org/a?utm_campaign=z", symbols=("AAA",)),
            NewsEvent("Special release", "SEC", T1, T2, content="Memo 100% complete", symbols=("BBB",)),
        ])
        rows = self.call()["items"]
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["title"], "Special release")
        self.assertEqual(set(rows[1]["via"]), {"IR","wire"})
        self.assertEqual(len(self.call(query="body")["items"]), 1)
        self.assertEqual(len(self.call(query="100%")["items"]), 1)
        self.assertEqual(self.call(symbol="AAA",query="100%")["items"], [])
        self.assertEqual(self.call(query="') OR 1=1 --")["items"], [])
        self.assertEqual(self.call("search",query="BRK.B NOT")["items"], [])

    def test_recall_persists_across_calls_and_isolates_issuer(self):
        memory.add_state(self.store,entity_type="macro",entity_key="US",state_type="regime",
                         as_of=T0,available_at=T0,source="regime",
                         value={"factor":{"detail":"VIX 16.22"},"environment":{"通胀":"上行"}})
        memory.add_fact(self.store,entity_type="symbol",entity_key="AAA",fact_type="sec_fundamentals",
                        value={"metrics":{"income":1250000000},"form":"10-Q"},source="sec",available_at=T0)
        for sym, value in [("AAA","跟踪经营现金流是否改善"),("BBB","经营现金流下滑")]:
            memory.add_fact(self.store,entity_type="symbol",entity_key=sym,fact_type="agent_note",
                            value={"text":value},source="note",available_at=T0)
        data = self.call("recall",symbol="AAA")
        self.assertIn("12.50", data["fundamentals"])
        self.assertEqual(data["macro"], "VIX 16.22")
        self.assertEqual(data["indicators"]["通胀"], "上行")
        hits = self.call("recall",symbol="AAA",search=True,query="现金流")["items"]
        self.assertEqual([h["text"] for h in hits], ["跟踪经营现金流是否改善"])
        with self.assertRaises(ValueError):
            self.call("recall",symbol="CCC")

    def test_nested_headline_returns_readable_evidence_not_serialized_data(self):
        memory.add_fact(self.store, entity_type="symbol", entity_key="AAA", fact_type="agent_snapshot",
                        value={"change":"首次建档", "events":[{"headline":"AI demand update",
                               "source":"https://example.org/ir"}], "internal":"raw-payload"},
                        source="agent_snap", available_at=T0)
        hit = self.call("recall", symbol="AAA", search=True, query="AI")["items"][0]
        self.assertEqual(hit["text"], "首次建档 · 当时新闻 · AI demand update")
        self.assertEqual(hit["url"], "https://example.org/ir")
        self.assertNotIn("raw-payload", hit["text"])
        other = self.call("recall", symbol="AAA", search=True, query="internal")["items"][0]
        self.assertEqual(other["text"], "首次建档")

    def test_search_cannot_resurrect_revised_or_future_facts(self):
        for at, text in [(T0,"withdrawn"),(T1,"corrected"),("2099-03-12T00:00:00+00:00","future")]:
            memory.add_fact(self.store, entity_type="symbol",entity_key="AAA",fact_type="agent_note",
                            value=text,valid_from=T0,available_at=at,source="test")
        for q in ["withdrawn","future"]:
            self.assertEqual(self.call("recall",symbol="AAA",search=True,query=q)["items"], [])
        self.assertEqual(len(self.call("recall",symbol="AAA",search=True,query="corrected")["items"]), 1)

    def test_official_manual_refresh_is_bounded_and_idempotent(self):
        (self.root / "sec-identity.txt").write_text("dev@example.test")
        self.engine.cached = lambda k: (0, {"AAA":{"cik_str":123}} if k=="wire:tickers" else None)
        yesterday = (dt.datetime.now(dt.UTC) - dt.timedelta(days=1)).isoformat()
        data = {"cik":"0000000123","filings":{"recent":{
            "form":["4","4"],"accessionNumber":["001-01","001-02"],
            "acceptanceDateTime":[yesterday,yesterday],"primaryDocument":["x.htm","y.htm"]}}}
        response = SimpleNamespace(status_code=200, content=json.dumps(data).encode(),json=lambda:data)
        self.engine.wire = SimpleNamespace(public=Mock(return_value=response))
        for _ in range(2):
            result = self.call("sync_sec",symbol="AAA")
            self.assertEqual(result["count"],2)
        self.engine.wire.public.assert_called_with(self.engine,"https://data.sec.gov/submissions/CIK0000000123.json")
        self.assertEqual(len(self.call(symbol="AAA")["items"]), 2)
        hits = self.call("recall",symbol="AAA",search=True,kind="news_event")["items"]
        self.assertEqual(len(hits), 2)
        self.assertIn("sec.gov",hits[0]["url"])
        with self.assertRaises(ValueError):
            self.call("sync_sec",symbol="AAA",at=T1)
        with self.assertRaises(ValueError):
            self.call("collect",sources=[{"type":"rss","url":"https://untrusted.test"}])
