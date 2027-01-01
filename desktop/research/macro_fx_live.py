"""Indicative broker quotes and an independent six-rate dollar reconstruction.

The host owns subscription demand, reconnects and the point-in-time archive.
Only source quote times enter observations. No implicit daily-rate fallback.
"""

from __future__ import annotations

import datetime as dt
from email.utils import parsedate_to_datetime
import json
import math
import time
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
API = "https://biquote.io/api/latest"
HUB = "wss://biquote.io/hubs/tick"
DOCS = "https://biquote.io/docs/"
PROVIDER = "arwenprime.com"
MAX_BYTES = 65536
MAX_AGE = 90
MAX_SKEW = 45
MAX_CLOSED_AGE = 5 * 86400

# Use the same orientation and weights as the daily series in macro_assets.
PAIRS = dict(
    EURUSD="DEXUSEU",
    USDJPY="DEXJPUS",
    GBPUSD="DEXUSUK",
    USDCAD="DEXCAUS",
    USDSEK="DEXSDUS",
    USDCHF="DEXSZUS",
)
DIRECT = {
    "BTCUSD": (
        "BTCUSD",
        "CRYPTO",
        "比特币 CFD",
        "比特币兑美元合约指示中间价，与交易所现货成交价可能有差异。",
    ),
    "ETHUSD": (
        "ETHUSD",
        "CRYPTO",
        "以太币 CFD",
        "以太币兑美元合约指示中间价，与交易所现货成交价可能有差异。",
    ),
    "XAUUSD": ("XAU", "OTC", "黄金场外 CFD", "黄金兑美元场外指示中间价，每金衡盎司美元。"),
    "DXY": (
        "DXY",
        "INDEX",
        "美元指数 CFD",
        "经纪商美元指数指示中间价，与 ICE 官方指数可能有差异。",
    ),
    "USOIL": (
        "DCOILWTICO",
        "OTC",
        "WTI 原油 CFD",
        "WTI 场外指示中间价，与 EIA 库欣现货或 NYMEX 期货口径不同。",
    ),
}
SYMBOLS = (*DIRECT, *PAIRS)


class RateLimited(ValueError):
    def __init__(self, header):
        super().__init__("biquote rate limit")
        try:
            delay = int(header)
        except (ValueError, TypeError):
            try:
                delay = math.ceil(parsedate_to_datetime(header).timestamp() - time.time())
            except (ValueError, TypeError, OverflowError, AttributeError):
                delay = 60
        self.retry_after = delay if delay > 0 else 60


def is_live(item, now=None):
    """Fail closed as the quote ages, including while a stream is interrupted."""
    if now is None:
        now = time.time()
    if not isinstance(item, dict) or item.get("state") != "open":
        return False
    last = item.get("observed")
    first = item.get("oldestObserved", last)
    return (
        type(first) is int
        and type(last) is int
        and now - MAX_AGE <= first <= last <= now
        and last - first <= MAX_SKEW
    )


def _quote(symbol, row, now, *, pushed=False):
    if (
        not isinstance(row, dict)
        or row.get("symbol") != symbol
        or row.get("source") != PROVIDER
    ):
        return None
    expected = "FOREX" if symbol in PAIRS else DIRECT[symbol][1]
    if row.get("exchange") != expected:
        return None
    bid, ask = row.get("bid"), row.get("ask")
    if (
        type(bid) not in (int, float)
        or type(ask) not in (int, float)
        or not 1e-6 <= bid <= ask < 1e9
    ):
        return None
    try:
        stamp = dt.datetime.fromisoformat(row["timestamp"])
        if stamp.utcoffset() != dt.timedelta(0):
            return None
        observed = int(stamp.timestamp())
        if not 0 <= now - stamp.timestamp() <= MAX_CLOSED_AGE:
            return None
        if row.get("lastQuoteAt") and dt.datetime.fromisoformat(row["lastQuoteAt"]) != stamp:
            return None
    except (KeyError, ValueError, TypeError, OverflowError, OSError):
        return None
    # After subscription seeding the hub sends only changed quotes. These
    # messages normally carry a UTC timestamp but no REST freshness metadata.
    state = row.get("marketState", "open" if pushed else None)
    age = row.get("quoteAgeSeconds", now - observed if pushed else None)
    stale = row.get("stale", False if pushed else None)
    if (
        state == "open"
        and stale is False
        and type(age) in (int, float)
        and 0 <= age <= MAX_AGE
        and now - observed <= MAX_AGE
        and abs(now - observed - age) <= 12
    ):
        state = "open"
    elif state != "closed":
        state = "stale"
    item = dict(observed=observed, bid=bid, ask=ask, state=state)
    if symbol in PAIRS:
        return item
    _, _, title, note = DIRECT[symbol]
    return dict(
        item,
        date=str(stamp.astimezone(ET).date()),
        value=round((bid + ask) / 2, 10),
        symbol=symbol,
        source=f"biquote · Arwen Prime · {title}",
        provider=PROVIDER,
        url=DOCS,
        note=note,
    )


def _basket(components, now):
    from macro_assets import DOLLAR, dxy

    if not all(components.get(key) for key in PAIRS):
        return None
    stamps = [components[s]["observed"] for s in PAIRS]
    first, last = min(stamps), max(stamps)
    day = dt.datetime.fromtimestamp(last, ET).date()
    if last - first > MAX_SKEW or dt.datetime.fromtimestamp(first, ET).date() != day:
        return None
    mid, lower, upper = {}, {}, {}
    for symbol, code in PAIRS.items():
        leg = components[symbol]
        a, b = leg["bid"], leg["ask"]
        mid[code] = (a + b) / 2
        lower[code], upper[code] = (a, b) if DOLLAR[code] > 0 else (b, a)
    states = {components[s]["state"] for s in PAIRS}
    if states == {"closed"}:
        state = "closed"
    elif states == {"open"} and 0 <= now - first <= MAX_AGE:
        state = "open"
    else:
        state = "stale"
    return dict(
        date=str(day),
        observed=last,
        oldestObserved=first,
        value=dxy(mid),
        bid=dxy(lower),
        ask=dxy(upper),
        symbol="DXY6",
        provider=PROVIDER,
        state=state,
        source="biquote · Arwen Prime · 六币估算",
        url=DOCS,
        note="按 ICE 六币权重和经纪商外汇中间价重建，买卖边界仅为估算。",
        components={s: dict(components[s]) for s in PAIRS},
    )


def _unique_fields(pairs):
    out = {}
    for key, val in pairs:
        if key in out:
            raise ValueError("ambiguous biquote field")
        out[key] = val
    return out


def parse(rows, now):
    """Partial batches are valid. A synthetic basket always needs all six legs."""
    if not isinstance(rows, dict):
        raise ValueError("invalid biquote batch")
    items, legs = {}, {}
    for symbol in SYMBOLS:
        quote = _quote(symbol, rows.get(symbol), now)
        if not quote:
            continue
        if symbol in PAIRS:
            legs[symbol] = quote
        else:
            items[DIRECT[symbol][0]] = quote
    six = _basket(legs, now)
    if six:
        items["DXY6"] = six
    if not items:
        raise ValueError("no verified biquote market")
    return items


def fetch(session):
    """One batched snapshot. Never poll individual instruments or follow redirects."""
    deadline = time.monotonic() + 12
    with session.get(
        API, params={"symbols": SYMBOLS}, stream=True, timeout=(4, 6), allow_redirects=False
    ) as response:
        if response.status_code == 429:
            raise RateLimited(response.headers.get("Retry-After"))
        typ = response.headers.get("Content-Type", "").split(";")[0].strip().lower()
        if response.status_code != 200 or typ != "application/json":
            raise ValueError("invalid biquote response")
        if not 0 <= int(response.headers.get("Content-Length", 0)) <= MAX_BYTES:
            raise ValueError("invalid biquote length")
        buf = bytearray()
        for block in response.iter_content(8192):
            if len(buf) + len(block) > MAX_BYTES or time.monotonic() > deadline:
                raise ValueError("biquote snapshot exceeds limits")
            buf.extend(block)
    return parse(json.loads(buf, object_pairs_hook=_unique_fields), time.time())


# SignalR's JSON hub protocol terminates records with the ASCII record separator.
RS = "\x1e"


def _send(ws, data):
    ws.send(json.dumps(data, separators=(",", ":")) + RS)


def _messages(ws):
    try:
        frame = ws.recv(timeout=0.5)
    except TimeoutError:
        return []
    if (
        not isinstance(frame, str)
        or len(frame) > MAX_BYTES
        or not frame.endswith(RS)
        or frame.count(RS) > 128
    ):
        raise ValueError("invalid biquote SignalR frame")
    messages = [
        json.loads(part, object_pairs_hook=_unique_fields) for part in frame[:-1].split(RS)
    ]
    if not all(isinstance(m, dict) for m in messages):
        raise ValueError("invalid SignalR message")
    return messages


class _Quotes:
    def __init__(self, initial):
        self.last = {}
        for symbol, (key, *_) in DIRECT.items():
            if isinstance(initial.get(key), dict):
                self.last[symbol] = initial[key]
        self.legs = dict((initial.get("DXY6") or {}).get("components", {}))

    def update(self, tick, now, *, seeded=False):
        symbol = tick.get("symbol")
        if symbol not in SYMBOLS:
            return {}
        quote = _quote(symbol, tick, now, pushed=not seeded)
        if not quote:
            return {}
        cache = self.legs if symbol in PAIRS else self.last
        old = cache.get(symbol)
        if old:
            if quote["observed"] < old["observed"]:
                return {}
            if quote["observed"] == old["observed"]:
                # Timesteps have one-second resolution. Preserve multiple changed
                # prices within a second but never reopen a known closed quote.
                if old["state"] != "open" and quote["state"] == "open":
                    return {}
                if all(quote[key] == old[key] for key in ("bid", "ask", "state")):
                    return {}
        if not seeded and quote["state"] == "stale":
            return {}
        cache[symbol] = quote
        if symbol in PAIRS:
            six = _basket(self.legs, now)
            return {"DXY6": six} if six else {}
        return {DIRECT[symbol][0]: quote}


def _listen(ws, initial, on_tick, active, *, on_seed=None):
    book = _Quotes(initial)
    _send(ws, {"protocol": "json", "version": 1})
    handshake = ready = False
    pending, states = {}, {}
    start = received = sent = time.monotonic()
    while active():
        now = time.monotonic()
        if (not ready and now - start > 8) or now - received > 35:
            raise TimeoutError("biquote SignalR timeout")
        if ready and now - sent >= 10:
            _send(ws, {"type": 6})
            sent = now
        for message in _messages(ws):
            if not active():
                return
            received = time.monotonic()
            if not handshake:
                if message != {}:
                    raise ValueError("SignalR handshake rejected")
                handshake = True
                _send(
                    ws,
                    {
                        "type": 1,
                        "target": "Subscribe",
                        "invocationId": "1",
                        "arguments": [list(SYMBOLS)],
                    },
                )
                continue
            kind = message.get("type")
            if kind == 6:
                continue
            if kind == 7 or "error" in message:
                raise ValueError("SignalR connection ended")
            if kind == 3 and message.get("invocationId") == "1" and not ready:
                # The server sends cached quotes BEFORE the subscription states
                # and completion. A closed-market seed must never appear live.
                changes = {}
                for symbol, tick in pending.items():
                    status = states.get(symbol)
                    if not status or status.get("seeded") is not True:
                        continue
                    state = status.get("state")
                    seeded = dict(
                        tick,
                        marketState=state,
                        stale=state != "open",
                        quoteAgeSeconds=status.get("quoteAgeSeconds"),
                    )
                    changes.update(book.update(seeded, time.time(), seeded=True))
                ready = True
                pending.clear()
                states.clear()
                if changes:
                    # Hub subscription replays are snapshots, even if received
                    # over a WebSocket. Only later ReceiveTick events are pushes.
                    (on_seed if on_seed is not None else on_tick)(changes)
                continue
            if kind != 1:
                continue
            args = message.get("arguments")
            if not isinstance(args, list) or len(args) != 1:
                continue
            arg = args[0]
            if message.get("target") == "ReceiveSubscriptionState" and isinstance(arg, list):
                if not ready:
                    for info in arg:
                        if isinstance(info, dict) and info.get("symbol") in SYMBOLS:
                            states[info["symbol"]] = info
            elif message.get("target") == "ReceiveTick" and isinstance(arg, dict):
                if arg.get("symbol") not in SYMBOLS:
                    continue
                if not ready:
                    pending[arg["symbol"]] = arg
                else:
                    updates = book.update(arg, time.time())
                    if updates:
                        on_tick(updates)


def stream(initial, on_tick, active, *, on_seed=None):
    """One bounded direct WebSocket subscription. The caller owns reconnect policy."""
    if not active():
        return
    from websockets.exceptions import InvalidStatus
    from websockets.sync.client import connect

    try:
        with connect(
            HUB,
            open_timeout=8,
            close_timeout=1,
            ping_interval=12,
            ping_timeout=8,
            max_size=MAX_BYTES,
            max_queue=8,
        ) as ws:
            if active():
                _listen(ws, initial, on_tick, active, on_seed=on_seed)
    except InvalidStatus as exc:
        if exc.response.status_code == 429:
            raise RateLimited(exc.response.headers.get("Retry-After")) from exc
        raise
