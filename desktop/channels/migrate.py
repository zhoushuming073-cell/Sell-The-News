"""Import legacy V7 evidence into a read-only history, never into training.

Make byte-exact backups of the old files and their journals, and recover only
disposable copies. SQLite identities differ across the two application bundles,
so equality is checked using the content of individual logical records.
"""

from __future__ import annotations

import csv
import json
import sqlite3
from collections import Counter
from contextlib import closing
from dataclasses import dataclass
from datetime import date
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from . import reviews

TABLES = """
CREATE TABLE IF NOT EXISTS legacy_refs(
 source TEXT,ref TEXT,hash TEXT,origin TEXT,archive TEXT,
 PRIMARY KEY(source,ref,hash,origin,archive));
CREATE TABLE IF NOT EXISTS legacy_conflicts(
 source TEXT,ref TEXT,hash TEXT,symbol TEXT,day TEXT,summary TEXT,data TEXT,
 PRIMARY KEY(source,ref,hash));
"""
CARDS = {
    "flashcard_reviews.sqlite": ("普通单词卡", ""),
    "flashcard_reviews_directional_v1v2.sqlite": ("方向复盘", "dir12-"),
    "flashcard_reviews_preference_v1.sqlite": ("偏好单词卡", "pref1-"),
}
FILES = (*CARDS, "human-lab.sqlite", "channel_structure.sqlite", "score_reviews.sqlite")
ACTIONS = {
    "keep": "保留",
    "cut": "砍掉",
    "skip": "跳过",
    "reject": "拒绝",
    "absent": "无通道",
}
ARCHIVE = "imports"


def canonical(value):
    return json.dumps(
        value,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def checksum(value):
    return sha256(value).hexdigest()


def _date(value):
    return date.fromisoformat(str(value)).isoformat()


def _read_stable(source: Path):
    # Never open a writer or even create a SQLite -shm file in the old app's
    # directory. A shared-memory index is transient and reconstructed locally.
    suffixes = {".sqlite": ("-wal", "-journal"), ".duckdb": (".wal",)}.get(
        source.suffix, ()
    )
    paths = [source, *(Path(str(source) + s) for s in suffixes)]

    def read():
        return {f.name: f.read_bytes() for f in paths if f.is_file()}

    for _ in range(3):
        try:
            raw = read()
            if source.name in raw and raw[source.name] and raw == read():
                return raw
        except FileNotFoundError:
            continue
    raise ValueError(f"旧文件为空或仍在写入，稍后重试 · {source.name}")


def _stage(source: Path, folder: Path, tmp: Path):
    raw = _read_stable(source)
    sums = {name: checksum(b) for name, b in raw.items()}
    key = checksum(canonical(sums).encode())
    target = folder / key
    if not target.is_dir():
        with TemporaryDirectory(dir=folder) as stage:
            for name, b in raw.items():
                q = Path(stage) / name
                q.write_bytes(b)
                q.chmod(0o400)
            try:
                Path(stage).rename(target)
            except OSError:
                if not target.is_dir():
                    raise
    for name, digest in sums.items():
        if checksum((target / name).read_bytes()) != digest:
            raise ValueError(f"旧版归档完整性校验失败 · {name}")
        (tmp / name).write_bytes(raw[name])
    return {"id": key, "path": str(Path(ARCHIVE) / key / source.name), "files": sums}


@dataclass
class Item:
    source: str
    ref: str
    symbol: str
    day: str
    summary: str
    data: dict


def _chart(path, info):
    import duckdb

    # DuckDB may need to replay its WAL. This is the disposable directory.
    with duckdb.connect(str(path), config={"enable_external_access": False}) as db:
        rows = db.execute(
            "SELECT symbol,period,cutoff,payload,saved_at FROM chart_annotations ORDER BY 1,2,3"
        ).fetchall()
    info["tables"] = {"chart_annotations": len(rows)}
    info["symbols"] = len({r[0] for r in rows})
    windows = Counter()
    lines = 0
    seen_marks = set()
    for symbol, period, cutoff, payload, saved_at in rows:
        obj = json.loads(payload)
        latest = cutoff == "latest"
        # "latest" is not an exact historical timestamp, even if a drawn
        # channel happens to end at the rightmost candle of the chart.
        day = (obj.get("channel") or {}).get("end", "") if latest else _date(cutoff)
        rails = obj.get("lines", [])
        lines += len(rails)
        points = []
        for mark in obj.get("buy_marks", []):
            at = _date(mark["point"]["time"])
            visibility = (
                "latest"
                if latest
                else "same"
                if at == day
                else "later"
                if at < day
                else "unverified"
            )
            windows[visibility] += 1
            seen_marks.add((symbol, at))
            # V6 always populated strength=70 unless explicitly edited. The
            # original payload is kept for recovery, without inventing a vote.
            points.append({"date": at, "score": None, "visibility": visibility})
        visibility = "最新视图，截止未知" if latest else "历史快照"
        msg = f"{visibility} · {len(rails)} 条线 · {len(points)} 个买点"
        yield Item(
            "日线标注",
            f"{symbol}/{period}/{cutoff}",
            symbol,
            day,
            msg,
            {
                "period": period,
                "cutoff": cutoff,
                "saved_at": str(saved_at),
                "payload": obj,
                "points": points,
            },
        )
    info.update(
        lines=lines,
        marks=sum(windows.values()),
        unique_marks=len(seen_marks),
        windows=dict(windows),
    )


def _id(card_id, prefix):
    if not card_id.startswith(prefix):
        raise ValueError("旧单词卡编号不匹配")
    key = card_id[len(prefix) :]
    if len(key) < 12 or key[-11] != "-":
        raise ValueError("旧单词卡缺少观察日")
    return key[:-11], _date(key[-10:])


def _sqlite(path, info, exposed):
    with closing(sqlite3.connect(path)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA trusted_schema=OFF")
        if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise ValueError(f"旧版 SQLite 完整性校验失败 · {path.name}")
        db.execute("PRAGMA query_only=ON")
        names = {
            r[0]
            for r in db.execute(
                "select name from sqlite_master where type='table' and name not like 'sqlite_%'"
            )
        }
        info["tables"] = {
            t: db.execute(
                'select count(*) from "' + t.replace('"', '""') + '"'
            ).fetchone()[0]
            for t in sorted(names)
        }

        def rows(table):
            return (dict(r) for r in db.execute("SELECT * FROM " + table))

        if path.name in CARDS:
            source, prefix = CARDS[path.name]
            for r in rows("flashcard_reviews"):
                s, d = _id(r["card_id"], prefix)
                decision = ACTIONS.get(r["decision"], r["decision"])
                seen = r.get("max_seen")
                if seen is not None:
                    if not 0 <= seen <= 10:
                        raise ValueError("复盘天数越界")
                    if seen:
                        exposed[s, d] = max(exposed.get((s, d), 0), seen)
                detail = (
                    "可见范围未知"
                    if seen is None
                    else f"已看后 {seen} 日"
                    if seen
                    else "未展开后续"
                )
                yield Item(source, r["card_id"], s, d, f"{decision} · {detail}", r)
            if "replay_review_events" in names:
                # Prior reviews can have revealed more than the latest edit.
                # The event log is already archived. Do not count it as a vote.
                for r in rows("replay_review_events"):
                    s, d = _id(r["card_id"], prefix)
                    seen = r["max_seen"]
                    if not 0 <= seen <= 10:
                        raise ValueError("复盘历史天数越界")
                    if seen:
                        exposed[s, d] = max(exposed.get((s, d), 0), seen)
        elif path.name == "channel_structure.sqlite":
            for r in rows("shape_feedback"):
                key = r.get("event_key") or r["event_id"]
                yield Item(
                    "通道反馈",
                    str(key),
                    r["symbol"],
                    _date(r["observed"]),
                    ACTIONS.get(r["decision"], r["decision"]),
                    r,
                )
        elif path.name == "score_reviews.sqlite":
            for r in rows("score_reviews"):
                scope = "看过后续" if r["revealed"] else "未揭晓"
                yield Item(
                    "1.9 评分",
                    str(r["seq"]),
                    r["symbol"],
                    _date(r["day"]),
                    f"{r['model']} · {scope}",
                    r,
                )
        else:
            by_session = {}
            for r in rows("sessions"):
                raw = json.loads(r.pop("source_snapshot"))
                s, d = r["symbol"], _date(raw["as_of"])
                if s != raw["symbol"]:
                    raise ValueError("标注会话与证券不匹配")
                by_session[r["session_id"]] = (s, d)
                # Raw bars in the original include future candles. Do not
                # expose them in the host database. The file archive keeps all.
                yield Item("标注会话", r["session_id"], s, d, "旧会话 · 非训练标签", r)
            if "human_labels" in names:
                for r in rows("human_labels"):
                    s, d = by_session[r["session_id"]]
                    yield Item(
                        "人工标签",
                        r["label_id"],
                        s,
                        d,
                        f"旧标签 · 修订 {r['revision']}",
                        r,
                    )


def _audit(path, info, reference):
    data = json.loads(path.read_bytes())
    if data.get("format") != "v7-box-user-review-1" or not data.get("batch"):
        raise ValueError("评分审核格式不匹配")
    cards = {}
    if reference:
        if data["batch"] != reference["batch"]:
            raise ValueError("评分审核与原图批次不匹配")
        cards = {c["id"]: c for c in reference["cards"]}
    confirmed = edited = 0
    keys = set()
    for r in data["rows"]:
        key, s, d = r["id"], r["symbol"], _date(r["date"])
        if key in keys:
            raise ValueError("评分图号重复")
        keys.add(key)
        if reference:
            c = cards.get(key)
            if (
                not c
                or (s, d) != (c["symbol"], c["date"])
                or c["dates"][-1] != d
                or any(c[k] != r["initial"][k] for k in ("shape", "entry"))
            ):
                raise ValueError(f"评分原图校验失败 · {key}")
        approved = r["status"] == "已确认"
        changed = []
        if approved:
            review = r["review"]
            for k in ("shape", "entry"):
                value = review[k]
                if type(value) not in (float, int) or not 0 <= value <= 100:
                    raise ValueError("审核评分越界")
                if value != r["initial"][k]:
                    changed.append(k)
            confirmed += 1
            edited += bool(changed)
            status = "主动改分" if changed else "确认初稿"
            msg = f"{status} · 形态 {review['shape']} · 买点 {review['entry']}"
        else:
            msg = "待审核 · 未评分"
        yield Item(
            "箱体审核",
            data["batch"] + "/" + key,
            s,
            d,
            msg,
            {"row": r, "confirmed": approved, "edited_fields": changed, "seen": None},
        )
    info.update(
        rows=len(keys),
        confirmed=confirmed,
        edited=edited,
        accepted_initial=confirmed - edited,
        pending=len(keys) - confirmed,
        batch=data["batch"],
    )


# Pin the complete legacy export without embedding individual feedback.
BLIND_EXPORT_SHA256 = "79770f7132929f9e3b83f17118e592fb11ef0b4c7c6c73e4e26023ab62896a85"


def _narrow(path, info):
    if sha256(path.read_bytes()).hexdigest() != BLIND_EXPORT_SHA256:
        raise ValueError("盲审偏窄反馈与原图不匹配")
    matched = {}
    with path.open(encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            if r["用户指出偏窄"].lower() not in ("true", "1"):
                continue
            k = r["盲图号"]
            s, d = r["代码"], _date(r["截止日"])
            matched[k] = (s, d)
            yield Item(
                "用户补充",
                "盲审/" + k,
                s,
                d,
                k + " · 通道偏窄",
                {
                    "album": "盲审",
                    "id": k,
                    "tag": "通道太窄",
                    "score": None,
                    "seen": None,
                },
            )
    info["narrow"] = len(matched)


def _notes(path, info):
    """Import explicit retrospective examples without assigning any inferred labels."""
    obj = json.loads(path.read_bytes())
    if obj.get("format") != "stn-review-notes-1" or not obj.get("source"):
        raise ValueError("复核线索缺少原始来源")
    count = 0
    for item in obj["rows"]:
        symbol, day = str(item["symbol"]).upper(), _date(item["day"])
        strength = item["entry"]
        reviews.value(strength)
        side = {"up": "上行", "down": "下行", "range": "震荡"}[item["direction"]]
        yield Item(
            "图例复核",
            symbol + "/" + day,
            symbol,
            day,
            f"{side} · 买入强度 {strength} · 回看图例",
            {**item, "note": obj["source"]},
        )
        count += 1
    info["examples"] = count


def _ingest(db, staged, exposed):
    added = duplicates = conflicts = 0
    for origin, archive, item in staged:
        source, ref = item.source, item.ref
        data = canonical(item.data)
        digest = checksum(data.encode())
        row = db.execute(
            "select data from legacy where source=? and ref=?", (source, ref)
        ).fetchone()
        if row is None:
            db.execute(
                "insert into legacy(source,ref,symbol,day,summary,data) values (?,?,?,?,?,?)",
                (source, ref, item.symbol, item.day, item.summary, data),
            )
            added += 1
        elif row[0] == data:
            duplicates += 1
        else:
            # Preserve the first accepted source. Disagreements remain
            # separately inspectable even when encountered during retries.
            db.execute(
                "insert or ignore into legacy_conflicts values (?,?,?,?,?,?,?)",
                (source, ref, digest, item.symbol, item.day, item.summary, data),
            )
            conflicts += 1
        db.execute(
            "insert or ignore into legacy_refs values (?,?,?,?,?)",
            (source, ref, digest, origin, archive),
        )
    for (s, d), days in exposed.items():
        reviews.record_view(db, s, d, aided=True, seen=days)
    for _, _, item in staged:
        if item.source == "图例复核":
            # The user has already made a retrospective judgement on a later
            # chart. Never count the same example as a first independent vote.
            reviews.record_view(db, item.symbol, item.day, aided=True)
    return {
        "added": added,
        "duplicates": duplicates,
        "conflicts": conflicts,
        "counts": dict(
            db.execute(
                "select source,count(*) from legacy group by source order by source"
            )
        ),
    }


def migrate(
    root: Path,
    data: Path,
    legacy_home: Path | None = None,
    audit: Path | None = None,
    notes: Path | None = None,
) -> dict:
    """Idempotent migration. Caller chooses the destination, normally Reversal/v7."""
    root, data = Path(root), Path(data)
    home = (
        Path(legacy_home)
        if legacy_home is not None
        else Path.home() / "Library/Application Support"
    )
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    folder = root / ARCHIVE
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    sources = {
        "Sell the News/chart_annotations.duckdb": data / "chart_annotations.duckdb"
    }
    if notes is not None:
        notes = Path(notes)
        if not notes.is_file():
            raise FileNotFoundError(notes)
        sources["复核/" + notes.name] = notes
    for app in ("V7HumanLab", "V7HumanLab19"):
        for f in FILES:
            # The original app predates the two independent scores.
            if (
                app == "V7HumanLab"
                and f == "score_reviews.sqlite"
                and not (home / app / f).exists()
            ):
                continue
            sources[app + "/" + f] = home / app / f
    if audit is not None:
        audit = Path(audit)
        if not audit.is_file():
            raise FileNotFoundError(audit)
        base = audit.parent
        sources.update(
            {
                "审核/评分明细.json": base / "评分明细.json",
                "审核/模拟日线.json": base / "模拟日线.json",
                "审核/" + audit.name: audit,
                "盲审/当期741张逐图复核.csv": base.parent.parent
                / "scoring19_assessment/当期741张逐图复核.csv",
            }
        )
    staged, archives, exposed = [], {}, {}
    reference = None
    for origin, source in sources.items():
        if not source.is_file():
            continue
        with TemporaryDirectory(dir=folder) as tmp:
            info = archives[origin] = _stage(source, folder, Path(tmp))
            path = Path(tmp) / source.name
            if source == notes:
                items = _notes(path, info)
            elif source == audit:
                items = _audit(path, info, reference)
            elif source.suffix == ".sqlite":
                items = _sqlite(path, info, exposed)
            elif source.suffix == ".duckdb":
                items = _chart(path, info)
            elif origin == "审核/评分明细.json":
                reference = json.loads(path.read_bytes())
                info["pilot"] = len(reference["cards"])
                continue
            elif origin == "审核/模拟日线.json":
                obj = json.loads(path.read_bytes())
                if obj.get("synthetic") is not True:
                    raise ValueError("模拟图标识缺失")
                info["synthetic"] = len(obj["drawings"])
                continue
            else:
                items = _narrow(path, info)
            for record in items:
                staged.append((origin, info["id"], record))

    manifest = {
        "archives": archives,
        "missing": sorted(sources.keys() - archives.keys()),
        "seen": len(exposed),
    }
    encoded = canonical(manifest).encode()
    label = checksum(encoded)
    archive = folder / (label + ".json")
    if not archive.exists():
        with TemporaryDirectory(dir=folder) as tmp:
            f = Path(tmp) / "manifest.json"
            f.write_bytes(encoded)
            f.chmod(0o400)
            f.replace(archive)
    if archive.read_bytes() != encoded:
        raise ValueError("迁移清单校验失败")
    with closing(reviews.open_db(root)) as db:
        db.executescript(TABLES)
        with reviews.transaction(db):
            result = _ingest(db, staged, exposed)
            result.update(
                manifest=str(archive),
                archives=archives,
                missing=manifest["missing"],
                seen=len(exposed),
            )
            result["stats"] = {
                name: {
                    k: v
                    for k, v in info.items()
                    if k not in ("files", "id", "path", "tables")
                }
                for name, info in archives.items()
                if "tables" not in info or "lines" in info
            }
            prior = reviews.get(db, "legacy-" + label)
            if not prior:
                reviews.put(
                    db,
                    "legacy-" + label,
                    {
                        "manifest": str(archive.relative_to(root)),
                        "counts": result["counts"],
                    },
                )
                reviews.audit(
                    db,
                    "legacy_import",
                    {
                        "manifest": label,
                        "added": result["added"],
                        "conflicts": result["conflicts"],
                    },
                )
    return result
