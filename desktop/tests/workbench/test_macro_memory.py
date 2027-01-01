"""Macro regime memory keeps derived state point-in-time and explicit."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "research" / "integrated"))
import regime
from common import Store

AT = "2026-05-01T16:00:00+00:00"
FUTURE = "2026-05-02T16:00:00+00:00"


class MacroMemory(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(self.tmp.name)
        self.addCleanup(self.store.db.close)

    def test_remember_and_read_macro_regime(self):
        panel = {
            "at": AT,
            "session": "盘前",
            "factor": {"score": 0.4, "confidence": 0.5, "available": AT, "detail": "偏好风险"},
            "environment": {"失业率环比": "下降"},
            "macro": [{"code": "VIXCLS", "value": 16, "date": "2026-05-01", "available": AT, "status": "有效"}],
            "issues": [],
        }
        with patch.object(regime, "inputs", return_value=panel):
            state_id = regime.remember_state(self.store, AT, {})
        self.assertGreater(state_id, 0)
        rows = regime.remembered_states(self.store, AT)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["value"]["factor"]["score"], 0.4)
        self.assertEqual(rows[0]["value"]["session"], "盘前")

    def test_future_regime_is_hidden(self):
        panel = {
            "at": FUTURE,
            "session": "盘前",
            "factor": {"score": -0.5, "confidence": 0.4, "available": FUTURE, "detail": "规避风险"},
            "environment": {},
            "macro": [],
            "issues": [],
        }
        with patch.object(regime, "inputs", return_value=panel):
            regime.remember_state(self.store, FUTURE, {})
        self.assertEqual(regime.remembered_states(self.store, AT), [])
        self.assertEqual(regime.remembered_states(self.store, FUTURE)[0]["value"]["factor"]["score"], -0.5)


if __name__ == "__main__":
    unittest.main()
