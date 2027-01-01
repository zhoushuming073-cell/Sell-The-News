"""Isolated local routing, resource protections and model accounting."""

import contextlib
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "research"))

import ai_router as r
import engine as e
import events
import triage


class Routing(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        root = Path(folder) / "Research"
        root.mkdir()
        self.enterContext(patch.object(e, "ROOT", root))
        self.enterContext(patch.object(e, "watchlist", return_value=["NVDA", "SNDK"]))
        self.enterContext(patch.object(e, "battery_delay", return_value=3))
        self.enterContext(patch.object(triage, "pressure", return_value=1))
        self.enterContext(patch.object(e.pages, "opened_pages", return_value={}))
        self.now = int(time.time())
        self.db = self.enterContext(contextlib.closing(e.db()))
        self.title = (
            "SanDisk Schedules Fiscal First Quarter 2027 Earnings Conference Call"
        )
        self.row = dict(
            id=1, headline=self.title, datetime=self.now - 30, related="SNDK"
        )
        self.news = dict(
            self.row,
            headline="Nvidia signs $5 million contract",
            related="NVDA",
            url="https://example.com/news",
        )
        self.full = dict(full=True, title="英伟达签订合同", impact={}, at=self.now)
        self.http = self.enterContext(patch("requests.Session.post"))
        self.http.side_effect = AssertionError("unexpected model request")

    def test_calendar_and_old_payload(self):
        for title in (
            self.title,
            "SNDK to report quarterly results on January 28",
            "SanDisk announces date for its Q1 earnings release",
            "Sandisk will hold a conference call on May 3 to discuss Q3 earnings",
            "闪迪将于1月28日公布财报",
        ):
            old = dict(
                headline=title,
                materiality=0.9,
                event_type="财报",
                stage="结果",
                perEntity={"SNDK": {"direction": 1}},
                direction=1,
            )
            corrected = r.correct_event(old)
            self.assertEqual(old["perEntity"]["SNDK"]["direction"], 1)
            self.assertIsNone(corrected["perEntity"]["SNDK"]["direction"])
            self.assertEqual(corrected["event_type"], "财报日程")
            self.assertLess(corrected["materiality"], 0.3)
            decision = r.route(
                None,
                dict(title=title, event=old),
                ["SNDK"],
                dict(kind="财报", need=True),
            )
            self.assertEqual(decision["priority"], "P4", title)
            self.assertFalse(decision["deep"])
        e.ingest("Finnhub", [self.row])
        events.drain(e)
        payload = json.loads(
            self.db.execute("select payload from wire_event").fetchone()[0]
        )
        self.assertEqual(payload["stage"], "预告")
        self.assertFalse(e.feed({"important": True})["items"])
        with (
            patch.object(triage, "infer") as quick,
            patch.object(e, "translate") as deep,
        ):
            triage.work(e, self.now)
            e.run_one(3, True)
            quick.assert_not_called()
            deep.assert_not_called()

    def test_confirmed_results_and_conditional(self):
        for title in (
            "Sandisk reports Q1 financial results and schedules conference call",
            "SanDisk cuts guidance ahead of earnings call and posts EPS of $2",
            "SNDK earnings beat estimates",
            "Sandisk announces quarterly results and conference call",
        ):
            self.assertFalse(r.is_schedule(title), title)
        for title in (
            "Nvidia could win a contract",
            "Apple signs new supply contract",
            "Nvidia earnings preview",
            "Nvidia reportedly signs contract",
        ):
            self.assertFalse(
                r.route(None, dict(title=title), ["NVDA"], {"need": True})["deep"],
                title,
            )
        self.assertTrue(
            r.route(None, dict(title="SNDK earnings beat estimates"), ["SNDK"])["deep"]
        )
        self.assertTrue(
            r.route(
                None,
                dict(
                    title="Nvidia signs contract",
                    event=dict(
                        novelty=0,
                        conflict=True,
                        verifiedSpan=True,
                        evidence="Nvidia signs contract",
                    ),
                ),
                ["NVDA"],
            )["deep"]
        )

    def test_structure_and_current_revision(self):
        e.ingest("Finnhub", [self.news])
        self.http.side_effect = None
        self.http.return_value.json.return_value = {
            "done": True,
            "message": {
                "content": '{"A":"业务|公告|新增|是|签约|英伟达签订 $5 million 合同"}'
            },
        }
        triage.work(e, self.now)
        row = json.loads(self.db.execute("select body from news_triage").fetchone()[0])
        self.assertTrue(row["need"])
        self.assertEqual(row["rationale"], "签约")
        self.assertEqual(row["sourceTitle"], self.news["headline"])
        self.assertTrue(row["decision"]["deep"])
        self.assertIn("format", self.http.call_args.kwargs["json"])
        self.assertEqual(r.status(e)["models"]["2B"]["calls"], 1)
        self.assertEqual(
            triage.compact_decode({"A": "业务|未知|新鲜|是|签约|标题"}, 1), [{}]
        )

    def test_no_blanket_large_fallback(self):
        e.ingest("Finnhub", [dict(self.row, headline="Sandisk could move higher")])
        with (
            patch.object(triage, "infer", side_effect=TimeoutError) as f,
            patch.object(e, "translate") as g,
        ):
            triage.work(e, self.now)
            triage.work(e, self.now + 10)
            e.run_one(3, True)
            self.assertEqual(f.call_count, 1)
            self.assertEqual(f.call_args.args[2], triage.SMALL)
            g.assert_not_called()
        self.assertIn("2B", str(r.status(e)["degraded"]))

    def test_duplicate_revision_and_correction(self):
        e.ingest(
            "Finnhub",
            [
                self.news,
                dict(self.news, id=2),
                dict(
                    self.news,
                    id=3,
                    headline="Correction: Nvidia signs $7 million contract",
                ),
            ],
        )
        events.drain(e)
        self.assertEqual(r.status(e)["duplicates"], 1)
        self.assertEqual(r.status(e)["queue"]["deep"], 2)
        with patch.object(e, "translate", return_value=self.full) as g:
            for _ in range(4):
                e.run_one(3, True)
            self.assertEqual(g.call_count, 2)
            self.assertIn("Correction", g.call_args_list[0].args[0]["title"])
        self.assertEqual(r.status(e)["queue"]["deep"], 0)

    def test_same_timestamp_correction_preserves_brief(self):
        e.ingest("Finnhub", [dict(self.news, summary="Due in 2026")])
        events.drain(e)
        with patch.object(e, "translate", return_value=self.full):
            e.run_one(3, True)
        e.ingest("Finnhub", [dict(self.news, summary="Correction: Due in 2027")])
        events.drain(e)
        self.assertEqual(
            self.db.execute("select count(*) from briefs").fetchone()[0], 1
        )
        self.assertEqual(r.status(e)["queue"]["deep"], 1)
        self.assertNotIn("brief", e.feed({})["items"][0])
        with patch.object(e, "translate", return_value=self.full):
            e.run_one(3, True)
        self.assertEqual(
            self.db.execute("select count(*) from briefs").fetchone()[0], 2
        )

    def test_timeout_restart_and_cap(self):
        e.ingest("Finnhub", [self.news])
        with patch.object(e, "translate", side_effect=TimeoutError) as g:
            for _ in range(3):
                e.run_one(3, True)
                e.run_one(3, True)
                with contextlib.closing(e.db()) as c, c:
                    c.execute("update ai_retry set due=1 where due>0")
            self.assertEqual(g.call_count, 3)
            e.run_one(3, True)
            self.assertEqual(g.call_count, 3)
        self.assertEqual(r.status(e)["queue"]["retry"], 0)

    def test_pressure_busy_manual_and_stale_marker(self):
        e.ingest("Finnhub", [self.news])
        marker = e.ROOT / "backtest.busy"
        marker.touch()
        with patch.object(e, "translate", return_value=self.full) as f:
            self.assertFalse(r.allow(e, "9B"))
            e.run_one(3, True)
            os.utime(marker, (self.now - 100, self.now - 100))
            self.assertTrue(r.allow(e, "9B"))
            with patch.object(e, "battery_delay", return_value=-1):
                e.run_one(3, True)
            with patch.object(triage, "pressure", return_value=2):
                e.run_one(3, True)
            with e.inference_lock():
                e.run_one(3, True)
            f.assert_not_called()
            e.run_one(3, True)
            f.assert_called_once()

    def test_statistics_timeout_interrupted_and_manual(self):
        self.http.side_effect = TimeoutError
        with self.assertRaises(TimeoutError):
            triage.infer(e, ["Synthetic headline"], triage.SMALL)
        with self.db:
            self.db.execute(
                """insert into ai_call(at,model,task,auto,state,pid)
                               values(?,'9B','事件',1,'running',?)""",
                (self.now - 301, os.getpid()),
            )
        with r.task("财报研究", auto=True), r.measure(e, "9B"):
            self.assertEqual(r.status(e)["queue"]["running"], 1)
        r.hit(e, "9B", "财报研究")
        self.http.side_effect = None
        self.http.return_value.json.return_value = {"message": {"content": "测试"}}
        e.manual({"text": "合成样例"})
        state = r.status(e)
        json.dumps(state, allow_nan=False)
        self.assertEqual(state["models"]["2B"]["timeouts"], 1)
        self.assertEqual(state["models"]["9B"]["failed"], 1)
        self.assertEqual(state["models"]["9B"]["cacheHits"], 1)
        self.assertEqual(state["models"]["9B"]["calls"], 3)
        self.assertEqual(state["budget"]["9B"]["used"], 2)
        self.assertEqual(state["budget"]["9B"]["breakdown"]["财报"]["used"], 1)
        self.assertNotIn("合成样例", str(state))

    def test_soft_limits_and_manual_exemption(self):
        with self.db:
            self.db.executemany(
                """insert into ai_call(at,model,task,auto,state,ms)
                                 values(?,'9B','事件',1,'ok',20)""",
                [(self.now,)] * 22,
            )
        self.assertTrue(r.allow(e, "9B", "事件"))
        self.assertEqual(
            r.status(e)["budget"]["9B"]["breakdown"]["事件"]["borrowed"], 1
        )
        with self.db:
            self.db.executemany(
                """insert into ai_call(at,model,task,auto,state,ms)
                                 values(?,'9B','事件',1,'ok',20)""",
                [(self.now,)] * 35,
            )
        self.assertFalse(r.allow(e, "9B", "事件"))
        self.assertTrue(r.allow(e, "9B", "记忆"))
        with self.assertRaises(BlockingIOError), r.measure(e, "9B", "事件", auto=True):
            self.fail("resource gate")
        with r.measure(e, "9B", "事件", auto=False):
            pass

    def test_waiting_and_user_priority(self):
        old = dict(age=1300, priority="P1", opened=False)
        new = dict(age=10, priority="P0", opened=False)
        self.assertLess(r.order(old), r.order(new))
        self.assertLess(r.order(dict(new, opened=True)), r.order(old))

    def test_missing_article_has_no_large_translation(self):
        e.ingest("Finnhub", [self.news])
        with patch.object(
            e.pages, "acquire", side_effect=e.articles.Unavailable("未取得正文")
        ):
            e.run_one(3, True)
        self.http.assert_not_called()
        self.assertEqual(e.feed({})["items"][0]["brief"]["model"], "rules")

    def test_two_billion_vote_needs_matching_evidence(self):
        tag = dict(kind="业务", stage="执行", delta="新增", need=True, rationale="生效")
        news = dict(title="Nvidia delivered its first production shipment")
        self.assertFalse(r.route(None, news, ["NVDA"])["deep"])
        self.assertTrue(r.route(None, news, ["NVDA"], tag)["deep"])
        self.assertFalse(r.route(None, news, ["NVDA"], dict(tag, need=False))["deep"])
        self.assertFalse(r.route(None, news, ["SNDK"], tag)["deep"])
        self.assertFalse(
            r.route(None, dict(title="Nvidia shares were volatile"), ["NVDA"], tag)[
                "deep"
            ]
        )

    def test_fair_rotation_preserves_fresh_urgent_news(self):
        older = dict(self.news, id=4, datetime=self.now - 1600)
        e.ingest(
            "Finnhub",
            [
                older,
                *[
                    dict(self.news, id=i, headline=f"Nvidia cuts guidance by {i}%")
                    for i in (10, 11, 12, 13)
                ],
            ],
        )
        with patch.object(e, "translate", return_value=self.full) as g:
            for _ in range(5):
                e.run_one(3, True)
        jobs = [call.args[0]["id"] for call in g.call_args_list]
        self.assertEqual(jobs.index("Finnhub:4"), 3)

    def test_current_story_duplicate_never_hides_review(self):
        e.ingest("Finnhub", [self.news])
        events.drain(e)
        with patch.object(e, "translate", return_value=self.full):
            e.run_one(3, True)
        e.ingest("Finnhub", [dict(self.news, id=3, datetime=self.now - 5)])
        events.drain(e)
        items = e.feed({})["items"]
        self.assertEqual(len(items), 1)
        self.assertTrue(items[0]["brief"]["full"])

    def test_no_database_lock_during_request(self):
        def post(*args, **kwargs):
            with contextlib.closing(e.db()) as c, c:
                c.execute("PRAGMA busy_timeout=1")
                c.execute("BEGIN IMMEDIATE")
            raise TimeoutError

        self.http.side_effect = post
        with self.assertRaises(TimeoutError):
            e.generate({"title": {"type": "string"}}, "任务", {}, False)

    def test_restricted_9b_repair_does_not_block_2b(self):
        with self.db:
            self.db.executemany(
                """insert into ai_call(at,model,task,auto,state,ms)
                                 values(?,'9B','翻译复核',1,'ok',20)""",
                [(self.now,)] * 6,
            )
        e.ingest("Finnhub", [self.news])
        with patch.object(triage, "infer", return_value=[{}]) as quick:
            triage.work(e, self.now)
            triage.work(e, self.now + 40)
        self.assertEqual(quick.call_count, 2)
        self.assertTrue(
            all(call.args[2] == triage.SMALL for call in quick.call_args_list)
        )

    def test_reader_rejects_old_text_id_on_same_stamp_unit_correction(self):
        old = dict(self.news, summary="The amount is $5 million.")
        new = dict(old, summary="The amount is $5 billion.")
        e.ingest("Finnhub", [old])
        pages = e.pages.Pages()

        def latest():
            return json.loads(self.db.execute("SELECT body FROM news").fetchone()[0])

        old_story = latest()
        prior = pages.remember(
            e.pages.revision(old_story), "example.com", "original", manual=True
        )
        e.ingest("Finnhub", [new])
        current = latest()
        self.assertNotEqual(e.pages.revision(current), e.pages.revision(old_story))
        with self.assertRaises(e.articles.Unavailable):
            pages.get(current, expected=prior["textId"])
        self.assertNotIn(e.pages.revision(current), pages.opened())
        e.ingest("Finnhub", [old])
        self.assertEqual(latest(), current)

    def test_alpaca_correction_without_clock_change(self):
        first = dict(self.news, symbols=["NVDA"])
        second = dict(first, headline="Correction: Nvidia signs $6 million contract")
        e.ingest("Alpaca", [first, second, first])
        self.assertEqual(e.feed({})["items"][0]["title"], second["headline"])
        self.assertEqual(self.db.execute("SELECT count(*) FROM wire").fetchone()[0], 2)
