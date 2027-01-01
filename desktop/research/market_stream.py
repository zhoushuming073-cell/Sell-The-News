"""Foreground stock trade acceleration. REST owns session, feed, prior close and recovery."""

import datetime as dt
import json
import re
import threading
import time
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")
HOST = "stream.data.alpaca.markets"
LIMIT = 30
FLUSH = 0.15
# Alpaca Market Data FAQ, trade conditions. Keep only unconditional green
# open/close updates on BOTH minute and daily bars. Unknown combinations wait for REST.
GREEN = {"A": " EFKLOX56", "B": " EFKLOX56", "C": "@ABDFKLOXY56"}
RFC3339 = re.compile(
    r"(\d{4}-\d\d-\d\d[Tt]\d\d:\d\d:\d\d)(?:\.(\d{1,9}))?([Zz]|[+-]\d\d:\d\d)",
    re.ASCII,
)


def nanoseconds(raw):
    """Retain all nine decimals. A float or datetime alone loses ordering within a µs."""
    match = RFC3339.fullmatch(raw) if isinstance(raw, str) else None
    if not match:
        raise ValueError
    stamp, fraction, zone = match.groups()
    if zone == "-00:00" or (
        len(zone) > 1 and (int(zone[1:3]) > 23 or int(zone[4:]) > 59)
    ):
        raise ValueError
    whole = dt.datetime.fromisoformat(stamp + zone.upper())
    return int(whole.timestamp()) * 1_000_000_000 + int((fraction or "").ljust(9, "0"))


def reference(trade):
    """Return an internal exact timestamp and exchange-local trade identity."""
    try:
        exchange, number = trade["x"], trade["i"]
        if (
            not isinstance(exchange, str)
            or len(exchange) != 1
            or type(number) is not int
            or number < 0
        ):
            return None
        return nanoseconds(trade["t"]), exchange, number
    except (TypeError, KeyError, ValueError, OverflowError, OSError):
        return None


def eligible(trade, packet, now):
    """Strict subset of eligible regular session prints, never quote or bar messages."""
    flags = trade.get("c")
    tape = trade.get("z")
    if (
        not isinstance(tape, str)
        or tape not in GREEN
        or not isinstance(flags, list)
        or not flags
    ):
        return None
    if any(
        not isinstance(f, str) or len(f) != 1 or f not in GREEN[tape] for f in flags
    ):
        return None
    if packet["feed"] == "iex" and trade.get("x") != "V":
        return None
    if any(
        type(v) not in (int, float) or not 0 < v < 1e18
        for v in (trade.get("p"), trade.get("s"))
    ):
        return None
    ref = reference(trade)
    if not ref:
        return None
    ts = ref[0] / 1e9
    if not packet["start"] <= ts < packet["end"] or not -0.25 <= now - ts <= 3:
        return None
    return ref


class TradeBook:
    """Hold only the latest qualifying print per symbol between authoritative snapshots."""

    def __init__(self):
        self.base = {}
        self.refs = {}
        self.pending = {}
        self.invalid = {}
        self.high = {}
        self.subscribed = set()

    def active(self, now):
        p = self.base
        return (
            p.get("state") == "open"
            and p.get("feed") in ("sip", "iex")
            and not p.get("error")
            and p["start"] <= now < p["end"]
            and 0 <= now - p["at"] < 10
        )

    def replace(self, packet, refs, now):
        old = self.base
        self.base = packet
        self.refs = {s: refs[s] for s in packet["quotes"] if refs.get(s)}
        if (
            not self.active(now)
            or packet.get("start") != old.get("start")
            or packet.get("feed") != old.get("feed")
        ):
            self.subscribed.clear()
            self.invalid.clear()
            self.high.clear()
            self.pending.clear()
        # A slow HTTPS request may have started before a newer push. Keep it for at
        # most two cycles, then always yield to the provider's latest eligible trade.
        for symbol, (ref, _) in list(self.pending.items()):
            baseline = self.refs.get(symbol)
            if not baseline or baseline[0] >= ref[0] or now - ref[0] / 1e9 >= 6:
                del self.pending[symbol]
        self.high = {
            s: max(self.high.get(s, 0), ref[0]) for s, ref in self.refs.items()
        }

    def consume(self, msg, now):
        kind = msg.get("T")
        s = msg.get("S")
        if (
            not self.active(now)
            or not isinstance(s, str)
            or s not in self.subscribed
            or s not in self.refs
        ):
            return False
        if kind in ("c", "x"):
            # Never synthesize a price from a correction (cp). Wait for same-feed REST
            # to confirm a replacement. Don't resurrect the invalidated print in a race.
            x = msg.get("x")
            i = msg.get("oi" if kind == "c" else "i")
            pending = self.pending.get(s)
            if not isinstance(x, str) or type(i) is not int:
                self.pending.pop(s, None)
                x, i = self.refs[s][1:]
            self.invalid[s, x, i] = None
            if len(self.invalid) > 256:
                self.invalid.pop(next(iter(self.invalid)))
            if pending and pending[0][1:] == (x, i):
                del self.pending[s]
            return True
        if kind != "t":
            return False
        ref = eligible(msg, self.base, now)
        if not ref or ref[0] <= self.high.get(s, 0) or (s, *ref[1:]) in self.invalid:
            return False
        self.pending[s] = (ref, msg["p"])
        self.high[s] = ref[0]
        return True

    def render(self, now, *, push=False):
        if not self.active(now):
            return self.base
        quotes = {}
        for s, q in self.base["quotes"].items():
            ref = self.refs.get(s)
            tick = self.pending.get(s)
            if tick and s in self.subscribed and now - tick[0][0] / 1e9 < 6:
                ns = tick[0][0]
                stamp = dt.datetime.fromtimestamp(ns // 1_000_000_000, NY).strftime(
                    "%Y-%m-%d %H:%M:%S 美东"
                )
                # A first trade of the day can arrive while REST still describes yesterday.
                seed = q if stamp[:10] == q["time"][:10] else {}
                quotes[s] = dict(seed, ws=True, close=tick[1], time=stamp, ts=ns / 1e9)
            elif not ref or (s, *ref[1:]) not in self.invalid:
                quotes[s] = q
        return dict(
            self.base,
            quotes=quotes,
            streamCount=len(self.subscribed),
            at=now if push else self.base["at"],
        )


class _Retry(Exception):
    def __init__(self, code=0):
        self.pause = 300 if code in (401, 402, 403, 405, 406, 409, 410, 429) else 0


def receive(ws, timeout):
    batch = json.loads(ws.recv(timeout=timeout))
    if not isinstance(batch, list) or any(not isinstance(msg, dict) for msg in batch):
        raise _Retry()
    for msg in batch:
        if msg.get("T") == "error":
            raise _Retry(msg.get("code"))
    return batch


def authenticate(ws, engine, feed):
    # The client may follow redirects during its upgrade. Never send credentials
    # to a different origin or path, or put them in query strings and diagnostics.
    if ws.request.headers["Host"] != HOST or ws.request.path != "/v2/" + feed:
        raise _Retry(401)
    hello = receive(ws, 4)
    if not hello or hello[0].get("msg") != "connected":
        raise _Retry()
    key, secret = engine.alpaca()
    ws.send(json.dumps({"action": "auth", "key": key, "secret": secret}))
    auth = receive(ws, 4)
    if not auth or auth[0].get("msg") != "authenticated":
        raise _Retry(401)


class Stream:
    """The condition serializes snapshot and stream publication for a single window."""

    def __init__(self, engine, demand):
        self.engine = engine
        self.demand = demand
        self.lock = demand.condition
        self.book = TradeBook()

    def start(self):
        threading.Thread(target=self._run, daemon=True, name="equity-prints").start()

    def _current(self):
        return (
            self.book.base.get("id") == self.demand.id
            and self.demand.symbols
            and time.monotonic() < self.demand.expires
        )

    def _wanted(self):
        if self._current() and self.book.active(time.time()):
            return self.book.base["feed"], set(self.demand.symbols[:LIMIT])
        return None, set()

    def snapshot(self, packet, refs):
        with self.lock:
            if packet["id"] != self.demand.id or not self.demand.symbols:
                return
            now = time.time()
            self.book.replace(packet, refs, now)
            self.lock.notify_all()
            if self._current():
                self.engine.emit_calendar("stn:stock-quote", self.book.render(now))

    def _push(self):
        now = time.time()
        if self._current() and self.book.active(now):
            self.engine.emit_calendar(
                "stn:stock-quote", self.book.render(now, push=True)
            )

    def _listen(self, ws, feed):
        confirmed = set()
        expected = None
        deadline = sent = idle = 0
        dirty = False
        while True:
            mono = time.monotonic()
            with self.lock:
                active, wanted = self._wanted()
                if active == feed:
                    self.book.subscribed = confirmed & wanted
                if dirty and active == feed and mono - sent >= FLUSH:
                    self._push()
                    sent, dirty = mono, False
            if active != feed:
                # A scroll changes the token; allow a brief cancel + renew pair on one socket.
                if active or (idle and mono - idle > 0.45):
                    return
                idle = idle or mono
                time.sleep(0.05)
                continue
            idle = 0
            if expected is not None and mono > deadline:
                raise _Retry()
            if expected is None and wanted != confirmed:
                # Drop first to avoid briefly exceeding the plan's symbol cap.
                drop = confirmed - wanted
                action = "unsubscribe" if drop else "subscribe"
                expected = confirmed - drop if drop else wanted
                ws.send(
                    json.dumps(
                        {
                            "action": action,
                            "trades": sorted(drop or (wanted - confirmed)),
                        }
                    )
                )
                deadline = mono + 5
            try:
                batch = receive(ws, FLUSH)
            except TimeoutError:
                continue
            with self.lock:
                now = time.time()
                active, wanted = self._wanted()
                for msg in batch:
                    if msg.get("T") == "subscription":
                        confirmed = set(msg.get("trades", []))
                        if confirmed != expected or any(
                            not confirmed.issubset(msg.get(field, []))
                            for field in ("corrections", "cancelErrors")
                        ):
                            raise _Retry(405)
                        expected = None
                        self.book.subscribed = (
                            confirmed & wanted if active == feed else set()
                        )
                        dirty = True
                    elif active == feed and msg.get("S") in wanted:
                        dirty = self.book.consume(msg, now) or dirty

    def _run(self):
        from websockets.sync.client import connect

        backoff = 3
        while True:
            with self.lock:
                self.lock.wait_for(lambda: bool(self._wanted()[0]))
                feed, _ = self._wanted()
            if not feed:
                continue
            started = time.monotonic()
            pause = 0
            try:
                with connect(
                    "wss://" + HOST + "/v2/" + feed,
                    open_timeout=6,
                    close_timeout=1,
                    ping_interval=15,
                    ping_timeout=8,
                    max_queue=16,
                    max_size=2**20,
                ) as ws:
                    with self.lock:
                        if self._wanted()[0] != feed:
                            continue
                    authenticate(ws, self.engine, feed)
                    self._listen(ws, feed)
                backoff = 3
            except Exception as exc:  # noqa: BLE001 - keep server/credential errors outside IPC
                if time.monotonic() - started > 60:
                    backoff = 3
                status = getattr(getattr(exc, "response", None), "status_code", 0)
                pause = max(
                    backoff,
                    exc.pause if isinstance(exc, _Retry) else _Retry(status).pause,
                )
                backoff = min(backoff * 2, 60)
            finally:
                with self.lock:
                    if self.book.subscribed or self.book.pending:
                        self.book.subscribed.clear()
                        self.book.pending.clear()
                        self._push()
            if pause:
                time.sleep(pause)
