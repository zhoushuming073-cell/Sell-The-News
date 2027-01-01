"""Regression checks for day-close isolation, scoring, labels and forward records."""

import json
import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd
from test_daily import series
from daily import phase
from daily.bars import observe
from daily.timing import score, inputs, structure, targets, WINDOWS


class TimingTest(unittest.TestCase):
    def test_causal_features_and_anchor(self):
        frame = series(np.linspace(180, 100, 230) + np.sin(np.arange(230)))
        before, marks = inputs(*observe(frame))
        frame.iloc[170:, :4] *= 1.9
        after, altered = inputs(*observe(frame))
        self.assertTrue(np.isfinite(before[169]).all())
        np.testing.assert_array_equal(before[:170], after[:170])
        pd.testing.assert_frame_equal(marks.iloc[:170], altered.iloc[:170])

    def test_horizons_and_labels(self):
        f, _ = observe(series([100] * 150))
        y = targets(f)
        for j, h in enumerate(WINDOWS):
            self.assertTrue((y[-h:, j] == -1).all())
            self.assertGreaterEqual(y[-h - 1, j], 0)
        # A gap at the entry must not count as a forecast gain.
        f.iloc[141:, f.columns.get_indexer(["open", "close", "low", "high"])] += 10
        self.assertEqual(targets(f)[140, 2], 2)
        f.iloc[144, f.columns.get_indexer(["open", "close", "low", "high"])] = np.nan
        self.assertTrue((targets(f)[140, :2] >= 0).all())
        self.assertTrue((targets(f)[140, [2, 3, 5, 6, 7, 8]] == -1).all())

    def test_conflicting_barriers(self):
        f, _ = observe(series([100] * 150))
        f.loc[f.index[141], ["high", "low"]] = [104, 96]
        self.assertEqual(targets(f)[140, 6:8].tolist(), [-1, -1])
        # Next session opens above both upward thresholds, resolving order.
        f.loc[f.index[141], ["open", "high", "low"]] = [100, 100.2, 99.6]
        f.loc[f.index[142], ["open", "high", "low"]] = [103, 104, 96]
        self.assertEqual(targets(f)[140, 6:8].tolist(), [1, 0])

    def test_floor_breach_reclaim_and_streak(self):
        frame = pd.DataFrame(
            dict(
                close=[103, 100.3, 98, 99, 100.4, 101, 102, 103, 104],
                low=[102, 99.9, 97, 98, 99, 100.5, 101.5, 102.5, 103.5],
                support=[100, 100, 99.9, 97, 97, 97, 97, 97, 97],
                atr=1,
                high=105,
                state=["下跌"] * 4 + ["阶段反弹"] * 5,
                guard="观察",
                resist=110,
                channel="下行通道",
                pressure=50,
            )
        )
        a = structure(frame)
        self.assertEqual(a.anchor.iloc[1:7].tolist(), [100] * 6)
        self.assertEqual(a.broken.tolist()[:5], [0, 0, 1, 1, 0])
        self.assertEqual(a.reclaim.iloc[4], 1)
        values = [score(r, a.iloc[i], None) for i, r in frame.iterrows()]
        self.assertLessEqual(values[0]["buy"], 27)
        self.assertGreater(values[1]["buy"], values[0]["buy"])
        for v in values[2:4]:
            self.assertLessEqual(v["buy"], 9)
            self.assertGreaterEqual(v["sell"], 79)
        self.assertGreater(values[4]["buy"], values[3]["buy"])
        for prev, cur in zip(values[4:], values[5:]):
            self.assertLess(cur["buy"], prev["buy"])
            self.assertGreater(cur["sell"], prev["sell"])
        for v in values:
            self.assertEqual(42 + sum(b for _, b, s in v["changes"]), v["buy"])
            self.assertEqual(37 + sum(s for _, b, s in v["changes"]), v["sell"])

    def test_forecasts_immutable_and_settled_separately(self):
        raw = series(np.linspace(101, 128, 160))
        with tempfile.TemporaryDirectory() as t:
            c = phase.ledger(Path(t))
            self.addCleanup(c.close)

            def tick(n, signal=None):
                panel = observe(raw.iloc[:n])
                f = {"A": inputs(*panel)}
                candidates = (
                    {"A": {"signal": [signal] * 4}} if signal is not None else {}
                )
                phase.freeze(
                    c,
                    {"key": "trial"},
                    list(raw.index[:n]),
                    {"A": panel},
                    (f, {}, candidates, {}),
                    "stamp",
                )

            tick(150, 2)
            tick(150, 1)
            self.assertEqual(
                json.loads(c.execute("select body from forecasts").fetchone()[0])[
                    "signal"
                ],
                [2] * 4,
            )
            for k in (1, 3, 5):
                tick(150 + k)
                self.assertEqual(
                    [r["n"] for r in phase.review(c)],
                    [int(h <= k) for h in (1, 3, 5, 10)],
                )
            raw.iloc[149, 3] -= 1
            tick(160)
            self.assertEqual(phase.review(c)[-1]["excluded"], 1)
            self.assertEqual(phase.review(c)[0]["n"], 1)
            self.assertEqual(phase.pending(c), [])

    def test_forward_strength_excludes_ambiguous_and_other_versions(self):
        with tempfile.TemporaryDirectory() as t:
            c = phase.ledger(Path(t))
            self.addCleanup(c.close)
            for sym, version, up, down in [
                ("A", "v2", 1, 0),
                ("B", "v2", -1, 1),
                ("C", "v1", 0, 0),
            ]:
                c.execute(
                    "insert into forecasts values(?,?,?,?,?,?)",
                    (
                        sym,
                        "day",
                        "time",
                        version,
                        "context",
                        json.dumps(dict(buy=60, sell=24, signal=[1] * 4)),
                    ),
                )
                c.execute(
                    "insert into outcomes values(?,?,?,?,?)",
                    (sym, "day", 5, "now", json.dumps({2: 1, 6: up, 7: down})),
                )
            review = phase.review(c, "v2")[2]
            self.assertEqual(review["n"], 2)
            self.assertEqual(review["grades"]["buy"]["high"], dict(n=1, hit=1))
            self.assertEqual(review["grades"]["sell"]["low"], dict(n=2, hit=0.5))
            self.assertIsNone(review["grades"]["sell"]["high"]["hit"])
