from __future__ import annotations

import unittest

import numpy as np
from shape import ChannelDetector


class ShapeTests(unittest.TestCase):
    def test_insufficient_abstains(self):
        r = ChannelDetector().analyze(np.ones(20))
        self.assertEqual(r.state, "insufficient")
        self.assertFalse(r.can_trade_channel)

    def test_synthetic_channel(self):
        rng = np.random.default_rng(7)
        t = np.arange(120)
        x = 100 * np.exp(
            0.001 * t + 0.04 * np.sin(t / 5) + rng.normal(0, 0.006, len(t))
        )
        r = ChannelDetector().analyze(x)
        self.assertTrue(r.can_trade_channel)
        self.assertIn(r.state, {"up_channel", "sideways_channel"})
        self.assertGreaterEqual(r.upper_touches, 2)
        self.assertGreaterEqual(r.lower_touches, 2)

    def test_random_walk_rejects(self):
        rng = np.random.default_rng(2)
        x = 100 * np.exp(np.cumsum(rng.normal(0, 0.025, 120)))
        r = ChannelDetector().analyze(x)
        self.assertFalse(r.can_trade_channel)
        self.assertLess(r.effective_channel_probability, 0.8)

    def test_one_way_rejects(self):
        t = np.arange(120)
        r = ChannelDetector().analyze(100 * np.exp(0.02 * t + 0.001 * np.sin(t)))
        self.assertFalse(r.can_trade_channel)

    def test_no_future_dependence(self):
        x = np.linspace(100, 110, 80)
        d = ChannelDetector()
        a = d.analyze(x)
        b = d.analyze(np.r_[x, 1000 * np.ones(20)])
        self.assertEqual(a.to_dict(), d.analyze(x).to_dict())
        self.assertNotEqual(a.to_dict(), b.to_dict())

    def test_gap_abstains(self):
        x = np.ones(70) * 100
        x[35] = np.nan
        r = ChannelDetector().analyze(x)
        self.assertEqual(r.state, "insufficient")


if __name__ == "__main__":
    unittest.main()
