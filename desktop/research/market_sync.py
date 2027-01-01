"""Observe the installed QuantData service; never run scripts from a selected dataset."""

import contextlib
import fcntl
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import time

BASE = Path.home() / "QuantData/US_Equities"


def read(db):
    return contextlib.closing(
        sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)
    )


def locked(base):
    try:
        lock_file = (base / "staging/intraday.lock").open("rb")
    except FileNotFoundError:
        # Older or partially initialized installations may not have created
        # the advisory lock yet. Treat that as unlocked and let the worker
        # perform its own readiness checks.
        return False
    with lock_file as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        return False


def wake():
    return (
        subprocess.run(
            [
                "/bin/launchctl",
                "kickstart",
                f"gui/{os.getuid()}/local.{Path.home().name}.intraday.worker",
            ],
            timeout=6,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        ).returncode
        == 0
    )


def status(p, e):
    base = BASE.resolve()
    config = e.ROOT.parent / "source"
    selected = Path(config.read_text().strip()).resolve() if config.exists() else base
    if (
        selected not in (base, base / "parquet", base.parent)
        or not (base / "db/intraday.sqlite3").is_file()
    ):
        return dict(mode="external", label="当前目录未绑定本机行情服务")
    with read(base / "db/intraday.sqlite3") as c:
        settings = {
            k: json.loads(v)
            for k, v in c.execute(
                "select key,value from settings where key in ('full_done','through','alarm','status','desired','next_due','pending_end','pid','phase')"
            )
        }
        pending = settings.get("pending_end")
        completed, total = (0, 0)
        if pending:
            completed, total = c.execute(
                "select count(*) filter(where state in ('done','invalid','split')),count(*) from jobs where phase=3 and hi=?",
                (pending,),
            ).fetchone()
    with read(base / "db/state.sqlite3") as c:
        day = c.execute(
            "select last_date from watermarks where dataset='daily_bars'"
        ).fetchone()
        run = c.execute(
            "select run_key,end_date,status from runs where mode='incremental' order by started_at desc limit 1"
        ).fetchone()
        count = (
            c.execute(
                "select count(*) from batch_checkpoints where run_key=? and status='done'",
                (run[0],),
            ).fetchone()[0]
            if run and run[2] == "running"
            else 0
        )
    now = int(time.time())
    due = settings.get("next_due", 0)
    through = settings.get("through")
    out = dict(
        daily=day and day[0],
        minute=through,
        next=due,
        checked=now,
        pending=pending or (run[1] if run and run[2] == "running" else None),
        total=total,
        completed=completed,
        batches=count,
    )
    if not settings.get("full_done") or not day or not through:
        return dict(out, mode="external", label="等待全量行情库就绪")
    if settings.get("desired") != "run":
        return dict(out, mode="paused", label=settings.get("alarm") or "行情服务已暂停")
    if locked(base):
        return dict(out, mode="busy", label=settings.get("status") or "行情同步中")
    if pending or now >= due:
        # The worker double checks the ledger, official session calendar and
        # writer lock. Never override a pause or kick a second concurrent job.
        last = e.cached("market:wake")[0]
        if now - last >= 90:
            e.store("market:wake", True)
            if not wake():
                return dict(out, mode="error", label="无法启动本机行情服务")
        return dict(out, mode="busy", label="正在检查到期交易日")
    if day[0] != through:
        return dict(out, mode="error", label="日线与分钟线尚未对齐")
    return dict(out, mode="ready", label="已核验至 " + through)
