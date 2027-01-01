"""Daily worker. All persisted research stays separate from the intraday experiment."""

import sys, os, time, datetime as dt, fcntl, json, subprocess
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from data import Market, NY, ROOT, read, write, digest, symbols, watch
from daily import phase, bottom
from daily.bars import days_closed, load, observe, labels, H, W
import numpy as np

os.umask(0o077)
HOME = ROOT / "daily"
JOB = HOME / "status.json"


def code():
    return digest(
        b"".join(
            p.read_bytes()
            for p in sorted(Path(__file__).parent.glob("*.py"))
            if p.name in ("learn.py", "bars.py")
        )
    )


def fit(names):
    from daily.learn import fit as learn

    start = time.monotonic()
    m = DayMarket()
    days = days_closed(m)
    path = HOME / dt.datetime.now().strftime("%Y%m%d%H%M%S%f")
    path.mkdir(parents=True)

    def progress(msg):
        print(msg, file=sys.stderr, flush=True)
        write(JOB, dict(running=True, stage=msg, pid=os.getpid()))

    progress("准备日线")
    stamp = code()
    tables = load(m, names, days)
    import shutil

    (path / "source").mkdir()
    for src in Path(__file__).parent.glob("*.py"):
        shutil.copyfile(src, path / "source" / src.name)
    report = learn(tables, days, path, progress)
    if stamp != code():
        raise ValueError("训练期间代码有变化，请重试")
    m.check()
    report.update(
        asof=days[-1],
        key=path.name,
        names=names,
        code=stamp,
        fp=m.fp,
        weights=digest((path / "weights.npz").read_bytes()),
        seconds=round(time.monotonic() - start, 1),
    )
    write(path / "report.json", report)
    multi = phase.publish(HOME, m, tables, days, progress, path)
    bottom.publish(HOME, m, tables, days, progress, HOME / "timing" / multi["key"])
    write(HOME / "latest.json", path.name)
    return report


def locked_train(names):
    HOME.mkdir(parents=True, exist_ok=True)
    with (HOME / "train.lock").open("w") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return dict(running=True)
        try:
            write(JOB, dict(running=True, stage="加载模型", pid=os.getpid()))
            result = fit(names)
            write(JOB, dict(running=False))
            return result
        except Exception as e:
            write(
                JOB,
                dict(
                    running=False,
                    error=str(e)
                    if isinstance(e, ValueError)
                    else "训练失败，请检查本地环境",
                ),
            )
            raise


import sqlite3
from data import source, listing
import duckdb


class DayMarket(Market):
    def __init__(self):
        self.root = source()
        self.files, self.fp = listing(self.root)
        self.db = duckdb.connect(
            config={
                "memory_limit": "512MB",
                "threads": 2,
                "autoinstall_known_extensions": False,
                "autoload_known_extensions": False,
            }
        )
        self.length = dict(
            self.db.execute(
                "select trade_date::varchar,epoch(close_time::timestamp-open_time::timestamp)/60 from read_parquet(?)",
                [self.files["calendar"]],
            ).fetchall()
        )
        self.now = dt.datetime.now(NY).replace(tzinfo=None)


def current():
    key = read(HOME / "latest.json", "")
    if not key.isdigit():
        return None
    info = read(HOME / key / "report.json")
    if info and info["code"] == code() and info["key"] == key:
        return info


def job():
    state = read(JOB, dict(running=False))
    if state["running"]:
        try:
            os.kill(state["pid"], 0)
        except ProcessLookupError:
            return dict(running=False, error="训练已中断，请重试")
    return state


def db():
    HOME.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(HOME / "shadow.db", timeout=15)
    con.execute("""create table if not exists shadow(
        symbol text, day text, created text, version text, context text, scores text, outcome text,
        primary key(symbol,day))""")
    return con


def context(f, i):
    # Avoid scoring frozen probabilities against a restatement of the input.
    v = f.iloc[i - W + 1 : i + 1]
    return digest(v.to_json(orient="split", double_precision=8).encode())


def record(con, panels, days, preds, info, stamp):
    pending = con.execute(
        "select symbol,day,context from shadow where outcome is null"
    ).fetchall()
    index = {day: i for i, day in enumerate(days)}
    for s, d, signature in pending:
        if d not in index or s not in panels or index[d] + H >= len(days):
            continue
        i = index[d]
        f = panels[s][0]
        y = labels(f).iloc[i]
        actual = (
            "excluded"
            if y.isna().any() or context(f, i) != signature
            else json.dumps(y.astype(int).tolist())
        )
        con.execute(
            "update shadow set outcome=? where symbol=? and day=? and outcome is null",
            (actual, s, d),
        )
    for s, p in preds.items():
        f = panels[s][0]
        con.execute(
            "insert or ignore into shadow values(?,?,?,?,?,?,NULL)",
            (s, days[-1], stamp, info["key"], context(f, len(f) - 1), json.dumps(p)),
        )


def feedback(con):
    rows = con.execute("select day,scores,outcome from shadow").fetchall()
    done = [
        (d, json.loads(p), json.loads(y)) for d, p, y in rows if y and y != "excluded"
    ]
    r = dict(
        total=len(rows),
        pending=sum(not y for _, _, y in rows),
        excluded=sum(y == "excluded" for _, _, y in rows),
        mature=len(done),
        sessions=len(set(d for d, _, _ in done)),
    )
    if done:
        r["accuracy"] = float(np.mean([np.argmax(p[:3]) == y[0] for _, p, y in done]))
        r["riskBrier"] = float(np.mean([(p[4] - y[1]) ** 2 for _, p, y in done]))
    return r


def track_pool(con, info, names, day):
    # Record the pool before the outcome is known. Never choose past winners by
    # filtering a completed backtest down to the stocks still on today's list.
    con.execute(
        "create table if not exists daily_pool(version text primary key, universe text, since_day text)"
    )
    pool = json.dumps(sorted(names))
    previous = con.execute(
        "select universe,since_day from daily_pool where version=?", (info["key"],)
    ).fetchone()
    if previous and previous[0] == pool:
        return previous[1]
    since = (
        (dt.date.fromisoformat(day) + dt.timedelta(days=1)).isoformat()
        if previous or set(names) != set(info["names"])
        else info["asof"]
    )
    con.execute(
        "insert or replace into daily_pool values(?,?,?)", (info["key"], pool, since)
    )
    return since


def allow_refresh(con, info, names=None, since=None):
    # Independent forward check. Compare both predictions as originally issued.
    changed = names is not None and set(names) != set(info["names"])
    if changed and (not names or not set(names).issubset(info["names"]) or not since):
        return False
    rows = con.execute(
        "select day,scores,outcome from shadow where version=? and day>=? and outcome is not null and outcome!='excluded' order by day desc",
        (info["key"], max(info["asof"], since or "")),
    ).fetchall()
    dates = {}
    for d, p, y in rows:
        if len(dates) >= 60 and d not in dates:
            break
        dates.setdefault(d, []).append((np.array(json.loads(p)), json.loads(y)))
    if len(dates) < 20:
        return False
    for k, off, size, j in [("direction", 0, 3, 0), ("risk", 3, 2, 1)]:
        needed = 20 if not changed and info["approved"].get(k) else 60
        if len(dates) < needed:
            continue
        blocks = []
        for pairs in list(dates.values())[:needed]:
            metrics = []
            for p, y in pairs:
                a = p[off : off + size]
                b = p[off + 5 : off + 5 + size]
                label = np.eye(size)[y[j]]
                metrics.append(
                    [
                        np.log(max(b[y[j]], 1e-9) / max(a[y[j]], 1e-9)),
                        ((a - label) ** 2 - (b - label) ** 2).sum(),
                        float(np.argmax(a) == y[j]) - float(np.argmax(b) == y[j]),
                    ]
                )
            blocks.append(np.mean(metrics, axis=0))

        # Without prior historical evidence, require three consecutive forward wins.
        def wins(window):
            log, brier, hit = np.mean(window, axis=0)
            return log < 0 and brier < 0 and hit >= 0

        if all(wins(blocks[i : i + 20]) for i in range(0, needed, 20)):
            return True
    return False


def cutoff(value, m):
    if not value or "T" not in value:
        return value
    t = dt.datetime.fromisoformat(value)
    day = t.date().isoformat()
    if day in m.length and 60 * t.hour + t.minute < 600 + int(m.length[day]):
        return (t.date() - dt.timedelta(days=1)).isoformat()
    return day


def known_at(stamp, at):
    if not at:
        return True
    when = dt.datetime.fromisoformat(stamp).astimezone(NY).replace(tzinfo=None)
    if "T" not in at:
        return when.date().isoformat() <= at
    return when <= dt.datetime.fromisoformat(at).replace(tzinfo=None)


def before_next_open(m, last):
    now = dt.datetime.now(NY).replace(tzinfo=None)
    # If the next session isn't in the calendar, stop at 09:30 next calendar day.
    following = min(
        (d for d in m.length if d > last),
        default=(dt.date.fromisoformat(last) + dt.timedelta(days=1)).isoformat(),
    )
    return now < dt.datetime.fromisoformat(following + "T09:30")


def launch(names):
    if not job()["running"]:
        subprocess.Popen(
            [
                sys.executable,
                "-IBu",
                str(Path(__file__).resolve()),
                "_train",
                json.dumps(names),
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    return dict(running=True)


def daily(o):
    op = o["op"]
    if op == "day_status":
        return job()
    names = symbols(o.get("symbols", watch()))
    if not names or len(names) > 100:
        raise ValueError("请选择 1 至 100 只股票")
    if op == "day_train":
        return launch(names)
    if op not in ("day_view", "day_tick"):
        raise ValueError("不支持的日线操作")
    at = o.get("at") or None
    info = current()
    tick = op == "day_tick"
    if tick and not info:
        return {}
    m = DayMarket()
    days = days_closed(m, at=cutoff(at, m))
    last = days[-1]
    if tick and (at or last < info["asof"] or not before_next_open(m, last)):
        return {}
    version = phase.active(HOME)
    expert = bottom.active(HOME)
    cache = [
        last,
        info["key"] if info else None,
        names,
        m.fp,
        version["key"] if version else None,
        expert["key"] if expert else None,
    ]
    if tick and read(HOME / "checked_shape.json") == cache:
        return {}
    # Include removed symbols until their forward labels mature.
    con = db()
    frozen = {
        (s, d): (json.loads(p), v)
        for s, d, p, v, stamp in con.execute(
            "select symbol,day,scores,version,created from shadow where day between ? and ?",
            (days[-min(252, len(days))], last),
        )
        if known_at(stamp, at)
    }
    pending = (
        [
            r[0]
            for r in con.execute(
                "select distinct symbol from shadow where outcome is null"
            )
        ]
        if tick
        else []
    )
    book = phase.ledger(HOME) if version else None
    if tick and book:
        pending.extend(phase.pending(book))
    shape_book = bottom.ledger(HOME) if expert else None
    if tick and shape_book:
        pending.extend(bottom.pending(shape_book))
    allnames = list(dict.fromkeys(names + pending))
    tables = load(m, allnames, days)
    panels = {s: observe(a) for s, a in tables.items()}
    preds = {}
    oos = {}
    if info:
        path = HOME / info["key"]
        if not tick:
            oos = read(path / "oos.json", {})
        if last >= info["asof"] and not at:
            xs = {
                s: x.to_numpy(dtype="f")[-W:].T
                for s, (f, x) in panels.items()
                if s in names
                and (s, last) not in frozen
                and x.iloc[-W:].notna().all().all()
            }
            if xs:
                if digest((path / "weights.npz").read_bytes()) != info["weights"]:
                    raise ValueError("权重校验失败，请重新验证")
                from daily.learn import infer

                preds = dict(zip(xs, infer(path, np.stack(list(xs.values()))).tolist()))
    prepared = (
        phase.prepare(HOME, version, book, days, panels, names, at, known_at, tick)
        if version
        else None
    )
    shapes = (
        bottom.prepare(
            HOME, expert, shape_book, days, panels, names, at, known_at, tick
        )
        if expert
        else None
    )
    m.check()
    if tick and before_next_open(m, last):
        with con:
            since = track_pool(con, info, names, last)
            record(con, panels, days, preds, info, dt.datetime.now(NY).isoformat())
        if prepared:
            phase.freeze(
                book, version, days, panels, prepared, dt.datetime.now(NY).isoformat()
            )
        age = sum(d > info["asof"] for d in days)
        if shapes and before_next_open(m, last):
            bottom.freeze(
                shape_book,
                expert,
                days,
                panels,
                shapes,
                dt.datetime.now(NY).isoformat(),
            )
        # Only train after scoring frozen estimates against mature labels.
        if (
            age >= 20 + H - 1
            and o.get("auto")
            and allow_refresh(con, info, names, since)
        ):
            launch(names)
        write(HOME / "checked_shape.json", cache)
    if tick:
        return feedback(con)
    rows = {}
    skips = []
    for s in names:
        if s not in panels or not np.isfinite(panels[s][0].close.iloc[-1]):
            skips.append(s)
            continue
        f = panels[s][0]
        # Do not draw across missing or invalid sessions.
        n = min(252, int(f.close.notna().iloc[::-1].cumprod().sum()))
        items = []
        for d, row in f.iloc[-n:].to_dict(orient="index").items():
            row["day"] = d
            if (s, d) in frozen:
                row["p"], row["version"] = frozen[s, d]
                row["source"] = "前瞻记录"
            elif d == last and s in preds:
                row.update(p=preds[s], source="收盘估计")
            elif d in oos.get(s, {}):
                row.update(p=oos[s][d], source="历史样本外")
            items.append(row)
        rows[s] = items
    if prepared:
        phase.enrich(rows, prepared)
    if shapes:
        bottom.enrich(rows, shapes)
    return dict(
        bottom=dict(
            report=expert["report"], live=bottom.review(shape_book, expert["key"])
        )
        if expert and not at
        else None,
        timing=None if at else version,
        tracking=phase.review(book, version["key"]) if book and not at else [],
        rows=rows,
        skips=skips,
        last=last,
        report=None if at else info,
        job=job(),
        feedback={} if at else feedback(con),
    )


if __name__ == "__main__":
    if sys.argv[1] == "_train":
        locked_train(symbols(json.loads(sys.argv[2])))
    else:
        try:
            req = (
                json.load(sys.stdin)
                if sys.argv[1] == "_ipc"
                else dict(
                    json.loads(sys.argv[2]) if len(sys.argv) > 2 else {}, op=sys.argv[1]
                )
            )
            print(json.dumps(daily(req), allow_nan=False, ensure_ascii=False))
        except Exception as e:
            if sys.argv[1] != "_ipc":
                raise
            print(
                json.dumps(
                    dict(
                        error=str(e)[:140]
                        if isinstance(e, ValueError)
                        else "日线读取失败，请检查数据与环境"
                    )
                )
            )
