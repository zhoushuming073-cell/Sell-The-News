import unittest, tempfile, sys
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "research" / "integrated"))
from common import Store, encode
import multiples, shadow

AT = "2026-05-01T12:00:00+00:00"


class Multiples(unittest.TestCase):
    def setUp(self):
        self.s = Mock()

        def quarter(form, day, income):
            return dict(
                period=day,
                source="sec",
                available=AT,
                data=dict(
                    form=form,
                    metrics=dict(
                        income=income, revenue=100, capex=5, operating=10, equity=150
                    ),
                ),
            )

        self.rows = [
            quarter("10-K", "2025-12-31", 20),
            quarter("10-Q", "2025-03-31", 3),
            quarter("10-Q", "2026-03-31", 8),
        ]
        self.s.read.return_value = self.rows
        self.facts = dict(
            seen=AT,
            source="SEC",
            rows=[
                dict(
                    end="2026-04-05", filed="2026-04-26", form="10-Q", val=10, accn="id"
                )
            ],
        )

    def value(self, splits={}, financial=False):
        return multiples.evaluate(
            self.s,
            "XYZ",
            AT,
            "2026-04-30",
            20,
            self.facts,
            splits,
            dict(value=4, date="2026-04-28", available=AT),
            financial,
        )

    def test_ttm_replaces_quarter(self):
        v = self.value()
        self.assertEqual(v["metrics"]["PE · TTM"], 8)
        self.assertEqual(v["metrics"]["PS · TTM"], 2)
        self.assertEqual(v["metrics"]["FCF 收益率 · TTM %"], 2.5)
        self.assertGreater(v["signal"], 0)
        self.assertLess(v["confidence"], 0.6)

    def test_ambiguous_or_missing_inputs(self):
        self.assertIsNone(self.value(None)["signal"])
        self.assertIsNone(self.value({"XYZ": ["2026-04-18"]})["signal"])
        self.assertIsNone(self.value(financial=True)["signal"])
        self.facts["rows"].append(dict(self.facts["rows"][0], val=20))
        self.assertIsNone(self.value()["signal"])

    def test_no_future_revision(self):
        self.rows.append(
            dict(
                self.rows[0],
                available="2026-06-01T00:00:00+00:00",
                data=dict(form="10-K", metrics={"income": 1000}),
            )
        )
        self.assertEqual(self.value()["metrics"]["PE · TTM"], 8)
        self.facts["seen"] = "2026-05-02T00:00:00+00:00"
        self.assertIsNone(self.value()["signal"])

    def test_missing_prior_and_loss(self):
        self.rows[0]["data"]["metrics"]["income"] = -100
        self.assertNotIn("PE · TTM", self.value()["metrics"])
        self.assertIsNone(self.value()["signal"])
        self.rows.pop(1)
        self.assertFalse(self.value()["metrics"])

    def test_paired_immutable_lock_and_result(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        db = Store(root)
        self.addCleanup(db.db.close)
        shadow.setup(db)
        data = dict(
            symbol="XYZ",
            at=AT,
            bands={
                h: dict(score=55, parts={"valuation": 5}, penalty=0)
                for h in shadow.HORIZONS
            },
            multiples=dict(used=True),
            events=[],
        )
        cut = db.db.execute(
            "insert into research_cut values(null,'XYZ',?,'V9',?)", (AT, encode(data))
        ).lastrowid
        entry = "2026-05-01"
        shadow.lock_pairs(db, data, entry, "2026-05-01T13:30:00+00:00", cut)
        self.assertFalse(db.db.execute("select * from research_pair").fetchall())
        shadow.lock_pairs(db, data, entry, AT, cut)
        shadow.lock_pairs(db, data, entry, AT, cut + 1)
        self.assertEqual(
            db.db.execute("select cut from research_pair").fetchone()[0], cut
        )
        self.assertEqual(sum(v["pending"] for v in shadow.pair_report(db, "XYZ")), 3)
        db.db.execute(
            "insert into research_result values('XYZ',?,5,?,?)",
            (
                entry,
                "2026-05-09T00:00:00+00:00",
                encode(
                    dict(available="2026-05-07T21:00:00+00:00", actual=0.04, spy=0.02)
                ),
            ),
        )
        report = next(
            v
            for v in shadow.pair_report(db, "XYZ")
            if v["days"] == 5 and v["arm"] == "valuation"
        )
        self.assertAlmostEqual(report["attribution"], 20)
