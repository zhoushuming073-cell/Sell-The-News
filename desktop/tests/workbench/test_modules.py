"""Deterministic fixtures, not evidence of live provider connectivity."""

import sys, unittest, tempfile
from pathlib import Path
from unittest.mock import patch
import pandas as pd
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "research"), str(ROOT / "lab")]
from common import Store, now, stamp
import analysis_local as ai
import fundamentals, macro, relations, learning, strategy


class Workbench(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(self.tmp.name)
        self.addCleanup(self.store.db.close)

    def test_accession_duration(self):
        end = "2025-06-30"
        q = {"accn": "A", "start": "2025-04-01", "end": end, "val": 80}
        rows = [q, dict(q, accn="B", val=200), dict(q, start="2025-01-01", val=140)]
        x = {
            "Revenues": {"units": {"USD": rows}},
            "GrossProfit": {"units": {"USD": [dict(q, val=20)]}},
        }
        self.assertEqual(
            fundamentals.metrics(x, "A", end, False),
            dict(revenue=80, gross=20, margin=0.25),
        )
        self.assertEqual(fundamentals.metrics(x, "A", end, True), {})

    def test_alfred_vintages(self):
        frame = pd.DataFrame(
            dict(
                date=pd.to_datetime(["2020-01-01"] * 2),
                realtime_start=pd.to_datetime(["2020-04-01", "2020-06-01"]),
                value=[1, 2],
            )
        )
        for _ in range(2):
            macro.save_series(self.store, "GDP", frame)
        self.assertEqual(
            self.store.db.execute("SELECT count(*) FROM records").fetchone()[0], 2
        )
        self.assertEqual(self.store.read("macro", stamp("2020-04-01T23:59")), [])
        self.assertEqual(
            self.store.read("macro", stamp("2020-06-01"))[0]["data"]["value"], 1
        )
        self.assertEqual(
            self.store.read("macro", stamp("2020-06-02"))[0]["data"]["value"], 2
        )
        with self.assertRaisesRegex(ValueError, "FRED"):
            macro.sync(self.store, dict(key="bad"))

    def test_macro_inputs_keep_latest_period(self):
        frame = pd.DataFrame(
            dict(
                date=pd.to_datetime(["2020-03-01", "2020-04-01", "2020-03-01"]),
                realtime_start=pd.to_datetime(
                    ["2020-04-01", "2020-05-01", "2020-05-10"]
                ),
                value=[1, 2, 10],
            )
        )
        macro.save_series(self.store, "UNRATE", frame)
        idx = pd.DatetimeIndex(
            ["2020-04-01", "2020-04-03", "2020-05-01", "2020-05-02", "2020-05-11"]
        )
        values = learning.macro_features(self.store, idx)["UNRATE"]
        self.assertTrue(pd.isna(values.iloc[0]))
        self.assertEqual(values.iloc[1:].tolist(), [1, 1, 2, 2])

    def test_provenance(self):
        t = stamp("2020-03-02")
        self.store.put("sec", "S", "r", "2019-12-31", None, t, "source", "body", {})
        self.assertEqual(self.store.read("sec", stamp("2020-03-01")), [])
        self.assertEqual(self.store.original(1, t), "body")
        self.store.db.execute("UPDATE raw SET body='edited'")
        with self.assertRaises(ValueError):
            self.store.original(1, t)

    def test_ai_rejects_unsupported_quotes(self):
        v = {k: "未知" for k in ai.fields}
        v.update(置信度=0.5, 原文证据=["not present"])
        with self.assertRaises(ValueError):
            ai.validate(v, "original statement")
        ai.validate(v, "phrase not present in report")
        with patch.object(ai, "request", side_effect=ValueError("offline")):
            self.assertFalse(ai.models()["online"])

    def test_ollama_timeout(self):
        with patch.object(ai.http, "build_opener") as factory:
            factory.return_value.open.side_effect = TimeoutError()
            self.assertFalse(ai.models()["online"])
            with self.assertRaisesRegex(ValueError, "420 秒"):
                ai.request("chat", {"model": "local"})

    def test_ollama_user_install_when_stopped(self):
        home = Path(self.tmp.name)
        (home / "Applications/Ollama.app").mkdir(parents=True)
        with (
            patch.object(ai, "request", side_effect=ValueError("offline")),
            patch.object(ai.shutil, "which", return_value=None),
            patch.object(Path, "home", return_value=home),
        ):
            self.assertEqual(ai.models(), dict(online=False, installed=True, models=[]))

    def test_relationships(self):
        p = dict(
            supplier="AA",
            customer="BB",
            status="pending",
            start="2020-01-01",
            source="https://example.org/",
            published="2020-01-01",
            evidence="fixture",
        )
        relations.add(self.store, p)
        self.assertFalse(relations.graph(self.store, now(), "AA")["nodes"])
        relations.add(self.store, dict(p, status="verified"))
        self.assertFalse(
            relations.graph(self.store, stamp("2021-01-01"), "AA")["nodes"]
        )
        graph = relations.graph(self.store, now(), "AA")
        self.assertEqual(graph["links"], [dict(source="AA", target="BB")])

    def test_purge_and_export(self):
        prices = pd.DataFrame(
            np.random.default_rng(2).uniform(80, 88, size=(260, 3)),
            index=pd.bdate_range("2020-01-01", periods=260),
            columns=["AAA", "BBB", "CCC"],
        )
        with patch.object(learning, "panel", return_value=prices):
            for h in (5, 20):
                run = learning.train(
                    self.store,
                    dict(symbols="AAA,BBB,CCC", horizon=h, rounds=10),
                    {},
                    now(),
                )["report"]
                self.assertEqual(run["n"], 3 * (126 - h))
                self.assertTrue(
                    all(f["labelEnd"] < f["testStart"] for f in run["folds"])
                )
                folder = Path(run["path"])
                signals = pd.read_csv(folder / "predictions.csv")
                self.assertNotIn("realized", signals)
                self.assertEqual(len(signals), 378)
                self.assertEqual(
                    strategy.inspect({"main.py": (folder / "main.py").read_text()})[
                        "issues"
                    ],
                    [],
                )

    def test_fred_preview_never_enters_replay(self):
        import service

        t = now()
        with self.store.db:
            self.store.put(
                "preview",
                "DGS10",
                "current",
                "2024-01-01",
                None,
                t,
                "fixture",
                "csv",
                [{"value": 1.1}],
            )
        inputs = dict(op="view", symbol="AA")
        self.assertIn("DGS10", service.run(self.store, inputs, {})["preview"])
        view = service.run(self.store, dict(inputs, at=t), {})
        self.assertEqual(view["preview"], {})
        self.assertEqual(view["macro"]["DGS10"], [])

    def test_unsupported_model_evidence_index(self):
        import json

        response = {k: "unknown" for k in ai.fields}
        response.update(置信度=0.7, 原文证据=[50])
        p = dict(
            symbol="AA",
            text="A short article with one sentence.",
            published="2020-01-01",
            model="local",
        )
        with (
            patch.object(ai, "models", return_value={"models": ["local"]}),
            patch.object(
                ai,
                "request",
                return_value={"message": {"content": json.dumps(response)}},
            ),
        ):
            with self.assertRaisesRegex(ValueError, "证据编号"):
                ai.analyze(self.store, p, now())
        self.assertFalse(self.store.read("ai", now()))

    def test_unpublished_margin_never_used(self):
        t = stamp("2020-03-03T09:00")
        with self.store.db:
            self.store.put(
                "sec",
                "AA",
                "ref",
                "2019-12-31",
                t,
                t,
                "fixture",
                "body",
                {"metrics": {"margin": 0.28}},
            )
        prices = pd.DataFrame(
            {"AA": np.arange(1, 81)}, index=pd.bdate_range("2020-01-01", periods=80)
        )
        pane = learning.samples(prices, 5, self.store)
        self.assertTrue(pd.isna(pane.loc[(pd.Timestamp("2020-03-03"), "AA"), "margin"]))
        self.assertAlmostEqual(
            pane.loc[(pd.Timestamp("2020-03-04"), "AA"), "margin"], 0.28
        )


if __name__ == "__main__":
    unittest.main()
