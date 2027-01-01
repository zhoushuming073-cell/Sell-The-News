"""The quote bridge must not promote stale or synthetic data to new market ticks."""

import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "research"))
import engine
import macro_realtime as live
import macro_signals as signals
import macro_environment as env


class Realtime(unittest.TestCase):
    def test_listener_is_demand_driven_and_heartbeats_expire(self):
        view = live.Stream()
        view.update("stream", {"XAU": dict(observed=500, state="open", value=2000)})
        self.assertIsNone(view.frame(500))
        with patch.object(live.time, "monotonic", return_value=100):
            view.subscribe()
            self.assertEqual(view.frame(500)["quotes"]["XAU"]["state"], "open")
            self.assertIsNone(view.frame(501))
            self.assertEqual(view.frame(591)["quotes"]["XAU"]["state"], "stale")
        with patch.object(live.time, "monotonic", return_value=166):
            self.assertFalse(view.active())
            self.assertIsNone(view.frame(601))

    def test_older_and_future_prices_are_not_accepted(self):
        v = live.Stream()
        v.subscribe()
        item = dict(value=99.1, observed=1700000000, state="open")
        v.update("stream", {"DXY": item})
        v.update("stream", {"DXY": dict(item, value=111, observed=1699999990)})
        v.update("stream", {"XAU": dict(item, observed=1700001000)})
        out = v.frame(1700000002)
        self.assertEqual(out["quotes"], {"DXY": item})
        v.update("stream", {"DXY": dict(item, value=99.2)})
        self.assertEqual(v.frame(1700000003)["quotes"]["DXY"]["value"], 99.2)
        v.update("snapshot", {})
        self.assertFalse(v.frame(1700000004)["quotes"])

    def test_disconnection_and_oldest_leg_invalidate_but_do_not_reprice(self):
        v = live.Stream()
        v.subscribe()
        tick = dict(value=105, observed=1000, state="open")
        v.update(
            "stream",
            {
                "DXY": tick,
                "DXY6": dict(tick, oldestObserved=920),
                "XAU": dict(tick, state="closed"),
            },
        )
        self.assertEqual(v.frame(1025)["quotes"]["DXY6"]["state"], "stale")
        v.update("offline")
        out = v.frame(1026)["quotes"]
        self.assertEqual(out["DXY"]["state"], "stale")
        self.assertEqual(out["XAU"]["state"], "closed")
        self.assertEqual(out["XAU"]["observed"], 1000)
        v.update("limited", retry_at=1100)
        self.assertEqual(v.frame(1030)["retryAt"], 1100)

    def test_missing_contract_does_not_lose_last_clock_across_reconnect(self):
        v = live.Stream()
        v.subscribe()
        btc = dict(value=105, observed=1000, state="open", source="original")
        eth = dict(value=2100, observed=999, state="open")
        v.update("stream", {"BTCUSD": btc, "ETHUSD": eth})
        v.update("offline")
        self.assertFalse(v.frame(1004)["streamed"])
        v.update("snapshot", {"ETHUSD": dict(eth, observed=1005)})
        v.update("stream", {"BTCUSD": dict(btc, observed=993, value=89)})
        report = v.frame(1007)
        self.assertNotIn("BTCUSD", report["quotes"])
        self.assertEqual(report["status"], "snapshot")
        self.assertEqual(report["streamed"], [])
        # Equal source seconds carry multiple valid prices.
        v.update("stream", {"BTCUSD": dict(btc, value=107)})
        report = v.frame(1008)
        self.assertEqual(report["quotes"]["BTCUSD"], dict(btc, value=107))
        self.assertEqual(report["streamed"], ["BTCUSD"])
        self.assertEqual(report["quotes"]["ETHUSD"]["state"], "open")
        v.update("limited")
        self.assertEqual(v.frame(1009)["streamed"], [])

    def test_old_snapshot_does_not_reopen_and_new_trading_day_recovers(self):
        v = live.Stream()
        v.subscribe()
        row = dict(value=90, observed=1000, state="open")
        v.update("stream", {"DXY": row})
        v.update("offline")
        self.assertEqual(v.frame(1001)["quotes"]["DXY"]["state"], "stale")
        v.update("snapshot", {"DXY": dict(row, observed=980, value=88, state="closed")})
        self.assertNotIn("DXY", v.frame(1003)["quotes"])
        v.update("snapshot", {"DXY": dict(row, state="closed")})
        v.update("stream", {"DXY": row})
        self.assertEqual(v.frame(1004)["quotes"]["DXY"]["state"], "closed")
        next_day = dict(row, value=92, observed=1000 + 86400)
        v.update("stream", {"DXY": next_day})
        self.assertEqual(v.frame(1002 + 86400)["quotes"]["DXY"], next_day)

    def test_foreign_clock_never_poisoned_and_other_symbols_cannot_restore_status(self):
        v = live.Stream()
        v.subscribe()
        normal = dict(value=123, observed=1000, state="open")
        with patch.object(live.time, "time", return_value=1001):
            v.update("snapshot", {"XAU": dict(normal, observed=9999999999)})
            self.assertFalse(v.frame(1001)["quotes"])
            v.update("stream", {"XAU": normal})
            self.assertEqual(v.frame(1001)["quotes"]["XAU"], normal)
            v.update("offline")
            v.update("stream", {"DXY": normal})
            report = v.frame(1002)
            self.assertEqual(report["quotes"]["XAU"]["state"], "stale")
            self.assertEqual(report["streamed"], ["DXY"])
        # If the wall clock is corrected backwards, previous future records cannot block recovery.
        with patch.object(live.time, "time", return_value=900):
            v.update("snapshot", {"XAU": dict(normal, observed=899)})
            self.assertEqual(v.frame(900)["quotes"]["XAU"]["observed"], 899)

    def test_dxy_basket_checks_each_leg_and_a_lagging_leg_can_catch_up(self):
        v = live.Stream()
        v.subscribe()

        def basket(first, last, closed=False):
            legs = {s: dict(observed=last, state="open") for s in live.broker.PAIRS}
            legs["USDSEK"] = dict(observed=first, state="closed" if closed else "open")
            return dict(
                observed=last,
                oldestObserved=first,
                state="stale" if closed else "open",
                components=legs,
            )

        v.update("stream", {"DXY6": basket(990, 1000)})
        v.update("snapshot", {"DXY6": basket(988, 1005)})
        self.assertNotIn("DXY6", v.frame(1006)["quotes"])
        v.update("stream", {"DXY6": basket(995, 1005, True)})
        self.assertEqual(v.frame(1006)["quotes"]["DXY6"]["state"], "stale")
        v.update("stream", {"DXY6": basket(998, 1005)})
        self.assertEqual(v.frame(1007)["quotes"]["DXY6"]["state"], "open")

    def test_gold_replays_cached_source_once_on_activation_without_a_request(self):
        v = live.Stream()
        e = Mock()
        now = 1798754318
        e.cached.return_value = (now - 5, True)
        quote = dict(
            date="2026-12-31", observed=now - 19, value=3521.87, samples=[[now - 19, 3521.87]]
        )
        with (
            patch.object(live.time, "time", return_value=now),
            patch.object(live.time, "monotonic", return_value=300) as clock,
            patch.object(live.assets, "snapshot", return_value={"gold": quote}) as read,
            patch.object(live.assets, "fetch") as fetch,
        ):
            v.subscribe()
            self.assertEqual(v._spot_step(e, None), 25)
            packet = e.emit_calendar.call_args.args[1]
            self.assertEqual(packet["at"], now)
            self.assertEqual(packet["gold"]["observed"], now - 19)
            self.assertEqual(packet["gold"]["value"], 3521.87)
            self.assertEqual(packet["gold"]["samples"], quote["samples"])
            clock.return_value = 325
            v.subscribe()
            self.assertFalse(v.spot_wake.is_set())
            e.cached.assert_called_once()
            read.assert_called_once()
            e.emit_calendar.assert_called_once()
            # A new visible session is entitled to another single replay.
            clock.return_value = 391
            v.subscribe()
            self.assertTrue(v.spot_wake.is_set())
            v._spot_step(e, None)
            self.assertEqual(e.emit_calendar.call_count, 2)
            fetch.assert_not_called()
            e.store.assert_not_called()

    def test_subscription_during_background_request_uses_one_fresh_result(self):
        now = 1798754318
        v = live.Stream()
        e = Mock()
        e.cached.return_value = (now - 320, True)
        quote = dict(date="2026-12-31", observed=now - 3, value=3522.42)

        def activate(*_args):
            v.subscribe()
            return quote

        with (
            patch.object(live.time, "time", return_value=now),
            patch.object(live.assets, "snapshot", return_value={"gold": quote}) as read,
            patch.object(live.assets, "fetch", side_effect=activate),
            patch.object(live.assets, "publish") as publish,
        ):
            self.assertEqual(v._spot_step(e, None), 30)
            self.assertFalse(v.spot_wake.is_set())
            read.assert_called_once_with(e, "2026-12-31", True)
            publish.assert_called_once_with(e, "gold", quote)
            e.emit_calendar.assert_called_once()

    def test_missing_or_unseen_gold_cache_is_never_fabricated(self):
        v = live.Stream()
        e = Mock()
        e.cached.return_value = (995, False)
        with (
            patch.object(live.time, "time", return_value=1000),
            patch.object(live.time, "monotonic", return_value=100) as clock,
            patch.object(live.assets, "snapshot", return_value={}) as read,
            patch.object(live.assets, "fetch") as fetch,
        ):
            v.subscribe()
            self.assertEqual(v._spot_step(e, None), 85)
            read.assert_called_once()
            clock.return_value = 170
            v.subscribe()
            clock.return_value = 240
            self.assertEqual(v._spot_step(e, None), 85)
            read.assert_called_once()
            fetch.assert_not_called()
            e.emit_calendar.assert_not_called()

    def test_calendar_discards_noise_without_losing_following_subscriptions(self):
        stocks, macro = Mock(), Mock()
        item = {"op": "stock_subscribe", "id": "1", "symbols": ["SPY"]}
        stocks.subscribe.side_effect = [ValueError(), None]
        engine.calendar_input(
            [
                "oops",
                "[]",
                "x" * 9999,
                json.dumps(item),
                json.dumps({"op": "start"}),
                json.dumps({"op": "macro_subscribe"}),
                json.dumps(item),
            ],
            stocks,
            macro,
        )
        self.assertEqual(stocks.subscribe.call_count, 2)
        macro.subscribe.assert_called_once_with()

    def test_output_allowlist_and_nonfinite_prices(self):
        with patch.object(engine.sys, "stdout", new_callable=io.StringIO) as output:
            self.assertFalse(engine.emit_calendar("bad", {}))
            self.assertFalse(engine.emit_calendar("stn:macro-quote", {"value": float("nan")}))
            self.assertFalse(engine.emit_calendar("stn:macro-quote", {"value": "x" * 270000}))
            self.assertTrue(engine.emit_calendar("stn:stock-quote", {"symbol": "AAPL"}))
            self.assertTrue(engine.emit_calendar("stn:macro-quote", {"status": "stream"}))
            lines = output.getvalue().splitlines()
            self.assertEqual(len(lines), 2)
            self.assertEqual(json.loads(lines[-1])["payload"], {"status": "stream"})


class CurveDaily(unittest.TestCase):
    def setUp(self):
        self.cut = "2026-12-31"
        self.earlier = "2026-12-30"
        self.e = env.Evidence({"DGS10": {self.earlier: (5.06, self.earlier)}}, self.cut)
        self.source = {}
        for key, a, b in [("DGS10", 5.06, 5.21), ("DGS2", 4.83, 4.98), ("DFII10", 2.90, 3.01)]:
            self.source[key] = dict(
                date=self.cut,
                observed=1000,
                url="https://example.com/" + key,
                rows=[[self.earlier, a], [self.cut, b]],
                value=b,
            )
        self.extra = {"treasury": {"items": self.source}}

    def test_official_daily_values_match_tape_without_rewriting_fred(self):
        prices = {p["key"]: p for p in signals.board(self.e, self.extra)}
        self.assertEqual(prices["DGS10"]["change"], 15)
        self.assertEqual(prices["T10Y2Y"]["value"], 0.23)
        self.assertEqual(prices["T10YIE"]["value"], 2.2)
        self.assertEqual(prices["DGS10"]["referenceValue"], 5.06)
        self.assertEqual(self.e.level("DGS10")["value"], 5.06)
        self.assertEqual(signals.board(self.e, {})[1]["value"], 5.06)
        priorities = signals.priorities(
            self.e,
            self.extra,
            {},
            signals.control(self.e),
            signals.matched(self.e, "VIXCLS", "VXVCLS", "test"),
        )
        self.assertEqual(priorities[2]["text"], "5.21%")
        self.assertEqual(priorities[2]["date"], self.cut)

    def test_no_cross_day_or_future_daily_spreads(self):
        self.source["DFII10"]["date"] = self.earlier
        self.source["DFII10"]["rows"].pop()
        self.source["DGS2"]["date"] = "2027-01-04"
        prices = {p["key"]: p for p in signals.board(self.e, self.extra)}
        self.assertIsNone(prices["T10Y2Y"]["value"])
        self.assertIsNone(prices["T10YIE"]["value"])
        self.assertIsNone(prices["DGS2"]["value"])
        self.assertEqual(prices["DFII10"]["date"], self.earlier)


if __name__ == "__main__":
    unittest.main()
