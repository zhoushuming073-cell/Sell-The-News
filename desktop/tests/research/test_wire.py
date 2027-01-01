"""No production writes or external requests. All messages here are fixtures."""

import contextlib
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "research"))
import engine as e
import events
import wire


class Wire(unittest.TestCase):
    def setUp(self):
        d = self.enterContext(tempfile.TemporaryDirectory())
        root = Path(d) / "Research"
        root.mkdir()
        self.enterContext(patch.object(e, "ROOT", root))
        self.enterContext(patch.object(e, "watchlist", return_value=["AAA"]))
        self.c = self.enterContext(contextlib.closing(e.db()))
        self.item = {
            "id": 8,
            "headline": "Example Corp signed a $5 million contract",
            "created_at": wire.iso(time.time() - 90),
            "url": "https://example.org/report?utm_source=a",
            "symbols": ["AAA"],
        }

    def test_form_items_and_unknowns(self):
        story = dict(
            self.item,
            form="8-K",
            items="5.02,1.05,9.01",
            headline="Issuer · 8-K 5.02,1.05,9.01",
        )
        e.ingest("SEC", [story])
        events.drain(e)
        payload = json.loads(
            self.c.execute("select payload from wire_event").fetchone()[0]
        )
        self.assertEqual(payload["event_type"], "召回安全")
        self.assertIn("1.05 重大网络安全事件", payload["risk_flags"])
        self.assertIsNone(payload["direction"])
        for form, items in (("6-K", "1.05"), ("8-K", "11.05"), ("8-K", "7.01,9.01")):
            self.assertFalse(
                events.filing_topics(dict(via="SEC", filing=form, items=items))
            )
        self.assertFalse(
            events.filing_topics(dict(via="Finnhub", filing="8-K", items="1.05"))
        )

    def test_reindex_unverified_filing_once(self):
        e.ingest("SEC", [dict(self.item, form="8-K", items="4.02")])
        with patch.object(events, "filing_topics", return_value=[]):
            events.drain(e)
        raw = self.c.execute("select * from wire").fetchall()
        events.refresh_filing_topics(e)
        events.refresh_filing_topics(e)
        payload = json.loads(
            self.c.execute("select payload from wire_event").fetchone()[0]
        )
        self.assertEqual(payload["event_type"], "审计会计")
        self.assertEqual(
            payload["event_id"], payload["beforeItems"]["payload"]["event_id"]
        )
        self.assertIsNone(payload["direction"])
        self.assertEqual(raw, self.c.execute("select * from wire").fetchall())

    def test_retry_and_recovery(self):
        self.enterContext(patch.object(e, "alpaca", return_value=("key", "secret")))
        first = Mock(status_code=200, headers={"X-Ratelimit-Remaining": "9"})
        first.json.return_value = {"news": [self.item], "next_page_token": "next"}
        limited = Mock(status_code=429, headers={"Retry-After": "600"})
        last = Mock(status_code=200, headers={})
        last.json.return_value = {"news": [dict(self.item, id=9)]}
        with patch("requests.get", side_effect=[first, limited, last]) as get:
            for i in range(3):
                wire.run_job(e, "Alpaca", 60, wire.DEFAULT, ["AAA"], {})
                due, fail, raw = self.c.execute(
                    "select due,fail,cursor from wire_job"
                ).fetchone()
                if i < 2:
                    self.assertEqual(json.loads(raw)["token"], "next")
                if i == 1:
                    self.assertEqual(fail, 1)
                    self.assertGreater(due - time.time(), 585)
            self.assertEqual(
                get.call_args_list[1].kwargs["params"],
                get.call_args_list[2].kwargs["params"],
            )
            self.assertEqual(
                self.c.execute("select count(*) from wire").fetchone()[0], 2
            )
            self.assertNotIn("token", json.loads(raw))

    def test_empty_and_failure_isolation(self):
        with patch.object(wire, "step", return_value=(0, {}, None, False)):
            wire.run_job(e, "Fed", 30, wire.DEFAULT, [], {})
        with patch.object(wire, "step", side_effect=TimeoutError):
            wire.run_job(e, "BIS", 30, wire.DEFAULT, [], {})
        self.assertEqual(
            dict(self.c.execute("select name,state from wire_job")),
            {"Fed": "空响应", "BIS": "TimeoutError"},
        )

    def test_duplicate_replay_and_actual_display(self):
        e.ingest("Alpaca", [self.item, self.item])
        self.assertEqual(events.drain(e), 1)
        self.assertEqual(events.drain(e), 0)
        self.assertIsNone(self.c.execute("select displayed from wire").fetchone()[0])
        wire.control(
            e,
            {
                "action": "display",
                "rows": [{"id": "Alpaca:8", "rev": self.item["created_at"]}],
            },
        )
        h = wire.health(e)
        self.assertEqual(h["events"], 1)
        self.assertEqual(h["timing"]["捕捉至呈现"]["n"], 1)
        self.assertEqual(h["timing"]["上游收录"]["n"], 0)

    def test_immutable_raw_and_updated_cluster(self):
        e.ingest(
            "Alpaca",
            [
                self.item,
                dict(self.item, id=9, url="https://example.org/report?utm_source=b"),
                dict(
                    self.item,
                    id=10,
                    headline="Example Corp signed a $9 million contract",
                ),
            ],
        )
        events.drain(e)
        rows = [
            json.loads(v)
            for (v,) in self.c.execute("select payload from wire_event order by wid")
        ]
        self.assertEqual(len(set(x["event_id"] for x in rows)), 1)
        self.assertEqual([x["novelty"] for x in rows], [1, 0, 0.65])

    def test_future_rejected(self):
        e.ingest(
            "Alpaca", [dict(self.item, created_at=wire.iso(time.time() + 500)), {}]
        )
        self.assertEqual(
            self.c.execute("select count(*) from wire_reject").fetchone()[0], 2
        )
        self.assertEqual(e.feed({})["items"], [])

    def test_issuer_and_provider_content(self):
        e.ingest(
            "Alpaca",
            [dict(self.item, symbols=[], content="Public issuer document. " * 32)],
            aliases={"AAA": {"title": "EXAMPLE CORP"}},
            watch=["AAA"],
        )
        row = e.feed({"watchOnly": True})["items"][0]
        self.assertNotIn("providerText", row)
        self.assertEqual(row["matched"], ["AAA"])
        story = json.loads(self.c.execute("select body from news").fetchone()[0])
        self.assertIn("Public issuer document", e.articles.read(story)[1])

    def test_scheduling_independent_of_model(self):
        with patch.object(e, "automatic", return_value=False):
            rules = dict(
                wire.schedule(e, dict(wire.DEFAULT, priority=["AAA"]), ["AAA", "BBB"])
            )
        self.assertLess(rules["Finnhub:AAA"], rules["Finnhub:BBB"])
        self.assertNotIn("GlobeNewswire", rules)

    def test_restricted_path(self):
        with (
            patch.object(
                wire,
                "fetch",
                return_value=Mock(
                    status_code=200, text="User-agent: *\nDisallow: /", ok=True
                ),
            ) as call,
            patch.object(e.articles, "public_address"),
        ):
            with self.assertRaises(wire.Offline):
                wire.public(e, "https://example.org/feed")
            self.assertEqual(call.call_count, 1)

    def test_xml_restrictions(self):
        with self.assertRaises(ValueError):
            wire.parse_feed("Fed", b"<!DOCTYPE foo><rss/>", {}, [])

    def test_negative_qualifiers_and_quote_guard(self):
        def check(t, span=None):
            n = dict(
                self.item, title=t, via="Alpaca", published=self.item["created_at"]
            )
            return events.extract(
                n,
                t,
                {
                    "kind": "商业合同",
                    "quote": span or t,
                    "direction": 1,
                    "model": "test",
                },
            )

        for text in [
            "Example signed a non-binding letter of intent.",
            "Example may be awarded a contract.",
            "Example announced an application for approval.",
        ]:
            self.assertIsNone(check(text)["direction"])
        v = check("Example was awarded a $5 million contract.")
        self.assertEqual(v["direction"], 1)
        self.assertIsNone(v["surprise"])
        self.assertIsNone(
            check("Example won a contract.", "They won a $55m contract.")["direction"]
        )

    def test_all_categories(self):
        self.assertGreaterEqual(len(events.TYPES), 20)
        self.assertNotEqual(events.HALF["财报"], events.HALF["传闻"])

    def test_no_economic_direction_from_title(self):
        v = events.extract(
            dict(
                self.item,
                title=self.item["headline"],
                via="Alpaca",
                published=self.item["created_at"],
            )
        )
        self.assertIsNone(v["direction"])

    def test_model_selection_limited_to_sentence(self):
        body = "The U.S. regulator issued a recall. Separate sentence here."
        with patch.object(e, "generate", return_value={"sentence": 0}):
            self.assertEqual(
                events.select(e, body)["quote"], "The U.S. regulator issued a recall."
            )
        with patch.object(e, "generate", return_value={"sentence": 20}):
            self.assertIsNone(events.select(e, body))
