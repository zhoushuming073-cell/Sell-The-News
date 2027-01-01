import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "research" / "integrated"))
from common import Store
import macro_sensitivity
import memory

T0 = "2026-01-01T00:00:00+00:00"
T1 = "2026-01-10T00:00:00+00:00"
T2 = "2026-01-20T00:00:00+00:00"


class MacroSensitivityMemory(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.s = Store(tmp.name)
        self.addCleanup(self.s.db.close)
        memory.setup(self.s)

    def observations(self):
        return [
            {"available": "2026-01-01T00:00:00+00:00", "symbol_return": -0.02, "VIXCLS": 1.0, "DGS10": 0.5},
            {"available": "2026-01-05T00:00:00+00:00", "symbol_return": 0.01, "VIXCLS": -0.5, "DGS10": -0.2},
            {"available": "2026-01-10T00:00:00+00:00", "symbol_return": -0.01, "VIXCLS": 0.4, "DGS10": 0.1},
            {"available": "2026-01-20T00:00:00+00:00", "symbol_return": 0.02, "VIXCLS": -0.8, "DGS10": -0.3},
        ]

    def test_estimate_and_pit_persist(self):
        rows = macro_sensitivity.estimate("AAA", self.observations(), as_of=T1, factors=("VIXCLS",))
        self.assertEqual(rows[0]["samples"], 3)
        self.assertLess(rows[0]["beta"], 0)
        ids = macro_sensitivity.remember(self.s, "AAA", self.observations(), as_of=T2, factors=("VIXCLS",))
        self.assertEqual(len(ids), 1)
        self.assertEqual(len(macro_sensitivity.remembered(self.s, "AAA", T1, factor="VIXCLS")), 0)
        self.assertEqual(len(macro_sensitivity.remembered(self.s, "AAA", "2026-01-21T00:00:00+00:00", factor="VIXCLS")), 1)

    def test_missing_and_future_rows_are_excluded(self):
        rows = macro_sensitivity.estimate("AAA", [{"available": T2, "symbol_return": 1, "VIXCLS": 1}], as_of=T1, factors=("VIXCLS", "FEDFUNDS"))
        self.assertEqual(rows[0]["samples"], 0)
        self.assertIsNone(rows[1]["beta"])


if __name__ == "__main__":
    unittest.main()
