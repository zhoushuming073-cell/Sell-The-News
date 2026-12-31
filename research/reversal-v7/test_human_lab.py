import json
import tempfile
import unittest
from pathlib import Path

from human_lab import (
    Bar,
    FutureDataError,
    HumanLabel,
    HumanTrainingLab,
    ObjectiveOutcome,
)


def bars(n=12):
    return [
        Bar(f"2026-01-{i + 1:02d}", 100 + i, 102 + i, 99 + i, 101 + i, 1000)
        for i in range(n)
    ]


class HumanLabTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.lab = HumanTrainingLab(Path(self.tmp.name) / "lab.sqlite")
        self.addCleanup(self.lab.close)
        self.addCleanup(self.tmp.cleanup)

    def test_blind_view_and_immutable_future_boundary(self):
        sid = self.lab.create_session(
            symbol="TEST", bars=bars(), decision_index=5, visible_bars=6
        )
        view = self.lab.view(sid)
        self.assertEqual(len(view["bars"]), 6)
        label = self.lab.lock_label(
            sid, HumanLabel(channel_valid=True, regime="down_channel", action="wait")
        )
        self.assertTrue(label)
        self.lab.advance(sid, 2)
        self.assertEqual(len(self.lab.view(sid)["bars"]), 8)
        with self.assertRaises(FutureDataError):
            self.lab.lock_label(sid, HumanLabel(action="buy"))

    def test_objective_outcome_requires_reveal_and_is_separate(self):
        sid = self.lab.create_session(
            symbol="TEST", bars=bars(), decision_index=3, visible_bars=4
        )
        with self.assertRaises(FutureDataError):
            self.lab.record_outcome(sid, ObjectiveOutcome(4, return_pct=0.05))
        self.lab.advance(sid, 4)
        oid = self.lab.record_outcome(
            sid, ObjectiveOutcome(4, return_pct=0.05), observed_through=7
        )
        self.assertTrue(oid)
        row = self.lab.db.execute("SELECT COUNT(*) FROM human_labels").fetchone()[0]
        self.assertEqual(row, 0)

    def test_revision_and_audit_export(self):
        sid = self.lab.create_session(
            symbol="TEST", bars=bars(), decision_index=2, visible_bars=3
        )
        self.lab.lock_label(sid, {"action": "wait", "confidence": 0.4})
        self.lab.lock_label(sid, {"action": "buy", "confidence": 0.7})
        rows = self.lab.db.execute(
            "SELECT revision FROM human_labels WHERE session_id=? ORDER BY revision",
            (sid,),
        ).fetchall()
        self.assertEqual([r[0] for r in rows], [1, 2])
        out = self.lab.export(Path(self.tmp.name) / "export")
        self.assertTrue((out / "human_labels.jsonl").exists())
        self.assertEqual(len((out / "audit_log.jsonl").read_text().splitlines()), 3)

    def test_posthoc_exposes_full_bars_but_stays_distinct(self):
        sid = self.lab.create_session(
            symbol="TEST", bars=bars(), decision_index=2, mode="posthoc"
        )
        self.assertEqual(len(self.lab.view(sid)["bars"]), 12)
        self.lab.lock_label(sid, {"action": "buy", "reason": "historical review"})
        self.lab.record_outcome(
            sid, ObjectiveOutcome(4, return_pct=0.02), observed_through=6
        )
        events = [
            json.loads(x)
            for x in (self.lab.export(Path(self.tmp.name) / "post") / "audit_log.jsonl")
            .read_text()
            .splitlines()
        ]
        self.assertEqual(
            [x["event_type"] for x in events],
            ["session_created", "human_label_locked", "objective_outcome_recorded"],
        )


if __name__ == "__main__":
    unittest.main()
