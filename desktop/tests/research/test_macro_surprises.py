"""Offline release and survey timing contracts. All values are invented."""
import datetime as dt
import json
from pathlib import Path
import sqlite3
import statistics
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "research"))
import economy
import expectations
import macro_surprises as news
import releases

END = "9999-12-31"


def unix(day, hour, minute):
    return int(dt.datetime.fromisoformat(day).replace(tzinfo=releases.ET, hour=hour, minute=minute).timestamp())


class Fixture:
    def __init__(self, cut="2026-02-15"):
        self.cut = cut
        self.now = unix(cut, 17, 0)
        self.events, self.trails, self.polls, self.data = [], {}, {}, {}
        self.calendar_at = unix("2023-01-01", 0, 0)

    def cached(self, key):
        return {
            releases.CAL: (self.calendar_at, dict(events=self.events)),
            expectations.STORE: (self.now, dict(snapshots=self.trails)),
            news.POLL_STORE: (self.now, self.polls),
        }[key]

    def event(self, group, day, stage=None):
        stage = stage if stage is not None else " · 初值" if group == 53 else ""
        event = releases.event(group, dt.date.fromisoformat(day), "BEA", "", stage=stage)
        self.events.append(event)
        return event

    def level(self, ev, value, *, period=None, version=None, end=END):
        code = ev["codes"][0]
        entry = self.data.setdefault(code, dict(code=code, since="2005-01-01", through=self.cut,
                                               at=self.now, rows=[]))
        day = str(dt.datetime.fromtimestamp(ev["at"], releases.ET).date())
        entry["rows"].append([period or ev["target"], version or day, end, value])

    def survey(self, ev, value, **extras):
        record = dict(vendor=expectations.AV, provider="Wire", value=value, initial=True,
                      archive=False, at=ev["at"] - 3600, checked=ev["at"] - 1800)
        record.update(extras)
        self.trails.setdefault(expectations.identity(ev), []).append(record)
        return record

    def summary(self, cutoff=None):
        with patch.object(news.time, "time", return_value=self.now):
            output = news.summary(self, cutoff or self.cut, not cutoff, self.data)
        json.dumps(output, allow_nan=False)
        return output


class SurpriseTests(unittest.TestCase):
    def test_poll_trajectory_exact_release_boundary_and_provider_range(self):
        f = Fixture()
        ev = f.event(180, "2026-02-12")
        f.level(ev, 201000)
        f.survey(ev, 190, at=ev["at"] - 2 * 86400)
        f.survey(ev, 198, at=ev["at"] - 600)
        f.survey(ev, 999, at=ev["at"])  # contemporaneous capture is too late
        f.survey(ev, 210, vendor=expectations.HE, reportedPeriod=economy.day(ev["target"], -1))
        f.polls[expectations.identity(ev)] = dict(
            source="Forex Factory · 公布前快照", value=202, at=ev["at"] - 500,
        )
        previous = f.summary("2026-02-11")
        self.assertEqual(previous["pending"]["expected"], 190)
        self.assertIsNone(previous["pending"]["actual"])
        self.assertEqual(previous["count"], 0)
        row = f.summary()["rows"][0]
        self.assertEqual((row["expected"], row["actual"], row["error"]), (198, 201, 3))
        self.assertEqual((row["sources"], row["range"]), (2, [198, 202]))
        self.assertEqual(row["errorUnit"], "千人")
        self.assertIsNone(row["z"])

    def test_no_future_survey_or_same_day_unpublished_actual(self):
        f = Fixture("2026-02-12")
        ev = f.event(180, f.cut)
        f.level(ev, 202000)
        f.survey(ev, 203)
        f.now = ev["at"] - 4000
        self.assertIsNone(f.summary()["pending"])
        f.now = ev["at"] - 1
        pending = f.summary()["pending"]
        self.assertEqual(pending["expected"], 203)
        self.assertTrue(all(pending[x] is None for x in ("actual", "error", "version", "z")))
        self.assertEqual(f.summary("2026-02-13")["count"], 0)

    def test_nonfarm_uses_exact_prior_month_as_revised_on_release_day(self):
        f = Fixture()
        ev = f.event(50, "2026-02-06")
        f.survey(ev, 81)
        f.level(ev, 1000, period="2025-12-01", version="2026-01-09", end="2026-02-05")
        f.level(ev, 1030, period="2025-12-01")
        f.level(ev, 1110, end="2026-02-09")
        f.level(ev, 1550, version="2026-02-10")
        row = f.summary()["rows"][0]
        self.assertEqual(row["actual"], 80)
        self.assertEqual(row["error"], -1)
        self.assertEqual(row["version"], "2026-02-06")

    def test_monthly_rate_uses_current_vintage_levels_not_prior_period_forecast(self):
        for group in (10, 54, 46, 9):
            with self.subTest(group=group):
                f = Fixture()
                ev = f.event(group, "2026-02-11")
                f.survey(ev, 0.1)
                f.level(ev, 100.15)
                self.assertEqual(f.summary()["count"], 0)
                f.level(ev, 100, period="2025-12-01", version="2026-01-15")
                row = f.summary()["rows"][0]
                self.assertEqual((row["actual"], row["error"], row["errorUnit"]), (0.2, 0.1, "百分点"))

    def test_no_wrong_group_unit_period_or_gdp_stage(self):
        for extras in (dict(unit="K"), dict(reportedPeriod="2025-07"), dict(initial=False),
                       dict(provider=""), dict(value=float("nan")), dict(value=True)):
            f = Fixture()
            ev = f.event(53, "2026-01-29")
            f.level(ev, 2.3)
            f.survey(ev, **dict({"value": 2.0}, **extras))
            self.assertEqual(f.summary()["count"], 0)
        f = Fixture()
        early = f.event(53, "2026-01-29")
        later = f.event(53, "2026-02-12", stage=" · 二估")
        f.level(early, 2.3, end="2026-02-11")
        f.level(later, 3.4)
        f.survey(early, 2.1, reportedPeriod="2025-10")
        f.survey(later, 1.3, initial=False)
        output = f.summary()
        self.assertEqual(output["count"], 1)
        self.assertEqual(output["rows"][0]["error"], 0.2)

    def test_next_day_upper_target_not_previous_rate(self):
        f = Fixture()
        ev = f.event(0, "2026-01-28")
        f.survey(ev, 4.25, reportedPeriod="2026-01-28")
        f.level(ev, 4, period="2026-01-28", version="2026-01-28")
        f.level(ev, 4.5, version="2026-01-29")
        self.assertEqual(f.summary("2026-01-28")["count"], 0)
        row = f.summary("2026-01-29")["rows"][0]
        self.assertEqual((row["error"], row["version"]), (0.25, "2026-01-29"))

    def test_no_substitution_for_delayed_or_preexisting_print(self):
        for version in ("2026-02-11", "2026-02-13"):
            f = Fixture()
            ev = f.event(180, "2026-02-12")
            f.survey(ev, 190)
            f.level(ev, 202000, version=version)
            self.assertEqual(f.summary()["count"], 0)
        f = Fixture()
        ev = f.event(180, "2026-02-12")
        f.survey(ev, 190)
        f.level(ev, 202000)
        f.data["ICSA"]["at"] = ev["at"] - 1
        self.assertEqual(f.summary()["count"], 0)

    def test_post_release_references_cannot_enter_past_or_training(self):
        f = Fixture()
        ev = f.event(180, "2026-02-12")
        f.level(ev, 203000)
        f.survey(ev, 198, at=None, checked=ev["at"] + 86400, archive=True)
        self.assertEqual(f.summary("2026-02-12")["references"], [])
        result = f.summary("2026-02-13")
        self.assertEqual((result["count"], result["referenceCount"]), (0, 1))
        ref = result["references"][0]
        self.assertIsNone(ref["pollAt"])
        self.assertIsNone(ref["z"])
        f.survey(ev, 200)
        result = f.summary()
        self.assertEqual((result["count"], result["referenceCount"]), (1, 0))

    def test_transcriptions_have_no_verified_capture_time(self):
        f = Fixture()
        ev = f.event(180, "2026-02-12")
        f.level(ev, 205000)
        with patch.dict(news.macro_events.ARCHIVE, {(180, ev["target"]): (204, "https://example.org")}):
            self.assertEqual(f.summary("2026-02-14")["referenceCount"], 0)
            live = f.summary()
            self.assertEqual((live["count"], live["referenceCount"]), (0, 1))

    def test_prior_only_standardization_with_provider_change(self):
        f = Fixture()
        surprises = list(range(12))
        for i, surprise in enumerate(surprises + [20, 500]):
            ev = f.event(180, economy.day("2025-11-13", 7 * i))
            f.level(ev, (200 + surprise) * 1000)
            f.survey(ev, 200, provider="Other" if i == 13 else "Wire")
        out = f.summary()
        self.assertEqual((out["count"], len(out["rows"])), (14, 6))
        latest, prior, older = out["rows"][:3]
        self.assertEqual((latest["n"], latest["z"]), (0, None))
        self.assertEqual(prior["n"], 12)
        self.assertEqual(prior["z"], round(20 / statistics.stdev(surprises), 4))
        self.assertIsNone(older["z"])

    def test_zero_dispersion_has_no_standardization(self):
        f = Fixture()
        for i in range(13):
            ev = f.event(180, economy.day("2025-11-13", 7 * i))
            f.level(ev, 200000)
            f.survey(ev, 199)
        latest = f.summary()["rows"][0]
        self.assertEqual(latest["n"], 12)
        self.assertIsNone(latest["z"])

    def test_later_schedule_correction_does_not_change_past_pending_state(self):
        f = Fixture()
        earlier = f.event(180, "2026-02-12")
        f.survey(earlier, 204, at=unix("2026-02-09", 9, 0))
        f.events.clear()
        revised = f.event(180, "2026-02-11")
        f.calendar_at = unix("2026-02-11", 7, 0)
        f.level(revised, 195000)
        self.assertEqual(f.summary("2026-02-10")["pending"]["expected"], 204)
        self.assertEqual(f.summary()["count"], 0)
        self.assertEqual(f.summary()["missing"], 1)

    def test_closed_archive_and_ambiguous_opening_day(self):
        f = Fixture()
        ev = f.event(180, "2026-02-12")
        f.survey(ev, 203)
        f.level(ev, 208000)
        f.data["ICSA"]["through"] = "2026-02-14"
        self.assertEqual(f.summary()["count"], 0)
        self.assertEqual(f.summary("2026-02-14")["count"], 1)
        f.data["ICSA"]["since"] = "2026-02-12"
        self.assertEqual(f.summary("2026-02-14")["count"], 0)

    def test_read_only_sqlite_and_no_network_or_schema_initialization(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            empty = SimpleNamespace(ROOT=root)
            self.assertFalse(news.summary(empty, "2025-12-01", False, {})["rows"])
            self.assertFalse((root / "research.sqlite").exists())
            db = root / "research.sqlite"
            conn = sqlite3.connect(db)
            conn.execute("CREATE TABLE cache(id PRIMARY KEY,ts,body)")
            f = Fixture()
            ev = f.event(180, "2026-02-12")
            f.survey(ev, 195)
            f.level(ev, 200000)
            conn.execute("INSERT INTO cache VALUES(?,?,?)", (
                expectations.STORE, f.now, json.dumps(dict(snapshots=f.trails))))
            conn.commit()
            conn.close()
            before = db.read_bytes()
            with patch("requests.Session.request", side_effect=AssertionError("network prohibited")):
                self.assertEqual(news.summary(empty, f.cut, False, f.data)["count"], 1)
            self.assertEqual(db.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
