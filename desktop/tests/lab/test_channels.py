"""Channel archive integration, using only tiny, job-private databases."""

import io
import json
import os
import subprocess
from pathlib import Path
import sqlite3
import sys
import tempfile
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "lab"))
import _duckdb
import channel_archive as archive
import store
from settings import Bar, validate
from strategy import Context


DAYS = ["2026-06-01", "2026-06-02"]


def signal(day, **changes):
    item = dict.fromkeys(archive.COLUMNS)
    item.update(
        day=day,
        symbol="ABC",
        close=50,
        n_bars=40,
        v0="up",
        v0_lo0=16,
        v0_hi0=26,
        v0_lo=48,
        v0_hi=58,
        v18_side="up",
        v18_quality=0.9,
        v18_pass=1,
        v18_signal=1,
        v18_first=int(day == DAYS[0]),
        v18_lo=46,
        v18_mid=51,
        v18_hi=56,
        v18_slope=0.02,
        v19_shape=89,
        v19_entry=82,
        v19_signal=1,
        v19_first=0,
        beta=2.3,
        asset_id="ID",
        kind="common",
        known="2026-05-28",
    )
    item.update(changes)
    return item


class Archive(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.path = Path(root.name).resolve()
        (self.path / "Lab").mkdir()
        (self.path / "Reversal/v7").mkdir(parents=True)
        self.db = sqlite3.connect(self.path / "Lab/lab.sqlite")
        self.addCleanup(self.db.close)
        store.init(self.db)
        cal = self.path / "calendar.parquet"
        with _duckdb.connect() as sql:
            sql.execute(
                "COPY (SELECT unnest($1)::DATE AS trade_date) TO $2 (FORMAT PARQUET)",
                [DAYS, str(cal)],
            )
        quotes = self.path / "prices.parquet"
        quotes.write_bytes(b"fixture for price identity only")
        self.files = {"calendar": [str(cal)], "all": [str(quotes)]}
        self.cfg = validate(
            dict(
                start=DAYS[0],
                end=DAYS[1],
                signals=True,
                dayProtection=True,
                symbols=["ABC"],
            )
        )
        self.source = self.create_source()
        self.feed = SimpleNamespace(
            cfg=self.cfg, calendar=DAYS, audit={}, warnings=set()
        )

    def create_source(self, market=False):
        path = (
            self.path
            / "Reversal/v7"
            / ("market.sqlite" if market else "signals.sqlite")
        )
        db = sqlite3.connect(path)
        self.addCleanup(db.close)
        db.execute("CREATE TABLE metadata(key TEXT PRIMARY KEY,value TEXT)")
        meta = dict(
            source=str(self.path),
            market=market,
            priceAdjustment="all",
            revision="sample",
            created="2026-06-03",
            weights={"1.9": "hash"},
        )
        db.executemany(
            "INSERT INTO metadata VALUES(?,?)",
            [(k, json.dumps(v)) for k, v in meta.items()],
        )
        db.execute(
            "CREATE TABLE signals(day," + ",".join(archive.COLUMNS) + ",future_result)"
        )
        for day in DAYS:
            row = signal(day, v19_shape=88 if day == DAYS[0] else 96)
            db.execute(
                "INSERT INTO signals VALUES("
                + ",".join("?" for _ in range(len(row) + 1))
                + ")",
                [day, *[row[k] for k in archive.COLUMNS], "later"],
            )
        db.commit()
        return db

    def freeze(self):
        return archive.freeze(self.db, self.cfg, self.files)

    def stream(self, summary):
        snap = archive.stage(self.db, summary["fingerprint"], self.path)
        return snap, io.BytesIO((self.path / "channel.frames").read_bytes())

    def test_only_current_session_and_raw_prices(self):
        catalog = archive.catalog(self.db)
        self.assertTrue(catalog["ready"])
        self.assertEqual(catalog["days"], 2)
        frozen = self.freeze()
        tape = archive.SignalTape(*self.stream(frozen), self.feed)
        bars = {"ABC": Bar(99, 105, 90, 100, 1000)}
        rows = tape.at_close(DAYS[0], bars)
        engine = SimpleNamespace(
            today_signals=rows,
            date=DAYS[0],
            cfg=self.cfg,
            positions={},
            cash=100.0,
            receivable=0.0,
            nav=lambda: 100.0,
            state={},
            history={},
        )
        ctx = Context(engine, bars, {}, True)
        self.assertEqual(ctx.signals["ABC"]["v19_shape"], 88)
        self.assertNotIn("future_result", ctx.signals["ABC"])
        self.assertEqual(ctx.signals["ABC"]["v0_lo"], 96)
        self.assertEqual(ctx.signals["ABC"]["v18_mid"], 102)
        self.assertEqual(ctx.signals["ABC"]["close"], 100)
        self.assertAlmostEqual(ctx.signals["ABC"]["v0_close_pos"], 0.2)
        self.assertEqual(ctx.signals["ABC"]["beta"], 2.3)
        with self.assertRaises(TypeError):
            ctx.signals["ABC"]["beta"] = 5
        with self.assertRaises(TypeError):
            ctx.signals["B"] = rows["ABC"]
        ctx.channel_entry("ABC", 0.5)
        self.assertEqual(ctx.requests[0]["kind"], "channel")
        self.assertEqual(tape.at_close(DAYS[1], bars)["ABC"]["v19_shape"], 96)
        self.assertEqual(ctx.signals["ABC"]["v19_shape"], 88)
        tape.finish()

    def test_integrity_and_date_order_are_verified(self):
        snap, stream = self.stream(self.freeze())
        with self.assertRaisesRegex(ValueError, "日期"):
            archive.SignalTape(snap, stream, self.feed).at_close(DAYS[1], {})
        with self.assertRaisesRegex(ValueError, "长度"):
            archive.SignalTape(snap, io.BytesIO(b""), self.feed).at_close(DAYS[0], {})
        snap["index"]["columns"] = []
        with self.assertRaisesRegex(ValueError, "摘要"):
            archive.SignalTape(snap, stream, self.feed)

    def test_sparse_watchlist_and_stale_catalog_fail_closed(self):
        with self.assertRaisesRegex(ValueError, "已更新"):
            archive.freeze(self.db, self.cfg, self.files, expected="replaced")
        self.source.execute("DELETE FROM signals WHERE day=?", [DAYS[1]])
        self.source.commit()
        with self.assertRaisesRegex(ValueError, "缺少信号覆盖"):
            self.freeze()
        self.assertEqual(
            self.db.execute("SELECT count(*) FROM channel_chunks").fetchone()[0], 0
        )

    def test_identity_must_be_known_before_market_session(self):
        db = self.create_source(True)
        self.cfg.update(market=True, symbols=[], signalSource="market")
        db.execute("UPDATE signals SET known=day")
        db.commit()
        with self.assertRaisesRegex(ValueError, "身份"):
            self.freeze()
        db.execute("UPDATE signals SET known='2026-01-01'")
        db.execute("UPDATE signals SET symbol='NEW' WHERE day=?", [DAYS[1]])
        db.commit()
        result = self.freeze()
        self.assertEqual(result["symbols"], 2)
        tape = archive.SignalTape(*self.stream(result), self.feed)
        bars = {s: Bar(50, 50, 50, 50, 10) for s in ("ABC", "NEW")}
        self.assertEqual(set(tape.at_close(DAYS[0], bars)), {"ABC"})
        self.assertEqual(set(tape.at_close(DAYS[1], bars)), {"NEW"})
        tape.finish()

    def test_identity_resets_and_permanent_id_enrichment(self):
        tape = archive.SignalTape(*self.stream(self.freeze()), self.feed)
        tape.check_identity("ABC", DAYS[0], "ABC@origin", set())
        tape.check_identity("ABC", DAYS[1], "sid-a", {"ABC"})
        self.assertEqual(tape.stats["identityUpgrades"], 1)
        self.assertFalse(tape.changed)
        with self.assertRaisesRegex(ValueError, "发行人"):
            tape.check_identity("ABC", "2026-06-03", "sid-b", {"ABC"})
        tape.check_identity("ABC", "2026-06-03", "sid-b", set())
        self.assertEqual(tape.changed, {"ABC"})
        tape.stream.close()

    def test_asof_raw_uses_no_scale_and_rejects_price_mismatch(self):
        db = self.create_source(True)
        self.cfg.update(market=True, symbols=[], signalSource="market")
        db.execute(
            "UPDATE metadata SET value=? WHERE key='priceAdjustment'",
            [json.dumps("asof_raw")],
        )
        db.commit()
        with self.assertRaisesRegex(ValueError, "缺少行情清单"):
            self.freeze()
        for k in ("raw", "actions"):
            p = self.path / (k + ".parquet")
            p.write_bytes(b"fixture")
            self.files[k] = [str(p)]
        manifest = [
            [p, Path(p).stat().st_size, Path(p).stat().st_mtime_ns]
            for group in self.files.values()
            for p in group
        ]
        db.execute(
            "INSERT INTO metadata VALUES ('prices_manifest',?)", [json.dumps(manifest)]
        )
        db.commit()
        self.assertEqual(
            archive.catalog(self.db, "market")["priceAdjustment"], "asof_raw"
        )
        result = self.freeze()
        self.assertEqual(result["priceAdjustment"], "asof_raw")
        tape = archive.SignalTape(*self.stream(result), self.feed)
        rows = tape.at_close(DAYS[0], {"ABC": Bar(50, 51, 49, 50.0001, 10)})
        self.assertEqual(rows["ABC"]["v0_lo"], 48)
        self.assertEqual(tape.stats["scaled"], 0)
        self.assertEqual(tape.stats["checkedRaw"], 1)
        self.assertEqual(tape.stats["priceAdjustment"], "asof_raw")
        with self.assertRaisesRegex(ValueError, "原价不一致"):
            tape.at_close(DAYS[1], {"ABC": Bar(80, 100, 80, 100, 10)})
        tape.stream.close()
        Path(self.files["raw"][0]).write_bytes(b"another")
        with self.assertRaisesRegex(ValueError, "日线"):
            self.freeze()

    @unittest.skipUnless(
        os.getenv("LAB_RUNTIME") and sys.platform == "darwin",
        "optional local LEAN integration",
    )
    def test_synthetic_auction_and_protection_in_lean(self):
        # Fully synthetic OHLC, including an intentionally unreadable all-mode
        # partition. An as-of execution must never open that partition.
        runtime = Path(os.environ["LAB_RUNTIME"]).resolve(strict=True)
        db = self.create_source(True)
        db.execute("DELETE FROM signals")
        days = DAYS + ["2026-06-03", "2026-06-04"]
        bar_rows = []
        for sym in ["SPY", "QQQ", "AAPL", "NVDA", "MRNA", "AMD", "SPLT"]:
            for i, d in enumerate(days):
                o, h, l, c, v = (100, 101, 99, 100, 100000)
                if i == 1:
                    o, h, l, c, v = {
                        "AAPL": (105, 110, 88, 92, 100000),
                        "NVDA": (99, 105, 98, 102, 100000),
                        "MRNA": (100, 104, 97, 102, 100000),
                        "AMD": (100, 100, 100, 100, 0),
                    }.get(sym, (o, h, l, c, v))
                if i == 2 and sym == "MRNA":
                    o, h, l, c, v = (106, 108, 92, 95, 100000)
                scale = 3 if sym == "SPLT" and i >= 2 else 1
                if scale == 3:
                    o, h, l, c = (318, 322, 310, 312)
                quote = "MRNX" if i >= 2 and sym == "MRNA" else sym
                bar_rows.append((d, quote, o, h, l, c, v))
                if sym in ("SPY", "QQQ"):
                    continue
                row = signal(
                    d,
                    symbol=quote,
                    asset_id=quote,
                    close=c,
                    v0_lo0=95 * scale,
                    v0_lo=95 * scale,
                    v0_hi0=115 * scale,
                    v0_hi=115 * scale,
                    v19_signal=int(i == 0),
                    v19_first=int(i == 0),
                )
                db.execute(
                    "INSERT INTO signals VALUES("
                    + ",".join("?" for _ in range(len(row) + 1))
                    + ")",
                    [d, *[row[k] for k in archive.COLUMNS], "hidden"],
                )
        raw = self.path / "year=2026/data_0.parquet"
        raw.parent.mkdir()
        actions = self.path / "actions.parquet"
        with _duckdb.connect() as sql:
            sql.execute(
                "CREATE TABLE bars(trade_date DATE,symbol TEXT,open DOUBLE,high DOUBLE,low DOUBLE,close DOUBLE,volume BIGINT)"
            )
            sql.executemany("INSERT INTO bars VALUES(?,?,?,?,?,?,?)", bar_rows)
            sql.execute(
                "COPY (SELECT *, 'raw' adjustment, 1 ingested_at,'S' feed FROM bars) TO ? (FORMAT PARQUET)",
                [str(raw)],
            )
            sql.execute(
                "COPY (SELECT DISTINCT trade_date FROM bars) TO ? (FORMAT PARQUET)",
                self.files["calendar"],
            )
            sql.execute("""CREATE TABLE acts(ex_date VARCHAR,effective_date VARCHAR,process_date VARCHAR,
                symbol VARCHAR,action_type VARCHAR,rate DOUBLE,new_rate DOUBLE,old_rate DOUBLE,
                payable_date VARCHAR,action_id VARCHAR,ingested_at VARCHAR,
                related_symbol VARCHAR,cusip VARCHAR,related_cusip VARCHAR,cash_rate DOUBLE)""")
            sql.execute(
                """INSERT INTO acts VALUES (NULL,NULL,'2026-06-03','MRNA',
                'name_change',NULL,NULL,NULL,NULL,'transfer-1',NULL,
                'MRNX','82003F309','82003F309',NULL)"""
            )
            sql.execute(
                """INSERT INTO acts (ex_date,process_date,symbol,action_type,new_rate,old_rate,action_id)
                VALUES ('2026-06-03','2026-06-03','SPLT','reverse_split',1,3,'split-1')"""
            )
            for s in ("MRNX", "SPY"):
                sql.execute(
                    """INSERT INTO acts VALUES ('2026-06-03',NULL,'2026-06-04',?,
                    'cash_dividend',.25,NULL,NULL,'2026-06-04',?,NULL,NULL,NULL,NULL,NULL)""",
                    [s, s],
                )
            sql.execute("COPY acts TO ? (FORMAT PARQUET)", [str(actions)])
        self.files.update(raw=[str(raw)], actions=[str(actions)])
        manifest = [
            [p, Path(p).stat().st_size, Path(p).stat().st_mtime_ns]
            for f in self.files.values()
            for p in f
        ]
        db.execute(
            "UPDATE metadata SET value=? WHERE key='priceAdjustment'",
            [json.dumps("asof_raw")],
        )
        db.execute(
            "INSERT INTO metadata VALUES ('prices_manifest',?)", [json.dumps(manifest)]
        )
        db.commit()
        code = """def on_close(ctx):
    if ctx.date < '2026-06-04' and any(a[1] not in ('rename','split') for a in ctx.actions):
        raise ValueError('dividend leaked before publication')
    if ctx.date < '2026-06-03' and (ctx.actions or 'MRNX' in ctx.bars):
        raise ValueError('ticker change leaked before publication')
    if ctx.date >= '2026-06-03' and ('MRNA' in ctx.signals or 'MRNA' in ctx.bars):
        raise ValueError('old ticker must not persist after the exit')
    if ctx.date == '2026-06-04' and not any(a[1]=='late_dividend' for a in ctx.actions):
        raise ValueError('missing dividend')
    for s,r in ctx.signals.items():
        if r['day']!=ctx.date or 'future_result' in r:
            raise ValueError('unexpected projection')
        if r['v19_first']:
            ctx.channel_entry(s, .2, version='1.9', skip_mid=True, take_mid=True)
"""
        strategy = store.save_strategy(
            self.db, dict(name="fixture", project={"main.py": code})
        )
        self.cfg.update(
            market=True,
            symbols=[],
            end=days[-1],
            signalSource="market",
            slipBps=5,
            feeBps=5,
            feeMin=1,
            maxDays=2,
        )
        job = store.handle(
            self.db,
            "submit",
            dict(
                items=[dict(id=strategy["id"], version=1, config=self.cfg)],
                files=self.files,
            ),
        )[0]
        run = self.path / "sandbox"
        run.mkdir()
        job.update(
            files=self.files,
            channelSnapshot=store.handle(
                self.db, "channel_snapshot", dict(id=job["id"], directory=str(run))
            ),
        )
        q = lambda p: json.dumps(str(p), ensure_ascii=False)
        policy = '(version 1)(allow default)(deny network*)(deny process-fork)(deny file-write*)(allow file-write-data (literal "/dev/null"))'
        policy += '(deny file-read-data (subpath "/Users")(subpath "/Volumes")(subpath "/private/var/folders")(subpath "/private/tmp"))'
        policy += f"(allow file-read-data (subpath {q(runtime)})(subpath {q(run)})"
        policy += "".join(
            f"(literal {q(p)})"
            for k, group in self.files.items()
            for p in group
            if k != "all"
        )
        policy += f")(allow file-write* (subpath {q(run)}))"
        proc = subprocess.run(
            [
                "/usr/bin/sandbox-exec",
                "-p",
                policy,
                str(runtime / "runtime/bin/python3.13"),
                "-IBu",
                str(runtime / "lab/worker.py"),
            ],
            cwd=run,
            input=json.dumps(job),
            text=True,
            capture_output=True,
            timeout=120,
            env={"LANG": "en_US.UTF-8", "TMPDIR": str(run)},
        )
        problems = [r for r in proc.stdout.splitlines() if "Error" in r or "error" in r]
        self.assertEqual(
            proc.returncode, 0, str(problems[-5:])[:1500] + proc.stderr[-350:]
        )
        result = json.loads((run / "report.json").read_text())
        self.assertEqual(result["audit"]["channels"]["scaled"], 0)
        self.assertEqual(result["audit"]["channels"]["skippedOpen"], 1)
        self.assertEqual(result["audit"]["channels"]["entered"], 3)
        self.assertEqual(result["audit"]["channels"]["sameDayExits"], 1)
        self.assertEqual(result["audit"]["execution"]["checkedPrices"], 6)
        self.assertGreater(
            result["days"][1]["openInvested"], result["days"][1]["invested"]
        )
        trades = {t["symbol"]: t for t in result["trades"]}
        self.assertEqual(set(trades), {"NVDA", "MRNA", "SPLT"})
        self.assertAlmostEqual(trades["SPLT"]["entryQty"], 190)
        self.assertEqual(trades["SPLT"]["qty"], 63)
        self.assertAlmostEqual(trades["SPLT"]["split"], 1 / 3)
        self.assertAlmostEqual(trades["SPLT"]["splitCash"], 100)
        self.assertAlmostEqual(result["audit"]["execution"]["cashInLieu"], 100)
        self.assertAlmostEqual(
            trades["SPLT"]["gross"],
            63 * trades["SPLT"]["exit"] + 100 - 190 * trades["SPLT"]["entry"],
        )
        self.assertEqual(trades["NVDA"]["days"], 1)
        self.assertAlmostEqual(trades["NVDA"]["entry"], 99.0495)
        self.assertAlmostEqual(trades["NVDA"]["exit"], 105)
        self.assertEqual(trades["MRNA"]["phase"], "open")
        self.assertEqual(trades["MRNA"]["exitSymbol"], "MRNX")
        self.assertEqual(
            result["audit"]["renames"],
            [
                dict(
                    date=days[2],
                    symbol="MRNA",
                    quoteSymbol="MRNX",
                    cusip="82003F309",
                    qty=trades["MRNA"]["qty"],
                    close=95,
                    actionId="transfer-1",
                )
            ],
        )
        self.assertAlmostEqual(trades["MRNA"]["exit"], 105.947)
        income = trades["MRNA"]["qty"] * 0.25
        self.assertAlmostEqual(trades["MRNA"]["income"], income)
        self.assertAlmostEqual(
            result["days"][3]["equity"] - result["days"][2]["equity"], income
        )
        self.assertAlmostEqual(result["days"][2]["bench"]["SPY"], 100000.0)
        self.assertAlmostEqual(result["days"][3]["bench"]["SPY"], 100250.0)
        self.assertEqual(result["audit"]["execution"]["lateDistributions"], 1)

    def test_catalog_cache_and_dynamic_session_count(self):
        db = self.create_source(True)
        db.execute("CREATE TABLE sessions(day TEXT, scanned INTEGER)")
        db.executemany("INSERT INTO sessions VALUES(?,1)", [(day,) for day in DAYS])
        cached = dict(
            start=DAYS[0],
            end=DAYS[-1],
            days=2,
            rows=2,
            v18=1,
            v19=0,
            both=0,
            symbols=["ABC"],
        )
        db.execute(
            "INSERT INTO metadata VALUES ('lab_catalog',?)", [json.dumps(cached)]
        )
        db.commit()
        result = archive.catalog(self.db, "market")
        self.assertTrue(result["ready"])
        self.assertEqual({k: result[k] for k in cached}, cached)
        db.execute("UPDATE sessions SET scanned=3 WHERE day=?", [DAYS[0]])
        db.commit()
        self.cfg.update(market=True, symbols=[], signalSource="market")
        with self.assertRaisesRegex(ValueError, "行数"):
            self.freeze()

    def test_snapshot_is_immutable_across_model_change_and_replay(self):
        base = store.save_strategy(
            self.db, dict(name="test", project={"main.py": "def on_close(ctx): pass"})
        )

        def submit(item):
            return store.handle(
                self.db, "submit", dict(files=self.files, items=[item])
            )[0]["id"]

        item = dict(id=base["id"], version=base["version"], config=self.cfg)
        first = submit(item)
        same = submit(item)
        self.assertEqual(
            self.db.execute("SELECT count(*) FROM channel_chunks").fetchone()[0], 2
        )
        self.source.execute("UPDATE signals SET v19_shape=30 WHERE day=?", [DAYS[0]])
        self.source.commit()
        second = submit(item)
        again = submit(dict(fromRun=first, config=self.cfg))

        def stamp(job):
            return store.get(self.db, "run", job)["manifest"]["channels"]["fingerprint"]

        self.assertEqual(stamp(first), stamp(same))
        self.assertEqual(stamp(first), stamp(again))
        self.assertNotEqual(stamp(first), stamp(second))
        self.assertEqual(
            self.db.execute("SELECT count(*) FROM channel_chunks").fetchone()[0], 3
        )
        for job in (same, first, again):
            store.handle(self.db, "finish", dict(id=job, status="中断"))
            store.handle(self.db, "delete", dict(id=job, kind="run"))
        self.assertEqual(
            self.db.execute("SELECT count(*) FROM channel_chunks").fetchone()[0], 2
        )
        self.stream(dict(fingerprint=stamp(second)))
        with open(self.files["all"][0], "ab") as out:
            out.write(b"\0")
        with self.assertRaisesRegex(ValueError, "数据版本"):
            submit(dict(fromRun=second, config=self.cfg))

    def test_reject_changed_prices(self):
        self.source.execute("INSERT INTO metadata VALUES('prices_manifest','[]')")
        self.source.commit()
        with self.assertRaisesRegex(ValueError, "日线"):
            self.freeze()

    def test_legacy_configs_are_opt_in_only(self):
        self.assertFalse(validate({})["dayProtection"])
        self.assertFalse(validate({})["signals"])
        for bad in [
            dict(signals=True, market=True, symbols=[]),
            dict(signals=True, mode="all"),
            dict(dayProtection=True, execution="close"),
            dict(signals=True, symbols=["A", "A"]),
            dict(signals=1),
        ]:
            with self.assertRaises(ValueError):
                validate(bad)


if __name__ == "__main__":
    unittest.main()
