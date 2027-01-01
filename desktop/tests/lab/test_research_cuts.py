"""End-to-end research snapshot -> candidate template tests. Uses private ledgers only."""

import copy
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import _duckdb

BASE = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(BASE / "lab"), str(BASE / "research" / "integrated")]
import catalyst_lab
import store
import strategy
from common import Store


class ResearchCuts(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.research = Store(self.root / "Research" / "Integrated")
        self.addCleanup(self.research.db.close)
        (self.root / "Lab").mkdir()
        self.db = sqlite3.connect(self.root / "Lab" / "lab.sqlite")
        self.addCleanup(self.db.close)
        store.init(self.db)
        self.days = ["2024-06-17", "2024-06-18", "2024-06-20", "2024-06-21"]
        cal = str(self.root / "calendar.parquet")
        with _duckdb.connect() as db:
            db.execute("CREATE TABLE sessions AS SELECT unnest(?) AS trade_date", [self.days])
            db.execute("COPY sessions TO ? (FORMAT PARQUET)", [cal])
        self.data = {
            "symbol": "AAPL",
            "start": self.days[1],
            "end": self.days[-1],
            "cuts": {},
            "calendar": [cal],
        }
        for i, score in ((0, 0.05), (2, -0.04)):
            # 00:30 UTC is still the previous NY day during daylight saving time.
            seen = self.days[i + 1] + "T00:30:00.000003+00:00"
            with patch.object(catalyst_lab, "_now", return_value=seen):
                x = catalyst_lab.archive(
                    self.research,
                    "AAPL",
                    self.days[i] + "T18:00:00Z",
                    {"excess5": score, "novelty": None, "ret1": 0.012},
                )
            self.data["cuts"][self.days[i + 1]] = {
                "available": x["available"],
                "features": {"excess5": score, "ret1": 0.012},
            }

    def test_inert_template_with_explicit_opt_in(self):
        s = store.handle(self.db, "research_cuts", self.data)
        self.assertEqual(s["check"]["issues"], [])
        self.assertFalse(s["check"]["native"])
        self.assertFalse(s["check"]["params"]["enabled"])
        self.assertEqual(store.listing(self.db, "run"), [])
        preset = store.listing(self.db, "preset")[0]
        self.assertEqual(s["id"], preset["strategyId"])
        self.assertEqual(preset["config"]["symbols"], ["AAPL"])
        self.assertEqual(preset["config"]["start"], self.days[1])
        self.assertEqual(preset["config"]["end"], self.days[3])
        meta_path, original = list(sys.meta_path), sys.modules.get("strategy_main")
        self.addCleanup(lambda: sys.meta_path.__setitem__(slice(None), meta_path))
        self.addCleanup(
            lambda: (
                sys.modules.pop("strategy_main", None)
                if original is None
                else sys.modules.update(strategy_main=original)
            )
        )
        for enabled in (False, True):
            on_close, params = strategy.load(s["project"], {"enabled": enabled})
            for i, day in enumerate(self.days):
                engine = SimpleNamespace(
                    cfg={},
                    date=day,
                    positions={"AAPL": {"qty": 10}},
                    state={},
                    cash=1000,
                    receivable=0,
                    nav=lambda: 2000,
                    history={},
                )
                ctx = strategy.Context(engine, {"AAPL": True}, params, True)
                on_close(ctx)
                self.assertEqual(bool(ctx.candidates), i in (1, 3))
                if ctx.candidates:
                    self.assertEqual(ctx.candidates[0]["factors"], self.data["cuts"][day]["features"])
                self.assertEqual(bool(ctx.requests), enabled and i in (1, 3))
                if ctx.requests:
                    self.assertEqual(ctx.requests[0]["weight"], 0.1 if i == 1 else 0)
        job = store.prepare(self.db, {"id": s["id"], "version": 1, "config": preset["config"]})
        store.handle(self.db, "save", {**s, "project": {"main.py": "def on_close(ctx): pass"}})
        self.assertEqual(store.get(self.db, "snapshot", job["id"]), s["project"])

    def test_rejects_altered_ipc_and_nontrading_dates(self):
        saved = store.listing(self.db, "strategy")
        bad = [
            {"symbol": "AAPL'\nraise Exception()"},
            {"symbol": "MSFT"},
            {"start": self.days[0]},
            {"cuts": {}},
        ]
        for d in (self.days[0], "2024-06-19", "2024-06-22", self.days[2], "2099-07-07"):
            bad.append({"start": d, "end": d, "cuts": {d: self.data["cuts"][self.days[1]]}})
        for item in bad:
            with self.subTest(item=item), self.assertRaises(ValueError):
                store.handle(self.db, "research_cuts", {**self.data, **item})
        for key, value in [
            ("features", {'x")\nimport os': 5}),
            ("features", {"excess5": 0.05, "ret1": float("nan")}),
            ("features", {"excess5": 0.06, "ret1": 0.012}),
            ("features", {"excess5": True, "ret1": 0.012}),
            ("available", "2024-06-18T11:30:00-04:00"),
            ("available", "2024-06-17"),
            ("available", "2024-06-17T19:00:00+00:00"),
        ]:
            data = copy.deepcopy(self.data)
            data["cuts"][self.days[1]][key] = value
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                store.handle(self.db, "research_cuts", data)
        self.assertEqual(store.listing(self.db, "strategy"), saved)
        self.assertEqual(store.listing(self.db, "preset"), [])

    @unittest.skipUnless(
        os.getenv("LAB_RUNTIME") and os.getenv("LAB_SOURCE") and sys.platform == "darwin",
        "optional macOS LEAN sandbox smoke test",
    )
    def test_sandbox_lean(self):
        runtime = Path(os.environ["LAB_RUNTIME"]).resolve(strict=True)
        source = Path(os.environ["LAB_SOURCE"]).resolve(strict=True) / "parquet"
        paths = {
            "raw": [str(x) for x in sorted(source.glob("daily_bars_raw/year=2024/*.parquet"))],
            "calendar": [str(source / "calendar/us_trading_calendar.parquet")],
            "actions": [str(source / "corporate_actions/corporate_actions.parquet")],
            "master": [str(source / "security_master/current.parquet")],
        }
        s = store.handle(self.db, "research_cuts", {**self.data, "calendar": paths["calendar"]})
        cfg = store.listing(self.db, "preset")[0]["config"]
        job = store.prepare(self.db, {"id": s["id"], "version": 1, "config": cfg}, files=paths)
        job["files"] = paths
        run = (self.root / "worker").resolve()
        run.mkdir()
        allowed = "".join(
            "(literal " + json.dumps(p, ensure_ascii=False) + ")" for group in paths.values() for p in group
        )
        policy = f"""(version 1)(allow default)(deny network*)(deny file-write*)(deny process-fork)
          (allow file-write-data (literal "/dev/null"))
          (deny file-read-data (subpath "/Users")(subpath "/Volumes")(subpath "/private/var/folders")
             (subpath "/private/tmp")(subpath "/Applications"))
          (allow file-read-data (subpath "/System")(subpath "/usr/lib")(subpath "/dev")
            (subpath "/private/var/db/timezone")(literal "/private/etc/localtime")
            (subpath {json.dumps(str(runtime), ensure_ascii=False)}) {allowed} (subpath {json.dumps(str(run))}))
          (allow file-write* (subpath {json.dumps(str(run))}))"""
        result = subprocess.run(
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
            check=False,
            timeout=120,
            env={"LANG": "en_US.UTF-8", "TMPDIR": str(run)},
        )
        self.assertEqual(result.returncode, 0, result.stdout[-1800:] + result.stderr[-900:])
        report = json.loads((run / "report.json").read_text())
        self.assertTrue(report["version"].startswith("LEAN/"))
        self.assertFalse(report["orders"])
        self.assertFalse(report["trades"])
        self.assertEqual([r["date"] for r in report["days"] if r["candidates"]], [self.days[1], self.days[3]])
        self.assertEqual(report["days"][0]["candidates"][0]["factors"]["excess5"], 0.05)
