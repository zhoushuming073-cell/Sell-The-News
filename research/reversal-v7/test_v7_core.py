import unittest

import numpy as np
from contracts import Action, HumanLabel, MarketState
from fusion import fit_oof


class CoreTests(unittest.TestCase):
    def test_fusion_requires_oof_and_can_fallback(self):
        x = np.zeros((60, 2))
        x[:, 0] = np.linspace(-1, 1, 60)
        y = (x[:, 0] > 0).astype(float)
        fit = fit_oof(
            x, y, np.repeat(np.arange(3), 20), feature_names=("market", "human")
        )
        self.assertGreaterEqual(fit.validation_rows, 20)
        self.assertEqual(len(fit.predict(x)), 60)

    def test_contract_ranges(self):
        with self.assertRaises(ValueError):
            HumanLabel(Action.BUY, MarketState.RANGE, confidence=1.1)


if __name__ == "__main__":
    unittest.main()
