"""Causal daily fixtures, isolated from the real market and forward ledger."""

import sys
import json
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace
from pathlib import Path
import pandas as pd
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "reversal"))
from daily import run
from daily.bars import prepare, observe, labels, H
from daily.learn import split, passes, sequences


def series(prices):
    d = list(pd.bdate_range("2020-01-01", periods=len(prices)).strftime("%Y-%m-%d"))
    v = np.array(prices, dtype=float)
    return pd.DataFrame(
        dict(o=v - 0.25, h=v + 0.5, l=v - 0.5, c=v, v=100, factor=1), index=d
    )


class DailyTest(unittest.TestCase):
    def test_prefix_and_channel(self):
        a = series(np.linspace(140, 100, 180))
        full, xx = observe(a)
        self.assertEqual(full.channel.iloc[-1], "下行通道")
        modified = a.copy()
        modified.iloc[124:, :4] *= 3
        before, x = observe(modified)
        pd.testing.assert_frame_equal(before.iloc[:124], full.iloc[:124])
        pd.testing.assert_frame_equal(x.iloc[:124], xx.iloc[:124])
        np.testing.assert_allclose(
            sequences(xx.to_numpy())[92], xx.iloc[92:124].to_numpy().T, rtol=1e-6
        )
        self.assertAlmostEqual(before.lo.iloc[124], full.lo.iloc[124])

    def test_two_bar_confirmation(self):
        a = series([100] * 98 + [94, 96, 99, 100, 104])
        f, _ = observe(a)
        self.assertEqual(f.state.iloc[98], "破位")
        self.assertNotEqual(f.state.iloc[99], "止跌确认")
        self.assertEqual(f.state.iloc[100], "止跌确认")
        self.assertEqual(f.state.iloc[102], "局部反转")
        self.assertIn("不追涨", f.guard.iloc[102])

    def test_rebound_in_channel(self):
        a = series([*np.linspace(145, 100, 150), 101, 102, 103])
        f, _ = observe(a)
        self.assertEqual(f.channel.iloc[-1], "下行通道")
        self.assertGreater(f.close.iloc[-1], f.resist.iloc[-1])
        self.assertEqual(f.state.iloc[-1], "局部反转")
        limited = series([*np.linspace(145, 100, 150), 100.4, 100.8, 101.2])
        weak, _ = observe(limited)
        self.assertLess(weak.close.iloc[-1], weak.resist.iloc[-1])
        self.assertEqual(weak.state.iloc[-1], "阶段反弹")

    def test_exact_horizon(self):
        a = series([100] * 111)
        a.iloc[101, 0] = 103
        a.iloc[103, 2] = 95
        f, _ = observe(a)
        y = labels(f)
        self.assertEqual(y.iloc[100].tolist(), [1, 1])
        self.assertTrue(y.iloc[-5:].isna().all().all())
        a.iloc[103] = np.nan
        self.assertTrue(labels(observe(a)[0]).iloc[100].isna().all())

    def test_splits_and_gaps(self):
        a = series([100] * 120 + [50] * 10).drop(columns="factor")
        g = a.reset_index(names="d")
        b = prepare(g, list(a.index), {a.index[120]: 2})
        self.assertEqual(b.c.iloc[-1], b.c.iloc[119])
        self.assertEqual(b.factor.iloc[119], 1)
        self.assertEqual(b.factor.iloc[120], 2)
        g = pd.concat([g, g.iloc[[100]]])
        self.assertTrue(
            np.isnan(observe(prepare(g, list(a.index), {}))[0].close.iloc[-1])
        )

    def test_walk_forward(self):
        for tr, cs, ce, ts, te in split(2600):
            self.assertLess(tr - 1 + H, cs)
            self.assertLess(ce - 1 + H, ts)
            self.assertLessEqual(te, 2600 - H)
        self.assertFalse(passes([], {}, "risk"))

    def test_session(self):
        m = SimpleNamespace(length={"2026-11-27": 210, "2026-12-16": 390})
        self.assertEqual(run.cutoff("2026-11-27T13:02", m), "2026-11-26")
        self.assertEqual(run.cutoff("2026-11-27T13:30", m), "2026-11-27")
        self.assertEqual(run.cutoff("2026-12-16T16:00", m), "2026-12-15")

    def test_first_write_maturity(self):
        with (
            tempfile.TemporaryDirectory() as temp,
            patch.object(run, "HOME", Path(temp)),
        ):
            con = run.db()
            a = series([100] * 112)
            for n in [107, 107, 111, 112]:
                with con:
                    run.record(
                        con,
                        {"A": observe(a.iloc[:n])},
                        list(a.index[:n]),
                        {"A": [0.2, 0.3, 0.5, 0.6, 0.4]} if n == 107 else {},
                        {"key": "1"},
                        "frozen",
                    )
                self.assertEqual(run.feedback(con)["mature"], int(n == 112))
            self.assertEqual(run.feedback(con)["total"], 1)
            con.close()

    def test_forward_gate(self):
        with (
            tempfile.TemporaryDirectory() as temp,
            patch.object(run, "HOME", Path(temp)),
        ):
            con = run.db()
            meta = dict(key="a", asof="2026", approved=dict(direction=True, risk=False))
            for n in range(20):
                self.assertFalse(run.allow_refresh(con, meta))
                con.execute(
                    "insert into shadow values(?,?,?,?,?,?,?)",
                    (
                        "A",
                        f"2026-01-{n + 1:02d}",
                        "",
                        "a",
                        "",
                        json.dumps([0.8, 0.1, 0.1, 0.2, 0.8, 0.2, 0.1, 0.7, 0.5, 0.5]),
                        "[0,1]",
                    ),
                )
            self.assertTrue(run.allow_refresh(con, meta))
            meta["approved"]["direction"] = False
            self.assertFalse(run.allow_refresh(con, meta))
            for n in range(40):
                con.execute(
                    "insert into shadow select symbol,?,created,version,context,scores,outcome from shadow limit 1",
                    (f"2026-{2 + n // 20:02d}-{1 + n % 20:02d}",),
                )
            self.assertTrue(run.allow_refresh(con, meta))
            meta.update(names=["A", "B"], approved=dict(direction=True, risk=False))
            self.assertFalse(run.allow_refresh(con, meta, ["A", "C"], "2026-01-01"))
            self.assertFalse(run.allow_refresh(con, meta, ["A"], "2026-01-02"))
            self.assertTrue(run.allow_refresh(con, meta, ["A"], "2026-01-01"))
            self.assertEqual(
                run.track_pool(con, meta, ["A"], "2026-01-01"), "2026-01-02"
            )
            self.assertEqual(
                run.track_pool(con, meta, ["A"], "2026-01-05"), "2026-01-02"
            )
            self.assertEqual(
                run.track_pool(con, meta, ["A", "B"], "2026-01-06"), "2026-01-07"
            )
            con.execute("update shadow set outcome='[2,0]'")
            self.assertFalse(run.allow_refresh(con, meta))
            con.close()

    def test_asof(self):
        stamp = "2026-12-30T23:20:00-05:00"
        self.assertFalse(run.known_at(stamp, "2026-12-30T17:00"))
        self.assertTrue(run.known_at(stamp, "2026-12-30T23:21"))
        self.assertFalse(run.known_at("2026-12-31T00:00:00-05:00", "2026-12-30"))
