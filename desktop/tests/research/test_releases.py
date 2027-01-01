"""Offline tests for publisher schedules and FRED freshness checks."""

import datetime as dt
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "research"))
import releases as r


class Memory:
    def __init__(self):
        self.items = {}

    def cached(self, k):
        return self.items.get(k, (0, None))

    def store(self, k, d):
        self.items[k] = (100, d)


class ReleaseTests(unittest.TestCase):
    def test_daylight_saving(self):
        winter = r.event(50, dt.date(2027, 1, 8), "BLS", r.BLS)
        summer = r.event(10, dt.date(2027, 7, 14), "BLS", r.BLS)
        self.assertEqual(winter["target"], "2026-12-01")
        self.assertEqual(
            winter["at"],
            int(dt.datetime(2027, 1, 8, 13, 30, tzinfo=dt.UTC).timestamp()),
        )
        self.assertEqual(
            summer["at"],
            int(dt.datetime(2027, 7, 14, 12, 30, tzinfo=dt.UTC).timestamp()),
        )

    def test_agency_over_snapshot_and_folded_calendar(self):
        ics = """BEGIN:VEVENT
SUMMARY:GDP (Second Esti
 mate) and Corporate Profits
DTSTART:20270226T133000Z
END:VEVENT
BEGIN:VEVENT
SUMMARY:GDP (Advance Estimate)
STATUS:CANCELLED
DTSTART:20270220T133000Z
END:VEVENT"""
        live = r.parse_ics(ics, "BEA", r.BEA)
        self.assertEqual(len(live), 1)
        self.assertEqual(live[0]["target"], "2026-10-01")
        all_events = r.merge(
            [list(r.fallback()), live], dt.date(2027, 2, 1), dt.date(2027, 2, 28)
        )
        self.assertEqual(len(all_events), 3)
        self.assertEqual(all_events[-1]["source"], "BEA")
        self.assertIn("二估", all_events[-1]["label"])

    def test_conditions_and_partial_release(self):
        item = r.event(50, dt.date(2027, 1, 8), "BLS", r.BLS)
        data = dict(updated="2027-01-08 07:45:00-06", rows=[["2026-11-01", 4.0]])
        self.assertFalse(r.confirmed(item, data))
        data["rows"].append(["2026-12-01", 4.0])
        self.assertTrue(r.confirmed(item, data))
        self.assertFalse(
            r.confirmed(item, dict(data, updated="2027-01-08 07:20:00-06"))
        )
        e = Memory()
        e.store("release:calendar", dict(events=[item]))
        e.store("fred:UNRATE", data)
        with patch.object(r.time, "time", return_value=item["at"] + 999):
            self.assertEqual(r.board({}, e)["events"][0]["hits"], ["UNRATE"])
        with patch.object(r.time, "time", return_value=item["at"] - 1):
            self.assertEqual(r.board({}, e)["events"][0]["hits"], [])

    def test_release_window(self):
        self.assertEqual(
            [r.cadence(age) for age in (-1, 0, 299, 300, 7200, 86400)],
            [None, 15, 15, 60, 900, None],
        )

    def test_delayed_observation_does_not_advance_cache(self):
        e = Memory()
        older = dict(updated="2026-12-10 07:54:00-06", rows=[["2026-11-01", 300.0]])
        e.store("fred:CPIAUCSL", older)
        event = r.event(10, dt.date(2027, 1, 13), "BLS", r.BLS)
        series = dict(
            seriess=[
                dict(
                    title="CPI",
                    last_updated="2027-01-13 07:45:00-06",
                    frequency="Monthly",
                    units="Index",
                )
            ]
        )
        delayed = dict(count=1, observations=[dict(date="2026-11-01", value="300")])
        new = dict(count=1, observations=[dict(date="2026-12-01", value="301.2")])
        with patch.object(r, "fred", side_effect=[series, delayed, series, new]):
            r.update(e, "", "CPIAUCSL", event)
            self.assertEqual(e.cached("fred:CPIAUCSL")[1], older)
            r.update(e, "", "CPIAUCSL", event)
            self.assertTrue(r.confirmed(event, e.cached("fred:CPIAUCSL")[1]))

    def test_new_period_and_later_revision(self):
        ev = r.event(53, dt.date(2027, 2, 25), "BEA", r.BEA)
        old = dict(updated="2027-01-28 07:44:00-06", rows=[["2026-10-01", 33090.0]])
        self.assertFalse(r.confirmed(ev, old))
        self.assertTrue(r.confirmed(ev, dict(old, updated="2027-02-25 07:41:00-06")))
