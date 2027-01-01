"""Separate in-memory quotes for the active screen from the delayed SIP research cache."""

import datetime as dt
import math
import re
import threading
import time
from zoneinfo import ZoneInfo

import market_stream
import market_sync

NY = ZoneInfo("America/New_York")
META = "market:sip:status"
DATA = "market:sip:quotes"
URL = "https://data.alpaca.markets/v2/stocks/snapshots"


def local(raw):
    t = dt.datetime.fromisoformat(raw)
    if t.tzinfo is None:
        raise ValueError
    return t.astimezone(NY)


def parse(row):
    trade = row.get("latestTrade") or {}
    try:
        t = local(trade["t"])
        p = float(trade["p"])
        if p <= 0 or not math.isfinite(p):
            return
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        return
    # During pre-market dailyBar can still refer to yesterday.
    bars = []
    for key in ("dailyBar", "prevDailyBar"):
        try:
            date = local(row[key]["t"]).date()
            close = float(row[key]["c"])
            if date < t.date() and close > 0 and math.isfinite(close):
                bars.append((date, close))
        except (KeyError, TypeError, ValueError, OverflowError):
            pass
    result = {"close": p, "time": t.strftime("%Y-%m-%d %H:%M:%S 美东")}
    if bars:
        day, result["previous"] = max(bars)
        result["base"] = str(day)
    return result


def universe():
    import duckdb

    path = market_sync.BASE / "parquet/security_master/current.parquet"
    with duckdb.connect(config={"threads": 1}) as db:
        # The listed SIP feed does not cover OTC securities.
        return [
            x[0]
            for x in db.execute(
                "select distinct symbol from read_parquet(?) where status='active' and exchange!='OTC' order by symbol",
                [str(path)],
            ).fetchall()
        ]


def refresh(e):
    import requests

    now = int(time.time())
    last = e.cached(META)[1] or {}
    # A weekend/overnight poll must not postpone the first premarket round.
    ny = dt.datetime.fromtimestamp(now, NY)
    opening = (
        last.get("status") == "已更新"
        and ny.weekday() < 5
        and 4 <= ny.hour < 21
        and now - last.get("attempt", 0) >= 1100
    )
    if last.get("next", 0) > now and not opening:
        return
    if market_sync.status({}, e)["mode"] not in ("ready", "busy"):
        return
    info = dict(last, status="同步中", attempt=now, next=now + 300, done=0)
    e.store(META, info)
    try:
        key, secret = e.alpaca()
        symbols = universe()
        info["total"] = len(symbols)
        rows = {}
        error = ""
        with requests.Session() as client:
            client.headers.update(
                {"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret}
            )
            for i in range(0, len(symbols), 350):
                batch = symbols[i : i + 350]
                for retry in range(3):
                    if retry:
                        time.sleep(3 * retry)
                    started = time.monotonic()
                    try:
                        res = client.get(
                            URL,
                            params={"symbols": ",".join(batch), "feed": "delayed_sip"},
                            timeout=(6, 16),
                            allow_redirects=False,
                        )
                        if res.status_code != 200:
                            error = "HTTP " + str(res.status_code)
                            if 400 <= res.status_code < 500:
                                break
                            continue
                        data = res.json()
                        if not isinstance(data, dict) or not data:
                            raise ValueError
                        for s in batch:
                            item = data.get(s)
                            if isinstance(item, dict) and (q := parse(item)):
                                rows[s] = q
                        error = ""
                        break
                    except (ValueError, requests.RequestException):
                        error = "请求失败"
                if error:
                    break
                info.update(done=i + len(batch), next=int(time.time()) + 300)
                e.store(META, info)
                time.sleep(max(0, 2.5 - (time.monotonic() - started)))
        end = int(time.time())
        if error or not rows:
            info.update(
                status=error or "未返回报价",
                next=end + (3600 if error in ("HTTP 403", "HTTP 401") else 600),
            )
        else:
            stamp = dt.datetime.fromtimestamp(end, NY)
            trading = stamp.weekday() < 5 and 4 <= stamp.hour < 21
            # Publish complete rounds atomically. Missing trades stay absent.
            e.store(
                DATA,
                {"rows": rows, "total": len(symbols), "started": now, "finished": end},
            )
            info.update(status="已更新", next=end + (900 if trading else 3600))
    except Exception:
        info.update(status="快照暂不可用", next=int(time.time()) + 600)
    e.store(META, info)


def monitor(e):
    # A full-universe delayed round can take minutes. Never block the foreground feed.
    threading.Thread(target=_listen, args=(e,), daemon=True).start()
    while True:
        try:
            refresh(e)
        except Exception:
            pass
        time.sleep(30)


def view(p, e):
    info = e.cached(META)[1] or {}
    data = e.cached(DATA)[1] or {}
    rows = data.get("rows", {})
    subset = {
        s: rows[s]
        for s in (p.get("symbols") or [])[:513]
        if isinstance(s, str) and s in rows
    }
    return dict(
        **info,
        received=len(rows),
        finished=data.get("finished"),
        covered=data.get("total"),
        quotes=subset,
    )


# Active workspace. No writes to e.store, the history library or the premarket feed.
CALENDAR = "https://paper-api.alpaca.markets/v2/calendar"
POLL = 3
LEASE = 90


class _Demand:
    """Single main window. A late cancellation must not cancel a newer selection."""

    def __init__(self):
        self.condition = threading.Condition()
        self.version = self.expires = 0
        self.id = ""
        self.symbols = ()

    def set(self, data):
        token, symbols = data.get("id"), data.get("symbols")
        if not isinstance(token, str) or not re.fullmatch(
            r"[\w:.-]{1,96}", token, re.ASCII
        ):
            return
        if not isinstance(symbols, list) or len(symbols) > 128:
            return
        wanted = tuple(
            dict.fromkeys(
                s
                for s in symbols
                if isinstance(s, str) and re.fullmatch(r"[A-Z][A-Z0-9.-]{0,14}", s)
            )
        )
        with self.condition:
            if not wanted and (symbols or token != self.id):
                return
            self.id, self.symbols = token, wanted
            self.version += 1
            self.expires = time.monotonic() + LEASE
            self.condition.notify_all()

    def wait(self, seen, timeout):
        with self.condition:
            self.condition.wait_for(lambda: self.version != seen, timeout)
            while not self.symbols or time.monotonic() >= self.expires:
                self.condition.wait()
            return self.version, self.id, self.symbols


_demand = _Demand()


def subscribe(data):
    if isinstance(data, dict):
        _demand.set(data)


def _schedule(rows):
    """Reject a partial/invalid calendar instead of assuming weekdays are sessions."""
    if not isinstance(rows, list) or not rows:
        raise ValueError
    days = {}
    for row in rows:
        day = dt.date.fromisoformat(row["date"])

        def timestamp(value, day=day):
            return dt.datetime.combine(
                day, dt.time.fromisoformat(value), NY
            ).timestamp()

        opening, close = timestamp(row["open"]), timestamp(row["close"])
        start = timestamp(row.get("session_open", "0400"))
        end = (
            timestamp(row["session_close"])
            if row.get("session_close")
            else close + 4 * 3600
        )
        if not start <= opening < close <= end or row["date"] in days:
            raise ValueError
        # IEX Equities accepts executions 08:00 ET through one hour past the regular close.
        days[row["date"]] = (start, opening, close, end, timestamp("0800"))
    return days


def _phase(now, days, feed):
    local_day = str(dt.datetime.fromtimestamp(now, NY).date())
    if not days or not feed:
        return {"state": "unknown", "label": "时段待核验"}
    hours = days.get(local_day)
    if not hours:
        return {"state": "closed", "label": "休市"}
    start, opening, close, end, iex_open = hours
    if feed == "iex":
        start, end = max(start, iex_open), min(end, close + 3600)
    if now < start:
        return {"state": "closed", "label": "未开市", "end": start}
    if now < opening:
        return {"state": "pre", "label": "盘前", "start": start, "end": opening}
    if now < close:
        return {"state": "open", "label": "盘中", "start": opening, "end": close}
    if now < end:
        return {"state": "post", "label": "盘后", "start": close, "end": end}
    return {"state": "closed", "label": "已收市"}


def _spot(row, now, days):
    if not isinstance(row, dict) or not (q := parse(row)):
        return None
    stamp = local(row["latestTrade"]["t"]).timestamp()
    if stamp > now + 2:
        return None
    q["ts"] = stamp
    day = q["time"][:10]
    prior_day = max((d for d in days if d < day), default=None)
    # An illiquid stock may have skipped sessions. Never call a multi-day move daily.
    if day not in days or not prior_day or q.get("base") != prior_day:
        q.pop("previous", None)
        q.pop("base", None)
    return q


class _Unavailable(Exception):
    def __init__(self, label, delay=0):
        self.label, self.delay = label, delay


class SpotFeed:
    """Synchronous batched HTTPS on one dedicated worker, including all retries."""

    def __init__(self, engine, client):
        self.engine, self.client = engine, client
        self.feed = None
        self.days = {}
        self.covered = ()
        self.packet = None
        self.refs = {}
        self.authorized = self.calendar_due = 0
        self.allowed = self.due = self.failures = 0

    def _get(self, url, **params):
        return self.client.get(
            url, params=params, timeout=(3, 5), allow_redirects=False
        )

    def _calendar(self, now):
        if now < self.calendar_due:
            return
        self.days = {}
        self.calendar_due = now + 300
        day = dt.datetime.fromtimestamp(now, NY).date()
        try:
            res = self._get(
                CALENDAR,
                start=str(day - dt.timedelta(days=15)),
                end=str(day + dt.timedelta(days=7)),
            )
            if res.status_code == 200:
                days = _schedule(res.json())
                if min(days) < str(day) < max(days):
                    self.days = days
                    self.calendar_due = now + 6 * 3600
        except (OSError, ValueError, KeyError, TypeError, OverflowError):
            # Calendar outages must not promote old prints to real-time.
            return

    def _snapshots(self, now, symbols):
        if now >= self.authorized:
            self.feed = None
            try:
                key, secret = self.engine.alpaca()
            except Exception:  # noqa: BLE001 - the key reader may raise private provider details
                raise _Unavailable("未配置行情密钥", 300) from None
            self.client.headers.update(
                {"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret}
            )
            self.authorized = now + 6 * 3600
        self._calendar(now)
        feed = self.feed or "sip"
        joined = ",".join(symbols)
        res = self._get(URL, symbols=joined, feed=feed)
        if res.status_code == 403 and feed == "sip":
            try:
                reason = str(res.json().get("message", "")).lower()
            except (ValueError, AttributeError):
                reason = ""
            if "subscription" in reason and "sip" in reason:
                feed = self.feed = "iex"
                res = self._get(URL, symbols=joined, feed=feed)
        if res.status_code in (401, 403):
            self.authorized = 0
            raise _Unavailable("行情授权失败", 300)
        if res.status_code == 429:
            try:
                retry = int(res.headers.get("Retry-After", "0"))
                reset = int(res.headers.get("X-RateLimit-Reset", "0")) - now
            except (ValueError, TypeError):
                retry = reset = 0
            raise _Unavailable("行情服务限流", max(60, retry, reset))
        if res.status_code != 200:
            raise _Unavailable("行情服务异常 · HTTP " + str(res.status_code))
        rows = res.json()
        if not isinstance(rows, dict) or "message" in rows:
            raise _Unavailable("行情返回异常")
        self.feed = feed
        received = time.time()
        quotes = {
            s: q for s in symbols if (q := _spot(rows.get(s), received, self.days))
        }
        self.failures = 0
        phase = _phase(received, self.days, feed)
        self.refs = (
            {s: market_stream.reference(rows[s]["latestTrade"]) for s in quotes}
            if phase["state"] == "open"
            else {}
        )
        return dict(**phase, at=received, feed=feed, quotes=quotes)

    def poll(self, token, symbols):
        now = time.time()
        if now >= self.allowed and (
            now >= self.due or not set(symbols).issubset(self.covered)
        ):
            try:
                packet = self._snapshots(now, symbols)
            except (
                _Unavailable,
                OSError,
                ValueError,
                KeyError,
                TypeError,
                OverflowError,
            ) as exc:
                self.failures = min(self.failures + 1, 6)
                failure = (
                    exc
                    if isinstance(exc, _Unavailable)
                    else _Unavailable("行情连接异常")
                )
                self.allowed = self.due = time.time() + max(
                    failure.delay, POLL * 2**self.failures
                )
                packet = dict(
                    **_phase(time.time(), self.days, self.feed),
                    at=time.time(),
                    feed=self.feed,
                    quotes={},
                    error=failure.label,
                )
            else:
                pause = {"closed": 600, "unknown": 30}.get(packet["state"], POLL)
                self.allowed = now + POLL
                self.due = min(
                    now + pause, self.calendar_due, packet.get("end", math.inf)
                )
            self.packet, self.covered = packet, symbols
        packet = self.packet
        quotes = {s: packet["quotes"][s] for s in symbols if s in packet["quotes"]}
        due = self.due if set(symbols).issubset(self.covered) else self.allowed
        return dict(packet, id=token, quotes=quotes), max(
            0.1, max(self.allowed, due) - time.time()
        )


def _listen(e):
    import requests

    with requests.Session() as client:
        stream = SpotFeed(e, client)
        relay = market_stream.Stream(e, _demand)
        relay.start()
        seen, delay = 0, None
        while True:
            seen, token, symbols = _demand.wait(seen, delay)
            try:
                packet, delay = stream.poll(token, symbols)
                relay.snapshot(packet, stream.refs)
            except Exception:  # noqa: BLE001 - contain worker faults without exposing provider details
                delay = 10
