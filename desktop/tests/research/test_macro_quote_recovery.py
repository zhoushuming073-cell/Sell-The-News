"""Treasury display freshness and model isolation during FRED failures, using a scratch database."""

import contextlib
import copy
import datetime as dt
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "research"))
import economy
import macro_archive as archive
import macro_assets as assets
import macro_environment as env
import macro_signals as signals

DAY = "2026-12-31"
PRIOR = "2026-12-30"
NOW = int(dt.datetime.fromisoformat("2026-12-31T21:00:00Z").timestamp())


def curve(day=DAY, at=NOW - 5, nominal=5.21, real=3.01):
    items = {}
    for key, value in (("DGS2", 4.98), ("DGS10", nominal), ("DFII10", real)):
        if value is not None:
            items[key] = {
                "value": value,
                "date": day,
                "observed": at,
                "rows": [[day, value]],
                "url": "https://home.treasury.gov/" + key,
            }
    return {"date": day, "items": items}


def indexed(report):
    return {item["key"]: item for item in report["prices"]}


class Ledger:
    def __init__(self, folder):
        self.ROOT = Path(folder)
        with contextlib.closing(self.db()) as db, db:
            db.execute("CREATE TABLE cache(id TEXT PRIMARY KEY, ts INTEGER, body TEXT)")

    def db(self):
        return sqlite3.connect(self.ROOT / "research.sqlite")

    def cached(self, key):
        with contextlib.closing(self.db()) as db:
            result = db.execute("SELECT ts, body FROM cache WHERE id=?", (key,)).fetchone()
        return (result[0], json.loads(result[1])) if result else (0, None)

    def store(self, key, obj):
        with contextlib.closing(self.db()) as db, db:
            db.execute("REPLACE INTO cache VALUES(?,?,?)", (key, NOW, json.dumps(obj, allow_nan=False)))


class TestDisplay(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.e = Ledger(stack.enter_context(tempfile.TemporaryDirectory()))
        self.today = stack.enter_context(
            patch.object(economy, "today", return_value=dt.date.fromisoformat(DAY))
        )
        self.clock = stack.enter_context(patch.object(assets.time, "time", return_value=NOW))
        stack.enter_context(
            patch("requests.Session.request", side_effect=AssertionError("unexpected network"))
        )
        self.e.store(
            archive.PROGRESS, {"error": True, "outage": True, "retryAt": NOW + 1200, "running": False}
        )

    def seed(self):
        panel = {
            k: {PRIOR: (v, PRIOR)}
            for k, v in (
                ("DGS10", 5.06),
                ("DFII10", 2.90),
                ("T10YIE", 2.16),
                ("DGS2", 4.83),
                ("T10Y2Y", 0.23),
                ("VIXCLS", 20.0),
                ("VXVCLS", 22.0),
            )
        }
        evidence = env.Evidence(panel, PRIOR)
        old = env.build({}, PRIOR, live=True)
        old["head"].update(at=NOW - 86000, stale=True, probability=0.18)
        old["prices"] = signals.board(evidence, {})
        term = signals.matched(evidence, "VIXCLS", "VXVCLS", "VIX")
        old["priorities"] = signals.priorities(evidence, {}, {}, signals.control(evidence), term)
        archive.publish(self.e, old)
        return self.e.cached(archive.REPORT)[1]

    def test_live_prices_and_priorities_update_without_moving_model_or_report(self):
        old = self.seed()
        assets.publish(self.e, "treasury", curve())
        view = archive.query({}, self.e)
        p = indexed(view)
        self.assertEqual(p["DGS10"]["value"], 5.21)
        self.assertEqual(p["DGS10"]["referenceDate"], PRIOR)
        self.assertEqual(p["DGS10"]["referenceValue"], 5.06)
        self.assertEqual(p["DGS10"]["revisionAt"], NOW - 5)
        self.assertEqual(p["T10Y2Y"]["date"], DAY)  # same numeric value as yesterday
        self.assertEqual(p["T10YIE"]["value"], 2.20)
        self.assertEqual(
            [x["text"] for x in view["priorities"][:4]], ["3.01%", "4.98%", "5.21%", "2.20%"]
        )
        self.assertEqual(view["head"], old["head"])
        self.assertEqual(view["axes"], old["axes"])
        self.assertEqual(view["scenarios"], old["scenarios"])
        self.assertEqual(self.e.cached(archive.REPORT)[1], old)

    def test_revision_replaces_prior_estimate_not_the_fred_comparator(self):
        self.seed()
        assets.publish(self.e, "treasury", curve())
        old = archive.query({}, self.e)
        self.e.store(archive.REPORT, old)
        assets.publish(self.e, "treasury", curve(at=NOW - 2, real=3.11, nominal=5.22))
        view = archive.query({}, self.e)
        p = indexed(view)
        self.assertEqual(p["T10YIE"]["value"], 2.11)
        self.assertEqual(p["T10YIE"]["referenceValue"], 2.16)
        self.assertEqual(p["DGS10"]["referenceValue"], 5.06)
        self.assertEqual(view["priorities"][3]["text"], "2.11%")
        assets.publish(self.e, "treasury", curve(at=NOW - 20, real=3.01))
        self.assertEqual(indexed(archive.query({}, self.e))["DFII10"]["value"], 3.11)

    def test_no_cross_day_estimate_or_leg_rollback(self):
        self.seed()
        assets.publish(self.e, "treasury", curve(day=PRIOR, at=NOW - 86400, real=2.90))
        assets.publish(self.e, "treasury", curve(real=None))
        view = archive.query({}, self.e)
        p = indexed(view)
        self.assertEqual(p["DFII10"]["date"], PRIOR)
        self.assertEqual(p["DGS10"]["date"], DAY)
        self.assertEqual(p["T10YIE"]["date"], PRIOR)
        self.assertEqual(p["T10YIE"]["value"], 2.16)
        self.assertIn("中断", view["priorities"][0]["why"])
        assets.publish(self.e, "treasury", curve())
        delayed = curve(day=PRIOR, at=NOW - 86400)
        incoming = curve(at=NOW - 1, nominal=5.22)
        incoming["items"]["DFII10"] = delayed["items"]["DFII10"]
        assets.publish(self.e, "treasury", incoming)
        view = archive.query({}, self.e)
        self.assertEqual(indexed(view)["DFII10"]["date"], DAY)
        self.assertEqual(view["priorities"][3]["text"], "2.21%")

    def test_cold_start_without_a_model_never_persists_placeholder(self):
        self.assertTrue(archive.query({}, self.e)["pending"])
        assets.publish(self.e, "treasury", curve())
        view = archive.query({}, self.e)
        self.assertFalse(view["pending"])
        self.assertTrue(view["head"]["partial"] and view["head"]["stale"])
        self.assertFalse(view["head"]["confirmed"])
        self.assertIsNone(view["head"]["probability"])
        self.assertEqual(view["priorities"][2]["text"], "5.21%")
        self.assertTrue(set(env.build({}, DAY, live=True)) <= set(view))
        self.assertIsNone(self.e.cached(archive.REPORT)[1])
        self.seed()
        self.assertFalse(archive.query({}, self.e)["head"]["partial"])

    def test_cold_start_also_accepts_independent_gold_or_fx(self):
        for source, item, code in (
            ("gold", {"date": DAY, "value": 2301.5, "observed": NOW - 30}, "XAU"),
            ("fx", {"date": DAY, "rows": [[DAY, 102.45]]}, "DXY"),
        ):
            with (
                self.subTest(source=source),
                patch.object(assets, "snapshot", return_value={source: item}),
            ):
                view = archive.query({}, self.e)
                self.assertFalse(view["pending"])
                self.assertTrue(view["head"]["partial"])
                self.assertIsNotNone(indexed(view)[code]["value"])
                self.assertIsNone(self.e.cached(archive.REPORT)[1])

    def test_no_backdating_and_no_future_timestamps(self):
        self.seed()
        future = curve()
        future["items"]["DFII10"]["observed"] = NOW + 600
        assets.publish(self.e, "treasury", future)
        view = archive.query({}, self.e)
        self.assertEqual(indexed(view)["DFII10"]["value"], 2.90)
        self.assertEqual(indexed(view)["T10YIE"]["value"], 2.16)
        historical = archive.query({"asof": PRIOR}, self.e)
        self.assertFalse(historical["head"]["live"])
        self.assertIsNone(indexed(historical)["DGS10"]["value"])
        self.assertNotIn("treasury", assets.snapshot(self.e, PRIOR, False))

    def test_curves_expire_in_both_panels_but_archive_and_prior_legs_survive(self):
        old = self.seed()
        assets.publish(self.e, "treasury", curve())
        self.e.store("macro:last-scan:treasury", {"outage": True, "retryAfter": 3600})
        view = archive.query({}, self.e)
        self.assertIn("中断", indexed(view)["DGS10"]["note"])
        self.assertIn("中断", view["priorities"][2]["why"])
        self.today.return_value = dt.date(2027, 1, 24)
        self.clock.return_value = NOW + 24 * 86400
        expired = archive.query({}, self.e)
        self.assertTrue(indexed(expired)["DGS10"]["stale"])
        self.assertIsNone(indexed(expired)["DGS10"]["value"])
        self.assertTrue(all(p["text"] is None for p in expired["priorities"][:4]))
        self.assertIsNone(next(p for p in expired["priorities"] if p["key"] == "volatility")["text"])
        self.assertEqual(self.e.cached(archive.REPORT)[1], old)
        historical = archive.query({"asof": DAY}, self.e)
        self.assertEqual(indexed(historical)["DGS10"]["value"], 5.21)
        self.assertNotIn("中断", indexed(historical)["DGS10"]["note"])

    def test_missing_component_time_is_not_copied_from_another_series(self):
        old = self.seed()
        copy_of_old = copy.deepcopy(old)
        quote = curve()
        quote["items"]["DFII10"]["observed"] = None
        output = signals.live_display(old, {"treasury": quote}, DAY)
        self.assertIsNone(indexed(output)["T10YIE"]["revisionAt"])
        self.assertEqual(old, copy_of_old)


if __name__ == "__main__":
    unittest.main()
