"""RL/1 fixed dispatch. No file paths or shell commands accepted over IPC."""

import sys, os, json, time, subprocess, fcntl, datetime as dt
from pathlib import Path

os.umask(0o077)
sys.path.insert(0, str(Path(__file__).resolve().parent))
from live import *

ROOT.mkdir(exist_ok=True, parents=True)
JOBS = ROOT / "jobs"
JOBS.mkdir(exist_ok=True)


def token():
    return dt.datetime.now().strftime("%Y%m%d%H%M%S%f")


def jobfile(key):
    directory(key)
    return JOBS / (key + ".json")


def options(o, m):
    if "symbols" in o and o.get("symbols") and not symbols(o["symbols"]):
        raise ValueError("无有效股票代码")
    if o.get("pool") == "all" and o["op"] == "train":
        raise ValueError("全历史训练请指定研究池，全库可分批扫描")
    names = m.pool() if o.get("pool") == "all" else symbols(o.get("symbols", []))
    sector = next(iter(symbols([o.get("sector")])), None)
    return dict(
        o,
        symbols=names
        or (
            ["AAPL", "MSFT", "AMD", "NVDA", "MRNA"]
            if o.get("op") == "train"
            else watch()
        ),
        sector=sector,
    )


def audit(m, o):
    out = []
    for batch in group(o["symbols"], 12):
        out.extend(m.load(batch, m.days[-65], m.last)[1])
    return dict(
        allSymbols=len(m.pool()),
        published=int(
            m.db.execute(
                "select sum(num_rows) from parquet_file_metadata(?)",
                [m.files["minutes"]],
            ).fetchone()[0]
        ),
        last=m.last,
        fp=m.fp,
        sample=out,
        schemas={
            k: list(
                m.db.execute("select * from read_parquet(?) limit 0", [p[0]])
                .df()
                .columns
            )
            if p
            else []
            for k, p in m.files.items()
        },
    )


def cases(m):
    import csv, random

    requested = {
        "NVDA": ["2026-12-11", "2026-12-16", "2026-12-17", "2026-12-18"],
        "MRNA": ["2026-12-28", "2026-12-29", "2026-12-30"],
    }
    start = "2026-10-01"
    names = list(requested) + random.Random(731).sample(
        ["AAPL", "MSFT", "AMD", "AMZN", "TSLA", "GOOGL", "META"], 4
    )
    tab, aud = m.load(names, start, m.last)
    events = []
    examples = {}
    for s in names:
        v, d, br = tab[s]
        paths = Paths(m, v)
        a = aggregate(v, 30).set_index("stamp")
        for r in decisions(m, s, v, d, br):
            q = paths.label(r)
            b = a.loc[r["at"]]
            item = dict(
                symbol=s,
                time=r["at"],
                **{k: float(b[k] / b.factor) for k in "ohlc"},
                S=r["S"],
                lo=r["lo"],
                hi=r["hi"],
                speed=r["features"]["speed"],
                state=r["state"],
                signals="/".join(r["signals"]),
                entry=q.get("entry_at"),
                price=q.get("P0"),
                outcome=q.get("status"),
                label=q.get("y") if q.get("status") == "确定" else None,
                label_end=q.get("label_end"),
            )
            if s in requested and r["day"] in requested[s]:
                events.append(item)
            elif s not in requested and q["status"] == "确定":
                if "局部转涨" in r["signals"]:
                    examples.setdefault(str(q["y"]), item)
                if not r["signals"] and r["state"] == "正常":
                    examples.setdefault("none", item)
    events.extend(examples.values())
    if not events:
        raise ValueError("指定区间无数据")
    dest = ROOT / ("cases-" + token() + ".csv")
    with dest.open("w", encoding="utf-8-sig") as file:
        w = csv.DictWriter(file, fieldnames=list(events[0]))
        w.writeheader()
        w.writerows(events)
    return dict(
        csv=dest.name,
        audit=aud,
        events=[e for e in events if e["signals"]],
        examples=examples,
    )


def status():
    jobs = [read(p) for p in sorted(JOBS.glob("*.json"), reverse=True)[:20]]
    for j in jobs:
        if j["state"] in ("running", "queued") and "pid" in j:
            try:
                os.kill(j["pid"], 0)
            except ProcessLookupError:
                j.update(state="interrupted")
    return dict(jobs=jobs, runs=runs(), active=current().name if current() else None)


def spawn(key):
    subprocess.Popen(
        [sys.executable, "-IBu", str(HERE / "worker.py"), "_work", key],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def queue(o):
    key = token()
    write(
        jobfile(key),
        dict(key=key, op=o["op"], state="queued", message="等待本地计算", options=o),
    )
    spawn(key)
    return {"key": key}


def task(key):
    p = jobfile(key)
    waiting = read(p)
    if waiting["state"] != "queued":
        return
    waiting.update(pid=os.getpid())
    write(p, waiting)
    with (ROOT / "queue.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        j = read(p)
        if j["state"] != "queued":
            return
        started = time.monotonic()
        j.update(pid=os.getpid(), state="running")
        write(p, j)
        cancel = JOBS / (key + ".cancel")

        def tick(msg):
            if cancel.exists():
                raise InterruptedError("已安全取消，可恢复")
            if msg:
                j.update(message=msg, seconds=round(time.monotonic() - started, 1))
                write(p, j)
                with (JOBS / (key + ".log")).open("a") as log:
                    print(j["seconds"], msg, file=log)

        try:
            tick("检查已发布分区")
            result = execute(j["options"], tick, key)
            tick("保存输出")
            write(JOBS / (key + ".result"), result)
            j.update(state="done", message="已完成")
        except Exception as e:
            msg = (
                str(e)[:150]
                if isinstance(e, (ValueError, InterruptedError))
                else type(e).__name__ + " · 检查环境和数据，重试或新建实验"
            )
            j.update(
                state="cancelled" if isinstance(e, InterruptedError) else "failed",
                message=msg.replace(str(Path.home()), "~"),
            )
        write(p, j)


def execute(o, tick, key):
    op = o["op"]
    m = Market()
    if op in ("scan", "train", "audit"):
        o = options(o, m)
    if op == "audit":
        r = audit(m, o)
    elif op == "train":
        p = directory(key)
        p.mkdir(exist_ok=True, parents=True)
        r = fit(m, p, o, tick)
    elif op == "scan":
        cache = (
            ROOT
            / "scans"
            / (
                digest(
                    json.dumps(
                        [o, m.fp, code(), str(current())], sort_keys=True
                    ).encode()
                )
                + ".json"
            )
        )
        if (
            cache.exists()
            and m.last < m.now.date().isoformat()
            and not o.get("refresh")
        ):
            r = read(cache)
        else:
            r = scan(m, o, tick)
            write(cache, r)
    elif op == "outcome":
        # Separate explicit retrospective request. Never called by prediction code.
        s = symbols([o["symbol"]])[0]
        start, end, at = bounds(m, o, 35)
        last = m.days[min(m.days.index(end) + 6, len(m.days) - 1)]
        tab, _ = m.load([s], start, last)
        v, d, b = tab[s]
        view = v[v.stamp <= at]
        obs = decisions(m, s, view, d, b)
        if not obs:
            raise ValueError("缺少完整决策柱")
        row = obs[-1]
        label = Paths(m, v).label(row)
        r = dict(
            at=row["at"],
            status=label["status"],
            entry=label.get("entry_at"),
            price=label.get("P0"),
            y=label.get("y") if label["status"] == "确定" else None,
            end=label.get("label_end"),
        )
    elif op in ("neighbors", "replay"):
        r = replay(m, o)
    elif op == "cases":
        r = cases(m)
    elif op == "backtest":
        import sim

        for k in ["bp", "buy", "sell", "cash"]:
            if k in o and not 0 <= float(o[k]) < 1e7:
                raise ValueError("成本和资金参数无效")
        p = current(o.get("run"))
        if not p:
            raise ValueError("请先训练")
        r = sim.run(m, p, o)
        write(p / ("simulation-" + token() + ".json"), r)
    else:
        raise ValueError("未知操作")
    m.check()
    return r


def api(o):
    op = o["op"]
    if o.get("version", 1) != 1:
        raise ValueError("协议升级，请刷新客户端")
    if op in ("doctor", "health"):
        import models

        return dict(
            status(),
            ready=True,
            version=1,
            torch=str(models.torch.__version__),
            mps=models.torch.backends.mps.is_available(),
            source=source().name,
            protocol=code()["protocol.json"],
        )
    if op == "status":
        return status()
    if op == "source":
        return dict(fp=listing(source())[1])
    if op in ("activate", "evaluate"):
        path = current(o.get("run"))
        if not path:
            raise ValueError("暂无已完成实验")
        report = read(path / "manifest.json")
        if not report or not report.get("complete"):
            raise ValueError("实验尚未完成")
        if op == "activate":
            if report["fp"] != listing(source())[1]:
                raise ValueError("行情指纹已变，请先训练")
            write(ROOT / "active.json", path.name)
        report["stale"] = report["fp"] != listing(source())[1]
        return report
    if op in ("cancel", "resume", "result"):
        key = o["key"]
        p = jobfile(key)
        j = read(p)
        if not j:
            raise ValueError("任务不存在")
        if op == "result":
            if j["state"] != "done":
                return j
            r = read(JOBS / (key + ".result"))
            if "rows" in r:
                start = max(0, int(o.get("offset", 0)))
                r["total"] = len(r["rows"])
                r["rows"] = r["rows"][start : start + 500]
                r["audit"] = r.get("audit", [])[:500]
            return r
        marker = JOBS / (key + ".cancel")
        if op == "cancel":
            marker.touch()
            if j["state"] == "queued":
                j.update(state="cancelled", message="已从队列取消")
                write(p, j)
        else:
            if j["state"] == "done":
                raise ValueError("该任务已完成")
            if j["state"] in ("running", "queued") and "pid" in j:
                try:
                    os.kill(j["pid"], 0)
                except ProcessLookupError:
                    pass
                else:
                    raise ValueError("正在运行，请等待安全停止")
            marker.unlink(missing_ok=True)
            j.update(state="queued")
            write(p, j)
            spawn(key)
        return {"key": key}
    if op in ("train", "scan", "audit", "backtest") and o.get("queue"):
        return queue(o)
    if op in ("train", "scan", "backtest", "audit"):
        with (ROOT / "queue.lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            return execute(
                o, lambda msg: print(msg, file=sys.stderr) if msg else None, token()
            )
    return execute(o, lambda msg: print(msg, file=sys.stderr) if msg else None, token())


if __name__ == "__main__":
    if sys.argv[1:2] == ["_work"]:
        task(sys.argv[2])
        sys.exit()
    ipc = sys.argv[1:2] == ["_ipc"]
    try:
        o = (
            json.load(sys.stdin)
            if ipc
            else dict(
                json.loads(sys.argv[2]) if len(sys.argv) > 2 else {},
                op=sys.argv[1] if len(sys.argv) > 1 else "doctor",
            )
        )
        print(json.dumps(api(o), ensure_ascii=False, default=str, allow_nan=False))
    except Exception as exc:
        if not ipc:
            raise
        print(
            json.dumps(
                {
                    "error": str(exc)[:180]
                    if isinstance(exc, (ValueError, InterruptedError))
                    else type(exc).__name__ + " · 请运行环境诊断并检查行情路径"
                }
            )
        )
