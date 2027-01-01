"""Offline REST and SignalR fixtures. No provider, portfolio or live keys needed."""

import datetime as dt
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "research"))
import macro_fx_live as fx

NOW = int(dt.datetime.fromisoformat("2027-01-01T01:00:00Z").timestamp())
PRICES = {
    "EURUSD": (1.05405, 1.05419),
    "USDJPY": (162.983, 162.990),
    "GBPUSD": (1.26668, 1.26673),
    "USDCAD": (1.44692, 1.44704),
    "USDSEK": (10.64377, 10.65812),
    "USDCHF": (0.87456, 0.87465),
    "XAUUSD": (3576.819, 3576.959),
    "USOIL": (80.658, 80.668),
    "DXY": (107.472, 107.487),
    "BTCUSD": (49302.84, 49307.32),
    "ETHUSD": (1596.85, 1597.55),
}


def tick(symbol, age=0, *, closed=False, **overrides):
    bid, ask = PRICES[symbol]
    exchange = {
        "XAUUSD": "OTC",
        "USOIL": "OTC",
        "DXY": "INDEX",
        "BTCUSD": "CRYPTO",
        "ETHUSD": "CRYPTO",
    }.get(symbol, "FOREX")
    stamp = dt.datetime.fromtimestamp(NOW - age, dt.UTC).isoformat().replace("+00:00", "Z")
    return (
        dict(
            symbol=symbol,
            source="arwenprime.com",
            exchange=exchange,
            timestamp=stamp,
            bid=bid,
            ask=ask,
            marketState="closed" if closed else "open",
            stale=closed,
            quoteAgeSeconds=age,
        )
        | overrides
    )


def batch():
    return {k: tick(k) for k in PRICES}


def pushed(symbol, age=0, **changes):
    raw = tick(symbol, age)
    for field in ("marketState", "quoteAgeSeconds", "stale"):
        del raw[field]
    return raw | changes


def session(data, status=200, **headers):
    mock = MagicMock()
    response = mock.get.return_value.__enter__.return_value
    response.status_code = status
    response.headers = {"Content-Type": "application/json; charset=utf-8"} | headers
    body = data if isinstance(data, bytes) else json.dumps(data).encode()
    response.iter_content.return_value = [body[:26], body[26:]]
    return mock


class SnapshotTest(unittest.TestCase):
    def test_fixed_batch_and_independent_six_leg_reconstruction(self):
        client = session(batch())
        with patch.object(fx.time, "time", return_value=NOW):
            result = fx.fetch(client)
        client.get.assert_called_once()
        args, kwargs = client.get.call_args
        self.assertEqual(args, ("https://biquote.io/api/latest",))
        self.assertEqual(set(kwargs["params"]["symbols"]), set(PRICES))
        self.assertFalse(kwargs["allow_redirects"])
        self.assertTrue(kwargs["stream"])
        self.assertEqual(set(result), {"XAU", "DXY", "DXY6", "DCOILWTICO", "BTCUSD", "ETHUSD"})
        for key, expected in (
            ("XAU", 3576.889),
            ("DXY", 107.4795),
            ("DXY6", 107.47852),
            ("DCOILWTICO", 80.663),
            ("BTCUSD", 49305.08),
            ("ETHUSD", 1597.2),
        ):
            item = result[key]
            self.assertAlmostEqual(item["value"], expected)
            self.assertEqual(item["date"], "2026-12-31")
            self.assertTrue(fx.is_live(item, NOW))
            self.assertFalse(fx.is_live(item, NOW + 91))
            self.assertLess(item["bid"], item["value"])
            self.assertGreater(item["ask"], item["value"])
            self.assertIn("Arwen Prime", item["source"])
        self.assertEqual(len(result["DXY6"]["components"]), 6)

    def test_daily_fixings_and_outdated_legs_cannot_complete_live_basket(self):
        for invalid in (
            None,
            tick("USDJPY", 46),
            tick("USDJPY", source="other"),
            tick("USDJPY", exchange="INDEX"),
        ):
            data = batch()
            data["USDJPY"] = invalid
            report = fx.parse(data, NOW)
            self.assertNotIn("DXY6", report)
            self.assertIn("DXY", report)
            self.assertIn("BTCUSD", report)
        data = batch()
        data["USDSEK"] = tick("USDSEK", age=42)
        item = fx.parse(data, NOW)["DXY6"]
        self.assertTrue(fx.is_live(item, NOW + 48))
        self.assertFalse(fx.is_live(item, NOW + 49))
        data["USDSEK"] = tick("USDSEK", closed=True)
        self.assertEqual(fx.parse(data, NOW)["DXY6"]["state"], "stale")

    def test_closed_is_never_live_even_if_received_just_now(self):
        rows = {key: tick(key, age=34000, closed=True) for key in PRICES}
        for item in fx.parse(rows, NOW).values():
            self.assertEqual(item["state"], "closed")
            self.assertFalse(fx.is_live(item, NOW))
            self.assertEqual(item["observed"], NOW - 34000)
        self.assertFalse(fx.is_live({}, NOW))

    def test_fail_closed_when_market_state_and_clock_disagree(self):
        for row in (
            tick("DXY", 91),
            tick("DXY", stale=True),
            tick("DXY", quoteAgeSeconds=66),
            tick("DXY", marketState="other"),
            pushed("DXY"),
        ):
            item = fx.parse({"DXY": row}, NOW)["DXY"]
            self.assertEqual(item["state"], "stale")
            self.assertFalse(fx.is_live(item, NOW))

    def test_malformed_clock_source_or_quote_isolated(self):
        for bad in (
            tick("DXY", -1),
            tick("DXY", age=6 * 86400),
            tick("DXY", bid=True),
            tick("DXY", bid=1e-50),
            tick("DXY", bid=120),
            tick("DXY", ask=float("NaN")),
            tick("DXY", source="other"),
            tick("DXY", exchange="OTHER"),
            tick("USDJPY"),
            tick("DXY", timestamp="2027-01-01T01:00:00"),
            tick("DXY", lastQuoteAt="2027-01-01T01:00:05Z"),
        ):
            self.assertEqual(
                set(fx.parse({"DXY": bad, "XAUUSD": tick("XAUUSD")}, NOW)), {"XAU"}
            )
            with self.assertRaises(ValueError):
                fx.parse({"DXY": bad}, NOW)

    def test_transport_limits_and_rate_limits(self):
        for client in (
            session(batch(), 302),
            session(batch(), 503),
            session(batch(), **{"Content-Type": "text/html"}),
            session(batch(), **{"Content-Length": "999999"}),
            session(json.dumps(batch()).encode() + b" " * fx.MAX_BYTES),
            session(b'{"DXY":{},"DXY":{}}'),
        ):
            with self.assertRaises(ValueError):
                fx.fetch(client)
            client.get.return_value.__exit__.assert_called_once()
        with patch.object(fx.time, "time", return_value=NOW):
            for value, delay in (
                ("130", 130),
                ("invalid", 60),
                (None, 60),
                ("Fri, 01 Jan 2027 01:03:00 GMT", 180),
            ):
                with self.assertRaises(fx.RateLimited) as caught:
                    fx.fetch(session({}, 429, **{"Retry-After": value}))
                self.assertEqual(caught.exception.retry_after, delay)


def frame(*messages):
    return "".join(json.dumps(message) + fx.RS for message in messages)


def event(t):
    return {"type": 1, "target": "ReceiveTick", "arguments": [t]}


def status(*states):
    return {"type": 1, "target": "ReceiveSubscriptionState", "arguments": [list(states)]}


ACK = {"type": 3, "invocationId": "1", "result": None}


class Socket:
    def __init__(self, *frames):
        self.frames = list(frames)
        self.sent = []

    def send(self, frame):
        self.sent.append(json.loads(frame[:-1]))

    def recv(self, timeout):
        if timeout > 0.5:
            raise AssertionError("active policy blocked")
        item = self.frames.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class StreamTest(unittest.TestCase):
    def listen(self, socket, initial=None):
        changes = []
        with patch.object(fx.time, "time", return_value=NOW):
            fx._listen(socket, initial or {}, changes.append, lambda: bool(socket.frames))
        return changes

    def test_handshake_seed_state_and_multiple_prices_per_second(self):
        ws = Socket(
            frame({}),
            frame(event(pushed("DXY", age=6)), event(pushed("BTCUSD", age=1))),
            frame(
                status(
                    dict(symbol="DXY", state="closed", quoteAgeSeconds=6, seeded=True),
                    dict(symbol="BTCUSD", state="open", quoteAgeSeconds=1, seeded=True),
                ),
                ACK,
            ),
            frame(
                {"type": 6},
                event(pushed("BTCUSD", age=1, bid=49302.73)),
                event(pushed("BTCUSD", age=1, bid=49302.73)),
                event(pushed("BTCUSD", age=2, bid=49302.82)),
                event(pushed("DXY", age=6)),
                event(pushed("DXY", age=1)),
            ),
            TimeoutError(),
        )
        changes = self.listen(ws)
        self.assertEqual(ws.sent[0], {"protocol": "json", "version": 1})
        self.assertEqual(ws.sent[1]["target"], "Subscribe")
        self.assertEqual(set(ws.sent[1]["arguments"][0]), set(PRICES))
        self.assertEqual(len(changes), 3)
        self.assertEqual(changes[0]["DXY"]["state"], "closed")
        self.assertEqual(changes[0]["BTCUSD"]["state"], "open")
        self.assertEqual(changes[1]["BTCUSD"]["bid"], 49302.73)
        self.assertEqual(changes[2]["DXY"]["state"], "open")

    def test_replayed_websocket_seed_is_not_classified_as_a_push(self):
        ws = Socket(
            frame({}),
            frame(event(pushed("BTCUSD", age=1))),
            frame(
                status(dict(symbol="BTCUSD", state="open", quoteAgeSeconds=1, seeded=True)), ACK
            ),
            frame(event(pushed("BTCUSD", age=1, bid=49302.77))),
            TimeoutError(),
        )
        initial, updates = [], []
        with patch.object(fx.time, "time", return_value=NOW):
            fx._listen(ws, {}, updates.append, lambda: bool(ws.frames), on_seed=initial.append)
        self.assertEqual(len(initial), 1)
        self.assertEqual(len(updates), 1)
        self.assertEqual(initial[0]["BTCUSD"]["observed"], NOW - 1)
        self.assertEqual(updates[0]["BTCUSD"]["observed"], NOW - 1)
        self.assertNotEqual(initial[0]["BTCUSD"]["value"], updates[0]["BTCUSD"]["value"])

    def test_no_state_no_seed_and_no_regressed_or_future_quotes(self):
        ws = Socket(
            frame({}),
            frame(event(pushed("DXY")), ACK),
            frame(
                event(pushed("DXY", age=200)),
                event(pushed("DXY", age=-3)),
                event(pushed("BTCUSD", source="unknown")),
                event({"symbol": "VIX"}),
            ),
            TimeoutError(),
        )
        self.assertEqual(self.listen(ws), [])

    def test_recomputed_basket_keeps_independent_snapshot(self):
        initial = fx.parse(batch(), NOW)
        original = initial["DXY6"]["value"]
        ws = Socket(
            frame({}),
            frame(ACK),
            frame(event(pushed("EURUSD", bid=1.05411)), event(pushed("EURUSD", bid=1.05412))),
            TimeoutError(),
        )
        changes = self.listen(ws, initial)
        self.assertEqual(len(changes), 2)
        self.assertLess(changes[0]["DXY6"]["value"], original)
        self.assertEqual(changes[0]["DXY6"]["components"]["EURUSD"]["bid"], 1.05411)
        self.assertEqual(initial["DXY6"]["components"]["EURUSD"]["bid"], 1.05405)
        self.assertNotIn("DXY", changes[0])

    def test_invalid_handshake_frame_or_server_close(self):
        for bad in (
            frame({"error": "reject"}),
            b"binary",
            "{}",
            frame("x"),
            frame({"type": 7}),
            frame({}) * 129,
            frame({"padding": "x" * fx.MAX_BYTES}),
        ):
            with self.assertRaises(ValueError):
                self.listen(Socket(bad, TimeoutError()))
        for end in ({"type": 7}, {"type": 3, "invocationId": "1", "error": "not supported"}):
            with self.assertRaises(ValueError):
                self.listen(Socket(frame({}), frame(end), TimeoutError()))

    def test_heartbeat_and_idle_reconnect_signal(self):
        ws = Socket(frame({}), frame(ACK), TimeoutError(), TimeoutError())
        with patch.object(fx.time, "monotonic", side_effect=[0, 0, 0, 1, 1, 12, 37]):
            with self.assertRaises(TimeoutError):
                self.listen(ws)
        self.assertIn({"type": 6}, ws.sent)

    def test_no_connection_when_inactive_and_graceful_stop(self):
        with patch("websockets.sync.client.connect") as connect:
            fx.stream({}, lambda item: None, lambda: False)
            connect.assert_not_called()
            active = iter([True, False])
            fx.stream({}, lambda item: None, lambda: next(active))
            connect.assert_called_once()
            connect.return_value.__exit__.assert_called_once()
            self.assertEqual(connect.call_args.args, ("wss://biquote.io/hubs/tick",))
            self.assertLessEqual(connect.call_args.kwargs["max_size"], 65536)


if __name__ == "__main__":
    unittest.main()
