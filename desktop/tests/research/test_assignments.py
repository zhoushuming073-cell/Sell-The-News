"""Do not let a model switch silently change the work or the accounting."""

import contextlib
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "research"))

import ai_router as r
import engine as e
import triage


class Assignments(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(e, "ROOT", Path(tmp)))
        self.enterContext(patch.object(e, "watchlist", return_value=["NVDA"]))
        self.enterContext(patch.object(e, "battery_delay", return_value=3))
        self.enterContext(patch.object(triage, "pressure", return_value=1))
        self.enterContext(patch.object(e.pages, "opened_pages", return_value={}))
        self.http = self.enterContext(patch("requests.Session.post"))
        self.http.side_effect = AssertionError("unexpected inference")
        self.now = int(time.time())
        self.story = dict(
            id=3,
            headline="Nvidia signs $5 million contract",
            datetime=self.now - 30,
            related="NVDA",
            url="https://example.com/example",
        )
        self.c = self.enterContext(contextlib.closing(e.db()))

    def set_policy(self, **items):
        config = r.settings(e)
        return r.save_settings(e, {**config["values"], **items}, config["revision"])

    def respond(self, value):
        self.http.side_effect = None
        self.http.return_value.json.return_value = {
            "done": True,
            "message": {"content": json.dumps(value)},
        }

    def test_full_validation_and_atomic_revision(self):
        e.set_auto({"enabled": False})
        values = r.settings(e)["values"]
        self.assertEqual(len(values), 14)
        self.set_policy(初筛="9B", 事件精读="2B", 独立反证="2B")
        self.assertFalse(e.automatic())
        with self.assertRaises(ValueError):
            r.save_settings(e, values, 0)
        for obj in (
            dict(values, 初筛="http://elsewhere"),
            dict(values, 未知="9B"),
            dict(values, 研究问答="off"),
            dict(values, 手动精读=[]),
            {},
        ):
            with self.assertRaises(ValueError):
                r.save_settings(e, obj, 1)
        with contextlib.closing(e.db()) as other:
            version, actual = r.policy_row(other)
        self.assertEqual((version, actual["初筛"], actual["独立反证"]), (1, "9B", "2B"))

    def test_screen_on_large_keeps_stage_schema(self):
        self.set_policy(初筛="9B")
        e.ingest("Finnhub", [self.story])
        self.respond({"A": "业务|公告|新增|是|签约|英伟达签署 $5 million 合同"})
        triage.work(e, self.now)
        request = self.http.call_args.kwargs["json"]
        self.assertEqual(request["model"], e.MODEL)
        self.assertIn("A", request["format"]["properties"])
        tag = next(iter(triage.lookup(self.c).values()))
        self.assertEqual(
            (tag["model"], tag["delta"], tag["stage"]), (e.MODEL, "新增", "公告")
        )
        limits = r.budget_usage(self.c, self.now + 2)
        self.assertEqual((limits["2B"]["used"], limits["9B"]["used"]), (0, 1))

    def test_screen_off_keeps_deep_job_and_model_identity(self):
        self.set_policy(初筛="off", 事件精读="2B")
        e.ingest("Finnhub", [self.story])
        triage.work(e, self.now)
        self.http.assert_not_called()
        self.respond(
            dict(
                title="英伟达签约",
                summary="合同",
                points=["披露合同"],
                impact={"NVDA": {"direction": "证据不足", "reason": "待核实"}},
            )
        )
        with patch.object(
            e.pages,
            "acquire",
            return_value={
                "host": "example.com",
                "text": "Nvidia signs contract.",
                "textId": "a" * 64,
            },
        ):
            e.run_one(3, True)
        self.assertEqual(self.http.call_args.kwargs["json"]["model"], triage.SMALL)
        self.assertEqual(e.feed({})["items"][0]["brief"]["model"], triage.SMALL)
        self.assertEqual(
            self.c.execute("select model,task,auto from ai_call").fetchone(),
            ("2B", "事件精读", 1),
        )

    def test_all_background_off_does_not_block_manual(self):
        self.set_policy(**{k: "off" for k in r.AUTOMATED}, 材料问答="2B")
        e.ingest("Finnhub", [self.story])
        with patch.object(e, "translate") as deep:
            e.run_one(3, True)
            deep.assert_not_called()
        triage.work(e, self.now)
        self.http.assert_not_called()
        self.assertEqual(r.status(e)["queue"]["deep"], 0)
        self.http.side_effect = None
        self.http.return_value.json.return_value = {"message": {"content": "本地结果"}}
        self.assertEqual(e.manual({"text": "测试"})["model"], triage.SMALL)
        self.assertEqual(self.http.call_args.kwargs["json"]["model"], triage.SMALL)
        self.assertEqual(r.selected(), "9B")

    def test_repair_can_move_to_small_without_disclosing_amount(self):
        self.set_policy(翻译复核="2B")
        e.ingest("Finnhub", [self.story])
        with patch.object(triage, "infer", return_value=[{}]):
            triage.work(e, self.now)
        self.respond({"zh": "英伟达签署 [N0] 合同", "kind": "业务"})
        triage.work(e, self.now + 60)
        request = self.http.call_args.kwargs["json"]
        self.assertEqual(request["model"], triage.SMALL)
        self.assertNotIn("$5", json.dumps(request["messages"]))
        self.assertIn("$5 million", next(iter(triage.lookup(self.c).values()))["title"])
        self.assertEqual(
            self.c.execute("select model,task from ai_call").fetchone(),
            ("2B", "翻译复核"),
        )

    def test_disabled_repair_does_not_fall_back(self):
        self.set_policy(翻译复核="off")
        e.ingest("Finnhub", [self.story])
        e.store("news:2b:backoff", True)
        triage.work(e, self.now)
        self.http.assert_not_called()

    def test_change_while_waiting_for_inference_lock(self):
        with r.bind("财报精读", "9B"):
            self.set_policy(财报精读="2B")
            with (
                self.assertRaises(BlockingIOError),
                r.measure(e, "9B", "财报精读", auto=True),
            ):
                self.fail("stale request reached model")
        self.assertEqual(
            self.c.execute("select count(*) from ai_call").fetchone()[0], 0
        )

    def test_each_topic_respects_its_own_choice(self):
        self.set_policy(财报精读="off", 宏观产业精读="2B", 反证复核="9B")
        values = r.choices(e)
        for kind, why, expected in (
            ("财报", "财报", ("2B", False)),
            ("宏观", "宏观", ("2B", True)),
            ("宏观", "冲突", ("9B", True)),
        ):
            d = r.apply_choices(
                dict(eventType=kind, reason=why, deep=True, model="9B"), values
            )
            self.assertEqual((d["model"], d["deep"]), expected)

    def test_manual_article_respects_model_on_cache_hit(self):
        e.ingest("Finnhub", [self.story])
        key, n, targets = next(iter(e.recent_news({"NVDA"}, self.c)))
        tid = "a" * 64
        previous = dict(
            model=e.MODEL, textId=tid, full=True, title="历史", impact={}, at=self.now
        )
        e.save_article(n, targets, previous)
        self.set_policy(手动精读="2B")
        with patch.object(
            e,
            "translate",
            side_effect=lambda *args: dict(previous, model=r.model_name(e)),
        ) as step:
            self.assertEqual(
                e.read_story({"id": n["id"], "textId": tid})["model"], triage.SMALL
            )
            self.assertEqual(
                e.read_story({"id": n["id"], "textId": tid})["model"], triage.SMALL
            )
        self.assertEqual(step.call_count, 1)
