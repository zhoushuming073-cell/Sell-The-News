import json
import tempfile
import unittest
from pathlib import Path

from imitation import fit_jsonl


class ImitationTests(unittest.TestCase):
    def test_blind_chronological_holdout(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "labels.jsonl"
            rows = [
                {
                    "as_of": f"2026-01-{i + 1:02d}",
                    "mode": "blind",
                    "features": [i % 3, i / 10],
                    "action": "buy" if i % 2 else "wait",
                }
                for i in range(30)
            ]
            p.write_text("".join(json.dumps(x) + "\n" for x in rows))
            m = fit_jsonl(p)
            self.assertEqual(m.train_rows, 24)
            self.assertEqual(m.holdout_rows, 6)

    def test_posthoc_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "labels.jsonl"
            p.write_text(
                json.dumps(
                    {
                        "as_of": "2026-01-01",
                        "mode": "posthoc",
                        "features": [1, 2],
                        "action": "buy",
                    }
                )
                + "\n"
                + json.dumps(
                    {
                        "as_of": "2026-01-02",
                        "mode": "blind",
                        "features": [2, 3],
                        "action": "wait",
                    }
                )
            )
            with self.assertRaises(ValueError):
                fit_jsonl(p)


if __name__ == "__main__":
    unittest.main()
