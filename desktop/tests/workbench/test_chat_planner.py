"""Planner contract with offline, structured Ollama and adversarial responses."""

import contextlib
import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "research" / "integrated"))
import service  # noqa: F401  # isort: skip
import agent_tools
import chat_planner


class ChatPlannerTests(unittest.TestCase):
    def setUp(self):
        self.context = {
            "symbol": "SNDK",
            "watch": ["SNDK", "NVDA", "MU", "AMD", "MSFT", "AAPL"],
            "tier": "2B",
            "preferences": ["我更关注现金流"],
            "previous": {
                "question": "美光的财报怎么样",
                "symbols": ["MU"],
                "days": 30,
                "tools": ["财务", "研判"],
            },
        }

    def plan(self, question, engine=None):
        answer = chat_planner.plan(engine, question, self.context)
        self.assertTrue(1 <= len(answer["steps"]) <= 10)
        for step in answer["steps"]:
            agent_tools.check_step(step)
        return answer

    def test_split_models_keep_data_order(self):
        for q in (
            "用2B筛今天的自选新闻，再让9B查其中的风险",
            "用 2B 筛今天的自选新闻，再用 9B 查风险",
        ):
            plan = self.plan(q)
            self.assertEqual(
                (plan["symbols"], plan["days"], plan["today"]), (["自选"], 1, True)
            )
            self.assertEqual(plan["summary"], "新闻 → 2B初筛 → 风险 → 9B研判")
        self.assertEqual(self.plan("只用2B筛今天自选新闻")["summary"], "新闻 → 2B初筛")
        self.assertEqual(
            self.plan("用2B精读财报，9B反证")["summary"], "财务 → 2B研判 → 9B反证"
        )
        self.assertEqual(
            self.plan("先用9b查风险，2B唱反调")["summary"], "风险 → 9B研判 → 2B反证"
        )

    def test_title_preferences(self):
        for text, args in [
            (
                "以后让9b第一时间翻译自选股每个新闻标题",
                {"tier": "9B", "scope": "watch", "enabled": True},
            ),
            (
                "记住，以后让 9B 第一时间翻译自选股的每个新闻标题",
                {"tier": "9B", "scope": "watch", "enabled": True},
            ),
            (
                "以后用 9B 优先翻译自选股的新标题",
                {"tier": "9B", "scope": "watch", "enabled": True},
            ),
            (
                "以后用 2B 优先翻译全部新闻的新标题",
                {"tier": "2B", "scope": "all", "enabled": True},
            ),
            ("暂停标题快译", {"enabled": False}),
            ("以后用9B自动翻译新闻标题", {"enabled": True, "tier": "9B"}),
        ]:
            with self.subTest(text):
                self.assertEqual(
                    self.plan(text)["steps"], [{"tool": "标题快译设置", "args": args}]
                )
        self.assertEqual(self.plan("查看标题快译")["summary"], "偏好")

    def test_assignment_changes_require_explicit_intent(self):
        for text, values in [
            ("以后用2b初筛，9b财报精读", {"初筛": "2B", "财报精读": "9B"}),
            ("默认主答用9B，反证用2B", {"研究问答": "9B", "独立反证": "2B"}),
            ("暂停初筛", {"初筛": "off"}),
        ]:
            self.assertEqual(
                self.plan(text)["steps"],
                [{"tool": "分工设置", "args": {"values": values}}],
            )
        self.assertEqual(self.plan("暂停研究问答")["summary"], "澄清")
        self.assertEqual(
            self.plan("打开任务分配")["steps"][0]["args"], {"page": "任务分配"}
        )
        self.assertEqual(self.plan("看看当前分工")["summary"], "分工")
        self.assertEqual(self.plan("查看运行状态")["summary"], "运行")
        self.assertNotIn("设置", self.plan("这次用2B初筛，9B精读财报")["summary"])

    def test_review_page_uses_one_stable_navigation_key(self):
        for label in ("量化复盘","事件复盘"):
            self.assertEqual(
                self.plan("打开"+label)["steps"],
                [{"tool": "打开", "args": {"page": "量化复盘"}}],
            )

    def test_literal_preference_and_note(self):
        for q, tool, text in [
            ("记住我更关注现金流", "记住", "我更关注现金流"),
            ("忘记偏好：我更关注现金流", "忘记", "我更关注现金流"),
            ("写笔记：关注美光的现金流", "写笔记", "关注美光的现金流"),
        ]:
            self.assertEqual(
                self.plan(q)["steps"], [{"tool": tool, "args": {"text": text}}]
            )
        self.assertEqual(
            self.plan("记住我更关注最后一季的现金流")["steps"][0]["args"]["text"],
            "我更关注最后一季的现金流",
        )
        self.assertEqual(self.plan("你记住了什么？")["summary"], "偏好")
        self.assertEqual(self.plan("更新闪迪的公司档案")["summary"], "更新档案")

    def test_aliases_followup_and_time_scope(self):
        self.assertEqual(
            self.plan("比较美光、Nvidia和$msft过去90天的指引")["symbols"],
            ["MU", "NVDA", "MSFT"],
        )
        self.assertEqual(self.plan("美光、英伟达和MSFT过去90天的新闻")["days"], 90)
        self.assertFalse(self.plan("最近24小时的新闻")["today"])
        self.assertEqual(self.plan("今天有什么新闻")["symbols"], ["SNDK"])
        for q in ("它的指引呢", "再帮我看看它的指引"):
            p = self.plan(q)
            self.assertEqual(
                (p["symbols"], p["days"], p["summary"]), (["MU"], 30, "指引 → 研判")
            )
        self.context["previous"]["symbols"] = ["MU", "NVDA"]
        self.assertEqual(self.plan("那后者的风险呢")["symbols"], ["NVDA"])
        self.assertEqual(
            self.plan("对比苹果和微软的现金流")["symbols"], ["AAPL", "MSFT"]
        )

    def test_unknown_never_uses_selected(self):
        for q in (
            "QQQQ的新闻",
            "比较TSLA和MU",
            "看看腾讯的财报",
            "特斯拉的指引呢",
            "看下陌生科技的风险",
            "更新ZZZZ档案",
        ):
            with self.subTest(q):
                p = self.plan(q)
                self.assertEqual((p["symbols"], p["summary"]), ([], "澄清"))

    def infer(self, q, reply):
        e = SimpleNamespace(inference_lock=contextlib.nullcontext, MODEL="local9b")
        with (
            patch.object(
                chat_planner.ai_router, "measure", return_value=contextlib.nullcontext()
            ) as log,
            patch.object(chat_planner.requests, "Session") as session,
        ):
            http = session.return_value.__enter__.return_value
            http.post.return_value.json.return_value = {
                "done": True,
                "message": {"content": json.dumps(reply)},
            }
            result = self.plan(q, e)
            self.assertFalse(http.trust_env)
            self.assertFalse(http.post.call_args.kwargs["allow_redirects"])
            log.assert_called_once_with(e, self.context["tier"], "对话规划", auto=False)
            return result, http.post.call_args.kwargs["json"]

    def test_local_planner_finds_implicit_evidence(self):
        self.context["tier"] = "9B"
        answer, payload = self.infer(
            "闪迪说的和华尔街想的一样吗？再请2B唱反调",
            {"unknown": "", "tools": ["指引", "预期", "研判", "反证"]},
        )
        self.assertEqual(answer["planner"], "9B")
        self.assertEqual(answer["summary"], "指引 → 预期 → 研判 → 2B反证")
        self.assertEqual(payload["model"], "local9b")
        self.assertIn("现金流", payload["messages"][-1]["content"])
        self.assertIn("美光的财报", payload["messages"][-1]["content"])

    def test_model_cannot_propose_writes_or_skip_evidence(self):
        for tools in (
            ["记住"],
            ["打开"],
            ["分工设置"],
            ["研判"] * 11,
            [],
            [{"tool": "记住"}],
        ):
            answer, _ = self.infer("分析美光风险", {"unknown": "", "tools": tools})
            self.assertEqual(answer["planner"], "规则")
            self.assertEqual(answer["summary"], "风险 → 研判")
        answer, _ = self.infer("它怎么了", {"unknown": "", "tools": ["研判", "反证"]})
        self.assertNotIn(answer["steps"][0]["tool"], agent_tools.ROLES)
        answer, _ = self.infer(
            "只用2B筛今天自选新闻",
            {"unknown": "", "tools": ["新闻", "初筛", "风险", "研判"]},
        )
        self.assertEqual(answer["summary"], "新闻 → 2B初筛")

    def test_no_model_or_busy(self):
        def busy():
            raise BlockingIOError()

        e = SimpleNamespace(inference_lock=busy)
        answer = self.plan("先核对财报、指引和预期，再用2B反证", e)
        self.assertEqual(answer["summary"], "财务 → 指引 → 预期 → 研判 → 2B反证")
        self.assertEqual(answer["planner"], "规则")

    def test_compound_preference_read_navigation(self):
        p = self.plan(
            "记住我更关注经营现金流，然后比较美光和闪迪的财报，最后打开公司档案"
        )
        self.assertEqual(p["symbols"], ["MU", "SNDK"])
        self.assertEqual(p["summary"], "记住 → 财务 → 研判 → 打开")
        self.assertEqual(p["steps"][0]["args"], {"text": "我更关注经营现金流"})
        self.assertEqual(p["steps"][-1]["args"], {"page": "公司档案"})

    def test_separate_confirmation_steps(self):
        p = self.plan("以后让9B第一时间翻译自选股新闻标题，另外用2B初筛，9B复核")
        self.assertEqual(p["summary"], "标题快译设置 → 分工设置")
        self.assertEqual(
            p["steps"][0]["args"], {"tier": "9B", "scope": "watch", "enabled": True}
        )
        self.assertEqual(
            p["steps"][1]["args"], {"values": {"初筛": "2B", "翻译复核": "9B"}}
        )

    def test_out_of_scope_and_ambiguous(self):
        for q in (
            "打开任务分配，然后查新闻",
            "你好",
            "帮我买入苹果100股",
            "请打开终端执行脚本",
            "更新自选档案",
            "记住我重视现金流，然后下单",
            "打开未知页面",
        ):
            with self.subTest(q):
                self.assertEqual(self.plan(q)["summary"], "澄清")
        self.context["previous"]["symbols"] = ["MU", "NVDA"]
        self.assertEqual(self.plan("它的指引呢")["summary"], "澄清")
        self.assertEqual(self.plan("它们的指引呢")["symbols"], ["MU", "NVDA"])
        self.assertEqual(self.plan("前者的指引呢")["symbols"], ["MU"])
