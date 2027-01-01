"""Atomic, local ALFRED vintages for macro analysis. No intraday reconstruction."""

from __future__ import annotations

import contextlib
import datetime as dt
import gzip
import json
import math
import os
import tempfile
import time
import zlib
from pathlib import Path

import economy
import macro_assets
import macro_transmission

# Archive frequency is explicit. No daily data are inferred from the monthly
# date stamp, and short market histories never substitute for missing vintages.
LONG = "PAYEMS INDPRO CE16OV W875RX1 CMRMTSPL PCEC96 USREC GS10 GS3M".split()
MONTHLY = """PCEPI PCEPILFE CPILFESL CPIAUCSL UNRATE SAHMREALTIME CFNAIMA3
CFNAIDIFF PERMIT HOUST AWHMAN PCETRIM12M159SFRBDAL MEDCPIM158SFRBCLE
U6RATE CES0500000003 JTSJOL JTSHIR CUSR0000SAH1 MICH UMCSENT TCU DGORDER
BUSLOANS M2SL MTSDS133FMS FEDFUNDS""".split()
QUARTERLY = "DRTSCILM A191RL1Q225SBEA GFDEGDQ188S A823RL1Q225SBEA".split()
WEEKLY = "ICSA CCSA WEI".split()
RECENT_WEEKLY = "NFCI ANFCI STLFSI4 WRESBAL WTREGEN WALCL".split()
DAILY = """T5YIFR T5YIE DFII10 DFF DGS10 BAMLH0A0HYM2 BAMLC0A0CM BAA10Y
DTWEXBGS DCOILWTICO DCOILBRENTEU SOFR IORB RRPONTSYD VIXCLS T10Y2Y""".split()
DAILY += (
    "VXVCLS DGS2 T10YIE DFII5 DEXUSEU DEXUSUK DEXCAUS DEXSDUS DEXSZUS DEXJPUS DFEDTARU DFEDTARL BAMLH0A3HYC".split()
    + macro_transmission.DAILY
)
MONTHLY += (
    "RSMVPD RSGASS RSBMGESD RSFSDP RSAFS DSPIC96 PSAVERT CIVPART PPIFIS JTSQUR TEMPHELPS TOTALSL HSN1F NEWORDER ISRATIO CUSR0000SEHC".split()
    + macro_transmission.MONTHLY
)
RECENT_WEEKLY += "MORTGAGE30US WLCFLPCL SWPT".split() + macro_transmission.RECENT_WEEKLY
QUARTERLY += "DRSFRMACBS DRCCLACBS TDSP GDPNOW".split() + macro_transmission.QUARTERLY
CODES = LONG + MONTHLY + QUARTERLY + WEEKLY + RECENT_WEEKLY + DAILY
REPORT = "macro:environment:v1"
PROGRESS = "macro:progress:v1"
REQUEST = "macro:request:v1"
RETRY = 900
REFRESH = 21600


def window(code, end):
    if code in DAILY:
        return economy.day(end, -730), economy.day(end, -731)
    if code in RECENT_WEEKLY:
        return economy.day(end, -1826), economy.day(end, -1827)
    return ("1966-12-01" if code in LONG else "2002-01-01"), "2005-01-01"


def store_dir(e):
    return Path(e.ROOT) / "MacroVintages" / "v1"


def save(e, code, data):
    folder = store_dir(e)
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=folder, delete=False) as tmp:
        name = tmp.name
    try:
        with gzip.open(name, "wt", encoding="utf-8", compresslevel=3) as file:
            json.dump(data, file, separators=(",", ":"), allow_nan=False)
        os.replace(name, folder / (code + ".json.gz"))
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(name)


def checked_rows(rows, end):
    # Reject overlaps instead of relying on the order of a network response.
    clean = []
    last = {}
    for date, start, finish, value in sorted(rows, key=lambda row: (row[0], row[1])):
        if date > end or start > end:
            continue
        if start > finish or start <= last.get(date, ""):
            raise ValueError("inconsistent interval")
        if value is not None and not math.isfinite(value):
            raise ValueError("non-finite")
        for field in (date, start, finish):
            if dt.date.fromisoformat(field).isoformat() != field:
                raise ValueError("bad date")
        last[date] = finish
        clean.append([date, start, finish, value])
    if not clean or not any(r[-1] is not None for r in clean):
        raise ValueError("empty series")
    return clean


def load(e, code):
    try:
        with gzip.open(store_dir(e) / (code + ".json.gz"), "rt", encoding="utf-8") as file:
            data = json.load(file)
        if (
            data["code"] == code
            and data["rows"]
            and 0 < data["at"] <= time.time()
            and data["through"] >= data["since"]
        ):
            return data
    except (OSError, EOFError, ValueError, TypeError, KeyError, zlib.error):
        pass
    return None


def read_all(e):
    return {c: data for c in CODES if (data := load(e, c))}


def download(session, key, code, end, edition=None):
    import releases

    first, since = window(code, end)
    result = releases.fred(
        session,
        key,
        "series/observations",
        series_id=code,
        observation_start=first,
        observation_end=end,
        realtime_start=since,
        realtime_end="9999-12-31",
        output_type=1,
        limit=100000,
    )
    if len(result["observations"]) != int(result["count"]):
        raise ValueError("truncated series")
    rows = checked_rows(
        [
            [
                r["date"],
                r["realtime_start"],
                r["realtime_end"],
                None if r["value"] == "." else float(r["value"]),
            ]
            for r in result["observations"]
        ],
        end,
    )
    return dict(
        code=code, since=since, through=end, edition=edition, at=int(time.time()), rows=rows
    )


def retain(prior, new):
    """Keep vintages that have rolled out of the daily/weekly request window.

    Expire their open intervals at the last verified cut. Overlapping periods
    are replaced wholesale so upstream correction/withdrawal always wins.
    """
    if not prior or new["since"] <= prior["since"]:
        return new
    if new["code"] != prior["code"] or new["through"] < prior["through"]:
        raise ValueError("archive rollback")
    first, _ = window(new["code"], new["through"])
    retired = [
        [d, start, min(finish, prior["through"]), v]
        for d, start, finish, v in prior["rows"]
        if d < first and start <= prior["through"]
    ]
    if not retired:
        return new
    return dict(new, since=prior["since"], rows=retired + new["rows"])


def visible(data, cut):
    """A dot withdraws a value. Never revive a previous edition or backfill a gap."""
    if not data or not data["since"] <= cut <= data["through"]:
        return {}
    return {
        d: (v, start)
        for d, start, end, v in data["rows"]
        if d <= cut and start <= cut <= end and v is not None and math.isfinite(v)
    }


def latest(e):
    return report_head(e.cached(REPORT)[1])


def report_head(report):
    if not report:
        return None
    head = report["head"]
    return dict(head, stale=head.get("stale", False) or time.time() - head["at"] > 36 * 3600)


def progress(e):
    stamp, state = e.cached(PROGRESS)
    if not state:
        return None
    if state.get("running") and time.time() - stamp > 240:
        return dict(state, running=False, interrupted=True)
    return state


def query(p, e):
    raw = p.get("asof")
    if raw:
        try:
            date = dt.date.fromisoformat(raw)
            if str(date) != raw or raw < "2005-01-01" or date >= economy.today():
                raise ValueError
        except (ValueError, TypeError):
            raise e.Problem("历史回放仅支持 2005-01-01 至美东昨日") from None
        # Replay is offline. In particular it cannot fall back to live FRED.
        import macro_environment

        data = read_all(e)
        view = macro_environment.build(data, raw, live=False, **context(e, raw, False))
        if "head" in view:
            import macro_surprises

            view["surprises"] = macro_surprises.summary(e, raw, False, data)
        return view
    _, report = e.cached(REPORT)
    state = progress(e)
    if not report or p.get("refresh"):
        if time.time() - e.cached(REQUEST)[0] > 60:
            e.store(REQUEST, True)
    day = str(economy.today())
    extra = {}
    if (not report or report.get("prices")) and hasattr(e, "db"):
        extra = macro_assets.snapshot(e, day, True)
    if not report:
        if not (extra.get("treasury", {}).get("items") or extra.get("gold") or extra.get("fx")):
            return dict(pending=True, progress=state)
        # Cold start during an ALFRED outage. Render the normal empty-model
        # contract; never publish this read-only fallback as a model capture.
        import macro_environment

        report = macro_environment.build({}, day, live=True, partial=True, extra=extra)
    view = dict(report, head=report_head(report), progress=state)
    if report.get("prices") and hasattr(e, "db"):
        import macro_signals
        import macro_surprises

        data = {k: obj for k, *_ in macro_surprises.FIELDS.values() if (obj := load(e, k))}
        view["surprises"] = macro_surprises.summary(e, day, True, data)
        view.update(macro_signals.live_display(report, extra, day))
    return view


def context(e, cut, live, capture=False):
    import macro_earnings

    try:
        if capture:
            macro_earnings.capture(e)
        earnings = macro_earnings.earnings_head(e, cut)
    except Exception:
        earnings = {}
    return dict(extra=macro_assets.snapshot(e, cut, live), earnings=earnings)


def publish(e, report):
    """Commit the current report and a replayable capture together."""
    head = report["head"]
    if not head.get("live") or head.get("partial"):
        raise ValueError("cannot publish a replay")
    stamp = max(int(time.time()), head["at"])
    with contextlib.closing(e.db()) as db, db:
        db.execute(
            "REPLACE INTO cache VALUES(?,?,?)",
            (REPORT, stamp, json.dumps(report, allow_nan=False, separators=(",", ":"))),
        )
        db.execute(
            "REPLACE INTO cache VALUES(?,?,?)",
            ("macro:state:v1:" + str(stamp), stamp, json.dumps(head, allow_nan=False)),
        )


def _transport_failure(exc):
    """Return HTTP status and requested wait only for service/transport failures."""
    import releases
    import requests

    if isinstance(exc, releases.FredUnavailable):
        return exc.status_code, exc.retry_after
    if isinstance(exc, requests.HTTPError):
        response = exc.response
        code = getattr(response, "status_code", 0)
        if code in (408, 429) or 500 <= code <= 599:
            wait = releases.retry_seconds(response.headers.get("Retry-After"))
            return code, wait
        return None
    if isinstance(exc, (ConnectionError, TimeoutError)) or (
        isinstance(exc, requests.RequestException) and not isinstance(exc, ValueError)
    ):
        return 0, 0
    return None


def _mark_stale(e):
    """Retain values and original sample time, log a separate withdrawal of validity."""
    report = e.cached(REPORT)[1]
    if not report or report["head"].get("stale"):
        return
    older = dict(report, head=dict(report["head"], stale=True))
    if older["head"].get("partial") or not hasattr(e, "db"):
        e.store(REPORT, older)
    else:
        publish(e, older)


def _waiting(status, now, manual):
    return (
        status.get("outage")
        and now < status.get("retryAt", 0)
        and (status.get("rateLimited") or not manual)
    )


def refresh(e, key, editions, force=False):
    """One writer, bounded retries and explicit unavailability on a failed batch."""
    import fcntl

    import macro_environment
    import requests

    root = store_dir(e)
    root.mkdir(parents=True, exist_ok=True)
    with (root / ".writer.lock").open("a") as lock, requests.Session() as session:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        previous = progress(e) or {}
        started = int(time.time())
        if _waiting(previous, started, force):
            return False
        end = str(economy.today())
        data = read_all(e)
        retry = set(previous.get("retry", previous.get("failed", [])))
        planned = set()
        for code in CODES:
            prior, edition = data.get(code), editions.get(code)
            if (
                code in retry
                or not prior
                or prior["through"] != end
                or (edition and edition != prior.get("edition"))
                or (force and started - prior["at"] >= 300)
                or started - prior["at"] >= 86400
            ):
                planned.add(code)
        failures = []

        def state(count, running, **extra):
            e.store(
                PROGRESS,
                dict(
                    running=running,
                    done=count,
                    total=len(CODES),
                    failed=list(failures),
                    started=started,
                    retry=sorted(planned),
                    **extra,
                ),
            )

        state(0, True)
        consecutive = wait = 0
        for i, code in enumerate(CODES, start=1):
            if code in planned:
                try:
                    obj = retain(
                        data.get(code), download(session, key, code, end, editions.get(code))
                    )
                    save(e, code, obj)
                    data[code] = obj
                    planned.remove(code)
                    consecutive = wait = 0
                except Exception as exc:
                    # No exception text, request URL or credentials in the state.
                    failures.append(code)
                    service = _transport_failure(exc)
                    if service is None:
                        consecutive = wait = 0
                    else:
                        status, delay = service
                        wait = max(wait, delay)
                        consecutive += 1
                        if status == 429 or delay > 0 or consecutive >= 3:
                            attempts = min(5, previous.get("attempts", 0) + 1)
                            backoff = min(RETRY, 60 * 2 ** (attempts - 1))
                            due = int(time.time()) + max(wait, backoff)
                            _mark_stale(e)
                            state(
                                i,
                                False,
                                error=True,
                                outage=True,
                                attempts=attempts,
                                retryAt=due,
                                rateLimited=status == 429 or delay > 0,
                            )
                            return True
                state(i, True)
            if i == 16 and not e.cached(REPORT)[1] and not failures:
                e.store(REPORT, macro_environment.build(data, end, live=True, partial=True))

        old_report = e.cached(REPORT)[1]
        # A per-series parse failure is isolated, never a network circuit break.
        # If even the core estimate is lost, keep the last useful capture marked
        # stale instead of issuing an empty, supposedly current environment.
        if failures and not any(
            d["through"] >= end and name not in failures for name, d in data.items()
        ):
            _mark_stale(e)
            state(len(CODES), False, error=True)
            return True
        result = macro_environment.build(
            data, end, live=True, failed=failures, **context(e, end, True, capture=True)
        )
        if (
            failures
            and old_report
            and old_report["head"].get("probability") is not None
            and result["head"].get("probability") is None
        ):
            _mark_stale(e)
            state(len(CODES), False, error=True)
            return True
        if (
            not old_report
            or old_report["head"].get("partial")
            or dict(result["head"], at=0) != dict(old_report["head"], at=0)
            or old_report.get("sources") != result["sources"]
            or old_report.get("priorities") != result["priorities"]
            or old_report.get("prices", [])[1:] != result.get("prices", [])[1:]
        ):
            publish(e, result)
        state(len(CODES), False)
        return True


def monitor(e):
    """Check edition changes in batches. Retry errors with a bounded delay."""
    key, key_time, seen, next_run, consumed = None, 0, None, 0, None
    while True:
        try:
            now = time.time()
            if not key or now - key_time >= 3600:
                key, key_time = economy.key(e), now
            entries = e.cached_many("fred:" + code for code in CODES)
            editions = {c: entries.get("fred:" + c, (0, {}))[1].get("updated") for c in CODES}
            request = e.cached(REQUEST)[0]
            day = str(economy.today())
            extra = macro_assets.snapshot(e, day, True)
            trigger = (
                day,
                editions,
                e.cached("macro:earnings:revision")[0],
                tuple(extra.get(k, {}).get("at") for k in ("fx", "orders", "path", "treasury")),
            )
            status = progress(e) or {}
            if consumed is None:
                consumed = status.get("started", 0)
            manual = request > consumed
            if not _waiting(status, now, manual) and (
                now >= next_run or trigger != seen or manual
            ):
                if refresh(e, key, editions, force=manual) is not False:
                    seen, consumed = trigger, request
                    status = progress(e) or {}
                    next_run = status.get("retryAt") or time.time() + (
                        RETRY if status.get("failed") else REFRESH
                    )
            wake_at = status.get("retryAt") or next_run
            for _ in range(9):
                time.sleep(5)
                if (
                    (wake_at and time.time() >= wake_at)
                    or e.cached(REQUEST)[0] > request
                    or e.cached("macro:earnings:revision")[0] != trigger[2]
                ):
                    break
        except Exception:
            with contextlib.suppress(Exception):
                _mark_stale(e)
            with contextlib.suppress(Exception):
                e.store(
                    PROGRESS,
                    dict(
                        running=False,
                        error=True,
                        done=0,
                        total=len(CODES),
                        failed=[],
                        started=int(time.time()),
                    ),
                )
            # A user retry after fixing credentials must not wait two minutes.
            for _ in range(24):
                time.sleep(5)
                with contextlib.suppress(Exception):
                    if e.cached(REQUEST)[0] > now:
                        break
