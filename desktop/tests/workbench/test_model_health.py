import unittest

from research.integrated.model_health import report


class ModelHealthTest(unittest.TestCase):
    def test_stable_distribution_has_low_psi(self):
        base = [{"score": i / 100} for i in range(100)]
        current = [{"score": i / 100} for i in range(100)]
        result = report(base, current)
        self.assertEqual(result["schema"], "stn.model-health/v1")
        self.assertAlmostEqual(result["distribution"]["psi"], 0.0)

    def test_shift_is_warned(self):
        base = [{"score": i / 100} for i in range(100)]
        current = [{"score": 0.9 + i / 1000} for i in range(100)]
        result = report(base, current)
        self.assertGreater(result["distribution"]["psi"], 0.25)
        self.assertTrue(any("漂移" in warning for warning in result["warnings"]))

    def test_calibration_gap_uses_current_labels(self):
        current = [{"score": 0.8, "label": 0.2} for _ in range(20)]
        result = report(current, current)
        self.assertAlmostEqual(result["calibrationGap"], -0.6)
