"""Viewport-scoped public market streams. No ticks enter the macro backtest."""

from __future__ import annotations

import datetime as dt
import threading
import time

import macro_assets as assets
import macro_fx_live as broker
import macro_signals as signals


class Stream:
    """Coalesce UI events without queuing historical frames after sleep."""

    def __init__(self):
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.spot_wake = threading.Event()
        self.view_wake = threading.Event()
        self.until = 0.0
        self.dirty = False
        self.status = "connecting"
        self.quotes = {}
        # The provider has no sequence numbers. Keep the last source clock
        # separately from the currently visible subset across reconnects.
        self.latest = {}
        self.transport = {}
        self.retry_at = 0
        self.sent_at = 0

    def subscribe(self):
        with self.lock:
            now = time.monotonic()
            if now >= self.until:
                self.spot_wake.set()
            self.until = now + 65
            self.dirty = True
        self.wake.set()
        self.view_wake.set()

    def active(self):
        return time.monotonic() < self.until

    @staticmethod
    def _valid_clock(item, previous, now, *, basket=False):
        observed = item.get("observed")
        if type(observed) is not int or not 0 < observed <= now:
            return False
        if not previous or previous["observed"] > now:
            return True
        if observed != previous["observed"]:
            return observed > previous["observed"]
        # Seconds are coarse: different prices in one second are valid, but a
        # cached duplicate cannot reopen a closed market.
        # A lagging leg can catch up without advancing the basket maximum.
        # Its own clock and market transition are checked below.
        return basket or previous["state"] == "open" or item["state"] != "open"

    def _accept(self, code, item, now):
        previous = self.latest.get(code)
        basket = code == "DXY6" and bool(item.get("components"))
        if not self._valid_clock(item, previous, now, basket=basket):
            return False
        # A newer basket timestamp does not imply every leg moved forward.
        if basket:
            legs = (previous or {}).get("components", {})
            for symbol, leg in item["components"].items():
                if not self._valid_clock(leg, legs.get(symbol), item["observed"]):
                    return False
        self.latest[code] = item
        return True

    def update(self, status, items=None, retry_at=0):
        with self.lock:
            now = time.time()
            if status != "stream":
                self.transport.clear()
            if status == "snapshot":
                # Only a verified new snapshot can restore visible observations.
                self.quotes.clear()
            accepted = False
            for code, item in (items or {}).items():
                if self._accept(code, item, now):
                    self.quotes[code] = item
                    self.transport[code] = status
                    accepted = True
            if status == "stream" and not accepted:
                return
            self.status, self.retry_at = status, retry_at
            self.dirty = True

    def frame(self, now):
        with self.lock:
            if not self.active() or (not self.dirty and 0 <= now - self.sent_at < 10):
                return None
            self.dirty = False
            self.sent_at = now
            out = {}
            for code, item in self.quotes.items():
                if item["observed"] > now or now - item["observed"] > 5 * 86400:
                    continue
                state = item["state"]
                if state == "open" and (
                    not broker.is_live(item, now)
                    or self.transport.get(code) not in ("snapshot", "stream")
                ):
                    state = "stale"
                out[code] = dict(item, state=state)
            streamed = [
                code
                for code, q in out.items()
                if self.transport.get(code) == "stream" and q["state"] == "open"
            ]
            return dict(
                at=now, status=self.status, quotes=out, streamed=streamed, retryAt=self.retry_at
            )

    def run(self):
        import requests

        failures, due = 0, 0
        with requests.Session() as session:
            while True:
                if not self.active() or time.monotonic() < due:
                    self.wake.wait(max(0.1, due - time.monotonic()) if self.active() else 60)
                    self.wake.clear()
                    continue
                began = time.monotonic()
                wait = 0
                try:
                    self.update("connecting")
                    seed = broker.fetch(session)
                    self.update("snapshot", seed)
                    broker.stream(
                        seed,
                        lambda items: self.update("stream", items),
                        self.active,
                        on_seed=lambda items: self.update("snapshot", seed | items),
                    )
                    if not self.active():
                        failures = 0
                        self.update("idle")
                        continue
                except broker.RateLimited as exc:
                    wait = exc.retry_after
                except Exception:
                    # Do not pass raw requests/stream exceptions to the renderer.
                    pass
                if time.monotonic() - began > 120:
                    failures = 0
                failures = min(6, failures + 1)
                delay = max(wait, min(180, 10 * 2 ** (failures - 1)))
                due = time.monotonic() + delay
                self.update("limited" if wait else "offline", retry_at=int(time.time() + delay))

    def _spot_step(self, e, session):
        """One independent Gold API refresh, or a single cache replay on activation."""
        with self.lock:
            activated = self.spot_wake.is_set()
            self.spot_wake.clear()
        key = "macro:last-scan:gold"
        checked, good = e.cached(key)
        interval = (30 if self.active() else 300) if good else 90
        delay = checked + interval - time.time()
        if 0 < delay <= interval:
            if not activated:
                return delay
        else:
            try:
                obj = assets.fetch(session, "gold", e)
                assets.publish(e, "gold", obj)
                e.store(key, True)
                delay = 300
            except Exception:
                e.store(key, False)
                delay = 90

        with self.lock:
            if not self.active():
                return delay
            # A lease may have opened during a background HTTP request.
            # This emission satisfies that request as well.
            self.spot_wake.clear()
            if delay == 300:
                delay = 30
        cut = str(dt.datetime.fromtimestamp(time.time(), assets.ET).date())
        quote = assets.snapshot(e, cut, True).get("gold")
        if quote and self.active():
            e.emit_calendar(
                "stn:macro-quote", dict(at=time.time(), gold=signals.gold_row(quote, cut))
            )
        return delay

    def gold(self, e):
        # Never mix Gold API spot samples with an indicative broker CFD.
        import requests

        with requests.Session() as session:
            while True:
                try:
                    delay = self._spot_step(e, session)
                except Exception:
                    delay = 60
                self.spot_wake.wait(max(0.5, delay))

    def start(self, e):
        threading.Thread(target=self.run, daemon=True).start()
        threading.Thread(target=self.gold, args=(e,), daemon=True).start()
        while True:
            if not self.active():
                self.view_wake.wait(5)
                self.view_wake.clear()
                continue
            frame = self.frame(time.time())
            if frame:
                e.emit_calendar("stn:macro-quote", frame)
            time.sleep(0.33)


_view = Stream()


def subscribe():
    _view.subscribe()


def monitor(e):
    _view.start(e)
