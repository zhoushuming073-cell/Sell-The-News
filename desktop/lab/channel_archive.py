"""Freeze only a model's approved T-close scalar outputs.

The trusted manager snapshots a rolling SQLite source into content-addressed
daily frames. The LEAN job receives only those frames, in its private scratch
directory. Never grant access to the review store, charts, research folder or
the source signal database from user code.
"""

from contextlib import contextmanager
from datetime import date
from hashlib import sha256
from pathlib import Path
import json
import math
import re
import sqlite3
import tempfile
import zlib

COLUMNS = (
    "symbol",
    "n_bars",
    "v0",
    "close",
    "v0_lo0",
    "v0_lo",
    "v0_hi0",
    "v0_hi",
    "v18_side",
    "v18_quality",
    "v18_pass",
    "v18_signal",
    "v18_first",
    "v18_lo",
    "v18_mid",
    "v18_hi",
    "v18_slope",
    "v19_shape",
    "v19_entry",
    "v19_signal",
    "v19_first",
    "beta",
    "v18_hit",
    "v18_brief",
    "v18_failed",
    "asset_id",
    "kind",
    "known",
)
BOOL = ("v18_pass", "v18_signal", "v18_first", "v19_signal", "v19_first")
PRICE = ("v0_lo0", "v0_lo", "v0_hi0", "v0_hi", "v18_lo", "v18_mid", "v18_hi")
PROBABILITY = ("v18_quality", "v18_hit", "v18_brief", "v18_failed")
NUMBER = ("close", "v18_slope", "v19_shape", "v19_entry", "beta", *PROBABILITY, *PRICE)
NOTES = {
    "watch": "冻结模型历史回放，含事后标注和指定名单。历史收益不代表独立样本外表现。",
    "market": "仅使用当日前有身份记录的普通股、ADR 和 REIT。未确认身份排除。缺少完整退市映射，且模型含事后标注。",
}
VERSION = "stn.channels/1"
NAME = re.compile(r"[A-Z][A-Z0-9.-]{0,14}")


def _note(scope, mode):
    if mode == "asof_raw":
        return (
            NOTES[scope]
            + " 仅按信号日已知公司行动调整历史窗口，通道价格和成交均按当日原价核验。"
        )
    return (
        NOTES[scope]
        + " 供应商全复权序列可能包含后续公司行动，成交前按当日原价换算轨道。"
    )


def _bytes(data):
    return json.dumps(
        data, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")
    ).encode()


def _hash(data):
    return sha256(data).hexdigest()


@contextmanager
def _read_lens(db, scope):
    if scope not in NOTES:
        raise ValueError("未知的信号来源")
    name = "market.sqlite" if scope == "market" else "signals.sqlite"
    path = db.execute("PRAGMA database_list").fetchone()[2]
    source = Path(path).parent.parent / "Reversal/v7" / name
    if not path or not source.is_file() or source.is_symlink():
        raise ValueError("信号字典尚未生成，请先到反转页更新数据")
    stat = source.stat()
    read = sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
    try:
        read.execute("PRAGMA trusted_schema=OFF")
        read.execute("PRAGMA query_only=ON")
        read.execute("BEGIN")
        tables = {
            r[0]
            for r in read.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        if "signals" not in tables or not {"day", *COLUMNS}.issubset(
            {r[1] for r in read.execute("PRAGMA table_info(signals)")}
        ):
            raise ValueError("信号库版本不匹配，请先更新反转页")
        meta = {
            k: json.loads(v) for k, v in read.execute("SELECT key,value FROM metadata")
        }
        if (
            meta.get("market") != (scope == "market")
            or meta.get("priceAdjustment") not in ("all", "asof_raw")
            or scope == "watch"
            and meta.get("priceAdjustment") != "all"
        ):
            raise ValueError("模型来源或价格口径不一致")
        # Published databases are replaced atomically. Do not reuse a snapshot
        # if the file was updated in place or has an active write-ahead log.
        if not source.with_name(source.name + "-wal").exists():
            meta["_generation"] = [
                stat.st_ino,
                stat.st_size,
                stat.st_mtime_ns,
                stat.st_ctime_ns,
            ]
        yield read, meta
    finally:
        read.close()


def _catalog_id(meta, scope):
    return _hash(
        _bytes(
            [
                VERSION,
                scope,
                meta.get("priceAdjustment"),
                meta.get("revision"),
                meta.get("weights"),
                meta.get("created"),
                meta.get("lab_catalog"),
                meta.get("_generation"),
            ]
        )
    )


def _catalog_cache(read, meta):
    """Read a publisher-supplied aggregate after checking the daily row counts."""
    cached = meta.get("lab_catalog")
    keys = ("start", "end", "days", "rows", "v18", "v19", "both")
    if not isinstance(cached, dict) or not isinstance(cached.get("symbols"), list):
        return None
    if not read.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='sessions'"
    ).fetchone():
        return None
    stats = tuple(cached.get(k) for k in keys)
    actual = read.execute(
        "SELECT min(day),max(day),count(*),sum(scanned) FROM sessions"
    ).fetchone()
    if stats[:4] != actual or any(
        type(n) is not int or not 0 <= n <= stats[3] for n in stats[4:]
    ):
        return None
    if stats[6] > min(stats[4], stats[5]):
        return None
    return stats, sorted(
        {s for s in cached["symbols"] if isinstance(s, str) and NAME.fullmatch(s)}
    )


def catalog(db, scope="watch"):
    result = dict(
        ready=False,
        start="",
        end="",
        symbols=[],
        days=0,
        rows=0,
        fingerprint="",
        note="",
        v18=0,
        v19=0,
        both=0,
    )
    try:
        with _read_lens(db, scope) as (read, meta):
            cache = _catalog_cache(read, meta)
            if cache:
                stats, names = cache
            else:
                stats = read.execute(
                    """SELECT MIN(day),MAX(day),COUNT(DISTINCT day),COUNT(*),
                       SUM(v18_first),SUM(v19_first),SUM(v18_first AND v19_first)
                       FROM signals"""
                ).fetchone()
                names = [
                    s
                    for (s,) in read.execute(
                        "SELECT DISTINCT symbol FROM signals ORDER BY symbol"
                    )
                    if NAME.fullmatch(s)
                ]
            if not stats[3]:
                raise ValueError("尚无可回放的模型判断")
            # This is the identity of the *catalog*. Each execution gets a
            # separate full-content SHA-256 over its selected daily frames.
            fp = _catalog_id(meta, scope)
            result.update(
                ready=True,
                start=stats[0],
                end=stats[1],
                days=stats[2],
                rows=stats[3],
                v18=stats[4],
                v19=stats[5],
                both=stats[6],
                symbols=names,
                fingerprint=fp,
                priceAdjustment=meta["priceAdjustment"],
                note=_note(scope, meta["priceAdjustment"]),
            )
    except (sqlite3.Error, OSError, TypeError, ValueError) as e:
        result["note"] = str(e)
    return result


def _valid(row, day, dynamic):
    item = dict(zip(COLUMNS, row, strict=True))
    context = str(item["symbol"]) + " " + day
    if (
        item["v0"] not in ("up", "down", "range", "absent", "insufficient")
        or type(item["n_bars"]) is not int
        or item["n_bars"] < 0
        or item["v18_side"] not in ("up", "down", None, "")
        or any(item[k] not in (0, 1) for k in BOOL)
    ):
        raise ValueError(context + " 信号状态无效")
    if dynamic:
        seen = item["known"]
        if item["kind"] not in ("common", "adr", "reit"):
            raise ValueError(context + " 所属类别不在历史普通股范围")
        if (
            not isinstance(item["asset_id"], str)
            or not item["asset_id"]
            or not seen
            or date.fromisoformat(seen).isoformat() != seen
            or seen >= day
        ):
            raise ValueError(context + " 身份证据未在该交易日前生效")
    for k in NUMBER:
        v = item[k]
        if v is not None and (
            type(v) not in (float, int)
            or not math.isfinite(v)
            or (k in ("close", *PRICE) and v <= 0)
        ):
            raise ValueError(context + " 信号数值无效 " + k)
    for k in (*PROBABILITY, "v19_shape", "v19_entry"):
        if item[k] is not None and not 0 <= item[k] <= (1 if k in PROBABILITY else 100):
            raise ValueError(context + " 评分超限")
    if item["v0"] in ("up", "down", "range"):
        if (
            any(
                item[k] is None
                for k in (
                    "close",
                    "v0_lo0",
                    "v0_hi0",
                    "v0_lo",
                    "v0_hi",
                    "v19_shape",
                    "v19_entry",
                )
            )
            or item["v0_hi0"] <= item["v0_lo0"]
            or item["v0_hi"] <= item["v0_lo"]
        ):
            raise ValueError(context + " 通道边界或双分不完整")
    elif item["v18_pass"] or item["v19_signal"]:
        raise ValueError(context + " 无通道却存在有效信号")
    if item["v18_pass"] and (
        item["v18_side"] != item["v0"]
        or any(
            item[k] is None
            for k in ("v18_lo", "v18_mid", "v18_hi", "v18_slope", "v18_quality")
        )
        or item["v18_lo"] >= item["v18_hi"]
    ):
        raise ValueError(context + " 1.8 结构与轨道不一致")
    if (
        item["v18_first"]
        and not item["v18_signal"]
        or item["v18_signal"]
        and not item["v18_pass"]
        or item["v19_first"]
        and not item["v19_signal"]
    ):
        raise ValueError(context + " 轮次标记冲突")


def _calendar(files, cfg):
    import _duckdb

    if not files or not files.get("calendar"):
        raise ValueError("缺少交易日历，无法验证信号覆盖")
    with _duckdb.connect(
        config={
            "threads": 1,
            "autoinstall_known_extensions": False,
            "autoload_known_extensions": False,
        }
    ) as sql:
        dates = [
            row[0]
            for row in sql.execute(
                """SELECT DISTINCT trade_date::DATE::VARCHAR d FROM read_parquet(?)
               WHERE trade_date::DATE BETWEEN ?::DATE AND ?::DATE ORDER BY d""",
                [files["calendar"], cfg["start"], cfg["end"]],
            ).fetchall()
        ]
    if len(dates) < 2:
        raise ValueError("测试至少需要两个交易日，信号在收盘后才可下单")
    return dates


def _prices(files, meta):
    """Reject a different data root and any revision of the generator inputs."""
    source = Path(meta["source"]).resolve()
    raw = meta["priceAdjustment"] == "asof_raw"
    expected = meta.get("prices_manifest")
    # A new fixed watchlist may share the full publication manifest with
    # the market archive even though its legacy predictions remain adjusted.
    has_raw = raw or any(
        "daily_bars_raw" in Path(p).parts for p, _, _ in expected or ()
    )
    keys = (
        ("all", "raw", "calendar", "actions")
        if has_raw
        else ("all", "calendar", "actions")
    )
    if raw and (
        not meta.get("prices_manifest") or not all(files.get(key) for key in keys)
    ):
        raise ValueError("动态原价快照缺少行情清单或公司行动")
    if not files.get("all") or any(
        not Path(p).resolve().is_relative_to(source)
        for k in keys
        for p in files.get(k, [])
    ):
        raise ValueError("信号和执行行情来自不同目录，请在反转重新生成")
    current = {}
    for k in keys:
        for p in files.get(k, []):
            st = Path(p).stat()
            current[str(Path(p).resolve())] = (st.st_size, st.st_mtime_ns)
    if (
        expected is not None
        and {str(Path(p).resolve()): (size, mtime) for p, size, mtime in expected}
        != current
    ):
        raise ValueError("日线、公司行动或日历已更新，请先在反转页刷新信号")
    return _hash(_bytes(sorted(current.items())))


def schema(db):
    db.execute(
        "CREATE TABLE IF NOT EXISTS channel_chunks (id TEXT PRIMARY KEY,body BLOB NOT NULL)"
    )
    db.execute(
        "CREATE TABLE IF NOT EXISTS channel_indexes (id TEXT PRIMARY KEY,body BLOB NOT NULL)"
    )
    db.execute(
        "CREATE TABLE IF NOT EXISTS channel_sources (id TEXT PRIMARY KEY,stamp TEXT NOT NULL,summary TEXT NOT NULL)"
    )


def _read_index(db, fp):
    saved = db.execute("SELECT body FROM channel_indexes WHERE id=?", (fp,)).fetchone()
    if not saved or _hash(saved[0]) != fp:
        raise ValueError("信号快照缺失或损坏，不能以最新训练结果替换")
    return json.loads(saved[0])


def purge(db, fp):
    """Call inside the same transaction as deletion of the final referencing run."""
    index = _read_index(db, fp)
    db.execute("DELETE FROM channel_sources WHERE stamp=?", (fp,))
    db.execute("DELETE FROM channel_indexes WHERE id=?", (fp,))
    alive = {
        c["id"]
        for (body,) in db.execute("SELECT body FROM channel_indexes")
        for c in json.loads(body)["frames"]
    }
    db.executemany(
        "DELETE FROM channel_chunks WHERE id=?",
        [(c["id"],) for c in index["frames"] if c["id"] not in alive],
    )


def freeze(db, cfg, files, previous=None, expected=None, current_fp=None):
    """Stream one date at a time. Never copy unselected dates or profile BLOBs."""
    schema(db)
    scope = cfg["signalSource"]
    dynamic = scope == "market"
    symbols = [] if cfg["market"] else sorted(cfg["symbols"])
    if any(not NAME.fullmatch(s) for s in symbols):
        raise ValueError("股票代码无效")
    calendar = _calendar(files, cfg)
    prior = previous and previous.get("manifest", {}).get("channels")
    if prior:
        old = _read_index(db, prior["fingerprint"])
        if (
            [f["day"] for f in old["frames"]] != calendar
            or old["symbols"] != symbols
            or old["scope"] != scope
        ):
            raise ValueError("变更日期或股票池请从策略新建任务，旧快照不混用新信号")
        if previous.get("fingerprint") != (current_fp or _data_fingerprint(files)):
            raise ValueError(
                "数据版本与原任务不一致，不能将冻结模型与不同版执行行情混跑"
            )
        return prior
    chunks = []
    seen = set()
    rows = 0
    omitted = 0
    with (
        _read_lens(db, scope) as (read, meta),
        tempfile.SpooledTemporaryFile(max_size=4 * 1024 * 1024) as spool,
    ):
        if expected and expected != _catalog_id(meta, scope):
            raise ValueError("信号目录已更新，请刷新后重新确认")
        quotes = _prices(files, meta)
        session_count = {}
        if (
            dynamic
            and read.execute(
                "SELECT 1 FROM sqlite_master WHERE name='sessions' AND type='table'"
            ).fetchone()
        ):
            session_count = dict(
                read.execute(
                    "SELECT day,scanned FROM sessions WHERE day BETWEEN ? AND ?",
                    (calendar[0], calendar[-1]),
                )
            )
            if set(session_count) != set(calendar):
                raise ValueError("动态信号交易日与共享行情不一致")
        source = _hash(
            _bytes(
                [
                    _catalog_id(meta, scope),
                    meta.get("_generation"),
                    COLUMNS,
                    symbols,
                    calendar,
                    quotes,
                ]
            )
        )
        if meta.get("_generation"):
            cache = db.execute(
                "SELECT stamp,summary FROM channel_sources WHERE id=?", (source,)
            ).fetchone()
            if cache:
                _read_index(db, cache[0])
                summary = json.loads(cache[1])
                if summary["fingerprint"] != cache[0]:
                    raise ValueError("快照目录校验失败")
                return summary
        marks = ",".join("?" for _ in symbols)
        sql = "SELECT " + ",".join(COLUMNS) + " FROM signals WHERE day=?"
        if symbols:
            sql += f" AND symbol IN ({marks})"
        sql += " ORDER BY symbol"
        for day in calendar:
            if (
                dynamic
                and not read.execute(
                    "SELECT 1 FROM signals WHERE day=? LIMIT 1", (day,)
                ).fetchone()
            ):
                raise ValueError(f"{day} 无动态股票池覆盖，请调整回测日期")
            frame = []
            found = set()
            total_rows = 0
            for row in read.execute(sql, (day, *symbols)):
                total_rows += 1
                s = row[0]
                if not NAME.fullmatch(s):
                    omitted += 1
                    continue
                if s in found:
                    raise ValueError(f"{day} {s} 有重复的模型判断")
                _valid(row, day, dynamic)
                frame.append(row)
                found.add(s)
            if session_count and not symbols and total_rows != session_count[day]:
                raise ValueError(f"{day} 动态股票池行数与生成记录不一致")
            if not dynamic and len(found) != len(symbols):
                s = next((s for s in symbols if s not in found), "")
                raise ValueError(
                    f"{day} {s} 缺少信号覆盖，请调整日期或股票池。无通道同样需要一条记录。"
                )
            data = _bytes(frame)
            fp = _hash(data)
            # Validation/compression of a large market history can take minutes.
            # Acquire the Lab DB writer lock only after staging all daily frames.
            body = zlib.compress(data, 3)
            spool.write(len(body).to_bytes(4, "big"))
            spool.write(body)
            chunks.append(dict(day=day, id=fp, count=len(frame)))
            seen.update(found)
            rows += len(frame)
        if not rows:
            raise ValueError("所选区间和股票均没有可用的信号记录")
        if symbols and set(symbols) - seen:
            raise ValueError(
                "以下代码在所选期间没有身份记录 "
                + ", ".join(sorted(set(symbols) - seen)[:10])
            )
        index = dict(
            schema=VERSION,
            columns=COLUMNS,
            scope=scope,
            symbols=symbols,
            active=len(seen),
            prices=quotes,
            priceAdjustment=meta["priceAdjustment"],
            revision=meta.get("revision"),
            weights=meta.get("weights"),
            frames=chunks,
        )
        spool.seek(0)
        for frame in chunks:
            size = int.from_bytes(spool.read(4), "big")
            db.execute(
                "INSERT OR IGNORE INTO channel_chunks VALUES(?,?)",
                (frame["id"], spool.read(size)),
            )
    blob = _bytes(index)
    stamp = _hash(blob)
    db.execute("INSERT OR IGNORE INTO channel_indexes VALUES(?,?)", (stamp, blob))
    summary = dict(
        fingerprint=stamp,
        days=len(calendar),
        rows=rows,
        symbols=len(seen),
        scope=scope,
        start=calendar[0],
        end=calendar[-1],
        schema=VERSION,
        priceAdjustment=meta["priceAdjustment"],
        note=_note(scope, meta["priceAdjustment"]),
        omitted=omitted,
        prices=quotes,
        weights=index["weights"],
        revision=index["revision"],
    )
    if meta.get("_generation"):
        db.execute(
            "INSERT OR REPLACE INTO channel_sources VALUES(?,?,?)",
            (source, stamp, _bytes(summary).decode()),
        )
    return summary


def _data_fingerprint(files):
    from identity import version

    return version(p for group in files.values() for p in group)


def stage(db, stamp, directory):
    """Only the native queue can specify a new per-job scratch directory."""
    path = Path(directory) / "channel.frames"
    index = _read_index(db, stamp)
    with path.open("xb") as target:
        for block in index["frames"]:
            row = db.execute(
                "SELECT body FROM channel_chunks WHERE id=?", (block["id"],)
            ).fetchone()
            if not row:
                raise ValueError("缺少模型日快照 " + block["day"])
            target.write(len(row[0]).to_bytes(4, "big"))
            target.write(row[0])
    return dict(fingerprint=stamp, index=index)


def claim_stream():
    path = Path("channel.frames")
    stream = path.open("rb")
    path.unlink()
    return stream


class SignalTape:
    """Day projection. No future keys, post-trade fields or store on Context."""

    def __init__(self, snapshot, stream, feed):
        index = snapshot["index"]
        stamp = snapshot["fingerprint"]
        if _hash(_bytes(index)) != stamp:
            raise ValueError("信号快照与任务摘要不符")
        symbols = [] if feed.cfg["market"] else sorted(feed.cfg["symbols"])
        if (
            index.get("schema") != VERSION
            or tuple(index.get("columns", ())) != COLUMNS
            or [f["day"] for f in index["frames"]] != feed.calendar
            or index["symbols"] != symbols
            or index["scope"] != feed.cfg["signalSource"]
        ):
            raise ValueError("信号与运行区间、股票池不符")
        self.stream = stream
        self._frames = iter(index["frames"])
        self.scope = index["scope"]
        self.adjustment = index.get("priceAdjustment", "all")
        if self.adjustment not in ("all", "asof_raw") or (
            self.adjustment == "asof_raw"
            and (self.scope != "market" or feed.cfg["mode"] != "raw")
        ):
            raise ValueError("快照与执行日线的价格口径不符")
        self.identities = {}
        self.changed = set()
        self.stats = dict(
            fingerprint=stamp,
            days=len(index["frames"]),
            rows=sum(f["count"] for f in index["frames"]),
            symbols=index["active"],
            covered=0,
            missing=0,
            noQuote=0,
            scaled=0,
            priceAdjustment=self.adjustment,
            checkedRaw=0,
            maxCloseError=0.0,
            scope=self.scope,
            skippedOpen=0,
            entered=0,
            midExits=0,
            sameDayExits=0,
            identityChanges=0,
            identityUpgrades=0,
        )
        feed.audit["channels"] = self.stats
        feed.warnings.add(_note(self.scope, self.adjustment))

    def check_identity(self, s, day, asset_id, protected):
        """Separate proven issuer changes from enrichment by a first master ID.

        Symbols initially get a dated provisional epoch, such as ABC@origin.
        When the first permanent ID arrives, retain any known delisting/reset
        epoch as well. Never carry costs or rolling history across two issuers.
        """
        prior, old_epoch, old_id = self.identities.get(s, ("", None, None))
        provisional = asset_id.startswith(s + "@")
        if provisional:
            epoch = asset_id[len(s) + 1 :]
            changed = bool(
                old_epoch
                and old_epoch != epoch
                or prior
                and epoch != "origin"
                and epoch > prior
            )
            issuer = None if changed else old_id
        else:
            epoch = old_epoch
            issuer = asset_id
            changed = bool(old_id and old_id != issuer)
            if old_epoch and not old_id:
                self.stats["identityUpgrades"] += 1
        if changed:
            if s in protected:
                raise ValueError(
                    f"{day} {s} 持仓或跨夜委托涉及不同发行人，不能按同一证券估值"
                )
            self.changed.add(s)
            self.stats["identityChanges"] += 1
        self.identities[s] = (day, epoch, issuer)

    def at_close(self, day, bars, protected=(), links=None):
        frame = next(self._frames, None)
        if not frame or frame["day"] != day:
            raise ValueError(f"信号日期不一致 {day}")
        size = int.from_bytes(self.stream.read(4), "big")
        if not 0 < size <= 128 * 1024 * 1024:
            raise ValueError("信号日快照长度无效")
        raw = zlib.decompress(self.stream.read(size))
        if _hash(raw) != frame["id"]:
            raise ValueError("信号日快照校验失败 " + day)
        today = {}
        self.changed = set()
        unmatched = set(protected)
        linked = set()
        if self.scope == "market" and links:
            from quote_links import verify_links

            linked = verify_links(links, day, bars, protected, self.identities)
            for old in linked:
                target, start, *_ = links[old]
                if self.identities.get(target, ("",))[0] >= start:
                    protected = set(protected) | {target}
            unmatched.difference_update(linked)
        for row in json.loads(raw):
            values = dict(zip(COLUMNS, row, strict=True))
            s = values["symbol"]
            if self.scope == "market":
                if links and s in links:
                    if s in linked:
                        raise ValueError(f"{day} {s} 更名后仍有原代码身份记录")
                    self.stats["noQuote"] += 1
                    continue
                self.check_identity(s, day, values["asset_id"], protected)
                unmatched.discard(s)
            if s not in bars or bars[s].volume <= 0:
                self.stats["noQuote"] += 1
                continue
            close = values["close"]
            if not close:
                if values["v0"] != "insufficient":
                    raise ValueError(f"{day} {s} 信号缺少收盘价")
                self.stats["missing"] += 1
                continue
            if self.adjustment == "asof_raw":
                # Never infer a multiplier from an as-of raw prediction. Its
                # observed close must independently agree with the trade feed.
                delta = abs(bars[s].close - close)
                if delta > 1e-4 + 1e-10:
                    raise ValueError(
                        f"{day} {s} 模型与执行当日收盘原价不一致 {close} / {bars[s].close}"
                    )
                self.stats["checkedRaw"] += 1
                self.stats["maxCloseError"] = max(self.stats["maxCloseError"], delta)
            else:
                scale = bars[s].close / close
                self.stats["scaled"] += int(abs(1 - scale) > 1e-10)
                for k in PRICE:
                    if values[k] is not None:
                        values[k] *= scale
            values["day"] = day
            values["close"] = bars[s].close
            values["v0_close_pos"] = None
            if values["v0"] in ("up", "down", "range"):
                values["v0_close_pos"] = (bars[s].close - values["v0_lo"]) / (
                    values["v0_hi"] - values["v0_lo"]
                )
            for k in BOOL:
                values[k] = bool(values[k])
            self.stats["covered"] += 1
            today[s] = values
        if self.scope == "market":
            if linked:
                verify_links(links, day, bars, linked, self.identities)
            for s in unmatched:
                if s in bars and bars[s].volume > 0:
                    raise ValueError(
                        f"{day} {s} 持仓或隔夜委托缺少当日身份依据，暂停估值"
                    )
        return today

    def finish(self):
        if (
            next(self._frames, None)
            or self.stream.read(1)
            or self.stats["covered"] + self.stats["missing"] + self.stats["noQuote"]
            != self.stats["rows"]
        ):
            raise ValueError("信号字典尚未逐日对完")
        self.stream.close()
