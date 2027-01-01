"""Isolated queue regression. No network or user state."""

import json
import sys
import time
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "research"))
import engine as e
import triage as t


class Routing(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        (base / "settings.json").write_text('{"watch":["NVDA","SPY"]}')
        (base / "Research").mkdir()
        p = patch.object(e, "ROOT", base / "Research")
        p.start()
        self.addCleanup(p.stop)
        p = patch.object(t, "pressure", return_value=1)
        p.start()
        self.addCleanup(p.stop)
        # Isolate scheduling tests from the laptop's changing power source.
        self.enterContext(patch.object(e, "battery_delay", return_value=3))
        self.now = int(time.time())
        self.row = dict(
            id=10,
            headline="Nvidia signs supply contract",
            datetime=self.now - 20,
            related="NVDA",
        )
        self.guess = dict(zh="英伟达签订供应合同", kind="业务")
        self.deeper = dict(
            title="英伟达签订合同",
            full=True,
            summary="已签订供应合同",
            points=["供应商公布订单"],
            impact={},
            at=2,
        )

    def test_priority_safety(self):
        for title in (
            "Apple cuts revenue guidance",
            "Company files for bankruptcy",
            "Foo reports first quarter financial results",
            "SEC charges insider",
            "Nasdaq issues trading halt",
            "FDA approves drug",
            "NVDA shares face delisting",
            "Company warns of insolvency",
            "Tesla recalls cars",
            "CFO files 8-K",
        ):
            self.assertEqual(
                t.classify(dict(title=title), ["NVDA"], "观点")[0], "P0", title
            )
        self.assertEqual(
            t.classify(dict(title="Nvidia could hit $400"), ["NVDA"], "业务")[0], "P2"
        )
        self.assertEqual(
            t.classify(dict(title="New tech stories"), ["NVDA"], "观点")[0], "P3"
        )

    def test_mixed_watch_and_view(self):
        e.ingest(
            "Finnhub",
            [
                self.row,
                dict(
                    self.row, id=11, headline="New tech stories", datetime=self.now - 10
                ),
                dict(self.row, id=12, related="SPY"),
            ],
        )
        with patch.object(
            t,
            "infer",
            return_value=[dict(zh="科技领域的最新故事", kind="其他"), self.guess],
        ) as infer:
            t.work(e, self.now)
            self.assertEqual(
                infer.call_args.args[1], ["New tech stories", self.row["headline"]]
            )
            self.assertEqual(infer.call_args.args[2], t.SMALL)
        info = e.feed(dict(watchOnly=True))
        self.assertEqual(info["auto"]["quick"], 2)
        self.assertEqual(info["auto"]["done"], 0)
        self.assertEqual(len(e.feed(dict(important=True))["items"]), 1)
        self.assertEqual(len(e.feed(dict(query="供应合同"))["items"]), 1)
        self.assertNotIn("brief", info["items"][0])
        with patch.object(e, "translate", return_value=self.deeper) as f:
            e.run_one(3, True)
            e.run_one(3, True)
            self.assertEqual(f.call_count, 1)
            self.assertEqual(f.call_args.args[0]["title"], self.row["headline"])
        self.assertEqual(e.feed({})["auto"]["quick"], 1)

    def test_urgent_bypass_and_manual_lock(self):
        e.ingest("Finnhub", [dict(self.row, headline="Nvidia cuts guidance")])
        with patch.object(e, "translate", return_value=self.deeper) as f:
            e.run_one(3, True)
        self.assertEqual(f.call_count, 1)
        with e.inference_lock():
            with (
                self.assertRaises(BlockingIOError),
                e.inference_lock(False, background=True),
            ):
                pass

    def test_retry_and_revision(self):
        e.ingest("Finnhub", [self.row])
        with patch.object(
            t, "infer", return_value=[dict(zh="英伟达新签100份合同", kind="业务")]
        ):
            t.work(e, self.now)
        self.assertFalse(e.feed({})["items"][0]["triage"]["title"])
        with patch.object(t, "review", return_value=self.guess) as r:
            t.work(e, self.now + 60)
            t.work(e, self.now + 70)
            r.assert_called_once()
        self.assertEqual(e.feed({})["items"][0]["triage"]["model"], e.MODEL)
        e.ingest(
            "Finnhub",
            [dict(self.row, headline="Nvidia changes terms", updated_at=self.now - 1)],
        )
        self.assertNotIn("title", e.feed({})["items"][0]["triage"])

    def test_dollar_and_units(self):
        self.assertTrue(t.valid("Worth $21.4M", "价值 $21.4M"))
        for s in [
            "价值 $21.4B",
            "价值 $21.4",
            "价值 $214M",
            "价值 21.4M",
            "价值 $21.4M 9%",
        ]:
            self.assertFalse(t.valid("Worth $21.4M", s))
        self.assertFalse(t.valid("Rises 5%", "上涨 5"))
        with patch.object(
            t, "infer", return_value=[dict(zh="合同价值 [N0]", kind="业务")]
        ):
            self.assertIn("$12B", t.review(e, "Contract $12B")["zh"])
            self.assertFalse(t.review(e, "Contract $12B for 5 years"))

    def test_provider_error_and_fallback(self):
        e.ingest("Finnhub", [self.row])
        with patch.object(t, "infer", side_effect=OSError):
            t.work(e, self.now)
        with patch.object(t, "infer", return_value=[self.guess]) as f:
            t.work(e, self.now + 5)
            self.assertEqual(f.call_args.args[2], e.MODEL)

    def test_low_battery_defers_and_then_releases_the_same_queued_item(self):
        e.ingest("Finnhub", [self.row])
        with patch.object(t, "infer", return_value=[self.guess]) as infer:
            with patch.object(e, "battery_delay", return_value=-1):
                t.work(e, self.now)
                infer.assert_not_called()
            t.work(e, self.now + 20)
            infer.assert_called_once()

    def test_paused_and_critical(self):
        e.ingest("Finnhub", [self.row])
        with patch.object(t, "infer") as f:
            with patch.object(t, "pressure", return_value=4):
                t.work(e, self.now)
            e.set_auto(dict(enabled=False))
            t.work(e, self.now)
            f.assert_not_called()

    def test_concurrent_manual_protected(self):
        e.ingest("Finnhub", [self.row])
        job = list(e.recent_news(set(e.watchlist()), e.db()))[0]
        e.save_article(job[1], job[2], self.deeper)
        with self.assertRaises(e.Problem):
            e.save_article(
                job[1], job[2], dict(self.deeper, full=False), expected_prior=None
            )
        self.assertTrue(e.feed({})["items"][0]["brief"]["full"])

    def test_title_only_reader_uses_same_guards(self):
        e.ingest("Finnhub", [self.row])
        job = list(e.recent_news(set(e.watchlist()), e.db()))[0]
        bad = dict(self.deeper, title="英伟达收购供应商", full=False, points=[], summary="")
        e.save_article(job[1], job[2], bad)
        story = e.feed({})["items"][0]
        self.assertTrue(story["brief"]["originalOnly"])
        self.assertEqual(story["brief"]["title"], "")
        self.assertEqual(story["title"], self.row["headline"])
        self.assertFalse(e.feed(dict(query="收购"))["items"])


class BatchFormat(unittest.TestCase):
    def test_order_not_inferred_from_response(self):
        output = t.compact_decode(
            {"B": "业务|博通签订供货协议", "A": "观点|苹果值得关注吗？"}, 2
        )
        self.assertEqual(output[0]["kind"], "观点")
        self.assertEqual(output[1]["zh"], "博通签订供货协议")
        self.assertEqual(
            t.compact_decode({"A": "坏格式", "B": "业务|供货协议"}, 2)[0], {}
        )
        with self.assertRaises(ValueError):
            t.compact_decode({"B": "其他|样例"}, 1)
        with self.assertRaises(ValueError):
            json.loads('{"A":"a","A":"b"}', object_pairs_hook=t.unique)

    def test_issuer_substitution(self):
        self.assertFalse(t.valid("Anthropic shares rise", "安恒科技股价上涨"))
        self.assertTrue(t.valid("Nvidia shares rise", "英伟达股价出现上涨"))
        self.assertEqual(
            t.classify(
                dict(title="NHTSA opens engineering review of Tesla doors"), ["TSLA"]
            )[0],
            "P1",
        )
        self.assertEqual(
            t.classify(dict(title="Meta to appeal ruling"), ["META"])[0], "P1"
        )
        self.assertNotEqual(
            t.classify(dict(title="Bankruptcy risk or buying opportunity?"), ["NVDA"])[
                0
            ],
            "P0",
        )

    def test_unsupported_claims(self):
        for title, zh in (
            ("Micron landed Apple", "美光收购苹果"),
            ("Sandisk falls 2%", "赛诺菲下跌2%"),
            ("3 items including a $5,600 break", "包含 $5,600 和 3 美元减免"),
            ("SEC charges company", "美国证监会对公司罚款"),
            ("Gigawatt project", "千瓦级项目"),
        ):
            self.assertFalse(t.valid(title, zh))
        self.assertTrue(t.valid("Apple acquires firm", "苹果收购一家公司"))
        self.assertTrue(t.valid("Regulator fines firm", "监管机构对公司罚款"))
