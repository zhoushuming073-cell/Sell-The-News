"""Deterministic unit fixtures only. Never include unit-test outcomes in financial metrics."""

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

import verify


class Evaluation(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def test_missing_is_not_neutral(self):
        with (self.root / "labels").open("w") as f:
            f.write(
                "id,symbol,manualType,manualDirection,severity,duplicateOf,reviewer\n1,X,A,-1,1,,r\n2,X,B,0,0,,r\n3,Y,B,1,0.2,,r\n"
            )
        with (self.root / "pred").open("w") as f:
            f.write("id,symbol,kind,direction,materiality\n2,X,B,0,0\n3,Y,B,1,0.3\n")
        result = verify.labels(self.root / "labels", self.root / "pred")
        self.assertEqual(result["majorRecall"], 0)
        self.assertAlmostEqual(result["macroF1"], 2 / 3)
        self.assertEqual(result["negativeMiss"], 1)
        self.assertIsNone(result["strengthCorr"])

    def test_duplicate_groups(self):
        (self.root / "labels").write_text(
            "id,symbol,manualType,manualDirection,severity,duplicateOf,reviewer\n1,X,A,-1,1,,r\n2,X,A,-1,1,1,r\n"
        )
        (self.root / "pred").write_text(
            "id,symbol,kind,direction,materiality,scored\n1,X,A,-1,1,1\n2,X,A,-1,1,1\n"
        )
        result = verify.labels(self.root / "labels", self.root / "pred")
        self.assertEqual(result["doubleVoteRate"], 1)
        self.assertIsNone(result["macroF1"])

    def test_fixed_pool_and_cutoff(self):
        db = self.root / "check.db"
        c = sqlite3.connect(db)
        self.addCleanup(c.close)
        c.executescript("""
        create table research_forward(symbol,entry,issued,cut);
        create table research_cut(id,at,body);
        create table research_result(symbol,entry,horizon,settled,body);
        """)
        for i in range(11):
            c.execute(
                "insert into research_cut values(?,?,?)",
                (
                    i,
                    "2020-01-02T13:00:00+00:00",
                    json.dumps(dict(bands=dict(impact=dict(score=i)))),
                ),
            )
            c.execute(
                "insert into research_forward values(?,'2020-01-02','2020-01-02T13:01:00+00:00',?)",
                (i, i),
            )
            c.execute(
                "insert into research_result values(?,'2020-01-02',1,'2020-01-02T22:00:00+00:00',?)",
                (
                    i,
                    json.dumps(
                        dict(
                            actual=i / 100,
                            spy=0,
                            end="2020-01-02",
                            available="2020-01-02T21:01:00+00:00",
                        )
                    ),
                ),
            )
        c.commit()
        self.assertAlmostEqual(verify.forward(db, 1)["rankIC"], 1)
        self.assertAlmostEqual(verify.forward(db, 1)["netExcess"], 0.078)
        c.execute(
            "update research_forward set issued='2020-01-02T14:30:00+00:00' where symbol=2"
        )
        c.commit()
        self.assertEqual(verify.forward(db, 1)["sessions"], 0)
        c.execute("update research_forward set issued='2020-01-02T13:30:00+00:00'")
        c.execute("delete from research_result where symbol=2")
        c.commit()
        self.assertEqual(verify.forward(db, 1)["sessions"], 0)
