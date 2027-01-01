"""Isolated calendar and synchronization tests. No real credentials or services."""

import datetime as dt
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "research"))
import economy
import releases
import expectations as a
import macro_events as events
import market_live as live
import market_sync as sync

EV = releases.event(180, dt.date(2026, 12, 31), "FRED", "")
AT = EV["at"]
AV = dict(
    country="US",
    indicator="us-initial-claims",
    kind="initial",
    unit="K",
    scheduled_at="2026-12-31T13:30:00Z",
    status="scheduled",
    reference_period="2026-12-26",
    consensus=185,
    consensus_source="Survey",
    forecast=197,
)
HE = dict(
    country="US",
    title="Initial Jobless Claims",
    status="due",
    datetime_utc=AV["scheduled_at"],
    period="2026-12-25",
    currency="USD",
    forecast="188K",
)


class Memory:
    def __init__(self):
        self.kv = {}

    def cached(self, k):
        return (0, self.kv.get(k))

    def store(self, k, v):
        self.kv[k] = v


class Calendar(unittest.TestCase):
    def test_reject_model_wrong_period_unit_and_country(self):
        for patchrow in [
            dict(consensus=None),
            dict(consensus_source=None),
            dict(unit="%"),
            dict(country="CA"),
            dict(reference_period="2026-12-19"),
            dict(actual=120),
            dict(scheduled_at="2026-12-31T08:30:00"),
        ]:
            self.assertEqual(a.ingest({}, a.AV, [AV | patchrow], AT - 1), 0)
        self.assertEqual(a.normalize(a.AV, AV | dict(consensus=0), AT - 1)["value"], 0)
        self.assertEqual(a.ingest({}, a.HE, [HE | dict(forecast="185%")], AT - 1), 0)
        self.assertEqual(a.ingest({}, a.HE, [HE | dict(forecast="185K")], AT), 0)

    def test_ledger(self):
        s = {}
        for now, n in [(1, 185), (2, 185), (3, 188)]:
            a.ingest(s, a.AV, [AV | dict(consensus=n)], now)
        a.ingest(s, a.HE, [HE], 4)
        self.assertEqual(len(a.choices(EV, s, 1)), 1)
        items = a.choices(EV, s, AT)
        self.assertEqual([i["value"] for i in items], [188, 185, 188])
        self.assertEqual(items[1]["at"], 1)
        self.assertEqual(items[1]["checked"], 2)
        self.assertEqual(items[2]["reportedPeriod"], "2026-12-25")
        self.assertEqual(a.schedule([EV], s, AT), [EV])
        self.assertEqual(len(a.schedule([], s, AT)), 1)
        s["feeds"] = {a.AV: dict(status="HTTP 403")}
        self.assertEqual(a.choices(EV, s, AT)[0]["vendor"], a.HE)

    def test_archive_never_advance(self):
        s = {}
        a.ingest(s, a.AV, [AV | dict(status="released", actual=175)], AT + 20)
        self.assertFalse(a.choices(EV, s, AT - 50))
        self.assertIsNone(a.choices(EV, s, AT + 30)[0]["at"])
        idx = economy.indexed(
            [
                ["2026-12-19", "2026-12-24", "9999-12-31", 181000],
                ["2026-12-26", "2026-12-31", "9999-12-31", 175000],
            ]
        )
        with patch.object(economy, "today", return_value=dt.date(2027, 1, 1)):
            row = events.measure(
                EV, idx, {}, AT + 30, {a.identity(EV): a.choices(EV, s, AT + 30)[0]}
            )
        self.assertEqual(
            (row["previous"], row["actual"], row["error"]), (181, 175, -10)
        )

    def test_gdp_stage(self):
        s = {}
        a.ingest(
            s,
            a.HE,
            [
                HE
                | dict(
                    title="GDP Q4 Advance Estimate",
                    period=None,
                    forecast="2.3%",
                    datetime_utc="2027-01-28T13:30:00Z",
                )
            ],
            AT,
        )
        ev = releases.event(53, dt.date(2027, 1, 28), "BEA", "", stage=" · 初值")
        self.assertEqual(a.choices(ev, s, AT)[0]["value"], 2.3)
        self.assertFalse(a.choices(ev | dict(label="修订"), s, AT))

    def test_quota_and_fallback(self):
        e = Memory()
        with (
            patch.object(a.time, "time", return_value=AT - 30),
            patch.object(
                a, "pull", side_effect=[("HTTP 429", None, None), ("正常", [HE], 20)]
            ) as pull,
        ):
            a.sync(e)
            a.sync(e)
            self.assertFalse(a.due(e, AT - 20))
            self.assertEqual(pull.call_count, 2)
            self.assertEqual(a.choices(EV, e.kv[a.STORE], AT)[0]["vendor"], a.HE)


class Snapshot(unittest.TestCase):
    def test_premarket_and_session(self):
        row = dict(
            latestTrade=dict(t="2026-12-29T13:00:00Z", p=105),
            dailyBar=dict(t="2026-12-28T05:00:00Z", c=102),
            prevDailyBar=dict(t="2026-12-24T05:00:00Z", c=101),
        )
        self.assertEqual(live.parse(row)["previous"], 102)
        row["dailyBar"]["t"] = "2026-12-29T05:00:00Z"
        self.assertEqual(live.parse(row)["previous"], 101)
        self.assertFalse(live.parse({}))
        row["latestTrade"]["p"] = float("inf")
        self.assertFalse(live.parse(row))

    def test_rate_limit_preserves_prior_snapshot(self):
        e = Memory()
        e.alpaca = lambda: ("k", "s")
        e.store(
            live.DATA,
            dict(rows={"SPY": {"close": 100}, "ABC": {}}, finished=1, total=2),
        )
        with (
            patch.object(sync, "status", return_value=dict(mode="ready")),
            patch.object(live, "universe", return_value=["SPY"]),
            patch("requests.Session") as session,
        ):
            req = session.return_value.__enter__.return_value.get
            req.return_value.status_code = 429
            live.refresh(e)
            live.refresh(e)
            self.assertEqual(req.call_count, 1)
            view = live.view(dict(symbols=["SPY"]), e)
            self.assertEqual(view["status"], "HTTP 429")
            self.assertEqual(view["quotes"], {"SPY": {"close": 100}})

    def test_worker_respects_pause_and_lock(self):
        e = Memory()
        with (
            tempfile.TemporaryDirectory() as d,
            patch.object(sync, "wake", return_value=True) as wake,
            patch.object(sync, "locked", return_value=False) as lock,
            patch.object(sync, "BASE", Path(d)),
        ):
            e.ROOT = Path(d) / "Research"
            db = Path(d) / "db"
            db.mkdir()
            with sqlite3.connect(db / "intraday.sqlite3") as c:
                c.execute("create table settings(key text,value text)")
                c.executemany(
                    "insert into settings values (?,?)",
                    [
                        (k, json.dumps(v))
                        for k, v in dict(
                            desired="pause",
                            full_done=True,
                            through="2026-01-01",
                            next_due=1,
                        ).items()
                    ],
                )
            with sqlite3.connect(db / "state.sqlite3") as c:
                c.executescript(
                    "create table watermarks(dataset,last_date);insert into watermarks values ('daily_bars','2026-01-01');create table runs(run_key,end_date,status,mode,started_at);"
                )
            self.assertEqual(sync.status({}, e)["mode"], "paused")
            with sqlite3.connect(db / "intraday.sqlite3") as c:
                c.execute(
                    "update settings set value=? where key='desired'",
                    [json.dumps("run")],
                )
            lock.return_value = True
            self.assertEqual(sync.status({}, e)["mode"], "busy")
            wake.assert_not_called()
            lock.return_value = False
            with patch.object(e, "cached", return_value=(0, None)):
                sync.status({}, e)
            wake.assert_called_once()
            (Path(d) / "source").write_text(str(Path(d) / "custom"))
            self.assertEqual(sync.status({}, e)["mode"], "external")
