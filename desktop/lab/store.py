"""Trusted SQLite service. No user Python modules are ever imported here."""

import json
import sqlite3
import contextlib
import math
import re
import sys
import uuid
import zlib
import hashlib
from pathlib import Path
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from strategy import inspect
import channel_archive
from identity import version as data_version
from research import plan, resolve
from settings import validate, DEFAULT
from paper import (
    create as paper_create,
    snapshot as paper_snapshot,
    trade as paper_trade,
)


def dumps(value):
    return json.dumps(value, allow_nan=False, ensure_ascii=False, separators=(",", ":"))


def digest(value):
    """Return a stable digest for JSON values used in a run manifest."""
    return hashlib.sha256(
        json.dumps(value, allow_nan=False, ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()


def source_manifest(source):
    """Describe the immutable strategy snapshot without retaining source text twice."""
    files = []
    for name in sorted(source):
        body = source[name]
        files.append(
            {
                "path": name,
                "bytes": len(body.encode("utf-8")),
                "sha256": hashlib.sha256(body.encode("utf-8")).hexdigest(),
            }
        )
    return {"files": files, "snapshotDigest": digest(source)}


def data_manifest(files):
    """Capture the published data identity used for a run.

    The existing data fingerprint intentionally hashes metadata instead of the
    full parquet payload.  Keep that fast behaviour while retaining enough
    file-level evidence for an operator to understand what was replayed.
    """
    groups = {}
    for group, paths in (files or {}).items():
        entries = []
        total = 0
        for raw in paths or []:
            path = Path(raw)
            try:
                stat = path.stat()
            except OSError:
                # data_version will reject a missing file before execution. A
                # manifest can still be written for queued jobs and explain why.
                entries.append({"name": path.name, "missing": True})
                continue
            total += stat.st_size
            # Keep the last three path components, matching identity.version,
            # so the manifest remains useful without leaking the whole home path.
            entries.append(
                {
                    "name": "/".join(path.parts[-3:]),
                    "bytes": stat.st_size,
                    "mtimeNs": stat.st_mtime_ns,
                    "inode": stat.st_ino,
                }
            )
        groups[group] = {"count": len(entries), "bytes": total, "files": entries}
    return groups


def run_manifest(run, source, files=None, observed_fingerprint=None):
    """Build a reproducibility manifest for a backtest run.

    This is additive metadata. The `snapshot` operation continues to return the
    historical project mapping so old clients can replay runs unchanged.
    """
    cfg = run["config"]
    return {
        "schema": "stn.run-manifest/v1",
        "runId": run["id"],
        "createdAt": run["updated"],
        "strategy": {
            "id": run.get("strategyId"),
            "name": run["strategy"],
            "version": run["version"],
            "digest": run["digest"],
            **source_manifest(source),
        },
        "config": {
            "digest": digest(cfg),
            "values": cfg,
            "start": cfg.get("start"),
            "end": cfg.get("end"),
            "symbols": cfg.get("symbols", []),
            "benchmark": cfg.get("benchmark"),
            "mode": cfg.get("mode"),
            "dividend": cfg.get("dividend"),
            "intraday": bool(cfg.get("intraday")),
            "parameters": cfg.get("params", {}),
        },
        "data": {
            "fingerprint": observed_fingerprint or run.get("fingerprint"),
            "groups": data_manifest(files),
        },
        "pointInTime": {
            "start": cfg.get("start"),
            "end": cfg.get("end"),
            "companyActions": bool((files or {}).get("actions")),
            "historicalAssetMaster": bool((files or {}).get("master")),
            "calendar": bool((files or {}).get("calendar")),
            "warning": "股票池仍按当前可用数据解析，未提供历史成分快照"
            if cfg.get("market")
            else None,
        },
        "replay": {
            "source": "本地发布 Parquet",
            "network": "disabled",
            "sandbox": True,
            "status": run.get("status"),
        },
    }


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
    channel_archive.schema(db)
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


def prepare(db, d, fingerprint=None, files=None, signal_cache=None):
    old = None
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
        if cfg["signals"] or cfg["dayProtection"]:
            raise ValueError(
                "通道信号和首日保护使用 on_close 模式。原生 QCAlgorithm 请自行定义订阅和撮合。"
            )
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
        digest=digest(source),
        group=d.get("group", ""),
    )
    run["manifest"] = run_manifest(run, source, files, fingerprint)
    if cfg["signals"]:
        cache = signal_cache if signal_cache is not None else {}
        key = (
            cfg["start"],
            cfg["end"],
            cfg["market"],
            cfg["signalSource"],
            tuple(sorted(cfg["symbols"])),
            d.get("fromRun"),
            d.get("channelCatalog"),
        )
        if key not in cache:
            cache[key] = channel_archive.freeze(
                db, cfg, files, old, d.get("channelCatalog"), fingerprint
            )
        run["manifest"]["channels"] = cache[key]
        run["manifest"]["pointInTime"]["warning"] = cache[key]["note"]
    put(db, "run", run)
    db.execute("INSERT INTO docs VALUES(?,?,?)", ("snapshot", run["id"], dumps(source)))
    return dict(
        id=run["id"],
        config=cfg,
        project=source,
        fingerprint=fingerprint,
        resolve=bool((run["study"] or {}).get("required")),
    )


def research_cuts(db, d):
    """Verify IPC against the local archive. Only numeric features enter the sandbox."""
    from bisect import bisect_right
    from datetime import date

    import _duckdb

    symbol, cuts = d.get("symbol"), d.get("cuts")
    if not isinstance(symbol, str) or not re.fullmatch(
        r"[A-Z][A-Z0-9.-]{0,14}", symbol
    ):
        raise ValueError("无效研究代码")
    if not isinstance(cuts, dict) or not 1 <= len(cuts) <= 252:
        raise ValueError("需提供 1–252 个交易日的研究快照")
    if d.get("start") != min(cuts) or d.get("end") != max(cuts):
        raise ValueError("研究快照日期范围不一致")
    if not d.get("calendar"):
        raise ValueError("缺少行情库交易日历")
    with _duckdb.connect(
        config={
            "threads": 1,
            "autoinstall_known_extensions": False,
            "autoload_known_extensions": False,
        }
    ) as sql:
        sessions = [
            r[0]
            for r in sql.execute(
                "SELECT DISTINCT trade_date::DATE AS d FROM read_parquet(?) WHERE trade_date IS NOT NULL ORDER BY d",
                [d["calendar"]],
            ).fetchall()
        ]
    # The path is fixed relative to the native manager DB, never supplied by IPC.
    lab_path = db.execute("PRAGMA database_list").fetchone()[2]
    archive = Path(lab_path).parent.parent / "Research/Integrated/research.sqlite"
    if not lab_path or not archive.is_file():
        raise ValueError("请先在研究台归档特征")
    zone = ZoneInfo("America/New_York")
    today = datetime.now(zone).date()
    trusted = {}
    with contextlib.closing(
        sqlite3.connect(archive.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)
    ) as records:
        for day, cut in sorted(cuts.items()):
            if (
                not isinstance(cut, dict)
                or set(cut) != {"available", "features"}
                or not isinstance(cut["available"], str)
                or not isinstance(cut["features"], dict)
            ):
                raise ValueError("研究快照格式无效")
            try:
                session = date.fromisoformat(day)
                seen = datetime.fromisoformat(cut["available"])
            except (ValueError, TypeError):
                raise ValueError("研究快照时间格式无效") from None
            if (
                not seen.tzinfo
                or session.isoformat() != day
                or session >= today
                or session.weekday() >= 5
            ):
                raise ValueError("请使用已结束的纽约交易日和带时区的归档时间")
            receipt = seen.astimezone(zone).date()
            idx = bisect_right(sessions, receipt)
            if (
                idx >= len(sessions)
                or sessions[idx] != session
                or (session - receipt).days > 5
            ):
                raise ValueError("候选日期必须是归档日期后的首个交易日")
            row = records.execute(
                """SELECT body,fingerprint FROM catalyst_snapshot
                WHERE symbol=? AND available=? ORDER BY id DESC LIMIT 1""",
                (symbol, cut["available"]),
            ).fetchone()
            if not row or hashlib.sha256(row[0].encode()).hexdigest() != row[1]:
                raise ValueError("未找到可核验的本机研究快照")
            saved = json.loads(row[0])
            if (
                saved.get("symbol") != symbol
                or datetime.fromisoformat(saved["at"]) > seen
                or (
                    saved.get("model")
                    and datetime.fromisoformat(saved["model"]["available"]) > seen
                )
            ):
                raise ValueError("研究快照包含错配标的或尚未可用的数据")
            numbers = {k: v for k, v in saved["features"].items() if v is not None}
            supplied = cut["features"]
            if not numbers or len(numbers) > 128 or numbers.keys() != supplied.keys():
                raise ValueError("研究特征与归档不一致")
            for k, v in numbers.items():
                if (
                    not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,95}", k)
                    or k
                    in {
                        "self",
                        "symbol",
                        "constructor",
                        "prototype",
                        "weight",
                        "reason",
                    }
                    or type(v) not in (int, float)
                    or type(supplied[k]) not in (int, float)
                    or not math.isfinite(v)
                    or not math.isclose(v, supplied[k], rel_tol=1e-14)
                ):
                    raise ValueError("无效特征或数值与归档不一致")
            trusted[day] = {"available": seen.isoformat(), "features": numbers}
    # Emit quoted literals from verified data only. The worker cannot read the
    # research store, model replies, or any other data besides this frozen copy.
    code = """# 研究台候选特征。归档日期后的首个交易日收盘可见，未归档日期不沿用。
# 默认只记录候选。手动启用 enabled 后，示例按 factor > threshold 模拟持仓。
# 未达到阈值时清仓，缺少因子时不调整。成交时间由回测设置决定。
PARAMS = {"enabled": False, "factor": "excess5", "threshold": 0.0, "weight": 0.1}
SYMBOL = %s


def on_close(ctx):
    snapshot = CUTS.get(ctx.date)
    if not snapshot or SYMBOL not in ctx.bars:
        return
    features = snapshot["features"]
    ctx.candidate(SYMBOL, **features)
    if not ctx.params["enabled"]:
        return
    score = features.get(ctx.params["factor"])
    if score is None:
        return
    if score > ctx.params["threshold"]:
        ctx.target(SYMBOL, ctx.params["weight"], "研究特征达到条件", **features)
    elif SYMBOL in ctx.positions:
        ctx.close(SYMBOL, "研究特征低于或等于阈值", **features)


CUTS = %s
""" % (json.dumps(symbol), json.dumps(trusted, allow_nan=False, indent=2))
    name = f"研究候选 · {symbol} · {min(cuts)} 至 {max(cuts)}"
    config = validate({"symbols": [symbol], "start": min(cuts), "end": max(cuts)})
    item = save_strategy(db, {"name": name, "project": {"main.py": code}})
    if item["check"]["issues"]:
        raise ValueError("候选模板未通过静态检查")
    config["params"] = item["check"]["params"]
    handle(db, "preset", {"strategyId": item["id"], "name": name, "config": config})
    return item


def handle(db, op, d):
    id = d.get("id")
    if op == "init":
        init(db)
        return DEFAULT
    if op == "channel_catalog":
        return channel_archive.catalog(db, d.get("signalSource", "watch"))
    if op == "channel_snapshot":
        # Internal operation, deliberately not exposed to renderer IPC.
        info = get(db, "run", id)["manifest"]["channels"]
        return channel_archive.stage(db, info["fingerprint"], d["directory"])
    if op == "list":
        return dict(
            strategies=listing(db, "strategy"),
            runs=listing(db, "run"),
            presets=listing(db, "preset"),
            portfolios=listing(db, "paper"),
        )
    if op == "paper":
        action = str(d.get("action", "list"))
        if action == "create":
            book = paper_create(
                d.get("name"), d.get("capital"), d.get("limits"), ident=d.get("id")
            )
            return put(db, "paper", book)
        if action == "list":
            return listing(db, "paper")
        if action in ("get", "snapshot"):
            book = get(db, "paper", id)
            return paper_snapshot(book, d.get("prices"))
        if action == "trade":
            book = get(db, "paper", id)
            book = paper_trade(
                book,
                d.get("symbol"),
                d.get("side"),
                d.get("quantity"),
                d.get("price"),
                d.get("fee", 0),
                d.get("at"),
                allow_breach=bool(d.get("allowBreach")),
            )
            put(db, "paper", book)
            return paper_snapshot(book, d.get("prices"))
        if action == "delete":
            db.execute("DELETE FROM docs WHERE kind='paper' AND id=?", (id,))
            return True
        raise ValueError("纸面组合操作不支持")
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
    if op == "research_cuts":
        return research_cuts(db, d)
    if op == "model":
        # Signals contain scores only, never test labels. A new versioned strategy
        # and its preset are committed together, without queueing any orders.
        signals = d["signals"]
        if not signals or len(signals) > 63:
            raise ValueError("缺少测试期预测")
        code = """# 测试期收盘信号 · 固定前五等权 · 默认次日开盘执行
SCORES = %s


def on_close(ctx):
    scores = SCORES.get(ctx.date)
    if not scores:
        return
    for symbol in ctx.positions:
        if symbol not in scores:
            ctx.close(symbol, "离开前五")
    for symbol, score in scores.items():
        if symbol in ctx.bars:
            ctx.candidate(symbol, prediction=score)
            ctx.target(symbol, 0.9 / len(scores), "模型前五", prediction=score)
""" % json.dumps(signals, allow_nan=False, indent=2)
        name = "Qlib · " + str(d["horizon"]) + "日 · " + d["date"] + " · " + now()[-8:]
        # LEAN clips today's algorithm end to yesterday in New York. Keep all
        # exported scores, but make the automatic preset state its executable end.
        ny_today = datetime.now(ZoneInfo("America/New_York")).date()
        end = min(d["date"], (ny_today - timedelta(days=1)).isoformat())
        if min(signals) > end:
            raise ValueError("测试期尚未进入 LEAN 可回测日期，请在纽约次日重试")
        if end != d["date"]:
            name += " · 回测至 " + end
        config = validate(dict(symbols=d["universe"], start=min(signals), end=end))
        item = save_strategy(db, dict(name=name, project={"main.py": code}))
        handle(db, "preset", dict(strategyId=item["id"], name=name, config=config))
        return item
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
        signal_cache = {}
        for item in d["items"]:
            if item["config"].get("intraday"):
                from intervals import job_files

                parts = job_files(d.get("minutes") or [], validate(item["config"]))
                paths = [p for group in d["files"].values() for p in group]
                job = prepare(
                    db, item, data_version(paths + parts), d["files"], signal_cache
                )
                job["minuteFiles"] = parts
            else:
                job = prepare(db, item, fp, d.get("files"), signal_cache)
            jobs.append(job)
        return jobs
    if op == "snapshot":
        return get(db, "snapshot", id)
    if op == "manifest":
        run = get(db, "run", id)
        # Runs created before manifests were introduced remain replayable. Build
        # a conservative manifest on demand from the immutable source snapshot.
        if "manifest" not in run:
            run["manifest"] = run_manifest(run, get(db, "snapshot", id))
        return run["manifest"]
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
            if run.get("status") == "完成":
                run.pop("error", None)
            result = d["result"]
            run.update(
                metrics=result["metrics"],
                engine=result["version"],
                fingerprint=result["fingerprint"],
            )
            manifest = run.get("manifest")
            if manifest:
                manifest["data"]["fingerprint"] = result["fingerprint"]
                manifest["replay"]["status"] = d.get("status", run.get("status"))
                manifest["result"] = {
                    "engine": result.get("version"),
                    "audit": result.get("audit", {}),
                }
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
            old_run = get(db, kind, id)
            if old_run["status"] in ("运行", "排队"):
                raise ValueError("请先取消任务")
            db.execute("DELETE FROM results WHERE id=?", (id,))
            db.execute("DELETE FROM docs WHERE kind='snapshot' AND id=?", (id,))
            if "channels" in old_run.get("manifest", {}):
                fp = old_run["manifest"]["channels"]["fingerprint"]
                if not db.execute(
                    """SELECT 1 FROM docs WHERE kind='run' AND id<>? AND
                    json_extract(body,'$.manifest.channels.fingerprint')=? LIMIT 1""",
                    (id, fp),
                ).fetchone():
                    channel_archive.purge(db, fp)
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
