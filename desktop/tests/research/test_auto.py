"""Local queue, watchlist and guardrails; no requests or client data."""

import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import datetime as dt

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "research"))
import engine as e


class BriefTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / "Research"
        self.root.mkdir()
        self.settings = self.root.parent / "settings.json"
        self.settings.write_text(json.dumps(dict(watch=["AA", "BB", "SPY", "QQQ"])))
        p = patch.object(e, "ROOT", self.root)
        p.start()
        self.addCleanup(p.stop)
        now = dt.datetime.now(dt.UTC)
        self.row = dict(
            id=1,
            headline="Company signs new supplier",
            summary="A new contract was signed.",
            datetime=int(now.timestamp()) - 30,
            related="AA",
        )
        self.fake = dict(
            title="公司签订新合同",
            summary="新供应商获签约",
            points=["订单下季交货"],
            full=True,
            impact={"AA": dict(direction="利好", reason="新订单")},
            at=1,
            checkNumbers=False,
        )

    def test_watch_and_manual_priority(self):
        e.ingest(
            "Finnhub",
            [
                self.row,
                dict(self.row, id=2, related="SPY"),
                dict(self.row, id=3, related="ZZ"),
            ],
        )
        self.assertEqual(e.watchlist(), ["AA", "BB"])
        self.assertEqual(len(e.feed(dict(watchOnly=True))["items"]), 1)
        with e.inference_lock():
            self.assertEqual(e.run_one(3)[0], "等待手动分析")
        self.assertEqual(e.run_one(-1)[0], "低电量暂停")
        with patch.object(e, "translate", return_value=self.fake) as model:
            e.run_one(3)
            e.run_one(3)
            self.assertEqual(model.call_count, 1)
        self.assertEqual(
            e.feed(dict(watchOnly=True, query="合同", direction="利好"))["items"][0][
                "brief"
            ]["title"],
            self.fake["title"],
        )
        self.assertFalse(e.feed(dict(direction="利空"))["items"])
        self.settings.write_text('{"watch":[]}')
        self.assertEqual(e.feed(dict(watchOnly=True))["items"], [])

    def test_merged_tickers_and_revision(self):
        e.ingest("Finnhub", [self.row, dict(self.row, related="BB")])
        row = e.feed(dict(watchOnly=True))["items"][0]
        self.assertEqual(row["targets"], ["AA", "BB"])
        with patch.object(e, "translate", return_value=self.fake):
            e.run_one(3)
        self.assertEqual(e.feed({})["auto"]["done"], 1)
        e.ingest("Finnhub", [dict(self.row, headline="Correction", related="AA,BB")])
        self.assertNotIn("brief", e.feed({})["items"][0])

    def test_failures_and_horizon(self):
        e.ingest(
            "Finnhub",
            [
                self.row,
                dict(
                    self.row,
                    id=22,
                    headline="old",
                    datetime=self.row["datetime"] - 86400,
                ),
            ],
        )
        with patch.object(e, "translate", side_effect=ValueError("failed")) as model:
            e.run_one(3)
            e.run_one(3)
            self.assertEqual(model.call_count, 1)
        self.assertTrue(e.feed({})["items"][0]["retry"])
        self.assertEqual(e.feed({})["auto"]["total"], 1)
        e.set_auto(dict(enabled=False))
        self.assertFalse(e.automatic())

    def test_schema_and_full_article(self):
        row = dict(title="Contract grows by 10%", summary="NEVER TRANSLATE THIS")
        out = e.validate_brief(self.fake, row, ["AA"], "The fee is $50.")
        self.assertTrue(out["checkNumbers"])
        with self.assertRaises(ValueError):
            e.validate_brief(self.fake, row, ["BB"], "Body")
        with self.assertRaises(ValueError):
            e.validate_brief(dict(self.fake, points=[]), row, ["AA"], "Body")
        with self.assertRaises(ValueError):
            e.validate_brief(
                self.fake, dict(row, title="Very long title " * 20), ["AA"], "Body"
            )

    def test_every_segment_and_no_teaser(self):
        body = "This is a long paragraph. " * 450 + "文末更正"
        with (
            patch.object(e.articles, "read", return_value=("example.org", body)),
            patch.object(
                e,
                "generate",
                side_effect=lambda fields, *_: (
                    dict(facts="分段记录") if "facts" in fields else self.fake
                ),
            ) as g,
        ):
            result = e.translate(dict(self.row, title="Company"), ["AA"])
        self.assertTrue(result["full"])
        self.assertGreater(result["parts"], 1)
        inputs = [call.args[2] for call in g.call_args_list]
        self.assertEqual("".join(part["article"] for part in inputs[:-1]), body)
        self.assertEqual(len(inputs[-1]["articleSections"]), result["parts"])
        self.assertNotIn(self.row["summary"], str(inputs))
        self.assertNotIn(body, json.dumps(result))

    def test_manual_no_body_and_retry(self):
        e.ingest("Finnhub", [self.row])
        with (
            patch.object(
                e.articles, "read", side_effect=e.articles.Unavailable("来源限流", 900)
            ),
            patch.object(e, "generate", return_value=self.fake) as model,
        ):
            e.read_story(dict(id="Finnhub:1"))
            e.run_one(3)
            self.assertEqual(model.call_count, 1)
            self.assertEqual(model.call_args.args[2], {"title": self.row["headline"]})
        row = e.feed({})["items"][0]
        self.assertNotIn("summary", row)
        self.assertFalse(row["brief"]["full"])
        self.assertEqual(row["brief"]["impact"], {})
        self.assertEqual(row["brief"]["summary"], "")
        self.assertEqual(row["brief"]["points"], [])
        self.assertEqual(e.feed({})["auto"]["full"], 0)
        with patch.object(e, "translate", return_value=self.fake):
            e.read_story(dict(id="Finnhub:1"))
        self.assertEqual(e.feed({})["auto"]["full"], 1)
        with (
            patch.object(e, "translate", return_value=dict(full=False, reason="限流")),
            self.assertRaises(e.Problem),
        ):
            e.read_story(dict(id="Finnhub:1"))
        self.assertEqual(e.feed({})["auto"]["full"], 1)
        with self.assertRaises(e.Problem):
            e.read_story(dict(id="not-a-record", url="https://example.org"))

    def test_overlong_and_interrupted(self):
        with (
            patch.object(e.articles, "read", return_value=("example.org", "a" * 80001)),
            patch.object(e, "generate", return_value=self.fake),
        ):
            result = e.translate(dict(self.row, title="Company"), ["AA"])
            self.assertFalse(result["full"])
        with (
            patch.object(e.articles, "read", return_value=("example.org", "x" * 8000)),
            patch.object(
                e,
                "generate",
                side_effect=[dict(facts="第一段"), ValueError(), ValueError()],
            ),
            self.assertRaises(ValueError),
        ):
            e.translate(dict(self.row, title="Company"), ["AA"])

    def test_hierarchical_long_article(self):
        body = (
            "The launch of a new product could affect sales. " * 1200
            + "The plan was cancelled."
        )

        def answer(fields, task, data, retry):
            if "article" in data:
                return {"facts": "中文笔记" * 44 + str(data["part"])}
            if "sections" in data:
                return {
                    "facts": "分组合并" + " ".join(x[176:] for x in data["sections"])
                }
            return self.fake

        with (
            patch.object(e.articles, "read", return_value=("example.org", body)),
            patch.object(e, "generate", side_effect=answer) as model,
        ):
            result = e.translate(dict(self.row, title="Company"), ["AA"])
        self.assertTrue(result["full"])
        self.assertGreater(result["parts"], 8)
        data = [call.args[2] for call in model.call_args_list]
        self.assertEqual("".join(x["article"] for x in data if "article" in x), body)
        self.assertTrue(data[-1]["articleSections"][-1].endswith(str(result["parts"])))
        self.assertNotIn(self.row["summary"], str(data))

    def test_recover_legacy_title_no_reprocessing_success(self):
        e.ingest(
            "Finnhub", [self.row, dict(self.row, id=2, headline="Another headline")]
        )
        with e.db() as db:
            row = json.loads(
                db.execute("SELECT body FROM news WHERE id='Finnhub:1'").fetchone()[0]
            )
        e.save_article(
            row,
            ["AA"],
            dict(
                self.fake,
                full=False,
                reason="原文连接或解析失败",
                summary="",
                points=[],
                impact={},
            ),
        )
        with patch.object(
            e, "translate", side_effect=lambda *args, **kw: dict(self.fake)
        ) as model:
            e.run_one(3)
            e.run_one(3)
            e.run_one(3)
        self.assertEqual(model.call_count, 2)
        self.assertEqual(model.call_args_list[0].args[0]["id"], "Finnhub:1")
        self.assertEqual(e.feed({})["auto"]["full"], 2)

    def test_retry_cap_and_title_reuse(self):
        e.ingest("Finnhub", [self.row])
        with (
            patch.object(
                e.articles, "read", side_effect=e.articles.Unavailable("读取超时", 300)
            ) as read,
            patch.object(e, "generate", return_value=self.fake) as model,
        ):
            for _ in range(4):
                e.run_one(3)
                with e.db() as db:
                    db.execute("UPDATE briefs SET retry=1 WHERE retry>0")
        self.assertEqual(read.call_count, 3)
        self.assertEqual(model.call_count, 1)
        self.assertEqual(e.feed({})["auto"]["full"], 0)

    def test_no_auto_retry_for_restricted_article(self):
        e.ingest("Finnhub", [self.row])
        with (
            patch.object(
                e.articles,
                "read",
                side_effect=e.articles.Unavailable("来源限制访问（HTTP 403）"),
            ) as read,
            patch.object(e, "generate", return_value=self.fake),
        ):
            e.run_one(3)
            e.run_one(3)
        self.assertEqual(read.call_count, 1)
