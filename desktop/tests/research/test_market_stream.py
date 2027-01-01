"""No sessions, clocks, credentials or sockets external to these synthetic fixtures."""

import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "research"))
import market_live as live
import market_stream as stream

TICK = {
    "T": "t",
    "S": "SPY",
    "t": "2027-01-04T15:05:01.123456789Z",
    "x": "V",
    "i": 15,
    "s": 100,
    "c": [" "],
    "z": "B",
    "p": 102.55,
}
NS = stream.nanoseconds(TICK["t"])
NOW = NS / 1e9 + 0.1
BASE = {
    "close": 101,
    "time": "2027-01-04 10:05:00 美东",
    "previous": 99,
    "base": "2026-12-31",
    "ts": NOW - 1,
}
PACKET = {
    "id": "m1",
    "state": "open",
    "feed": "iex",
    "label": "盘中",
    "at": NOW - 0.5,
    "start": NOW - 1000,
    "end": NOW + 1000,
    "quotes": {"SPY": BASE},
}
REFS = {"SPY": (NS - 1_000_000_000, "V", 14)}


def msg(**kw):
    return dict(TICK, **kw)


def ack(symbols):
    return {
        "T": "subscription",
        "trades": symbols,
        "corrections": symbols,
        "cancelErrors": symbols,
    }


class BookTests(unittest.TestCase):
    def setUp(self):
        self.book = stream.TradeBook()
        self.book.replace(PACKET, REFS, NOW)
        self.book.subscribed.add("SPY")

    def test_nanosecond_order_across_offsets_and_bad_inputs(self):
        self.assertEqual(
            stream.nanoseconds("2027-01-04T10:05:01.123456788-05:00"), NS - 1
        )
        self.assertEqual(stream.nanoseconds("2027-01-04T15:05:01Z"), NS - 123456789)
        for t in (
            None,
            "2027-01-04 15:05:01",
            "2027-01-04T15:05:01",
            "2027-01-04T15:05:01.1234567890Z",
            "2027-01-04T15:05:01+24:00",
            "2027-01-04T15:05:01-00:00",
        ):
            self.assertIsNone(stream.reference(msg(t=t)))
        self.assertTrue(self.book.consume(TICK, NOW))
        self.assertFalse(
            self.book.consume(msg(t="2027-01-04T15:05:01.123456788Z", i=25), NOW)
        )
        self.assertFalse(self.book.consume(msg(i=16), NOW))

    def test_tape_specific_eligibility_and_stale_or_wrong_exchange(self):
        for flags in ([" "], [" ", "F"], ["E"]):
            self.assertIsNotNone(stream.eligible(msg(c=flags), PACKET, NOW))
        self.assertIsNotNone(stream.eligible(msg(z="C", c=["@", "B"]), PACKET, NOW))
        for flags in (
            ["B"],
            ["I"],
            [" ", "I"],
            ["T"],
            ["@"],
            ["G"],
            ["Z"],
            ["4"],
            ["M"],
            ["9"],
            ["?"],
            [],
            None,
            [" F"],
        ):
            self.assertIsNone(stream.eligible(msg(c=flags), PACKET, NOW))
        for bad in (
            msg(x="N"),
            msg(z="O"),
            msg(c=["U"]),
            msg(s=-1),
            msg(p=True),
            msg(p=float("inf")),
            msg(p=0),
            msg(i=False),
            msg(S="ABC"),
            msg(T="q"),
        ):
            self.assertFalse(self.book.consume(bad, NOW))
        self.assertFalse(self.book.consume(TICK, NOW - 1))
        self.assertFalse(self.book.consume(TICK, NOW + 4))
        self.assertIsNotNone(stream.eligible(msg(x="N"), dict(PACKET, feed="sip"), NOW))

    def test_pending_keeps_same_source_close_and_loses_to_confirmation(self):
        self.book.consume(TICK, NOW)
        self.book.replace(dict(PACKET, at=NOW + 1), REFS, NOW + 1)
        q = self.book.render(NOW + 1)["quotes"]["SPY"]
        self.assertTrue(q["ws"])
        self.assertEqual(
            (q["close"], q["previous"], q["base"]), (102.55, 99, "2026-12-31")
        )
        self.assertEqual(BASE["close"], 101)
        packet = dict(
            PACKET, at=NOW + 2, quotes={"SPY": dict(BASE, close=103, ts=NOW + 1)}
        )
        self.book.replace(packet, {"SPY": (NS + 1_000_000_000, "V", 20)}, NOW + 2)
        q = self.book.render(NOW + 2)["quotes"]["SPY"]
        self.assertNotIn("ws", q)
        self.assertEqual(q["close"], 103)

    def test_previous_session_snapshot_never_contributes_stale_previous(self):
        packet = dict(
            PACKET, quotes={"SPY": dict(BASE, time="2026-12-31 15:59:58 美东")}
        )
        self.book.replace(packet, REFS, NOW)
        self.book.consume(TICK, NOW)
        self.assertNotIn("previous", self.book.render(NOW)["quotes"]["SPY"])
        self.assertNotIn("ws", self.book.render(NOW + 7)["quotes"]["SPY"])

    def test_correction_is_not_a_print_and_cancels_cannot_resurrect(self):
        self.book.consume(TICK, NOW)
        self.book.consume({"T": "c", "S": "SPY", "x": "V", "oi": 15, "cp": 999}, NOW)
        self.assertEqual(self.book.render(NOW)["quotes"]["SPY"]["close"], 101)
        self.assertFalse(
            self.book.consume(msg(t="2027-01-04T15:05:01.123456790Z"), NOW)
        )
        self.book.consume({"T": "x", "S": "SPY", "x": "V", "i": 14, "a": "C"}, NOW)
        self.book.replace(dict(PACKET, at=NOW + 1), REFS, NOW + 1)
        self.assertNotIn("SPY", self.book.render(NOW + 1)["quotes"])
        self.book.replace(dict(PACKET, at=NOW + 2), {"SPY": (NS + 5, "V", 16)}, NOW + 2)
        self.assertIn("SPY", self.book.render(NOW + 2)["quotes"])

    def test_source_change_clears_pending_and_subscription(self):
        self.book.consume(TICK, NOW)
        self.book.replace(dict(PACKET, feed="sip"), REFS, NOW)
        self.assertFalse(self.book.pending)
        self.assertFalse(self.book.subscribed)
        self.assertFalse(self.book.active(NOW + 12))


class StreamTests(unittest.TestCase):
    def setUp(self):
        self.epoch = patch.object(stream.time, "time", return_value=NOW)
        self.epoch.start()
        self.addCleanup(self.epoch.stop)
        self.demand = live._Demand()
        self.demand.set({"id": "m1", "symbols": ["SPY"]})
        self.engine = Mock()
        self.engine.alpaca.return_value = ("test-id", "test-placeholder")
        self.relay = stream.Stream(self.engine, self.demand)
        self.relay.snapshot(PACKET, REFS)
        self.ws = Mock()
        self.ws.request = SimpleNamespace(headers={"Host": stream.HOST}, path="/v2/iex")

    def test_closed_prepost_unknown_or_expired_never_open_socket(self):
        for state in ("pre", "post", "unknown", "closed"):
            self.relay.snapshot(dict(PACKET, state=state), REFS)
            self.assertIsNone(self.relay._wanted()[0])
        self.relay.snapshot(PACKET, REFS)
        self.assertEqual(self.relay._wanted(), ("iex", {"SPY"}))
        self.demand.expires = 0
        self.assertIsNone(self.relay._wanted()[0])

    def test_authoritative_snapshot_and_stream_share_trade_ids_and_previous(self):
        client = Mock(headers={})
        feed = live.SpotFeed(self.engine, client)
        days = [
            {"date": day, "open": "09:30", "close": "16:00"}
            for day in ("2026-12-31", "2027-01-04", "2027-01-05")
        ]
        previous = {"t": "2026-12-31T05:00:00Z", "c": 99}
        trade = msg(t="2027-01-04T15:05:00.123456789Z", i=14, p=101)

        def response(body, status=200):
            r = Mock(status_code=status)
            r.json.return_value = body
            return r

        client.get.side_effect = [
            response(days),
            response(
                {"message": "subscription does not permit querying recent SIP data"},
                403,
            ),
            response({"SPY": {"latestTrade": trade, "prevDailyBar": previous}}),
        ]
        packet, _ = feed.poll("m1", ("SPY",))
        self.assertEqual(feed.refs, REFS)
        self.relay.snapshot(packet, feed.refs)
        self.relay.book.subscribed.add("SPY")
        self.assertTrue(self.relay.book.consume(TICK, NOW))
        self.relay._push()
        latest = self.engine.emit_calendar.call_args.args[1]
        self.assertEqual(
            (latest["feed"], latest["quotes"]["SPY"]["previous"]), ("iex", 99)
        )
        self.assertTrue(latest["quotes"]["SPY"]["ws"])
        self.assertEqual(feed.packet["quotes"]["SPY"]["close"], 101)
        self.engine.store.assert_not_called()

    def test_merge_batch_and_cancel_lease(self):
        self.ws.recv.side_effect = [
            json.dumps(
                [
                    ack(["SPY"]),
                    TICK,
                    msg(i=16, p=103, t="2027-01-04T15:05:01.123456790Z"),
                ]
            )
        ]
        with self.assertRaises(StopIteration):
            self.relay._listen(self.ws, "iex")
        self.assertEqual(self.engine.emit_calendar.call_count, 2)
        channel, packet = self.engine.emit_calendar.call_args.args
        self.assertEqual((channel, packet["streamCount"]), ("stn:stock-quote", 1))
        self.assertEqual(packet["quotes"]["SPY"]["close"], 103)
        self.demand.set({"id": "m1", "symbols": []})
        self.relay._push()
        self.assertEqual(self.engine.emit_calendar.call_count, 2)

    def test_symbol_cap_selected_first_unsubscribe_before_subscribe(self):
        symbols = ["SPY"] + ["ABC" + str(i) for i in range(40)]
        self.demand.set({"id": "m1", "symbols": symbols})

        def batches():
            yield json.dumps([ack(symbols[:30])])
            self.demand.set({"id": "m2", "symbols": ["QQQ", *symbols]})
            self.relay.snapshot(dict(PACKET, id="m2"), REFS)
            yield json.dumps([])
            yield json.dumps([ack(symbols[:29])])
            yield json.dumps([ack(["QQQ", *symbols[:29]])])

        self.ws.recv.side_effect = batches()
        with self.assertRaises(StopIteration):
            self.relay._listen(self.ws, "iex")
        actions = [json.loads(c.args[0]) for c in self.ws.send.call_args_list]
        self.assertEqual(set(actions[0]["trades"]), set(symbols[:30]))
        self.assertEqual(actions[1], {"action": "unsubscribe", "trades": [symbols[29]]})
        self.assertEqual(actions[2], {"action": "subscribe", "trades": ["QQQ"]})

    def test_no_secret_on_redirect_or_foreign_host(self):
        self.ws.request.headers = {"Host": "example.invalid"}
        with self.assertRaises(stream._Retry):
            stream.authenticate(self.ws, self.engine, "iex")
        self.ws.send.assert_not_called()
        self.engine.alpaca.assert_not_called()

    def test_missing_correction_ack_falls_back_to_snapshot(self):
        self.ws.recv.return_value = json.dumps([dict(ack(["SPY"]), corrections=[])])
        with self.assertRaises(stream._Retry):
            self.relay._listen(self.ws, "iex")
        self.assertFalse(self.relay.book.subscribed)

    def test_disconnected_stream_withdraws_push_and_backs_off(self):
        self.ws.recv.side_effect = [
            json.dumps([{"T": "success", "msg": "connected"}]),
            json.dumps([{"T": "success", "msg": "authenticated"}]),
            json.dumps([ack(["SPY"]), TICK]),
            json.dumps([{"T": "error", "code": 406}]),
        ]
        with (
            patch("websockets.sync.client.connect") as connect,
            patch.object(stream.time, "sleep", side_effect=StopIteration) as sleep,
        ):
            connect.return_value.__enter__.return_value = self.ws
            with self.assertRaises(StopIteration):
                self.relay._run()
            sleep.assert_called_once_with(300)
            self.assertEqual(
                connect.call_args.args[0], "wss://stream.data.alpaca.markets/v2/iex"
            )
        self.assertNotIn(
            "test-placeholder", str(self.engine.emit_calendar.call_args_list)
        )
        self.assertEqual(
            self.engine.emit_calendar.call_args.args[1]["quotes"]["SPY"], BASE
        )
        self.assertFalse(self.relay.book.pending)
        self.assertFalse(self.relay.book.subscribed)
