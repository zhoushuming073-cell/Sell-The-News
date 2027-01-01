"""Checks for evidence selection, unit validation and local memory isolation."""

import unittest
from unittest.mock import patch
from tempfile import TemporaryDirectory
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "research"))
import engine as e
import research_notes as notes


class Evidence(unittest.TestCase):
    def test_units(self):
        self.assertTrue(
            notes.supported_numbers(
                "营收预计 1300 亿美元，浮动 3%。", "$130 billion +/- 3%"
            )
        )
        self.assertFalse(notes.supported_numbers("营收 130 亿美元。", "$130 billion"))
        self.assertFalse(notes.supported_numbers("增加了 3%。", "total $3"))

    def test_reference_integrity(self):
        source = dict(form="10-Q", date="2026-06-15", url="https://www.sec.gov/test")
        sentence = "Revenue increased to $35 million due to strong computer demand."
        fields = notes.candidates([(source, sentence)])
        self.assertEqual(fields["drivers"][0]["quote"], sentence)
        self.assertFalse(fields["guidance"])
        with patch.object(
            e,
            "generate",
            return_value={
                "drivers": {"ref": "d1", "text": "营收上涨，因计算机需求强劲。"}
            },
        ):
            self.assertEqual(notes.render(fields, e)["drivers"]["quote"], sentence)
        with (
            patch.object(
                e,
                "generate",
                return_value={"drivers": {"ref": "made-up", "text": "虚构依据"}},
            ),
            self.assertRaises(e.Problem),
        ):
            notes.render(fields, e)

    def test_context(self):
        with TemporaryDirectory() as path, patch.object(e, "ROOT", Path(path)):
            for s in ["AA", "AAPL"]:
                e.store(notes.KEY + s + ":0", dict(symbol=s, period="2026-09-30"))
            self.assertEqual(
                [n["symbol"] for n in notes.context(dict(symbol="AA"), e)["memory"]],
                ["AA"],
            )
            with self.assertRaises(e.Problem):
                notes.insights(dict(symbol="AA", id="bad"), e)

    def test_no_unrelated_release(self):
        doc = dict(period="2026-06-30", date="2026-07-31")
        self.assertIsNone(notes.choose_release(doc, [dict(date="2026-05-01")]))
