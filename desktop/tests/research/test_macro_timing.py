"""Regression tests for as-of filtering, forecast timing and out-of-sample reporting."""
import datetime as dt
import json
import math
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "research"))
import economy
import engine
import macro_archive as archive
import macro_environment as environment
import macro_model as model

END = "9999-12-31"


def synthetic(last="2012-01-01"):
    """Entirely invented monthly panel with nondegenerate overlapping cycles."""
    root = {code: dict(since="2005-01-01", through="2012-03-31", rows=[], at=1)
            for code in model.TRAIN}
    levels = [100.0] * len(model.ACTIVITY)
    for k, m in enumerate(range(model.month("1982-01"), model.month(last) + 1)):
        observation = model.iso(m)
        posted = max("2005-01-01", economy.day(model.iso(m + 1), 8))
        label = int(k % 43 < 7)
        for i, code in enumerate(model.ACTIVITY):
            move = 0.16 - 0.45 * label + 0.28 * math.sin(k / (i + 1.5))
            levels[i] *= math.exp(move / 100)
            root[code]["rows"].append([observation, posted, END, levels[i]])
        for code, value in (("USREC", label), ("GS10", 4 + math.sin(k / 7)), ("GS3M", 3.5)):
            root[code]["rows"].append([observation, posted, END, value])
    return root


class TimingTests(unittest.TestCase):
    def test_open_ended_vintage_stops_at_last_verified_day(self):
        data = dict(
            since="2012-03-03", through="2012-03-09",
            rows=[["2012-01-01", "2012-02-01", END, 4.1]],
        )
        panel = model.VintagePanel({"GS10": data})
        for cut, available in (
            ("2012-03-02", False), ("2012-03-03", True),
            ("2012-03-09", True), ("2012-03-10", False),
        ):
            self.assertEqual(bool(archive.visible(data, cut)), available)
            _, values = panel.matrix(cut)
            self.assertEqual(np.isfinite(values[:, model.TRAIN.index("GS10")]).any(), available)

    def test_inclusive_withdrawal_and_future_observation(self):
        rows = [
            ["2012-01-01", "2012-02-11", "2012-03-04", 0.9],
            ["2012-01-01", "2012-03-05", "2012-03-08", None],
            ["2012-01-01", "2012-03-09", END, 1.1],
            ["2012-04-01", "2012-03-01", END, 555],
        ]
        entry = dict(since="2005-01-01", through="2012-03-10", rows=rows)
        view = model.VintagePanel({"PAYEMS": entry})
        for cut, expected in (
            ("2012-03-04", 0.9), ("2012-03-05", None),
            ("2012-03-08", None), ("2012-03-09", 1.1),
        ):
            points = archive.visible(entry, cut)
            self.assertNotIn("2012-04-01", points)
            indices, matrix = view.matrix(cut)
            value = matrix[indices == model.month("2012-01"), 0][0]
            self.assertEqual(None if np.isnan(value) else value, expected)
            self.assertEqual(points.get("2012-01-01", (None,))[0], expected)

    def test_bad_response_does_not_create_an_edition(self):
        rows = [["2012-01-01", "2012-03-01", "2012-03-05", 3.4]]
        with self.assertRaises(ValueError):
            archive.checked_rows(rows + [["2012-01-01", "2012-03-05", END, 5.0]], "2012-03-07")
        with self.assertRaises(ValueError):
            archive.checked_rows(rows + [["2012-02-01", "2012-03-09", END, math.inf]], "2012-03-12")
        with patch("releases.fred", return_value={"observations": [], "count": 2}):
            with self.assertRaises(ValueError):
                archive.download(None, "", "GS10", "2012-03-31")

    def test_revision_cannot_move_an_earlier_asof(self):
        data = synthetic()
        cut = "2012-03-15"
        original = model.VintagePanel(data).estimate(cut)
        for series in data.values():
            row = series["rows"][-1]
            row[2] = cut
            series["rows"].append([row[0], "2012-03-16", END, None])
        revised = model.VintagePanel(data)
        self.assertEqual(revised.estimate(cut), original)
        self.assertEqual(revised.estimate("2012-03-16")[:2], (None, None))

    def test_training_embargo_and_announced_recession_labels(self):
        months = np.arange(model.month("2007-12"), model.month("2011-12"))
        blank = np.full(len(months), np.nan)
        before = model.labels_for("2010-09-19", months, blank)
        after = model.labels_for("2010-09-20", months, blank)
        self.assertTrue(np.isnan(before).all())
        self.assertEqual(after[0], 0)
        self.assertEqual(after[1], 1)
        self.assertTrue(np.isnan(after[months >= model.month("2008-09")]).all())
        data = synthetic()
        begin = model.VintagePanel(data).estimate("2012-03-15")
        for row in data["USREC"]["rows"]:
            if row[0] >= "2010-03-01":
                row[3] = 1 - row[3]
        self.assertEqual(model.VintagePanel(data).estimate("2012-03-15"), begin)
        self.assertEqual(max(begin[2]), "2010-02-01")
        self.assertEqual(begin[0]["trainEnd"], "2010-02-01")
        self.assertEqual(begin[1]["trainEnd"], "2010-02-01")

    def test_probit_uses_matched_months_and_exact_twelve_month_horizon(self):
        data = synthetic(last="2012-02-01")
        data["GS3M"]["rows"].pop()
        current, curve, _ = model.VintagePanel(data).estimate("2012-03-15")
        self.assertEqual(current["period"], "2012-02-01")
        self.assertEqual(curve["period"], "2012-01-01")
        self.assertEqual(curve["target"], "2013-01-01")
        self.assertAlmostEqual(curve["spread"], data["GS10"]["rows"][-2][3] - 3.5, 4)

    def test_stale_observations_cannot_issue_current_or_forward_signal(self):
        sample = model.VintagePanel(synthetic())
        first = sample.estimate("2012-03-21")  # Leap year, 80 days after Jan 1.
        self.assertTrue(first[0] and first[1])
        self.assertEqual(sample.estimate("2012-03-22")[:2], (None, None))
        self.assertTrue(model._fresh("2012-04-10", "2012-01-01", ["CMRMTSPL"]))
        self.assertFalse(model._fresh("2012-04-11", "2012-01-01", ["CMRMTSPL"]))

    def test_no_contraction_reading_without_employment(self):
        data = synthetic()
        for code in ("PAYEMS", "CE16OV"):
            data[code]["rows"][-1][-1] = None
        current, curve, _ = model.VintagePanel(data).estimate("2012-03-20")
        self.assertIsNone(current)
        self.assertIsNotNone(curve)

    def test_finite_dimension_oas_matches_chen_equation_23(self):
        # p=3, tr(S)=8 and tr(S²)=30 give rho=74/[(121/3)*(26/3)].
        cov = np.diag([1.0, 2.0, 5.0])
        rho = 333 / 1573
        expected = (1 - rho) * cov + rho * (8 / 3) * np.eye(3)
        np.testing.assert_allclose(model._oas_covariance(cov, 40), expected, rtol=1e-12)
        np.testing.assert_allclose(model._oas_covariance(cov, 2), (8 / 3) * np.eye(3))
        spherical = 4 * np.eye(5)
        np.testing.assert_allclose(model._oas_covariance(spherical, 35), spherical)

    def test_sparse_or_singular_inputs_degrade_without_nan(self):
        for code in model.ACTIVITY + model.CURVE:
            current, curve, truth = model.VintagePanel({code: synthetic()[code]}).estimate("2012-03-20")
            self.assertEqual((current, curve, truth), (None, None, {}))
        data = synthetic()
        for code in model.ACTIVITY + model.CURVE:
            for row in data[code]["rows"]:
                row[3] = 0.0
        result = model.VintagePanel(data).estimate("2012-03-20")
        self.assertEqual(result[:2], (None, None))
        json.dumps(result, allow_nan=False)

    def test_first_matching_origin_and_episode_counts_across_missing_months(self):
        truth = {
            "2008-01-01": 1, "2008-02-01": 1, "2008-03-01": 1,
            "2008-04-01": 1, "2008-05-01": 0, "2008-06-01": 1,
            "2008-07-01": None,
        }
        path = []
        for cut, target, p in (
            ("2008-04-30", "2008-02-01", 0.0), ("2008-03-31", "2008-02-01", 1.0),
            ("2008-05-31", "2008-04-01", 1.0), ("2008-06-30", "2008-05-01", 0.0),
            ("2008-07-31", "2008-06-01", 1.0), ("2008-08-31", "2008-07-01", 0.7),
        ):
            path.append({"cut": cut, "cycle": {"target": target, "p": p, "base": 0.5}})
        out = model.evaluate_path(path, truth, "cycle")
        self.assertEqual((out["n"], out["recessionN"], out["episodes"]), (4, 3, 2))
        self.assertEqual((out["brier"], out["baseline"], out["auc"]), (0.0, 0.25, 1.0))

    def test_walk_shades_calendar_month_and_replaces_cached_labels(self):
        cached = [{"cut": "2005-01-31", "truth": 1}, {"cut": "2005-02-28", "truth": 1}]
        panel = Mock()
        panel.estimate.return_value = (None, None, {})
        report = model.walk(panel, "2005-03-31", {"2005-01-01": 0, "2005-03-01": 1}, cached)
        self.assertEqual([r["truth"] for r in report["history"]], [0, None, 1])
        self.assertEqual(cached[0]["truth"], 1)
        panel.estimate.assert_called_once_with("2005-03-31")
        before = model.walk(panel, "2005-03-30", {}, cached)
        self.assertEqual(len(before["history"]), 2)

    def test_current_source_failure_does_not_rewrite_previous_origins(self):
        data = synthetic(last="2012-02-01")
        with patch.object(model, "ARCHIVE_START", "2011-10-01"):
            healthy = environment.build(data, "2012-03-15", live=True)
            failed = environment.build(data, "2012-03-15", live=True, failed=["GS3M"])
        self.assertTrue(healthy["curve"])
        self.assertIsNone(failed["curve"])
        self.assertFalse(failed["head"]["stale"])
        self.assertEqual(healthy["activity"],failed["activity"])
        self.assertEqual(healthy["head"]["confirmed"],failed["head"]["confirmed"])
        self.assertEqual(healthy["audit"], failed["audit"])
        self.assertTrue(any(row.get("curve") for row in healthy["audit"]["history"]))

    def test_uncertain_vintages_cannot_confirm_a_regime_or_trigger_its_scenarios(self):
        data = synthetic(last="2012-02-01")
        with patch.object(model, "ARCHIVE_START", "2011-10-01"):
            for reason in ({"partial":True},{"failed":["PAYEMS"]},{"failed":["USREC"]}):
                r = environment.build(data, "2012-03-15", live=True,**reason)
                self.assertTrue(r["head"]["stale"])
                self.assertFalse(r["head"]["confirmed"])
                self.assertNotIn("占优",r["head"]["label"])
                gates=[c["met"] for s in r["scenarios"] for c in s["conditions"] if "获确认" in c["name"]]
                self.assertGreater(len(gates),1)
                self.assertTrue(all(g is None for g in gates))

    def test_query_returns_one_consistent_report_even_during_publish(self):
        versions = []

        def cached(key):
            if key != archive.REPORT:
                return 0, None
            version = len(versions) + 1
            versions.append(version)
            return 1, {"head": {"at": 1, "label": str(version)}, "edition": str(version)}

        fake = Mock(cached=cached)
        payload = archive.query({}, fake)
        self.assertEqual(payload["head"]["label"], payload["edition"])
        self.assertEqual(len(versions), 1)
        self.assertTrue(payload["head"]["stale"])

    def test_replay_never_refreshes_or_reads_live_report(self):
        fake = Mock(Problem=engine.Problem)
        with (
            patch.object(economy, "today", return_value=dt.date(2012, 3, 21)),
            patch.object(archive, "read_all", return_value={}),
            patch.object(archive, "context", return_value={}),
            patch.object(environment, "build", return_value={"offline": True}) as render,
        ):
            result = archive.query({"asof": "2012-03-20", "refresh": True}, fake)
            self.assertEqual(result, {"offline": True})
            render.assert_called_once_with({}, "2012-03-20", live=False)
            fake.cached.assert_not_called()
            fake.store.assert_not_called()
            for invalid in ("2012-03-21", "2012-03-22", "2004-12-31", "2012-02-31"):
                with self.assertRaises(engine.Problem):
                    archive.query({"asof": invalid}, fake)


if __name__ == "__main__":
    unittest.main()
