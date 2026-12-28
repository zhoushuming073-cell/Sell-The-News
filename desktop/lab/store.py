"""Trusted SQLite service. No user Python modules are ever imported here."""

import json
import sqlite3
import sys
import uuid
import zlib
import hashlib
from pathlib import Path
from datetime import datetime

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from strategy import inspect
from identity import version as data_version
from research import plan, resolve
from settings import validate, DEFAULT


def dumps(value):
    return json.dumps(value, allow_nan=False, ensure_ascii=False, separators=(",", ":"))


def uid():
    return uuid.uuid4().hex


def now():
    return datetime.now().isoformat(timespec="seconds")


def project(root):
    result = {}
    total = 0

    def visit(folder, depth):
        nonlocal total
        if depth > 12:
            raise ValueError("目录嵌套过深")
        for path in folder.iterdir():
            if (
                path.is_symlink()
                or path.name.startswith(".")
                or path.name
                in ("venv", "__pycache__", "node_modules", "target", "dist", "build")
            ):
                continue
            if path.is_dir():
                visit(path, depth + 1)
            elif path.is_file() and path.suffix == ".py":
                total += path.stat().st_size
                if total > 2_000_000 or len(result) >= 150:
                    raise ValueError("项目上限为 150 个 Python 文件或 2 MB")
                result[path.relative_to(root).as_posix()] = path.read_text(
                    encoding="utf-8-sig"
                )

    if root.is_file():
        if root.suffix != ".py" or root.stat().st_size > 2_000_000:
            raise ValueError("请选择 Python 文件")
        result["main.py"] = root.read_text(encoding="utf-8-sig")
    else:
        visit(root, 0)
        if "main.py" not in result:
            choices = [n for n in result if n in ("algorithm.py", "strategy.py")]
            if len(choices) != 1:
                raise ValueError(
                    "项目根目录需要 main.py 或单个 strategy.py / algorithm.py"
                )
            result["main.py"] = result.pop(choices[0])
    return result


def init(db):
    db.executescript("""
    PRAGMA journal_mode=WAL;
    CREATE TABLE IF NOT EXISTS docs(kind TEXT,id TEXT,body TEXT NOT NULL,PRIMARY KEY(kind,id));
    CREATE TABLE IF NOT EXISTS versions(strategy TEXT,id TEXT,body TEXT,PRIMARY KEY(strategy,id));
    CREATE TABLE IF NOT EXISTS results(id TEXT PRIMARY KEY,body BLOB);
    """)
    if not db.execute("select 1 from docs where kind='init'").fetchone():
        for path in sorted((HERE / "templates").glob("*.py")):
            save_strategy(
                db, dict(name=path.stem[3:], project={"main.py": path.read_text()})
            )
        put(db, "init", {"id": "seed"})
    for run in listing(db, "run"):
        if run["status"] in ("排队", "运行"):
            run.update(status="中断", error="上次进程结束，可按快照重新运行")
            put(db, "run", run)


def put(db, kind, doc):
    db.execute(
        "INSERT OR REPLACE INTO docs VALUES (?,?,?)", (kind, doc["id"], dumps(doc))
    )
    return doc


def get(db, kind, id):
    r = db.execute("SELECT body FROM docs WHERE kind=? AND id=?", (kind, id)).fetchone()
    if not r:
        raise ValueError("找不到记录")
    return json.loads(r[0])


def listing(db, kind):
    return [
        json.loads(r[0])
        for r in db.execute(
            "SELECT body FROM docs WHERE kind=? order by rowid desc", (kind,)
        )
    ]


def save_strategy(db, d):
    old = get(db, "strategy", d["id"]) if d.get("id") else None
    title = d["name"].strip()
    if not title:
        raise ValueError("名称不能为空")
    files = d["project"]
    if "main.py" not in files or len(dumps(files)) > 3_000_000:
        raise ValueError("项目无效或过大")
    if any(
        Path(n).is_absolute() or ".." in Path(n).parts or not n.endswith(".py")
        for n in files
    ):
        raise ValueError("非法源码路径")
    doc = dict(
        id=old["id"] if old else uid(),
        name=title,
        version=old["version"] + 1 if old else 1,
        project=files,
        updated=now(),
        check=inspect(files),
    )
    db.execute(
        "INSERT INTO versions VALUES(?,?,?)",
        (doc["id"], str(doc["version"]), dumps(doc)),
    )
    return put(db, "strategy", doc)


def prepare(db, d, fingerprint=None):
    if d.get("fromRun"):
        old = get(db, "run", d["fromRun"])
        source = get(db, "snapshot", old["id"])
        name, version = old["strategy"], old["version"]
        d["config"].setdefault("dividend", "ex")
    else:
        s = get(db, "strategy", d["id"])
        if s["version"] != d.get("version"):
            raise ValueError("代码版本已变更，请重新检查")
        source = s["project"]
        name, version = s["name"], s["version"]
    check = inspect(source)
    if check["issues"]:
        raise ValueError(check["issues"][0]["message"])
    cfg = validate(d["config"])
    if check.get("native"):
        if cfg["intraday"]:
            raise ValueError("5 分钟研究接口仅支持 on_close 策略")
        # Price normalization and trade models are owned by QCAlgorithm.
        cfg.update(mode="raw", dividend="ex", fractional=False)
        for k in (
            "feeFixed",
            "feeMin",
            "feeCap",
            "feeShare",
            "feeBps",
            "slipBps",
            "maxWeight",
            "maxGross",
            "maxNames",
            "stopLoss",
            "takeProfit",
            "maxDays",
            "frequency",
            "execution",
            "path",
        ):
            cfg[k] = DEFAULT[k]
    cfg["params"] = {**check["params"], **cfg["params"]}
    run = dict(
        id=uid(),
        name=d.get("name") or name,
        strategy=name,
        strategyId=d.get("id"),
        version=version,
        config=cfg,
        study=d.get("study"),
        fingerprint=fingerprint,
        status="排队",
        updated=now(),
        note="",
        archived=False,
        digest=hashlib.sha256(dumps(source).encode()).hexdigest(),
        group=d.get("group", ""),
    )
    put(db, "run", run)
    db.execute("INSERT INTO docs VALUES(?,?,?)", ("snapshot", run["id"], dumps(source)))
    return dict(
        id=run["id"],
        config=cfg,
        project=source,
        fingerprint=fingerprint,
        resolve=bool((run["study"] or {}).get("required")),
    )


def handle(db, op, d):
    id = d.get("id")
    if op == "init":
        init(db)
        return DEFAULT
    if op == "list":
        return dict(
            strategies=listing(db, "strategy"),
            runs=listing(db, "run"),
            presets=listing(db, "preset"),
        )
    if op == "check":
        return inspect(d["project"])
    if op == "import":
        path = Path(d["path"])
        files = project(path)
        return dict(name=path.stem, project=files, check=inspect(files))
    if op == "workspace":
        return [
            dict(name=p.stem)
            for p in sorted(Path(d["path"]).iterdir())
            if not p.is_symlink()
            and not p.name.startswith(".")
            and (p.suffix == ".py" or (p / "main.py").is_file())
        ]
    if op == "save":
        return save_strategy(db, d)
    if op == "versions":
        return [
            json.loads(r[0])
            for r in db.execute(
                "SELECT body FROM versions WHERE strategy=? ORDER BY rowid DESC", (id,)
            )
        ]
    if op == "preset":
        return put(
            db,
            "preset",
            dict(
                id=id or uid(),
                name=d["name"],
                config=d["config"],
                strategyId=d.get("strategyId"),
            ),
        )
    if op == "plan":
        return plan(d["base"], d["spec"])
    if op == "resolve":
        r = resolve(get(db, "run", id), listing(db, "run"))
        put(db, "run", r)
        return r["config"]
    if op == "submit":
        fp = (
            data_version(p for group in d["files"].values() for p in group)
            if "files" in d
            else None
        )
        jobs = []
        for item in d["items"]:
            if item["config"].get("intraday"):
                from intervals import job_files

                parts = job_files(d.get("minutes") or [], validate(item["config"]))
                paths = [p for group in d["files"].values() for p in group]
                job = prepare(db, item, data_version(paths + parts))
                job["minuteFiles"] = parts
            else:
                job = prepare(db, item, fp)
            jobs.append(job)
        return jobs
    if op == "snapshot":
        return get(db, "snapshot", id)
    if op == "compact":
        result = handle(db, "result", d)
        return dict(
            periods=result["periods"],
            curve={r["date"]: r["ret"] for r in result["days"]},
        )
    if op == "result":
        r = db.execute("SELECT body FROM results WHERE id=?", (id,)).fetchone()
        if not r:
            raise ValueError("结果尚不可用")
        return json.loads(zlib.decompress(r[0]))
    if op in ("finish", "edit"):
        run = get(db, "run", id)
        for k in (
            ("name", "note", "archived")
            if op == "edit"
            else ("status", "error", "started", "duration")
        ):
            if k in d:
                run[k] = d[k]
        if op == "finish" and "result" in d:
            result = d["result"]
            run.update(
                metrics=result["metrics"],
                engine=result["version"],
                fingerprint=result["fingerprint"],
            )
            db.execute(
                "INSERT INTO results VALUES(?,?)",
                (id, zlib.compress(dumps(result).encode(), 3)),
            )
        return put(db, "run", run)
    if op == "delete":
        kind = d["kind"]
        if kind not in ("run", "strategy", "preset"):
            raise ValueError("记录类型错误")
        if kind == "run":
            if get(db, kind, id)["status"] in ("运行", "排队"):
                raise ValueError("请先取消任务")
            db.execute("DELETE FROM results WHERE id=?", (id,))
            db.execute("DELETE FROM docs WHERE kind='snapshot' AND id=?", (id,))
        if kind == "strategy":
            db.execute("DELETE FROM versions WHERE strategy=?", (id,))
        db.execute("DELETE FROM docs WHERE kind=? AND id=?", (kind, id))
        return True
    raise ValueError("未知操作")


if __name__ == "__main__":
    try:
        with sqlite3.connect(sys.argv[1], timeout=12) as conn:
            data = handle(conn, sys.argv[2], json.load(sys.stdin))
        print(dumps(data))
    except Exception as e:
        print(str(e), file=sys.stderr)
        sys.exit(1)
