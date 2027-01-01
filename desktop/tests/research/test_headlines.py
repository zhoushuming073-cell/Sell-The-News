"""Exercise the real ingest path and admission logic with private databases."""

import contextlib
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "research"))

import ai_router
import engine as e
import headlines as h
import triage


class Headlines(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(e, "ROOT", Path(tmp)))
        self.watch = self.enterContext(
            patch.object(e, "watchlist", return_value=["NVDA"])
        )
        self.power = self.enterContext(patch.object(e, "battery_delay", return_value=3))
        self.pressure = self.enterContext(
            patch.object(triage, "pressure", return_value=1)
        )
        self.enterContext(patch.object(e.pages, "opened_pages", return_value={}))
        self.http = self.enterContext(patch("requests.Session.post"))
        self.c = self.enterContext(contextlib.closing(e.db()))
        self.row = {
            "id": 1,
            "headline": "Nvidia signs $5.3 billion contract",
            "related": "NVDA",
            "datetime": int(time.time()) - 30,
        }
        self.values = {"enabled": True, "tier": "9B", "scope": "watch"}
        self.addCleanup(h.WAKE.clear)
        self.respond(A="英伟达签署 [A0] 合同")

    def respond(self, **values):
        self.http.return_value.json.return_value = {
            "done": True,
            "message": {"content": json.dumps(values)},
        }

    def save(self, **values):
        return h.save(e, {**self.values, **values}, h.status(e)["revision"])

    def put(self, **changes):
        return e.ingest("Finnhub", [{**self.row, **changes}])

    def test_defaults_settings_and_validation(self):
        self.assertEqual(
            h.status(e),
            {
                "enabled": False,
                "tier": "9B",
                "scope": "watch",
                "revision": 0,
                "pending": 0,
                "done": 0,
                "failed": 0,
                "updated": "",
                "recent": [],
                "limit": 360,
                "used": 0,
            },
        )
        for changes in (
            {"enabled": 1},
            {"scope": "*"},
            {"tier": ["9B"]},
            {"extra": True},
        ):
            with self.assertRaises(ValueError):
                self.save(**changes)
        self.assertEqual(self.save()["revision"], 1)
        for bad in (0, True, 1.0):
            with self.assertRaises(ValueError):
                h.save(e, self.values, bad)

    def test_only_new_titles_wake_and_exact_watchlist(self):
        self.put()
        self.save()
        h.WAKE.clear()
        self.put(summary="Correction: 123")
        self.put(related="NVDA,NVDAX")
        self.put(id=2, related="NVDAX", headline="NVDA signs deal")
        self.put(id=3, related="", headline="Nvidia signs deal")
        self.put(id=4, related="NVDA", headline="Apple releases new device")
        self.put(id=5, related="NVDA", headline="A look at the economy")
        self.assertFalse(h.WAKE.is_set())
        self.assertEqual(h.status(e)["pending"], 0)
        self.put(headline="Nvidia to announce quarterly earnings on March 6")
        self.assertTrue(h.WAKE.is_set())
        self.respond(A="英伟达将于三月 [A0] 日公布季度业绩")
        h.work(e)
        self.assertEqual(h.status(e)["done"], 1)
        self.assertEqual(self.c.execute("SELECT count(*) FROM briefs").fetchone()[0], 0)
        self.assertEqual(
            self.c.execute("SELECT count(*) FROM news_triage").fetchone()[0], 0
        )
        h.WAKE.clear()
        self.put(
            headline="Nvidia to announce quarterly earnings on March 6",
            updated_at=self.row["datetime"] + 4,
        )
        self.assertFalse(h.WAKE.is_set())
        self.put(headline="Nvidia superseded", updated_at=self.row["datetime"] + 1)
        self.assertEqual(h.status(e)["done"], 1)

    def test_independent_dedupe_and_bilingual_feed(self):
        e.set_auto({"enabled": False})
        self.put()
        self.save()
        self.put(id=2)
        self.put(id=3)
        self.assertEqual(h.status(e)["pending"], 1)
        h.work(e)
        h.work(e)
        self.http.assert_called_once()
        self.assertIn("127.0.0.1", self.http.call_args.args[0])
        request = self.http.call_args.kwargs["json"]
        self.assertEqual(request["model"], e.MODEL)
        self.assertNotIn("$5.3", json.dumps(request["messages"]))
        self.assertEqual(
            self.c.execute("SELECT model,task,auto,state FROM ai_call").fetchone(),
            ("9B", "标题快译", 1, "ok"),
        )
        self.assertFalse(e.automatic())
        self.assertIsNone(h.lookup(self.c, "Finnhub:1", self.row["headline"]))
        item = e.feed({"query": "签署"})["items"][0]
        self.assertEqual(item["title"], self.row["headline"])
        self.assertEqual(item["headline"]["zh"], "英伟达签署 $5.3 billion 合同")
        self.put(id=2, headline="Correction: Nvidia signs $7 billion contract")
        self.assertIsNone(h.lookup(self.c, "Finnhub:2", self.row["headline"]))
        self.assertEqual(h.status(e)["pending"], 1)
        self.assertEqual(h.status(e)["done"], 1)

    def test_batch_size_tier_scope_and_pause(self):
        self.save(scope="all", tier="2B")
        for i in range(7):
            self.put(
                id=i, headline=f"Nvidia signs ${i} million contract", related="XYZ"
            )
        self.save(enabled=False, scope="all", tier="2B")
        h.work(e)
        self.http.assert_not_called()
        self.save(scope="all", tier="2B")
        self.respond(**{key: f"英伟达签署 [{key}0] 合同" for key in "ABCD"})
        h.work(e)
        self.assertEqual(h.status(e)["done"], h.BATCH)
        self.assertEqual(self.http.call_args.kwargs["json"]["model"], triage.SMALL)
        self.assertEqual(self.save()["pending"], 0)

    def test_auto_priority_resource_limits_and_manual_access(self):
        self.save()
        self.put()
        self.assertFalse(ai_router.allow(e, "2B", "初筛"))
        self.assertFalse(ai_router.allow(e, "9B", "事件精读"))
        with ai_router.measure(e, "9B", "手动精读", auto=False):
            pass
        with e.inference_lock(), self.assertRaises(BlockingIOError):
            h.work(e)
        self.power.return_value = -1
        with self.assertRaises(BlockingIOError):
            h.work(e)
        self.power.return_value = 3
        self.pressure.return_value = 2
        with self.assertRaises(BlockingIOError):
            h.work(e)
        self.pressure.return_value = 1
        marker = e.ROOT / "backtest.busy"
        marker.touch()
        with self.assertRaises(BlockingIOError):
            h.work(e)
        marker.unlink()
        with patch.object(ai_router, "HEADLINE_LIMIT", 0):
            self.assertEqual(h.work(e), 15)
            self.assertTrue(ai_router.allow(e, "9B", "财报精读"))
        self.http.assert_not_called()
        self.assertEqual(h.status(e)["pending"], 1)
        self.power.return_value = 45
        self.assertEqual(h.work(e), 45)
        self.assertTrue(ai_router.allow(e, "2B", "初筛"))

    def test_hourly_limit_independent_of_deep_reading(self):
        self.save()
        self.put()
        with patch.dict(ai_router.LIMIT, {"9B": 0}):
            h.work(e)
        self.assertEqual(h.status(e)["used"], 1)
        self.assertEqual(ai_router.budget_usage(self.c, time.time())["9B"]["used"], 0)
        self.put(id=22, headline="Nvidia announces new chips")
        with patch.object(ai_router, "HEADLINE_LIMIT", 1):
            h.work(e)
            self.http.assert_called_once()
            self.assertEqual(h.status(e)["pending"], 1)
            with self.c:
                self.c.execute("UPDATE ai_call SET at=at-3601")
            self.assertEqual(h.status(e)["used"], 0)
            self.respond(A="英伟达发布新芯片")
            h.work(e)
            self.assertEqual(h.status(e)["done"], 2)

    def test_bad_numbers_partial_batch_retry_cap(self):
        self.save()
        self.put()
        self.put(id=2, headline="Nvidia shares up 3%")
        self.respond(A="英伟达签署 [A0] 合同", B="英伟达股价上涨 4%")
        h.work(e)
        self.assertEqual(h.status(e)["done"], 1)
        h.work(e)
        self.http.assert_called_once()
        for bad in ("英伟达股价上涨 [B0]", "英伟达股价上涨 [A0] [A0]"):
            with self.c:
                self.c.execute("UPDATE headline_queue SET due=1 WHERE due>0")
            self.respond(A=bad)
            h.work(e)
        self.assertEqual(h.status(e)["failed"], 1)
        self.assertEqual(h.status(e)["pending"], 0)
        self.assertIsNone(h.lookup(self.c, "Finnhub:2", "Nvidia shares up 3%"))
        self.assertTrue(ai_router.allow(e, "9B", "财报精读"))

    def test_same_stamp_title_change_and_stale_replay(self):
        self.save()
        row = {**self.row, "headline": "Nvidia announces earnings date"}
        e.ingest("Alpaca", [row])
        self.respond(A="英伟达公布业绩发布日期")
        h.work(e)
        self.assertEqual(h.status(e)["done"], 1)
        e.ingest("Alpaca", [{**row, "summary": "Updated content only"}])
        self.assertEqual(h.status(e)["pending"], 0)
        e.ingest("Alpaca", [{**row, "headline": "Nvidia delays earnings date"}, row])
        self.assertEqual(h.status(e)["pending"], 1)
        self.assertEqual(h.status(e)["done"], 0)
        self.assertEqual(e.feed({})["items"][0]["title"], "Nvidia delays earnings date")

    def test_number_order_units_signs_and_schedule_tense(self):
        title = "Nvidia cuts guidance from $5B to $4B"
        _, tokens = h._mask("A", title)
        for invalid in (
            "英伟达将指引从 [A1] 下调至 [A0]",
            "英伟达将指引从 [A0] 下调至 [A1] 亿美元",
            "英伟达将指引从 [A0] 下调至 -[A1]",
        ):
            self.assertIsNone(h._restore(title, invalid, tokens))
        self.assertIn(
            "$4B", h._restore(title, "英伟达将指引从 [A0] 下调至 [A1]", tokens)
        )
        self.assertIsNone(
            h._restore(
                "Nvidia to announce quarterly earnings", "英伟达公布了季度业绩", {}
            )
        )

    def test_finnhub_ambiguous_ticker_and_company_mapping(self):
        self.watch.return_value = ["A", "ACME"]
        self.save()
        self.put(related="A", headline="A new product launch")
        self.put(id=2, related="A", headline="$A schedules its quarterly earnings call")
        e.ingest(
            "Finnhub",
            [
                {
                    **self.row,
                    "id": 3,
                    "related": "ACME",
                    "headline": "Example Industries signs contract",
                }
            ],
            aliases={"ACME": {"title": "EXAMPLE INDUSTRIES INC"}},
        )
        self.assertEqual(h.status(e)["pending"], 2)

    def test_settings_changed_during_inference(self):
        self.save()
        self.put()

        def change(*args, **kwargs):
            self.save(tier="2B")
            return self.http.return_value

        self.http.side_effect = change
        h.work(e)
        self.assertEqual(h.status(e)["done"], 0)
        self.assertEqual(h.status(e)["pending"], 1)
        self.http.side_effect = None
        self.watch.return_value = ["MSFT"]
        h.work(e)
        self.http.assert_called_once()
        self.assertEqual(h.status(e)["pending"], 0)

    def test_timeline_and_sec_outbox(self):
        from integrated import service
        from news_intel import NewsEvent, NewsStore

        store = service.Store(e.ROOT / "Integrated")
        self.addCleanup(store.db.close)
        self.save()
        self.put()
        e.events.drain(e)
        h.work(e)
        query = {"op": "news_intel", "action": "timeline", "query": "签署"}
        item = service.desktop(store, query, {}, e)["items"][0]
        self.assertEqual(item["headline"]["tier"], "9B")
        self.assertEqual(item["title"], self.row["headline"])
        notice = NewsEvent(
            "Nvidia submits annual report",
            "SEC",
            "2025-01-01T00:00:00Z",
            "2025-01-01T00:01:00Z",
            symbols=("NVDA",),
        )
        for _ in range(2):
            with h.supplement(e, store):
                NewsStore(store.db).upsert([notice])
        self.assertEqual(h.status(e)["pending"], 1)
        self.respond(A="英伟达提交年度报告")
        h.work(e)
        results = service.desktop(store, {**query, "query": "annual"}, {}, e)
        self.assertEqual(results["items"][0]["headline"]["zh"], "英伟达提交年度报告")
