"""Append-only local human reviews. A post-reveal edit never replaces a blind target."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
import os
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

from . import personal

DDL = """
CREATE TABLE IF NOT EXISTS revisions(
 id INTEGER PRIMARY KEY, request TEXT UNIQUE, previous INTEGER NOT NULL,
 symbol TEXT NOT NULL, day TEXT NOT NULL, pool TEXT NOT NULL,
 stamp TEXT NOT NULL, doc TEXT NOT NULL, profile BLOB, raw TEXT NOT NULL, bars TEXT NOT NULL,
 seen INTEGER NOT NULL, aided INTEGER NOT NULL, undo INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS heads(symbol TEXT, day TEXT, id INTEGER NOT NULL DEFAULT 0,
 blind_id INTEGER NOT NULL DEFAULT 0, seen INTEGER NOT NULL DEFAULT 0, aided INTEGER NOT NULL DEFAULT 0,
 PRIMARY KEY(symbol,day));
CREATE TABLE IF NOT EXISTS versions(id INTEGER PRIMARY KEY, stamp TEXT, members TEXT, model TEXT, report TEXT,
 origin TEXT, state TEXT, count INTEGER);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS tags(name TEXT PRIMARY KEY, skill TEXT NOT NULL, sign INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS decks(pool TEXT,day TEXT,symbols TEXT,PRIMARY KEY(pool,day));
CREATE TABLE IF NOT EXISTS legacy(source TEXT, ref TEXT, symbol TEXT, day TEXT, summary TEXT, data TEXT,
 PRIMARY KEY(source,ref));
CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,stamp TEXT,action TEXT,payload TEXT);
CREATE TABLE IF NOT EXISTS reports(symbol TEXT,day TEXT,stamp TEXT,PRIMARY KEY(symbol,day));
CREATE TABLE IF NOT EXISTS training_manifest(version INTEGER PRIMARY KEY,stamp TEXT NOT NULL,
    digest TEXT NOT NULL, details TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS observations(revision INTEGER PRIMARY KEY, signature TEXT NOT NULL,
    market_revision TEXT NOT NULL,asset_id TEXT,known TEXT);
CREATE INDEX IF NOT EXISTS legacy_symbol ON legacy(symbol,day);
"""


def now():
    return dt.datetime.now(dt.UTC).isoformat(timespec="milliseconds")


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def open_db(root):
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    db = sqlite3.connect(root / "feedback.sqlite", timeout=10, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA synchronous=FULL")
    db.executescript(DDL)
    return db


@contextmanager
def transaction(db):
    db.execute("BEGIN IMMEDIATE")
    try:
        yield
        db.commit()
    except BaseException:
        db.rollback()
        raise


def get(db, key, fallback=None):
    row = db.execute("select value from settings where key=?", (key,)).fetchone()
    return json.loads(row[0]) if row else fallback


def put(db, key, value):
    db.execute("insert or replace into settings values (?,?)", (key, encode(value)))


def audit(db, action, value):
    db.execute(
        "insert into events(stamp,action,payload) values(?,?,?)",
        (now(), action, encode(value)),
    )


def tags(db):
    return {
        **personal.TAGS,
        **{k: (s, v) for k, s, v in db.execute("select * from tags order by rowid")},
    }


def add_tag(db, name, skill, sign):
    if (
        not isinstance(name, str)
        or not name.strip()
        or len(name) > 14
        or any(ord(c) < 32 for c in name)
    ):
        raise ValueError("标签长度需为 1–14 个字符")
    name = name.strip()
    if (
        skill not in ("形态", "买点", "复核")
        or type(sign) != int
        or sign not in (-1, 0, 1)
    ):
        raise ValueError("请选择影响的项目和方向")
    with transaction(db):
        if name in tags(db):
            raise ValueError("该标签已存在")
        db.execute("insert into tags values(?,?,?)", (name, skill, sign))
    return tags(db)


def value(x):
    if type(x) not in (float, int) or not math.isfinite(x) or not 0 <= x <= 100:
        raise ValueError("评分需为 0–100，未评分请留空")
    return x


def validate(doc, allowed, bars, seen):
    if not isinstance(doc, dict) or not set(doc) <= {
        "tags",
        "shape",
        "entry",
        "direction",
        "decision",
        "note",
        "drawing",
    }:
        raise ValueError("标注格式不正确")
    doc = {k: v for k, v in doc.items() if v is not None}
    for key in ("shape", "entry"):
        if key in doc:
            value(doc[key])
    if doc.get("direction") not in (None, "absent", "up", "down", "range"):
        raise ValueError("不支持的通道")
    if doc.get("decision") not in (None, "keep", "reject", "skip"):
        raise ValueError("不支持的操作")
    note = doc.get("note", "")
    if not isinstance(note, str) or len(note) > 800:
        raise ValueError("备注最多 800 字")
    selected = doc.get("tags", [])
    if not isinstance(selected, list) or not all(
        isinstance(t, str) and t in allowed for t in selected
    ):
        raise ValueError("未知标签")
    if len(selected) != len(set(selected)):
        raise ValueError("标签重复")
    for s in {allowed[t][0] for t in selected}:
        if s == "后续" and seen < 10:
            raise ValueError("请先揭晓完整 10 个交易日，再记录后续走势标签")
        if (
            len(
                {
                    allowed[t][1]
                    for t in selected
                    if allowed[t][0] == s and allowed[t][1]
                }
            )
            > 1
        ):
            raise ValueError("同一能力的相反标签只能选择一个")
    draw = doc.get("drawing", {})
    if not isinstance(draw, dict) or not set(draw) <= {"upper", "lower", "buys"}:
        raise ValueError("标注图形无效")
    dates = [b["date"] for b in bars]
    for k in ("upper", "lower"):
        if k not in draw:
            continue
        line = draw[k]
        if (
            set(line) != {"start", "end", "a", "b"}
            or line["start"] not in dates
            or line["end"] not in dates
            or line["end"] <= line["start"]
        ):
            raise ValueError("端点必须位于可见历史且按日期递增")
        for v in (line["a"], line["b"]):
            if type(v) not in (int, float) or not 0 < v < 1e10:
                raise ValueError("通道价格无效")
    if "upper" in draw and "lower" in draw:

        def y(line, t):
            u, v = dates.index(line["start"]), dates.index(line["end"])
            return line["a"] + (line["b"] - line["a"]) * (t - u) / (v - u)

        lo, hi = draw["lower"], draw["upper"]
        for t in (max(dates.index(z["start"]) for z in (lo, hi)), len(dates) - 1):
            if y(lo, t) >= y(hi, t):
                raise ValueError("两条线交叉，请保持上沿高于下沿")
    buys = draw.get("buys", [])
    if not isinstance(buys, list) or len(buys) > len(dates):
        raise ValueError("买点数量无效")
    for b in buys:
        if (
            not isinstance(b, dict)
            or not set(b) <= {"date", "score"}
            or b.get("date") not in dates
        ):
            raise ValueError("买点超出截止日")
        if b.get("score") is not None:
            value(b["score"])
    if len({b["date"] for b in buys}) != len(buys):
        raise ValueError("重复的买点")
    if not (draw.get("lower") or draw.get("upper") or buys):
        doc.pop("drawing", None)
    if not selected:
        doc.pop("tags", None)
    if not note.strip():
        doc.pop("note", None)
    return doc


def project_drawing(db, review, bars):
    """Preserve an endpoint's distance from that day's close across price bases.

    Only the display copy is reprojected. Historical votes keep their original
    prices, bars, descriptors and scores, even when undone from a different pool.
    """
    drawing = review["doc"].get("drawing")
    if not drawing or not bars:
        return
    before = json.loads(
        db.execute("select bars from revisions where id=?", (review["id"],)).fetchone()[
            0
        ]
    )
    old = {r["date"]: r["close"] for r in before}
    new = {r["date"]: r["close"] for r in bars}
    dates = {b["date"] for b in drawing.get("buys", [])}
    for key in ("upper", "lower"):
        if line := drawing.get(key):
            dates.update([line["start"], line["end"]])
    if any(not old.get(t) or not new.get(t) for t in dates):
        review["doc"].pop("drawing")
        review["readOnly"] = "原标注的交易日不全，请从「标注记录」打开原股票池后再编辑"
        return
    for key in ("upper", "lower"):
        if line := drawing.get(key):
            for date_key, value_key in (("start", "a"), ("end", "b")):
                day = line[date_key]
                if old[day] != new[day]:
                    line[value_key] *= new[day] / old[day]
                    review["converted"] = True


def head(db, symbol, day, bars=None):
    row = db.execute(
        """select h.id,h.blind_id,h.seen,h.aided,r.doc,r.stamp,r.previous,r.undo,
        exists(select 1 from reports t where t.symbol=h.symbol and t.day=h.day) report
        from heads h left join revisions r on h.id=r.id where h.symbol=? and h.day=?""",
        (symbol, day),
    ).fetchone()
    if not row:
        return {
            "id": 0,
            "blind_id": 0,
            "seen": 0,
            "aided": 0,
            "doc": {},
            "stamp": None,
            "canUndo": False,
        }
    data = dict(row)
    data.update(
        doc=json.loads(row["doc"] or "{}"),
        canUndo=bool(row["id"])
        and (not row["undo"] or bool(row["previous"]) or row["doc"] != "{}"),
    )
    project_drawing(db, data, bars)
    return data


def record_view(db, s, d, aided=False, seen=0):
    db.execute(
        """insert into heads(symbol,day,seen,aided) values(?,?,?,?) on conflict(symbol,day)
        do update set seen=max(seen,excluded.seen),aided=max(aided,excluded.aided)""",
        (s, d, seen, int(aided)),
    )


def from_report(db, s, d):
    """Knowing the outcome in the trade list ends blinding even if the chart is closed."""
    with transaction(db):
        db.execute("insert or ignore into reports values(?,?,?)", (s, d, now()))
        record_view(db, s, d, aided=True, seen=1)


def facts(db):
    # One vote per observation. Historical post-reveal edits can train only the outcome head.
    rs = db.execute("""select r.id,r.symbol,r.day,r.doc,r.profile,r.raw,0 risk from heads h join revisions r on h.blind_id=r.id
       union all select r.id,r.symbol,r.day,r.doc,r.profile,r.raw,1 risk from heads h join revisions r on h.id=r.id where r.seen>=10 and h.seen>=10
       order by 1""")
    items = []
    for row in rs:
        item = dict(row)
        item.update(
            doc=json.loads(row["doc"]),
            profile=personal.vector(row["profile"]),
            raw=json.loads(row["raw"]),
        )
        if not item["doc"] or item["profile"] is None:
            continue
        if item["risk"] and not set(item["doc"].get("tags", [])) & {
            "短破收回",
            "持续失效",
        }:
            continue
        items.append(item)
    return items


def mode(db):
    return get(db, "mode", "live")


def active(db):
    pin = mode(db)
    if pin == "base":
        return {}
    if pin == "live":
        return get(db, "live", {})
    row = db.execute("select model from versions where id=?", (int(pin),)).fetchone()
    if not row:
        raise ValueError("发布版本已缺失")
    return json.loads(row[0])


def status(db):
    return {
        "mode": mode(db),
        "total": get(db, "total", 0),
        "examples": get(db, "examples", {}),
        "generation": get(db, "generation", 0),
        "pending": get(db, "pending", 0),
        "trained": get(db, "trained"),
        "auto": get(db, "auto", True),
    }


def training_signature(groups):
    """Count distinct observations, not clicks, notes or revisions of an unchanged target."""
    signatures = {}
    for name, items in sorted(groups.items()):
        for _, symbol, day, profile, y in items:
            key = symbol + "/" + day
            signatures.setdefault(key, []).append([name, y, profile])
    return {
        key: hashlib.sha256(encode(values).encode()).hexdigest()
        for key, values in signatures.items()
    }


def save(db, data, raw, profile, bars):
    s, d = data["symbol"], data["day"]
    request = data.get("request")
    if not isinstance(request, str) or not 8 <= len(request) <= 96:
        raise ValueError("缺少保存标识")
    with transaction(db):
        state = head(db, s, d, bars)
        exists = db.execute(
            "select symbol,day from revisions where request=?", (request,)
        ).fetchone()
        if exists:
            if tuple(exists) != (s, d):
                raise ValueError("重复请求")
            return state
        if data.get("rev") != state["id"]:
            raise ValueError("该卡已在别处修改，请重新打开后再保存")
        if state.get("readOnly"):
            raise ValueError(state["readOnly"])
        undo = data.get("op") == "undo"
        prior = state["id"]
        if undo:
            if not state["canUndo"]:
                raise ValueError("没有可撤销的改动")
            target = state["previous"]
            source = db.execute(
                "select doc,previous,seen,pool,bars,raw,profile from revisions where id=?",
                (target,),
            ).fetchone()
            doc = json.loads(source[0]) if source else {}
            prior = source["previous"] if source else 0
        else:
            doc = validate(data.get("doc"), tags(db), bars, state["seen"])
            if doc == state["doc"]:
                return state
        if not bars or bars[-1]["date"] != d:
            raise ValueError("截止日无有效行情，不能标注")
        stamp = now()
        restore = source if undo else None
        rev = db.execute(
            """insert into revisions(request,previous,symbol,day,pool,stamp,doc,profile,raw,bars,seen,aided,undo)
          values(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                request,
                prior,
                s,
                d,
                restore["pool"] if restore else data["pool"],
                stamp,
                encode(doc),
                restore["profile"] if restore else profile,
                restore["raw"] if restore else encode(raw),
                restore["bars"] if restore else encode(bars),
                state["seen"],
                state["aided"],
                int(undo),
            ),
        ).lastrowid
        if restore:
            db.execute(
                """insert into observations select ?,signature,market_revision,asset_id,known
                       from observations where revision=?""",
                (rev, target),
            )
        elif "snapshot" in data:
            db.execute(
                "insert into observations values(?,?,?,?,?)",
                (rev, data["stamp"], *data["snapshot"]),
            )
        # Preserve the original as-of label even after the same chart has been revealed.
        locked = state["blind_id"] if state["seen"] else rev
        if undo and state["seen"]:
            if not source:
                locked = 0
            elif not source["seen"]:
                locked = target
        db.execute(
            """insert into heads(symbol,day,id,blind_id) values(?,?,?,?)
            on conflict(symbol,day) do update set id=excluded.id,blind_id=excluded.blind_id""",
            (s, d, rev, locked),
        )
        examples = facts(db)
        groups = personal.training_rows(examples, tags(db))
        teach = {r[0] for rows in groups.values() for r in rows}
        pool = {e["id"] for e in examples if not e["risk"]} & teach
        weights = {k: personal.train_head(k, rows) for k, rows in groups.items()}
        put(db, "live", weights)
        put(db, "examples", {k: len(v) for k, v in groups.items()})
        put(db, "total", len(pool))
        put(db, "generation", rev)
        put(db, "trained", stamp)
        signatures = training_signature(groups)
        previous = get(db, "signatures", {})
        pending = sum(
            signatures.get(k) != previous.get(k)
            for k in set(signatures) | set(previous)
        )
        put(db, "pending", pending if signatures else 0)
        audit(
            db,
            "undo" if undo else "save",
            {
                "symbol": s,
                "day": d,
                "from": state["id"],
                "to": rev,
                "labels": len(teach),
            },
        )
    saved = head(db, s, d, bars)
    saved["targets"] = [
        k
        for k, samples in groups.items()
        if any(sample[0] == rev for sample in samples)
    ]
    return saved


def evaluate(db, root, manual):
    """Train from a consistent snapshot, commit only after all checks complete."""
    with transaction(db):
        groups = personal.training_rows(facts(db), tags(db))
        generation = get(db, "generation", 0)
    if not groups:
        raise ValueError("先为一张有完整行情的卡片选择有效标签或评分")
    members = sorted({r[0] for v in groups.values() for r in v})
    signatures = training_signature(groups)
    if not manual and (not get(db, "auto", True) or get(db, "pending", 0) < 10):
        return status(db)
    flag = root / "cancel"
    weights, report = personal.validate(groups, flag.exists)
    if flag.exists():
        raise InterruptedError("训练已取消")
    scored = [a for a in report.values() if a["tested"]]
    for score in report.values():
        for item in score.get("examples", []):
            item["pool"] = db.execute(
                "select pool from revisions where id=?", (item["id"],)
            ).fetchone()[0]
    tested_keys = {
        (r[1], r[2])
        for k, values in groups.items()
        if report[k]["tested"]
        for r in values
        if r[0] in report[k]["validationIds"]
    }
    eligible = (
        bool(scored)
        and len(tested_keys) >= 8
        and all(a["loss"] <= min(a["baseline"], a["online"]) + 1.0e-8 for a in scored)
        and any(a["loss"] < a["baseline"] - 1.0e-6 for a in scored)
    )
    with transaction(db):
        current = generation == get(db, "generation", 0)
        state = (
            ("passed" if eligible else "review" if scored else "few")
            if current
            else "changed"
        )
        last = db.execute(
            "select id,members from versions order by id desc limit 1"
        ).fetchone()
        if (
            not last
            or json.loads(last["members"]) != members
            or (current and get(db, "signatures", {}) != signatures)
        ):
            version = db.execute(
                """insert into versions(stamp,members,model,report,origin,state,count)
                values(?,?,?,?,?,?,?)""",
                (
                    now(),
                    encode(members),
                    encode({k: v for k, v in weights.items() if report[k]["tested"]}),
                    encode(report),
                    "manual" if manual else "auto",
                    state,
                    len(signatures),
                ),
            ).lastrowid
            manifest = {
                "generation": generation,
                "samples": signatures,
                "code": {
                    p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                    for p in [Path(personal.__file__), Path(__file__)]
                },
                "tasks": {
                    k: {
                        "fit": v.get("trainIds", []),
                        "test": v.get("validationIds", []),
                    }
                    for k, v in report.items()
                },
            }
            body = encode(manifest)
            digest = hashlib.sha256(body.encode()).hexdigest()
            db.execute(
                "insert into training_manifest values(?,?,?,?)",
                (version, now(), digest, body),
            )
            audit(
                db,
                "fit",
                {
                    "id": version,
                    "generation": generation,
                    "state": state,
                    "manifest": digest,
                },
            )
        if current:
            put(db, "pending", 0)
            put(db, "members", members)
            put(db, "signatures", signatures)
    return status(db)


def switch(db, choice):
    with transaction(db):
        if choice not in ("base", "live"):
            if type(choice) != int:
                raise ValueError("版本不存在")
            row = db.execute(
                "select state from versions where id=?", (choice,)
            ).fetchone()
            if not row or row[0] != "passed":
                raise ValueError("没有通过独立检查，保留当前版本")
        audit(db, "switch", {"previous": mode(db), "mode": choice})
        put(db, "mode", choice)
    return status(db)


def records(db, term="", offset=0):
    q = str(term).strip()[:100].upper()
    clause = (
        " where instr(upper(symbol),?)>0 or instr(upper(doc),?)>0 or instr(day,?)>0"
    )
    args = (q, q, q)
    count = db.execute("select count(*) from revisions" + clause, args).fetchone()[0]
    offset = max(0, min(int(offset), max(0, count - 1)))
    changes = [
        dict(r)
        for r in db.execute(
            "select id,stamp,symbol,day,seen,undo,doc,pool from revisions"
            + clause
            + " order by id desc limit 100 offset ?",
            (*args, offset),
        )
    ]
    for row in changes:
        row["doc"] = json.loads(row["doc"])
    return {"rows": changes, "count": count}


def backup(db, folder: Path):
    """Create a user-initiated consistent copy incl. uncheckpointed WAL pages."""
    if not folder.is_dir():
        raise ValueError("未找到下载文件夹")
    name = (
        "反转标注与偏好-" + dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f") + ".sqlite"
    )
    path = folder / name
    os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    try:
        with closing(sqlite3.connect(path)) as dest:
            db.backup(dest)
            dest.execute("pragma journal_mode=delete")
            if dest.execute("pragma quick_check").fetchone()[0] != "ok":
                raise ValueError("备份核验未通过")
            count = dest.execute("select count(*) from revisions").fetchone()[0]
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return {"name": name, "count": count}


def center(db):
    versions = []
    for row in db.execute(
        """select v.id,v.stamp,v.report,v.origin,v.state,v.count,t.digest
        from versions v left join training_manifest t on t.version=v.id order by v.id desc limit 30"""
    ):
        report = json.loads(row["report"])
        for skill in report.values():
            skill.pop("trainIds", None)
            skill.pop("validationIds", None)
        versions.append({**dict(row), "report": report})
    counts = dict(db.execute("select source,count(*) from legacy group by 1"))
    reviewed = db.execute("""select count(*),coalesce(sum(h.seen>0),0),
            coalesce(sum(b.aided=0 and b.seen=0 and b.doc!='{}'),0)
        from heads h join revisions r on h.id=r.id left join revisions b on h.blind_id=b.id
        where r.doc!='{}'""").fetchone()
    recent = records(db)
    return {
        "state": status(db),
        "versions": versions,
        "legacy": counts,
        "history": recent["rows"],
        "reviewed": reviewed[0],
        "post": reviewed[1],
        "blind": reviewed[2],
        "tags": tags(db),
        "events": recent["count"],
    }
