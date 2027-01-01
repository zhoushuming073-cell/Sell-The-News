"""Calendar worker tests. Only fixture responses and a single synthetic credential."""

import datetime as dt
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "research"))
import market_live as m


def eastern(value):
    return dt.datetime.fromisoformat(value).replace(tzinfo=m.NY).timestamp()


def response(body, code=200, headers=None):
    r = Mock(status_code=code, headers=headers or {})
    r.json.return_value = body
    return r


def calendar(*dates):
    return [
        {
            "date": d,
            "open": "09:30",
            "close": "16:00",
            "session_open": "0400",
            "session_close": "2000",
        }
        for d in dates
    ]


DAYS = calendar("2026-12-30", "2026-12-31", "2027-01-04", "2027-01-05", "2027-01-06")
TICK = {
    "latestTrade": {"p": 101.25, "t": "2027-01-04T15:05:00.451345123Z"},
    "dailyBar": {"c": 101.0, "t": "2027-01-04T05:00:00Z"},
    "prevDailyBar": {"c": 100.0, "t": "2026-12-31T05:00:00Z"},
}
NOW = eastern("2027-01-04T10:05:02")


class SpotTest(unittest.TestCase):
    def setUp(self):
        self.clock = patch.object(m.time, "time", return_value=NOW)
        self.now = self.clock.start()
        self.addCleanup(self.clock.stop)
        self.engine = Mock()
        self.engine.alpaca.return_value = ("fixture-id", "fixture-secret")
        self.client = Mock(headers={})
        self.feed = m.SpotFeed(self.engine, self.client)

    def tearDown(self):
        self.engine.store.assert_not_called()
        self.engine.cached.assert_not_called()
        for call in self.client.get.call_args_list:
            self.assertFalse(call.kwargs["allow_redirects"])
            self.assertIn(call.args[0], (m.URL, m.CALENDAR))
            self.assertIn("timeout", call.kwargs)

    def poll(self, *symbols, token="fixture"):
        packet, wait = self.feed.poll(token, symbols or ("SPY", "AAPL"))
        self.assertNotIn("fixture-secret", json.dumps(packet, allow_nan=False))
        return packet, wait

    def feeds(self):
        return [
            call.kwargs["params"]["feed"]
            for call in self.client.get.call_args_list
            if call.args[0] == m.URL
        ]

    def test_permission_fallback_sticky_single_account(self):
        self.client.get.side_effect = [
            response(DAYS),
            response(
                {"message": "subscription does not permit querying recent SIP data"},
                403,
            ),
            response({"SPY": TICK, "AA": TICK}),
            response({"SPY": TICK}),
        ]
        p, wait = self.poll()
        self.assertEqual((p["feed"], p["state"], wait), ("iex", "open", 3))
        self.assertEqual(list(p["quotes"]), ["SPY"])
        self.assertEqual(p["quotes"]["SPY"]["base"], "2026-12-31")
        self.assertEqual(p["quotes"]["SPY"]["time"], "2027-01-04 10:05:00 美东")
        self.now.return_value += 3
        self.poll()
        self.engine.alpaca.assert_called_once_with()
        self.assertEqual(self.feeds(), ["sip", "iex", "iex"])
        self.assertEqual(
            self.client.get.call_args_list[-1].kwargs["params"]["symbols"], "SPY,AAPL"
        )

    def test_sip_entitled_and_cache_projection(self):
        self.client.get.side_effect = [
            response(DAYS),
            response({"SPY": TICK, "AAPL": TICK}),
            response({"TSLA": TICK}),
        ]
        p, _ = self.poll()
        self.assertEqual(p["feed"], "sip")
        self.now.return_value += 1
        q, w = self.poll("AAPL", "TSLA", token="new")
        self.assertEqual((list(q["quotes"]), q["id"], w), (["AAPL"], "new", 2))
        self.assertEqual(q["at"], p["at"])
        self.assertEqual(self.feeds(), ["sip"])
        self.now.return_value += 2
        p, _ = self.poll("AAPL", "TSLA")
        self.assertEqual(list(p["quotes"]), ["TSLA"])
        self.assertEqual(self.feeds(), ["sip", "sip"])

    def test_unauthorized_never_rotates_or_relabels(self):
        self.client.get.side_effect = [
            response(DAYS),
            response({"message": "forbidden"}, 403),
        ]
        p, w = self.poll()
        self.assertEqual(w, 300)
        self.assertIsNone(p["feed"])
        self.assertIn("授权", p["error"])
        self.poll("TSLA")
        self.engine.alpaca.assert_called_once_with()
        self.assertEqual(self.feeds(), ["sip"])

    def test_quota_backoff_survives_scroll_and_recovers(self):
        self.client.get.side_effect = [
            response(DAYS),
            response({}, 429, {"Retry-After": "75"}),
            response({"AAPL": TICK}),
        ]
        p, w = self.poll()
        self.assertEqual(w, 75)
        self.assertIn("限流", p["error"])
        self.now.return_value += 74
        self.poll("TSLA")
        self.assertEqual(self.feeds(), ["sip"])
        self.now.return_value += 1
        p, _ = self.poll()
        self.assertNotIn("error", p)
        self.assertTrue(p["quotes"])

    def test_calendar_failure_never_guesses_session_or_baseline(self):
        self.client.get.side_effect = [TimeoutError(), response({"SPY": TICK})]
        p, w = self.poll()
        self.assertEqual((p["state"], w), ("unknown", 30))
        self.assertNotIn("previous", p["quotes"]["SPY"])

    def test_new_year_keeps_last_trade_and_sleeps(self):
        self.now.return_value = eastern("2027-01-01T11:32")
        last = {"latestTrade": {"p": 100, "t": "2026-12-31T20:59:59.900254606Z"}}
        self.client.get.side_effect = [response(DAYS), response({"SPY": last})]
        p, w = self.poll()
        self.assertEqual((p["label"], w), ("休市", 600))
        self.assertEqual(
            p["quotes"]["SPY"]["ts"], eastern("2026-12-31T15:59:59.900254")
        )
        self.now.return_value += 30
        self.poll()
        self.assertEqual(self.feeds(), ["sip"])

    def test_corrupt_future_gap_and_preopen(self):
        days = m._schedule(DAYS)
        for item in (
            None,
            {},
            {"latestTrade": {"t": "xyz", "p": 23}},
            {"latestTrade": {"t": "2027-01-04T16:55:00Z", "p": 20}},
            {"latestTrade": {"t": "2027-01-04T15:05:00Z", "p": float("nan")}},
        ):
            self.assertIsNone(m._spot(item, NOW, days))
        gap = dict(TICK, prevDailyBar={"t": "2026-12-30T05:00:00Z", "c": 98})
        self.assertNotIn("previous", m._spot(gap, NOW, days))
        pre = dict(
            TICK,
            latestTrade={"t": "2027-01-04T13:30:01Z", "p": 102},
            dailyBar=TICK["prevDailyBar"],
        )
        self.assertEqual(m._spot(pre, NOW, days)["previous"], 100)

    def test_iex_boundaries_dst_and_early_close(self):
        rows = calendar("2027-03-15", "2027-11-26")
        rows[1].update(close="13:00", session_close="1700")
        schedule = m._schedule(rows)

        def state(value, feed="iex"):
            return m._phase(eastern(value), schedule, feed)["state"]

        for hour, expected in [
            ("07:59", "closed"),
            ("08:00", "pre"),
            ("09:30", "open"),
            ("16:00", "post"),
            ("17:00", "closed"),
        ]:
            self.assertEqual(state("2027-03-15T" + hour), expected)
        self.assertEqual(state("2027-03-15T07:59", "sip"), "pre")
        self.assertEqual(state("2027-11-26T13:01"), "post")
        self.assertEqual(state("2027-11-26T14:00"), "closed")
        self.assertEqual(state("2027-11-26T14:00", "sip"), "post")
        self.assertEqual(state("2027-11-26T17:00", "sip"), "closed")

    def test_late_cancellation_validation_and_dedup(self):
        slot = m._Demand()
        with patch.object(m, "_demand", slot):
            m.subscribe(
                {"id": "valid:1", "symbols": ["BRK.B", "SPY", "SPY", "bad", "x,y", 1]}
            )
            self.assertEqual(slot.symbols, ("BRK.B", "SPY"))
            m.subscribe({"id": "valid:2", "symbols": ["AAPL"]})
            m.subscribe({"id": "bad\n", "symbols": ["SPY"]})
            m.subscribe({"id": "oversize", "symbols": ["AAPL"] * 129})
            m.subscribe({"id": "valid:1", "symbols": []})
            self.assertEqual(slot.wait(1, 0), (2, "valid:2", ("AAPL",)))
            m.subscribe({"id": "valid:2", "symbols": []})
            self.assertFalse(slot.symbols)
