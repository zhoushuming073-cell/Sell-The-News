"""Watchlist research invariants using a disposable local store."""

import contextlib
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "research" / "integrated"))
import agent
import agent_factors as af
import news
from common import Store, encode

AT = "2026-05-01T16:00:00+00:00"
FUTURE = "2026-05-01T16:00:01+00:00"


class Agent(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.s = Store(tmp.name)
        self.addCleanup(self.s.db.close)
        agent.setup(self.s)
        self.e = SimpleNamespace(
            watchlist=lambda: ["AAA", "BBB"],
            automatic=lambda: True,
            inference_lock=lambda **kw: contextlib.nullcontext(),
            zh=lambda text: bool(text),
            MODEL="test",
            generate=lambda *args: {
                "primary": "宏观",
                "counter": "暂无反向证据",
                "monitor": "基本面",
            },
        )

    def act(self, action, **params):
        return agent.run(self.s, self.e, dict(action=action, **params), {})

    def cut(self, price=100):
        f = {k: af.describe(1, 1, AT, k) for k in af.NAMES}
        return {
            "symbol": "AAA",
            "at": AT,
            "ratings": af.rating(f, AT),
            "factors": f,
            "day": "2026-04-30",
            "price": price,
            "flags": [],
            "events": [],
            "missing": [],
            "positive": list(f),
            "negative": [],
        }

    def test_extremes_and_absent_inputs(self):
        x = self.cut()
        self.assertEqual(x["ratings"]["overall"], 100)
        for v in x["factors"].values():
            v["score"] = -1
        self.assertEqual(af.rating(x["factors"], AT)["overall"], 0)
        for v in x["factors"].values():
            v["available"] = FUTURE
        x["factors"]["market"]["available"] = AT
        r = af.rating(x["factors"], AT)
        self.assertIsNone(r["short"]["value"])
        self.assertEqual(r["short"]["coverage"], 30)
        self.assertIsNone(r["overall"])

    def test_no_redistribution_across_missing_factors(self):
        f = {k: af.missing("缺失") for k in af.NAMES}
        for k in ("market", "news"):
            f[k] = af.describe(1, 1, AT, k)
        r = af.rating(f, AT)
        self.assertEqual(r["short"]["value"], 80)
        self.assertEqual(r["medium"]["value"], 62.5)
        self.assertIsNone(r["long"]["value"])
        self.assertIsNone(r["overall"])

    def test_no_future_restatement_or_mixed_period(self):
        def add(period, form, n, at=AT):
            data = {"form": form, "metrics": {"revenue": n, "income": n}}
            self.s.put(
                "sec", "AAA", period + form, period, at, at, "SEC", encode(data), data
            )

        add("2026-03-31", "10-Q", 125)
        add("2025-03-31", "10-K", 250)
        self.assertIsNone(af.fundamentals(self.s, "AAA", AT)["score"])
        add("2025-03-31", "10-Q", 100)
        add("2026-03-31", "10-Q", 75, FUTURE)
        self.assertGreater(af.fundamentals(self.s, "AAA", AT)["score"], 0)
        self.assertLess(af.fundamentals(self.s, "AAA", FUTURE)["score"], 0)

    def test_news_dedup_decay_and_cutoff(self):
        r = {
            "headline": "Release",
            "score": 1,
            "confidence": 1,
            "source": "wire",
            "published": "2026-05-01T04:00:00+00:00",
            "available": AT,
        }
        f = news.aggregate(
            [
                r,
                dict(r, headline=" RELEASE "),
                dict(r, headline="later", available=FUTURE),
                dict(r, headline="old", published="2026-04-01T00:00:00+00:00"),
            ],
            AT,
        )
        self.assertEqual(len(f["events"]), 1)
        self.assertEqual(f["confidence"], 0.5)

    def test_benchmark_alignment(self):
        rows = [(f"2026-04-{i:02d}", 100 + i, 10, AT) for i in range(10, 31)]
        self.assertNotIn("SPY", af.momentum(rows, rows[:-1], AT)["detail"])
        self.assertIn("SPY +0.0pp", af.momentum(rows, rows, AT)["detail"])
        self.assertIsNone(af.momentum(rows, rows, "2026-05-08T00:00:00+00:00")["score"])

    def test_immutable_cuts_and_replay_isolation(self):
        self.assertTrue(agent.save(self.s, self.cut()))
        self.assertFalse(agent.save(self.s, self.cut()))
        self.s.db.commit()
        old = agent.stock(self.s, "AAA")["id"]
        self.act("explain", symbol="AAA", id=old)
        self.assertTrue(agent.save(self.s, self.cut(101)))
        self.s.db.commit()
        self.assertIsNone(self.act("detail", symbol="AAA")["report"])
        snap = self.act("history", symbol="AAA", id=old)
        self.assertEqual(snap["price"], 100)
        self.assertEqual(snap["report"]["thesis"], "宏观（偏正） · macro")
        with self.assertRaises(ValueError):
            self.act("history", symbol="BBB", id=old)
        with self.assertRaises(ValueError):
            self.act("explain", symbol="AAA", id=old)

    def test_memo_invalidates_report_but_cannot_change_rating(self):
        with self.s.db:
            agent.save(self.s, self.cut())
        x = agent.stock(self.s, "AAA")
        self.act("explain", symbol="AAA", id=x["id"])
        self.assertEqual(self.act("board")["reviews"], 1)
        d = self.act("memo", symbol="AAA", text="研究假设")
        self.assertIsNone(d["report"])
        self.assertEqual(d["snapshot"], x)
        self.assertEqual(self.act("board")["reviews"], 0)

    def test_invalid_model_source_never_saved(self):
        with self.s.db:
            agent.save(self.s, self.cut())
        self.e.generate = lambda *args: {
            "primary": "未知",
            "counter": "暂无反向证据",
            "monitor": "基本面",
        }
        with self.assertRaises(ValueError):
            self.act("explain", symbol="AAA", id=agent.stock(self.s, "AAA")["id"])
        self.assertIsNone(self.act("detail", symbol="AAA")["report"])

    def test_pause_and_watchlist(self):
        self.act("setting", name="enabled", value=False)
        self.act("tick")
        self.assertFalse(self.act("board")["enabled"])
        self.assertIsNone(self.act("board")["checked"])
        with self.assertRaises(ValueError):
            self.act("setting", name="enabled", value="true")
        with self.assertRaises(ValueError):
            self.act("memo", symbol="ZZZ", text="未加入")

    def test_event_total_never_rewritten_as_direction_count(self):
        x = self.cut()
        x["factors"]["news"]["detail"] = "72 小时内 70 条去重事件"
        x["factors"]["news"]["score"] = -0.12
        x["negative"] = ["news"]
        x["positive"].remove("news")
        x["ratings"] = af.rating(x["factors"], AT)
        with self.s.db:
            agent.save(self.s, x)
        self.e.generate = lambda *a: {
            "primary": "量价",
            "counter": "新闻",
            "monitor": "基本面",
            "risk": "70 条负面新闻",
        }
        d = self.act("explain", symbol="AAA", id=agent.stock(self.s, "AAA")["id"])
        self.assertEqual(d["report"]["risk"], "新闻（偏负） · 72 小时内 70 条去重事件")
        self.assertEqual(d["report"]["sources"], ["量价", "新闻"])
