"""One bounded IPC operation. A single lock protects off-screen model/index work."""

from __future__ import annotations

import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    __package__ = "channels"

import contextlib
import datetime as dt
import fcntl
import json
import os
import re
import traceback

from . import desk
from . import reviews as rv


def read_status(root):
    path = root / "progress.json"
    if not path.exists():
        return {}
    result = json.loads(path.read_text())
    if result.get("running"):
        try:
            os.kill(int(result["pid"]), 0)
        except ProcessLookupError:
            return {"running": False, "error": "上次更新已中断，可重试。旧版仍然可用。"}
    return result


def job(root, fn):
    with (root / "work.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return read_status(root)
        flag = root / "cancel"
        flag.unlink(missing_ok=True)

        def report(**detail):
            state = dict(pid=os.getpid(), stamp=rv.now(), **detail)
            tmp = root / "progress.tmp"
            tmp.write_text(rv.encode(state))
            tmp.replace(root / "progress.json")
            return state

        try:

            def progress(note, n, total):
                if flag.exists():
                    raise InterruptedError("已取消，保留原结果")
                report(running=True, note=note, n=n, total=total)

            progress("核对输入", 0, 1)
            result = fn(progress)
            return report(running=False, note=result)
        except Exception as e:
            report(running=False, error=str(e)[:350])
            raise


def update(data, root, progress, force):
    from . import index, snapshots

    folder = index.source_path(data)
    rev = index.revision(folder)
    code = snapshots.pipeline()
    catalogs = desk.catalog(root)
    with contextlib.closing(index.duckdb.connect(config={"threads": "2"})) as db:
        clock = index.exchange_days(db, folder)
    inputs = None
    results = []
    staged = []
    try:
        for pool, file in (("fixed", "signals.sqlite"), ("market", "market.sqlite")):
            current = catalogs.get(pool)
            market = pool == "market"
            old = root / file
            meta = snapshots.metadata(old) if current else {}
            if current and current["source"] != str(folder.resolve()) and not force:
                raise ValueError("行情目录已切换，请在反转页手动更新，原库将保留快照")
            if (
                current
                and meta.get("inputRevision") == rev
                and meta.get("pipeline") == code
                and current["days"][-1] == clock[-1]
            ):
                continue
            first = (
                current["days"][0]
                if current
                else ("2016-01-01" if market else "2026-06-01")
            )
            if current and clock[-1] < current["days"][-1]:
                raise ValueError("行情结束日早于现有库，已保留旧信号")
            if inputs is None:
                inputs = snapshots.capture(folder, progress)
            temp = root / ("pending-" + file)
            for suffix in ("", "-journal", "-shm", "-wal"):
                Path(str(temp) + suffix).unlink(missing_ok=True)
            label = "市场" if market else "100 股"
            staged.append((current, temp, old))

            def notify(d, n, t, label=label):
                progress(label + " · " + d, n, t)

            snapshots.build(old, temp, inputs, market, first, notify)
            results.append(label)
        if staged:
            progress("发布已校验信号", 1, 1)
            if index.revision(folder) != rev or snapshots.pipeline() != code:
                raise ValueError("行情或模型已变动，请重新更新")
            for current, temp, old in staged:
                if old.exists():
                    arc = root / "archive"
                    arc.mkdir(exist_ok=True)
                    prior = arc / (
                        current["revision"][:12]
                        + "-"
                        + current["days"][-1]
                        + "-"
                        + old.name
                    )
                    if not prior.exists():
                        os.link(old, prior)
            for current, temp, old in staged:
                temp.replace(old)
    finally:
        for _, temp, _ in staged:
            temp.unlink(missing_ok=True)
    return ("、".join(results) + "已更新至 " if results else "已核对至 ") + clock[-1]


def history(db, p):
    src = p.get("source", "")
    pattern = p.get("text", "").strip().upper()
    rows = db.execute(
        """select source,ref,symbol,day,summary from legacy
      where (?='' or source=?) and (instr(upper(symbol),?)>0 or instr(day,?)>0 or instr(upper(summary),?)>0)
      order by day desc, symbol, source limit 1000""",
        (src, src, pattern, pattern, pattern),
    ).fetchall()
    return [dict(r) for r in rows]


def request(data, p):
    if not isinstance(p, dict) or p.get("version") != 7:
        raise ValueError("通道研究协议不匹配")
    op = p["op"]
    root = data / "Reversal/v7"
    root.mkdir(exist_ok=True, parents=True, mode=0o700)
    if op == "progress":
        return read_status(root)
    if op == "cancel":
        (root / "cancel").touch()
        return {"ok": True}
    with contextlib.closing(rv.open_db(root)) as learn:
        if op == "info":
            return {
                "catalog": desk.catalog(root),
                "tags": rv.tags(learn),
                "state": rv.status(learn),
                "progress": read_status(root),
            }
        if op in ("tick", "refresh"):
            return job(
                root, lambda progress: update(data, root, progress, op == "refresh")
            )
        if op == "train":
            if not p.get("manual", True) and (
                not rv.get(learn, "auto", True) or rv.get(learn, "pending", 0) < 10
            ):
                return read_status(root)

            def run(progress):
                progress("按公司和时间分组验证", 0, 1)
                rv.evaluate(learn, root, p.get("manual", True))
                return "训练检查完成"

            return job(root, run)
        if op == "center":
            return rv.center(learn)
        if op == "records":
            return rv.records(learn, p.get("text", ""), p.get("offset", 0))
        if op == "backup":
            return rv.backup(learn, Path.home() / "Downloads")
        if op == "switch":
            return rv.switch(learn, p.get("mode"))
        if op == "auto":
            rv.put(learn, "auto", bool(p.get("on")))
            return rv.status(learn)
        if op == "tag":
            return rv.add_tag(learn, p["name"], p["skill"], p["sign"])
        if op == "history":
            return history(learn, p)
        if op == "audit":
            sql = """select id,stamp,previous,doc,pool,seen,aided,undo from revisions
              where symbol=? and day=? order by id desc limit 50"""
            return [
                {**dict(r), "doc": json.loads(r["doc"])}
                for r in learn.execute(sql, (p["symbol"], p["day"]))
            ]
        if p.get("pool") not in desk.POOLS:
            raise ValueError("请选择股票池")
        if (
            not isinstance(p.get("day"), str)
            or dt.date.fromisoformat(p["day"]).isoformat() != p["day"]
        ):
            raise ValueError("请选择交易日")
        with contextlib.closing(desk.connect(root, p["pool"])) as db:
            if op == "board":
                return desk.board(db, learn, p)
            if op == "rounds":
                return desk.rounds(db, learn, p)
            if not re.fullmatch(r"[A-Z][A-Z0-9.-]{0,14}", p.get("symbol", "")):
                raise ValueError("请选择有效的股票代码")
            if op in ("card", "reveal"):
                return desk.card(db, learn, p)
            if op in ("save", "undo"):
                return desk.commit(db, learn, p)
    raise ValueError("不支持的操作")


def dispatch(path, params):
    try:
        return rv.encode(request(path, json.loads(params)))
    except Exception as exc:  # noqa: BLE001 - keep unexpected worker errors inside the JSON boundary.
        if os.environ.get("STN_CHANNEL_TRACE"):
            traceback.print_exc()
        return rv.encode({"error": (str(exc) or "任务未完成")[:500]})


if __name__ == "__main__":
    os.umask(0o077)
    path = Path(os.environ["STN_CHANNEL_BASE"]).resolve()
    if sys.argv[1:] == ["--reader"]:
        for line in sys.stdin.buffer:
            print(dispatch(path, line), flush=True)
    else:
        print(dispatch(path, sys.stdin.buffer.read()))
