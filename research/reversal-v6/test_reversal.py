"""Offline checks. Artificial paths exercise code only, never research metrics."""

import json
import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd
import torch

from daily import data, factor_names
from market import Market, pack
from minute import Intraday, episodes
from models import predict
from reversal import DEFAULT, candidates, orders, outcome
from train import load, refit


class ResearchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        torch.set_num_threads(2)
        cls.configs = json.loads((DEFAULT / "folds.json").read_text())
        cls.nets = load(DEFAULT / "2-3.npz")

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name)
        days = pd.bdate_range("2026-01-01", periods=110).strftime("%Y-%m-%d")
        pd.DataFrame({"day": days, "bars": 78}).to_csv(
            path / "sessions.csv", index=False
        )
        names = ["TEST", "QQQ", "SPY"]
        (path / "symbols.txt").write_text(" ".join(names))
        bars = pd.MultiIndex.from_product(
            [names, days, range(78)], names=["sym", "day", "slot"]
        ).to_frame(index=False)
        bars.assign(o=100, h=101, l=99, c=100, v=100, vwap=100).to_csv(
            path / "minutes.csv", index=False
        )
        daily = pd.MultiIndex.from_product(
            [["TEST"] + factor_names, days], names=["sym", "day"]
        ).to_frame(index=False)
        x = 100 + np.sin(np.arange(len(daily)) / 3)
        daily.assign(o=100, h=102, l=98, c=x, v=7800).to_csv(
            path / "daily.csv", index=False
        )
        pack(path)
        self.m = Market(path)
        self.m.B = self.m.B.copy()

    def test_checkpoints(self):
        for k in self.configs:
            nets = load(DEFAULT / (k + ".npz"))
            self.assertEqual(set(nets), {"channel", "daily", "minute"})
        nets = load(DEFAULT / "final.npz", minute_only=True)
        p = predict(nets["minute"], np.zeros((1, 12, 10), "f"), np.zeros((1, 24), "f"))
        self.assertAlmostEqual(float(p[0, :4].sum()), 1, places=5)

    def test_no_lookahead(self):
        m = self.m

        def capture():
            cfg = self.configs["2-3"]
            out = candidates(data(m.ds, m.assets, m.names), self.nets, cfg, "2-3")
            x, z = Intraday(m).features(
                np.array([0]), np.array([95]), np.array([96]), 3
            )
            return out.loc[out.i <= 95].copy(), x, z

        frame, x, z = capture()
        for a in m.assets.values():
            a.iloc[96:, :4] *= 1.2
        m.D[:, 96:, 1:4] *= 1.2
        m.B[:, 96, 3:, :4] *= 1.2
        m.B[:, 97:, :, :4] *= 1.3
        after, u, v = capture()
        pd.testing.assert_frame_equal(frame, after)
        np.testing.assert_array_equal(x, u)
        np.testing.assert_array_equal(z, v)

    def test_gap_and_buffer(self):
        m = self.m
        frame = pd.DataFrame({"sym": ["TEST"], "i": [95]})
        cfg = dict(self.configs["2-3"], minute_cut=-1)

        def first():
            return orders(frame, Intraday(m), self.nets["minute"], cfg)[0][0]

        self.assertEqual(first()["k"], 3)
        m.B[0, 96, 4, 0] = 111
        self.assertEqual(first()["k"], 6)
        m.B[0, 96, 0] = np.nan
        self.assertEqual(first()["d"], 97)

    def test_horizon(self):
        m = self.m
        m.B[0, 96, 3, 1] = 120
        self.assertEqual(outcome(m, 0, 95, 96, 3, 100)["hit"], 0)
        m.B[0, 96, 4, 1] = 106
        self.assertEqual(outcome(m, 0, 95, 96, 3, 100)["hit"], 1)
        m.B[0, 96, 15] = np.nan
        self.assertEqual(outcome(m, 0, 95, 96, 3, 100)["status"], "incomplete")
        self.assertEqual(outcome(m, 0, 104, 105, 3, 100)["status"], "pending")

    def test_cooldown_and_embargo(self):
        q = pd.DataFrame({"sym": ["TEST"] * 4, "i": [1, 3, 11, 12], "signal": True})
        self.assertEqual(episodes(q, "signal").i.tolist(), [1, 12])
        ds = self.m.ds
        with self.assertRaises(ValueError):
            refit(
                None,
                None,
                ds,
                {
                    "trainEnd": ds[1],
                    "calStart": ds[11],
                    "calEnd": ds[20],
                    "start": ds[45],
                },
            )


if __name__ == "__main__":
    unittest.main()
