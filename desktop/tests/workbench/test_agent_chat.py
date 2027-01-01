"""Desktop conversation boundary tests. No external sources or live settings."""

import contextlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "research" / "integrated"))
import service  # isort: skip
import agent
import agent_tools as tools
import ai_router
import analyst
import chat_planner
import engine
import headlines
import pulse
import triage
from common import Store

AT = "2026-07-08T13:00:00+00:00"


def story(symbol="NVDA", title="Nvidia publishes a new report", when=AT):
    return {
        "title": title,
        "symbol": symbol,
        "provider": "company",
        "source": "IR",
        "published": when,
        "seen": when,
        "url": "https://example.org/report",
        "type": "财报",
        "stage": "公告",
        "evidence": "reported",
        "weight": 1,
    }


class TestChat(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(engine, "ROOT", self.root))
        self.enterContext(
            patch.object(engine, "watchlist", return_value=["NVDA", "AVGO", "MU"])
        )
        self.enterContext(patch.object(engine, "automatic", return_value=False))
        self.http = self.enterContext(
            patch(
                "requests.Session.post", side_effect=AssertionError("Unexpected HTTP")
            )
        )
        self.s = Store(self.root / "Integrated")
        self.addCleanup(self.s.db.close)

    def call(self, action, **kw):
        return service.desktop(
            self.s, {"op": "desk", "action": action, **kw}, {}, engine
        )

    def plan(self, q):
        return self.call("chatPlan", question=q, symbol="NVDA", tier="9B")

    def compose(self, *steps, symbols=None, q="多步研究", **extra):
        return self.call(
            "chatCompose",
            question=q,
            plan=dict(
                steps=[{"tool": v} if isinstance(v, str) else v for v in steps],
                symbols=["NVDA"] if symbols is None else symbols,
                **extra,
            ),
        )

    def advance(self, t):
        return self.call("chatNext", id=t["id"])

    def confirm(self, t, **extra):
        return self.call(
            "chatApply", id=t["id"], confirmation=t["confirmation"], **extra
        )

    def finish(self, t):
        for _ in range(10):
            if t["state"] != "running":
                break
            t = self.advance(t)
        return t

    def test_preview_only_and_explicit_watch_setting(self):
        t = self.advance(self.plan("以后让9B第一时间翻译自选股每个新闻标题"))
        self.assertEqual(t["state"], "confirm")
        self.assertNotIn("_proposal", t)
        self.assertNotIn("_args", t["steps"][0])
        self.assertFalse(headlines.status(engine)["enabled"])
        for action, args in (
            ("chatNext", {}),
            ("chatApply", {}),
            ("chatApply", {"confirmation": "old"}),
        ):
            with self.assertRaises(ValueError):
                self.call(action, id=t["id"], **args)
        self.assertEqual(self.confirm(t, scope="all", tier="2B")["state"], "done")
        current = headlines.status(engine)
        self.assertEqual(
            (current["enabled"], current["tier"], current["scope"]),
            (True, "9B", "watch"),
        )
        self.assertFalse(engine.automatic())
        with self.assertRaises(ValueError):
            self.confirm(t)
        again = self.advance(self.plan("以后用 9B 优先翻译自选股的新标题"))
        self.assertEqual(again["state"], "done")
        pause = self.advance(self.plan("暂停标题快译"))
        self.assertEqual(self.call("chatCancel", id=pause["id"])["state"], "cancelled")
        self.assertTrue(headlines.status(engine)["enabled"])

    def test_stale_preview_does_not_override_another_writer(self):
        t = self.advance(self.plan("以后用 2B 优先翻译全部新闻的新标题"))
        headlines.save(engine, {"enabled": True, "tier": "9B", "scope": "watch"}, 0)
        self.assertEqual(self.confirm(t)["state"], "error")
        self.assertEqual(headlines.status(engine)["scope"], "watch")

    def test_composition_does_not_replay_confirmation(self):
        t = self.compose(
            {"tool": "记住", "args": {"text": "现金流"}},
            {"tool": "分工设置", "args": {"values": {"初筛": "9B", "财报精读": "2B"}}},
            "分工",
            q="记住现金流，改任务分工",
        )
        first = self.advance(t)
        second = self.advance(self.confirm(first))
        self.assertEqual(second["state"], "confirm")
        self.assertNotEqual(first["confirmation"], second["confirmation"])
        with self.assertRaises(ValueError):
            self.confirm(first)
        self.assertEqual(self.finish(self.confirm(second))["state"], "done")
        self.assertEqual(ai_router.choices(engine)["初筛"], "9B")
        self.assertEqual(ai_router.choices(engine)["财报精读"], "2B")
        self.assertFalse(engine.automatic())

    def test_clear_preserves_preferences_and_forget_removes(self):
        self.confirm(self.advance(self.plan("记住我更关注经营现金流")))
        out = self.call("chatClear")
        self.assertFalse(out["turns"])
        self.assertEqual(len(out["preferences"]), 1)
        with contextlib.closing(Store(self.s.path).db) as c:
            self.assertEqual(
                c.execute("SELECT text FROM desk_preference").fetchone()[0],
                out["preferences"][0],
            )
        self.confirm(self.advance(self.plan("忘记偏好：" + out["preferences"][0])))
        self.assertFalse(self.call("chatHistory")["preferences"])

    def test_text_writes_are_literal_and_checked(self):
        t = self.compose({"tool": "记住", "args": {"text": "模型自行生成的偏好"}})
        self.assertEqual(self.advance(t)["state"], "error")
        t = self.compose(
            {"tool": "写笔记", "args": {"text": "核对现金流"}}, q="记录核对现金流"
        )
        preview = self.advance(t)
        self.assertEqual(agent.note(self.s, "NVDA")["text"], "")
        agent.run(
            self.s,
            engine,
            {"action": "memo", "symbol": "NVDA", "text": "另一处更新"},
            {},
        )
        self.assertEqual(self.confirm(preview)["state"], "error")
        t = self.compose(
            {"tool": "写笔记", "args": {"text": "核对现金流"}}, q="记录核对现金流"
        )
        self.assertEqual(self.confirm(self.advance(t))["state"], "done")
        self.assertEqual(agent.note(self.s, "NVDA")["text"], "另一处更新\n核对现金流")

    def test_restrict_structured_interface(self):
        self.assertEqual(len(self.call("chatTools")["tools"]), 24)
        for invalid in (
            {"tool": "shell"},
            {"tool": "宏观", "args": {"url": "example"}},
            {"tool": "研判", "tier": "cloud"},
            {"tool": "分工", "action": "chatApply"},
            {"tool": "打开", "args": {"page": "file://home"}},
            {"tool": "初筛"},
        ):
            with self.assertRaises(ValueError):
                self.compose(invalid)
        for symbols in (["TSLA"], ["自选", "NVDA"], ["../../"], []):
            with self.assertRaises(ValueError):
                self.compose("新闻", symbols=symbols)
        with self.assertRaises(ValueError):
            self.compose(*(["新闻"] * 11))
        with self.assertRaises(ValueError):
            self.call("chatPlan", at=AT, question="test")
        self.assertFalse(self.call("chatHistory")["turns"])

    def test_restart_cancel_and_history_limit(self):
        t = self.compose("偏好", "分工")
        with self.assertRaises(ValueError):
            self.plan("查看偏好")
        t = self.advance(t)
        reopened = Store(self.s.path)
        with contextlib.closing(reopened.db):
            snap = service.desktop(
                reopened, {"op": "desk", "action": "chatHistory"}, {}, engine
            )
        self.assertEqual(snap["turns"][-1], t)
        cancelled = self.call("chatCancel", id=t["id"])
        self.assertEqual([x["state"] for x in cancelled["steps"]], ["done", "skipped"])
        for i in range(17):
            self.finish(self.compose("偏好", q=f"查看偏好{i}"))
        self.assertEqual(len(self.call("chatHistory")["turns"]), 16)

    @patch.object(
        pulse,
        "chains",
        return_value=[
            story("MU", "Broadcom signs a deal"),
            story("AVGO", "Broadcom signs a deal"),
            story("NVDA"),
        ],
    )
    def test_named_issuers_and_answer_attribution(self, chains):
        bad = {"text": "博通（MU）", "kind": "answer", "ref": 1}
        with patch.object(analyst, "infer", return_value=[bad]):
            t = self.finish(self.compose("新闻", "研判", symbols=["自选"]))
        self.assertEqual([r["symbol"] for r in t["sources"]], ["AVGO", "NVDA"])
        self.assertTrue(t["points"][0]["withheld"])
        self.assertFalse(tools.issuer_conflict("博通 AVGO", t["sources"][0]))

    @patch.object(
        pulse, "chains", return_value=[story(), story("MU", "Micron signs agreement")]
    )
    def test_multi_model_pipeline_and_follow_up(self, chains):
        self.confirm(self.advance(self.plan("记住我更关注现金流")))

        def classify(e, items, model, auto):
            self.assertEqual(model, triage.SMALL)
            self.assertFalse(auto)
            return [
                {"stage": "初步", "kind": "观点", "need": False, "novelty": None},
                {"stage": "公告", "kind": "业务", "need": True, "novelty": 1},
            ]

        def infer(e, q, src, critic):
            self.assertEqual(ai_router.selected(), "2B" if critic else "9B")
            self.assertIn("现金流", q)
            self.assertEqual(src[0]["symbol"], "MU")
            self.assertNotIn("优先核对", src[0]["text"])
            return [
                {"text": "请核实", "kind": "counter" if critic else "answer", "ref": 1}
            ]

        with (
            patch.object(triage, "infer", side_effect=classify),
            patch.object(analyst, "infer", side_effect=infer),
        ):
            t = self.finish(
                self.compose(
                    "新闻",
                    {"tool": "初筛", "tier": "2B"},
                    {"tool": "研判", "tier": "9B"},
                    {"tool": "反证", "tier": "2B"},
                    symbols=["自选"],
                )
            )
        self.assertEqual(t["state"], "done", t.get("error"))
        self.assertEqual(t["points"][-1]["ref"], 2)
        with patch.object(chat_planner, "_infer", return_value=("", ["指引"])):
            follow = self.plan("前者的指引呢")
        self.assertEqual(follow["symbols"], ["MU"])

    @patch.object(
        pulse, "chains", return_value=[story(), story("MU", "Micron signs agreement")]
    )
    def test_invalid_batch_retried_and_failed_rows_isolated(self, chains):
        with (
            patch.object(
                triage,
                "infer",
                side_effect=[
                    ValueError("invalid"),
                    [{"kind": "业务", "stage": "公告"}, {}],
                ],
            ),
            patch.object(
                analyst,
                "infer",
                return_value=[{"text": "核实", "ref": 1, "kind": "answer"}],
            ) as infer,
        ):
            t = self.finish(self.compose("新闻", "初筛", "研判", symbols=["自选"]))
        self.assertEqual(t["state"], "done")
        self.assertIn("1/2", t["steps"][1]["detail"])
        self.assertEqual(len(infer.call_args.args[2]), 1)

    @patch.object(pulse, "chains", return_value=[])
    def test_no_news_no_fabricated_answer_or_scope_expansion(self, chains):
        t = self.finish(self.compose("新闻", "初筛", "风险", "研判", symbols=["自选"]))
        self.assertEqual(t["state"], "done")
        self.assertFalse(t["sources"])
        self.http.assert_not_called()

    def test_new_york_day_is_not_utc_day(self):
        t = {
            "_today": True,
            "_scope": ["NVDA"],
            "_cut": "2026-07-09T00:10:00+00:00",
            "steps": [],
            "sources": [],
            "points": [],
        }
        when = "2026-07-08T03:59:59+00:00"
        with patch.object(
            pulse,
            "chains",
            return_value=[story(), story(title="Nvidia previous", when=when)],
        ):
            tools.news(t, engine)
        self.assertEqual(len(t["sources"]), 1)
        self.assertNotIn("previous", t["sources"][0]["text"])

    def test_manual_screen_keeps_global_paused_and_uses_strict_schema(self):
        self.http.side_effect = None
        self.http.return_value.json.return_value = {
            "done": True,
            "message": {
                "content": json.dumps(
                    {"A_kind": "业务", "A_stage": "公告", "A_read": "是"}
                )
            },
        }
        with ai_router.task("初筛"):
            results = triage.infer(
                engine, ["Nvidia signs agreement"], triage.SMALL, auto=False
            )
        self.assertTrue(results[0]["need"])
        with contextlib.closing(engine.db()) as c:
            self.assertEqual(
                c.execute("SELECT model,task,auto,state FROM ai_call").fetchone(),
                ("2B", "初筛", 0, "ok"),
            )

    def test_multilingual_company_boundaries_and_restored_turn(self):
        import agent_chat

        src = {"id": 1, "symbol": "NVDA", "text": "供应与产能的风险描述发生了变化"}
        for wrong in (
            "NVDA在供应上有风险；AMD在客户合作上也有风险",
            "英伟达和美光",
            "关于AMD的判断",
            "关于超微电脑的判断",
            "英伟达和Broadcom",
        ):
            self.assertTrue(tools.issuer_conflict(wrong, src), wrong)
        self.assertFalse(tools.issuer_conflict("NVDA在供应上有风险", src))
        t = {
            "steps": [],
            "sources": [src],
            "points": [
                {
                    "kind": "answer",
                    "ref": 1,
                    "text": "NVDA在供应上有风险；AMD在客户合作上也有风险",
                }
            ],
        }
        self.assertTrue(agent_chat.public(t)["points"][0]["withheld"])
        self.assertIn("AMD", t["points"][0]["text"])

    @patch.object(pulse, "chains", return_value=[story()])
    def test_only_replace_unverified_points_on_retry(self, chains):
        first = [
            {"kind": "answer", "ref": 1, "text": "英伟达的披露"},
            {"kind": "risk", "ref": 1, "text": "AMD风险"},
            {"kind": "next", "ref": 1, "text": "美光的判断"},
        ]
        second = [
            {"kind": "answer", "ref": 1, "text": "替代答复"},
            {"kind": "risk", "ref": 1, "text": "交付不确定性"},
            {"kind": "next", "ref": 1, "text": "看新公告"},
        ]
        with patch.object(analyst, "infer", side_effect=[first, second]) as infer:
            t = self.finish(self.compose("新闻", "研判"))
        self.assertEqual(
            [p["text"] for p in t["points"]],
            ["英伟达的披露", "交付不确定性", "看新公告"],
        )
        self.assertTrue(infer.call_args.kwargs["qualitative"])
