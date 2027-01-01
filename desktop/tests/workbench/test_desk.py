"""Exercise the desktop desk across the wire and integrated stores without external services."""

import contextlib
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "research" / "integrated"))
import service
import agent
import ai_router
import analyst
import desk
import memory
import pulse
import wire
from common import Store

T0 = "2026-07-08T13:00:00+00:00"
T1 = "2026-07-08T13:30:00+00:00"
T2 = "2026-07-08T15:00:00+00:00"


class DeskTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.s = Store(root / "Integrated")
        self.addCleanup(self.s.db.close)
        memory.setup(self.s)
        desk.setup(self.s)
        self.e = SimpleNamespace(
            ROOT=root,
            db=lambda: sqlite3.connect(root / "wire.db"),
            MODEL="local9b",
            watchlist=lambda: ["AAA", "BBB"],
            automatic=lambda: True,
            cached=lambda _: (0, None),
        )
        with contextlib.closing(self.e.db()) as db:
            wire.setup(db)
            ai_router.setup(db)

    def put(self, key, at, title="AAA signs contract", processed=None, **updates):
        with contextlib.closing(self.e.db()) as db, db:
            wid = db.execute(
                "INSERT INTO wire(story,rev,provider,published,seen,stored,raw) VALUES(?,?,?,?,?,?,?)",
                (key, at, "IR", T0, at, at, "{}"),
            ).lastrowid
            ev = dict(
                event_id=key,
                headline=title,
                affected_entities=["AAA"],
                materiality=0.95,
                direction=1,
                verifiedSpan=True,
                evidence="signed",
                stage="公告",
            )
            ev.update(updates)
            db.execute(
                "INSERT INTO wire_event VALUES(?,?,?)",
                (wid, json.dumps(ev), processed or at),
            )

    def test_session_clock(self):
        self.assertIn("盘前", pulse.phase(T0, []))
        self.assertIn("开盘观察", pulse.phase(T1, []))
        self.assertIn("盘前", pulse.phase("2026-12-08T13:30:00+00:00", []))
        self.assertIn("休市", pulse.phase(T2, ["2026-07-07", "2026-07-09"]))
        self.assertEqual(
            pulse.phase("2026-07-11T16:00:00Z", []),
            pulse.phase("2026-07-12T14:00:00Z", []),
        )

    def test_calendar_is_not_result(self):
        for i, at in enumerate([T0, T1]):
            self.put(str(i), at, "AAA to report quarterly results on January 28, 2027")
        rows = pulse.chains(self.e, ["AAA"], T2)
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertEqual(
            (r["day"], r["count"], r["direction"], r["confirmed"]),
            ("2027-01-28", 2, None, False),
        )
        self.assertIsNone(desk.pending(self.s, self.e, ["AAA"], T2))

    def test_calendar_question_rejects_unrelated_financial_sections(self):
        sections = [dict(title="财报", items=[dict(title="财报日程缺预期")])]
        query = "财报日程公告是否包含实际业绩？"
        with self.assertRaises(ValueError):
            analyst.gather(self.s, self.e, "AAA", T1, query, sections)
        self.put("a", T0, "AAA to report quarterly results on January 28, 2027")
        self.put("b", T1)
        hits = analyst.gather(self.s, self.e, "AAA", T1, query, sections)
        self.assertEqual(len(hits), 1)
        self.assertIn("2027-01-28", hits[0]["text"])

    def test_calendar_dates_are_not_fiscal_years(self):
        source = [dict(at=T0, text="2027-01-28 · 财报日程 · 日程通知 · Earnings call")]
        result = {
            k: dict(ref=1, text=t)
            for k, t in [
                ("answer", "2026财年"),
                ("risk", "2027年1月28日"),
                ("next", "2027年1月29日"),
            ]
        }
        points = analyst.validate(result, source, False)
        self.assertTrue(points[0]["rule"])
        self.assertNotIn("2026", points[0]["text"])
        self.assertNotIn("rule", points[1])
        self.assertTrue(points[2]["rule"])

    def test_time_cut_and_revisions(self):
        self.put("a", T0)
        self.put("a", T1, processed=T2, evidence="withdrawn", direction=-1)
        self.put("b", T1, revision=T2)
        self.put("c", T1, time=T2)
        rows = pulse.chains(self.e, ["AAA"], T1)
        self.assertEqual([(r["key"], r["direction"]) for r in rows], [("a", 1)])
        rows = pulse.chains(self.e, ["AAA"], T2)
        self.assertEqual(len(rows), 3)
        self.assertEqual([r["direction"] for r in rows[-1]["changes"]], [1, -1])

    @patch.object(ai_router, "allow", return_value=True)
    def test_revised_and_second_release(self, allow):
        self.put("a", T0)
        self.put("b", T1)
        row, state, token, task = desk.pending(self.s, self.e, ["AAA"], T1)
        self.assertEqual(row["key"], "b")
        with self.s.db:
            agent.put(self.s, state, token)
        self.assertEqual(desk.pending(self.s, self.e, ["AAA"], T1)[0]["key"], "a")
        self.put("b", T2, evidence="signed for longer term")
        self.assertNotEqual(desk.pending(self.s, self.e, ["AAA"], T2)[2], token)

    def test_focus_precedes_thematic_hits(self):
        self.put("a", T0)
        row = pulse.chains(self.e, ["AAA"], T1)[0]
        items = [dict(title="营收利润财报" + str(i), at=T0) for i in range(20)]
        refs = analyst.gather(
            self.s,
            self.e,
            "AAA",
            T1,
            "营收利润财报",
            [dict(title=str(i), items=items) for i in range(8)],
            focus=row,
        )
        self.assertIn("signed", refs[0]["text"])
        self.assertLessEqual(len(refs), 14)

    def test_by_sentence_units_and_reference(self):
        source = [dict(text="Signed for $5 million; -8%")]
        candidate = {k: dict(text="待验证", ref=1) for k in ("answer", "risk", "next")}
        for text in ("支付$5B", "支付$5 billion", "增长+8%", "占比3%"):
            candidate["answer"]["text"] = text
            self.assertTrue(analyst.validate(candidate, source, False)[0]["withheld"])
        candidate["answer"]["text"] = "支付$5M"
        self.assertNotIn("withheld", analyst.validate(candidate, source, False)[0])
        candidate["answer"]["ref"] = 2
        with self.assertRaises(ValueError):
            analyst.validate(candidate, source, False)

    def test_qa_cache_and_review_boundary(self):
        sections = [
            dict(
                title="研究",
                items=[dict(title="已核实"), dict(title="未来披露", at=T2)],
            )
        ]
        with patch.object(
            analyst,
            "infer",
            side_effect=lambda *a, **kw: [
                dict(
                    kind="counter" if kw.get("critic") else "answer", ref=1, text="待查"
                )
            ],
        ) as model:
            a = analyst.answer(self.s, self.e, "AAA", T0, "营收", sections)
            self.assertEqual(len(a["sources"]), 1)
            self.assertEqual(model.call_args_list[0].args, model.call_args_list[1].args)
            self.assertTrue(
                analyst.answer(self.s, self.e, "AAA", T1, "营收", sections)["cached"]
            )
            self.assertEqual(model.call_count, 2)
            self.assertFalse(
                analyst.answer(self.s, self.e, "AAA", T2, "营收", sections)["cached"]
            )
        with self.assertRaises(ValueError):
            analyst.review(self.s, "BBB", a["id"], "事实准确")
        analyst.review(self.s, "AAA", a["id"], "遗漏信息")
        analyst.review(self.s, "AAA", a["id"], "事实准确")
        self.assertEqual(analyst.audits(self.s)["counts"], {"事实准确": 1})

    def test_immutable_brief(self):
        self.put("a", T0)
        pulse.brief(self.s, self.e, ["AAA"], T0, [], persist=True)
        self.put("b", T1)
        pulse.brief(self.s, self.e, ["AAA"], T0, [], persist=True)
        self.assertEqual(
            self.s.db.execute("SELECT count(*) FROM desk_brief").fetchone()[0], 1
        )
        b = pulse.brief(self.s, self.e, ["AAA"], T1, [])
        self.assertEqual((b["incremental"], b["previous"]), (1, T0))

    def test_refuses_retroactive_asks(self):
        for args in (
            dict(action="ask", at=T0, symbol="AAA"),
            dict(action="sync", symbol="ZZZ"),
        ):
            with self.assertRaises(ValueError):
                service.desktop(self.s, dict(op="desk", **args), {}, self.e)

    def test_assignment_ipc_and_custom_template(self):
        def call(action, **kw):
            return service.desktop(
                self.s, dict(op="desk", action=action, **kw), {}, self.e
            )

        settings = call("assignments")
        settings["values"].update(
            {"研究问答": "2B", "独立反证": "9B", "披露研判": "off"}
        )
        call("assign", revision=settings["revision"], values=settings["values"])
        question = "对照营收与利润变化"
        template = call("saveTemplate", question=question, watch=True)[0]
        self.assertEqual(
            (template["main"], template["critic"], template["whole"]),
            ("2B", "9B", True),
        )
        self.assertEqual(call("templates"), [template])
        self.assertEqual(
            call("saveTemplate", question=question, watch=True), [template]
        )
        self.assertEqual(call("deleteTemplate", id=template["id"]), [])
        with self.assertRaises(ValueError):
            call("saveTemplate", question=question, mainTier="unknown")
        with patch.object(pulse, "chains") as fetch:
            self.assertIsNone(desk.pending(self.s, self.e, ["AAA"], T1))
            fetch.assert_not_called()

    def test_override_and_cache_by_both_models(self):
        self.put("one", T0)
        called = []

        def mock_infer(*args, **kw):
            called.append((ai_router.selected(), kw.get("critic", False)))
            return [
                {
                    "kind": "counter" if kw.get("critic") else "answer",
                    "ref": 1,
                    "text": "核实",
                }
            ]

        def ask(**kw):
            return analyst.answer(self.s, self.e, "AAA", T1, "核实新签合约", [], **kw)

        with patch.object(analyst, "infer", side_effect=mock_infer):
            first = ask(main_tier="2B", critic_tier="9B")
            cached = ask(main_tier="2B", critic_tier="9B")
            changed = ask(main_tier="2B", critic_tier="2B")
            final = ask(critique=False)
            self.assertEqual(
                called,
                [
                    ("2B", False),
                    ("9B", True),
                    ("2B", False),
                    ("2B", True),
                    ("9B", False),
                ],
            )
            self.assertTrue(cached["cached"])
            self.assertNotEqual(first["id"], changed["id"])
            self.assertEqual(
                (first["model"], first["criticModel"]), ("qwen3.5:2b", self.e.MODEL)
            )
            self.assertIsNone(final["criticModel"])
            self.assertEqual(final["model"], self.e.MODEL)
            with self.assertRaises(ValueError):
                ask(main_tier="other")
        self.assertEqual(ai_router.choices(self.e), ai_router.DEFAULTS)
