"""Isolated checks for the learned regime system and prospective event protocol."""

from pathlib import Path
import tempfile
import unittest

import numpy as np
from test_daily import series
from daily.bars import observe
from daily import bottom
from daily.floor import inputs, sequences, classify, learn_structure, describe, outcomes
from daily.bottom_fit import train, restore, predict


class BottomTest(unittest.TestCase):
    def test_no_future_and_no_probe_in_regime(self):
        raw = series(100 + np.sin(np.arange(200) / 4))
        full, x, f = inputs(observe(raw)[0])
        ii, y, g = inputs(observe(raw.iloc[:170])[0])
        np.testing.assert_array_equal(ii, full[full < 170])
        np.testing.assert_array_equal(x[: len(ii)], y)
        np.testing.assert_array_equal(sequences(f, ii), sequences(g, ii))
        raw.iloc[169:, :4] *= 0.75
        ix, z, changed = inputs(observe(raw)[0])
        np.testing.assert_array_equal(x[full == 169, :2], z[ix == 169, :2])
        np.testing.assert_array_equal(x[full < 169], z[ix < 169])
        self.assertFalse(np.array_equal(x[full == 169, 2:], z[ix == 169, 2:]))
        raw.iloc[145, :4] = np.nan
        ix, _, _ = inputs(observe(raw)[0])
        self.assertNotIn(169, ix)

    def test_statistical_structure(self):
        rng = np.random.default_rng(160)
        prior = np.repeat(np.arange(-1, 2), 300)
        x = np.column_stack(
            [prior * 2, prior, *(rng.permutation(prior) for _ in range(3))]
        ) + rng.normal(0, 0.1, (900, 5))
        w = learn_structure(x)
        gate, edge = classify(w, x)
        np.testing.assert_array_equal(gate.argmax(1), prior + 1)
        for j in range(3):
            rows = prior == j - 1
            np.testing.assert_array_equal(
                edge[rows].argmax(1), np.rint(x[rows, j + 2]) + 1
            )
        self.assertTrue(describe(gate[0], edge[0])["p"] is None)

    def test_future_labels_and_entry_gap(self):
        f, _ = observe(series([100] * 155))
        self.assertTrue((outcomes(f)[-3:] == -1).all())
        f.loc[f.index[-1], "close"] = 101
        self.assertEqual(outcomes(f)[-4], 0)
        f.loc[f.index[-3], "open"] = 101
        self.assertEqual(outcomes(f)[-4], 1)
        f.loc[f.index[-2], "low"] = 98
        self.assertEqual(outcomes(f)[-4], 2)
        f.loc[f.index[-2], "close"] = np.nan
        self.assertEqual(outcomes(f)[-4], -1)

    def test_expert_roundtrip(self):
        rng = np.random.default_rng(301)
        x = rng.normal(size=(48, 8, 60)).astype("f")
        g = np.ones((48, 6)) / 3
        model = train(x, g, np.arange(48) % 3)
        w = dict(cal=np.eye(3), off=np.zeros(3))
        w.update({"cnn_" + k: v.numpy() for k, v in model.state_dict().items()})
        p = predict(w, model, x, g)
        np.testing.assert_allclose(p.sum(1), 1.0, atol=1e-6)
        np.testing.assert_allclose(p, predict(w, restore(w), x, g), atol=1e-6)

    def test_delayed_settlement_and_immutable_record(self):
        with tempfile.TemporaryDirectory() as root:
            home = Path(root)
            book = bottom.ledger(home)
            self.addCleanup(book.close)
            raw = series([100] * 156)
            info = {"key": "1"}

            def tick(n, body):
                b = {"S": body} if body else {}
                bottom.freeze(
                    book,
                    info,
                    raw.index[:n],
                    {"S": observe(raw.iloc[:n])},
                    ({}, b, {}),
                    "t",
                )

            tick(150, dict(alert=True, setup=True))
            tick(150, dict(alert=False, setup=True))
            self.assertEqual(bottom.review(book, "1")["alerts"], 1)
            tick(152, None)
            self.assertEqual(bottom.review(book, "1")["pending"], 1)
            tick(153, dict(alert=True, setup=True))
            self.assertEqual(bottom.review(book, "1")["n"], 1)
            raw.iloc[152, 3] -= 0.25
            tick(156, None)
            self.assertEqual(bottom.review(book, "1")["excluded"], 1)
            self.assertFalse(bottom.pending(book))
            self.assertEqual(bottom.review(book, "2")["total"], 0)
